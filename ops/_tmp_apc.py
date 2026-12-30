#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Dernier contrôle ponctuel après le nettoyage ACME du 2026-12-31 :
  - Programmé le 2027-01-02 à 19:00 UTC (après le passage quotidien ACME de Traefik de 18:40 UTC).
  - Analyse les logs de coolify-proxy depuis SINCE_UTC (défaut 2027-01-01T00:00:00Z, ce qui couvre les passes
    de renouvellement des 01/01 et 02/01 à 18:40 UTC, toutes deux postérieures au nettoyage).
  - Détecte spécifiquement les erreurs de RENOUVELLEMENT ACME ('Error renewing ACME certificate' ou ligne ERR de renouvellement),
    sans faux positif sur les jetons de challenge inconnus demandés par des robots externes.
  - Vérifie aussi en direct les certificats servis sur publish, hermes, dex, care et auth (valides et > 14 j restants).
  - Envoie un e-mail de synthèse via Brevo à ALERT_EMAIL_TO :
      [OK] ou [ALERTE] selon résultat.
  - Garde de date CHECK_DATE_UTC (défaut 2027-01-02) : no-op code 0 à toute autre date sauf FORCE_RUN=1 ou DRY_RUN=1.
  - DRY_RUN=1 : aucun e-mail, aucune attente ; SINCE_UTC peut être fourni pour tester la détection sur une période connue.
"""

import html
import http.client
import json
import os
import socket
import ssl
import sys
import urllib.request
from datetime import datetime, timezone

CHECK_DATE_UTC = os.environ.get('CHECK_DATE_UTC', '2027-01-02')
SINCE_UTC = os.environ.get('SINCE_UTC', '2027-01-01T00:00:00Z')
FORCE_RUN = os.environ.get('FORCE_RUN') == '1'
DRY_RUN = os.environ.get('DRY_RUN') == '1'
ALERT_TO = [e.strip() for e in os.environ.get('ALERT_EMAIL_TO', 'richard.yi@medicalcity.ai').split(',') if e.strip()]
TLS_DOMAINS_CHECK = ['publish.medicalcity.ai', 'hermes.medicalcity.ai', 'dex.medicalcity.ai', 'care.medicalcity.ai', 'auth.medicalcity.ai']


def _unix_http_get(path, timeout=45):
    class U(http.client.HTTPConnection):
        def __init__(self):
            super().__init__('localhost', timeout=timeout)
        def connect(self):
            self.sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
            self.sock.settimeout(timeout)
            self.sock.connect('/var/run/docker.sock')
    c = U()
    c.request('GET', path)
    r = c.getresponse()
    b = r.read()
    status = r.status
    c.close()
    if status >= 400:
        raise RuntimeError(f'Docker API GET {path} -> HTTP {status}')
    return b


def get_brevo_key():
    conts = json.loads(_unix_http_get('/containers/json'))
    ids = [c['Id'] for c in conts if any(str(n).startswith('/brevo-sync-') for n in c.get('Names', []))]
    ins = json.loads(_unix_http_get(f'/containers/{ids[0]}/json'))
    for e in (ins['Config'].get('Env') or []):
        if e.startswith('BREVO_API_KEY='):
            return e.split('=', 1)[1]
    raise RuntimeError('BREVO_API_KEY introuvable sur brevo-sync')


def send_brevo_email(subject, text_body):
    key = get_brevo_key()
    def breq(path, method='GET', payload=None):
        hdrs = {'api-key': key, 'Accept': 'application/json', 'User-Agent': 'MedicalCity-ACME-PostCheck/1.0'}
        data = None
        if payload is not None:
            data = json.dumps(payload, ensure_ascii=False).encode('utf-8')
            hdrs['Content-Type'] = 'application/json'
        req = urllib.request.Request('https://api.brevo.com/v3/' + path, data=data, headers=hdrs, method=method)
        with urllib.request.urlopen(req, timeout=25) as r:
            raw = r.read()
            return r.status, json.loads(raw) if raw else {}
    _, data = breq('senders?limit=50')
    active = [x for x in (data.get('senders') or []) if x.get('active') and x.get('email')]
    mc = [x for x in active if str(x.get('email', '')).endswith('@medicalcity.ai')]
    sender = (mc or active)[0]['email']
    html_body = '<html><body style="font-family:Arial,sans-serif;font-size:14px;color:#1f2937;line-height:1.5"><pre style="font-family:Consolas,monospace;font-size:12px;white-space:pre-wrap">' + html.escape(text_body) + '</pre></body></html>'
    st, resp = breq('smtp/email', 'POST', {'sender': {'name': 'MedicalCity Monitoring', 'email': sender},
                                         'to': [{'email': e} for e in ALERT_TO], 'subject': subject,
                                         'textContent': text_body, 'htmlContent': html_body})
    print(f'EMAIL ENVOYÉ via Brevo HTTP {st} -> {ALERT_TO} (messageId={resp.get("messageId", "")})', flush=True)


def read_proxy_logs_since(since_dt):
    raw = _unix_http_get(f'/containers/coolify-proxy/logs?stdout=1&stderr=1&since={int(since_dt.timestamp())}&timestamps=1')
    frames, i = [], 0
    while i + 8 <= len(raw):
        if raw[i] in (0, 1, 2) and raw[i + 1:i + 4] == b'\x00\x00\x00':
            sz = int.from_bytes(raw[i + 4:i + 8], 'big')
            frames.append(raw[i + 8:i + 8 + sz])
            i += 8 + sz
        else:
            frames.append(raw[i:])
            break
    text = b''.join(frames).decode('utf-8', 'replace') if frames else ''
    return text.splitlines()


def is_renewal_error(line):
    ll = line.lower()
    if 'error renewing acme certificate' in ll:
        return True
    if 'renew' in ll and 'err' in ll:
        return True
    return False


def live_tls(host):
    ctx = ssl.create_default_context()
    with socket.create_connection((host, 443), timeout=15) as raw:
        with ctx.wrap_socket(raw, server_hostname=host) as ss:
            c = ss.getpeercert()
            tls_ver = ss.version()
    na = datetime.strptime(c['notAfter'].replace('  ', ' '), '%b %d %H:%M:%S %Y %Z').replace(tzinfo=timezone.utc)
    days = (na - datetime.now(timezone.utc)).total_seconds() / 86400.0
    return na.strftime('%Y-%m-%d %H:%M:%S UTC'), days, tls_ver


def main():
    today = datetime.now(timezone.utc).strftime('%Y-%m-%d')
    if not (today == CHECK_DATE_UTC or FORCE_RUN or DRY_RUN):
        print(f'GARDE DE DATE : date UTC courante {today} != {CHECK_DATE_UTC} — aucune action (no-op one-shot).', flush=True)
        sys.exit(0)

    now_s = datetime.now(timezone.utc).strftime('%Y-%m-%d %H:%M:%S UTC')
    since_dt = datetime.fromisoformat(SINCE_UTC.replace('Z', '+00:00'))
    lines = read_proxy_logs_since(since_dt)
    ren_errors = [l for l in lines if is_renewal_error(l)]
    odoo_demo_mentions = [l for l in lines if ('odoo.medicalcity.ai' in l or 'demo.medicalcity.ai' in l) and 'acme' in l.lower()]
    # Les mentions demo/odoo non-renouvellement (ex: jetons inconnus) sont comptées à part à titre indicatif uniquement
    odoo_demo_ren_errs = [l for l in ren_errors if 'odoo.medicalcity.ai' in l or 'demo.medicalcity.ai' in l]

    print(f'Logs coolify-proxy lus depuis {SINCE_UTC} : {len(lines)} lignes ; erreurs de renouvellement = {len(ren_errors)} (dont odoo/demo = {len(odoo_demo_ren_errs)}).', flush=True)
    for l in ren_errors[-15:]:
        print('  REN_ERR:', l[:400], flush=True)

    tls_rows = []
    tls_bad = []
    for h in TLS_DOMAINS_CHECK:
        try:
            exp, days, ver = live_tls(h)
            ok = days > 14
            tls_rows.append(f'  - {h:25s} valide jusqu’au {exp} ({days:.1f} j, {ver}) — {"OK" if ok else "ÉCHÉANCE PROCHE (<14 j)"}')
            if not ok:
                tls_bad.append(h)
        except Exception as e:
            tls_rows.append(f'  - {h:25s} ERREUR TLS en direct : {e}')
            tls_bad.append(h)
    print('\n'.join(tls_rows), flush=True)

    ok = (len(ren_errors) == 0 and len(odoo_demo_ren_errs) == 0 and not tls_bad)

    lines_out = [
        f'Date du contrôle : {now_s}',
        f'Fenêtre analysée dans les logs Traefik : depuis {SINCE_UTC} (couvre les passages de renouvellement des 01/01 et 02/01 à 18:40 UTC après le nettoyage du 31/12).',
        f'Lignes de log analysées : {len(lines)}',
        f'Erreurs de renouvellement ACME détectées : {len(ren_errors)}',
        f'Dont erreurs liées à odoo/demo (sources de bruit nettoyées) : {len(odoo_demo_ren_errs)}',
        '',
        'État des certificats servis en direct :',
    ] + tls_rows

    if ren_errors:
        lines_out += ['', 'Erreurs de renouvellement relevées :'] + [l[:600] for l in ren_errors[-20:]]

    if ok:
        lines_out += [
            '',
            'CONCLUSION : aucun bruit ni aucune erreur de renouvellement ACME depuis le nettoyage. Les passages quotidiens de 18:40 UTC sont propres.',
            'Ce contrôle one-shot peut désormais être supprimé de Coolify (tâches « acme-post-cleanup-check-once », « acme-noise-cleanup-once » et « publish-renewal-check-once » si déjà passées).',
        ]
        subj = '[OK] ACME Traefik — zéro erreur depuis le nettoyage (passes des 01/01 et 02/01 à 18:40 UTC)'
    else:
        lines_out += [
            '',
            'CONCLUSION : anomalie(s) détectée(s) ci-dessus — vérifier les logs complets coolify-proxy et l’état du certificat mentionné.',
        ]
        subj = '[ALERTE] ACME Traefik — erreur(s) détectée(s) depuis le nettoyage du 31/12'

    body = '\n'.join(lines_out)
    print(body, flush=True)

    if DRY_RUN:
        print('DRY_RUN=1 terminé : aucun e-mail envoyé.', flush=True)
        sys.exit(0)

    send_brevo_email(subj, body)
    sys.exit(0 if ok else 1)


if __name__ == '__main__':
    main()
