#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Vérification ponctuelle unique : renouvellement automatique du certificat TLS de publish.medicalcity.ai
attendu après le passage quotidien de Traefik à 18:40 UTC le 2026-12-31.

- Garde de date : ne s'exécute réellement que si la date UTC courante == CHECK_DATE_UTC (défaut 2026-12-31),
  sauf FORCE_RUN=1 ou DRY_RUN=1. Toute exécution à une autre date (ex. le 31/12 d'une année suivante) est un no-op code 0.
- Vérifie en direct le certificat présenté sur publish.medicalcity.ai:443 (SNI, chaîne validée par ssl).
- Critère de renouvellement : nouveau certificat dont notBefore est postérieur à l'ancien (2026-11-01 17:41:38 UTC)
  ET jours restants > 80 j (un certificat 90 j fraîchement émis en a ~89).
- Si pas encore renouvelé à l'heure de déclenchement, retente toutes les 2 minutes jusqu'à 20 minutes max
  (au cas où le passage de Traefik aurait lieu un peu après 19:00 UTC).
- Envoie systématiquement un e-mail de résultat via Brevo (sujet [OK] ou [ALERTE]) à ALERT_EMAIL_TO,
  avec les extraits de logs Traefik de la fenêtre de renouvellement en cas d'échec.
- DRY_RUN=1 : exécute uniquement le contrôle en lecture, sans e-mail et sans attente de retry (pour test préalable).
"""

import html
import http.client
import json
import os
import socket
import ssl
import sys
import time
import urllib.request
from datetime import datetime, timezone

DOMAIN = 'publish.medicalcity.ai'
OLD_NOTBEFORE = datetime(2026, 11, 1, 17, 41, 38, tzinfo=timezone.utc)
CHECK_DATE_UTC = os.environ.get('CHECK_DATE_UTC', '2026-12-31')
FORCE_RUN = os.environ.get('FORCE_RUN') == '1'
DRY_RUN = os.environ.get('DRY_RUN') == '1'
MAX_RETRIES = 0 if DRY_RUN else int(os.environ.get('MAX_RETRIES', '10'))
RETRY_INTERVAL_SEC = int(os.environ.get('RETRY_INTERVAL_SEC', '120'))
ALERT_TO = [e.strip() for e in os.environ.get('ALERT_EMAIL_TO', 'richard.yi@medicalcity.ai').split(',') if e.strip()]


def _unix_http(method, path):
    class U(http.client.HTTPConnection):
        def __init__(self):
            super().__init__('localhost', timeout=30)
        def connect(self):
            self.sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
            self.sock.settimeout(30)
            self.sock.connect('/var/run/docker.sock')
    c = U()
    c.request(method, path)
    r = c.getresponse()
    b = r.read()
    c.close()
    return r.status, b


def get_brevo_key():
    k = os.environ.get('BREVO_API_KEY')
    if k:
        return k
    _, raw = _unix_http('GET', '/containers/json')
    containers = json.loads(raw)
    ids = [c['Id'] for c in containers if any(str(n).startswith('/brevo-sync-') for n in c.get('Names', []))]
    ins_status, ins_raw = _unix_http('GET', f'/containers/{ids[0]}/json')
    ins = json.loads(ins_raw)
    for e in ((ins.get('Config') or {}).get('Env') or []):
        if e.startswith('BREVO_API_KEY='):
            return e.split('=', 1)[1]
    raise RuntimeError('BREVO_API_KEY introuvable')


def brevo_request(path, method='GET', payload=None):
    hdrs = {'api-key': get_brevo_key(), 'Accept': 'application/json', 'User-Agent': 'MedicalCity-Publish-Renewal-Check/1.0'}
    body = json.dumps(payload, ensure_ascii=False).encode('utf-8') if payload is not None else None
    if payload is not None:
        hdrs['Content-Type'] = 'application/json'
    req = urllib.request.Request('https://api.brevo.com/v3/' + path, data=body, headers=hdrs, method=method)
    with urllib.request.urlopen(req, timeout=25) as r:
        raw = r.read()
        return r.status, json.loads(raw) if raw else {}


def send_email(subject, text_body):
    _, data = brevo_request('senders?limit=50')
    active = [x for x in (data.get('senders') or []) if x.get('active') and x.get('email')]
    mc = [x for x in active if str(x.get('email', '')).endswith('@medicalcity.ai')]
    sender = (mc or active)[0]['email']
    html_body = '<html><body style="font-family:Arial,sans-serif;font-size:14px;color:#1f2937;line-height:1.5"><pre style="font-family:Consolas,monospace;font-size:12px;white-space:pre-wrap">' + html.escape(text_body) + '</pre></body></html>'
    payload = {'sender': {'name': 'MedicalCity Monitoring', 'email': sender}, 'to': [{'email': e} for e in ALERT_TO],
               'subject': subject, 'textContent': text_body, 'htmlContent': html_body}
    st, resp = brevo_request('smtp/email', method='POST', payload=payload)
    print(f'EMAIL ENVOYÉ via Brevo HTTP {st} -> {ALERT_TO} (messageId={resp.get("messageId", "")})', flush=True)


def check_live_cert():
    ctx = ssl.create_default_context()
    with socket.create_connection((DOMAIN, 443), timeout=15) as raw:
        with ctx.wrap_socket(raw, server_hostname=DOMAIN) as ssock:
            cert = ssock.getpeercert()
            tls_ver = ssock.version()
    now = datetime.now(timezone.utc)
    nb = datetime.strptime(cert['notBefore'].replace('  ', ' '), '%b %d %H:%M:%S %Y %Z').replace(tzinfo=timezone.utc)
    na = datetime.strptime(cert['notAfter'].replace('  ', ' '), '%b %d %H:%M:%S %Y %Z').replace(tzinfo=timezone.utc)
    days_left = (na - now).total_seconds() / 86400.0
    renewed = nb > OLD_NOTBEFORE and days_left > 80
    return renewed, nb, na, days_left, tls_ver


def collect_proxy_logs_since(hour_utc=18, minute_utc=30):
    since_dt = datetime.now(timezone.utc).replace(hour=hour_utc, minute=minute_utc, second=0, microsecond=0)
    st, raw = _unix_http('GET', f'/containers/coolify-proxy/logs?stdout=1&stderr=1&since={int(since_dt.timestamp())}&timestamps=1')
    frames, i = [], 0
    while i + 8 <= len(raw):
        if raw[i] in (0, 1, 2) and raw[i + 1:i + 4] == b'\x00\x00\x00':
            sz = int.from_bytes(raw[i + 4:i + 8], 'big')
            frames.append(raw[i + 8:i + 8 + sz])
            i += 8 + sz
        else:
            break
    text = b''.join(frames).decode('utf-8', 'replace') if frames else raw.decode('utf-8', 'replace')
    lines = text.splitlines()
    hits = [l for l in lines if DOMAIN in l or 'Error renewing ACME' in l or ('acme' in l.lower() and 'ERR' in l)]
    return lines, hits


def main():
    today = datetime.now(timezone.utc).strftime('%Y-%m-%d')
    if not (today == CHECK_DATE_UTC or FORCE_RUN or DRY_RUN):
        print(f'GARDE DE DATE : date UTC courante {today} != {CHECK_DATE_UTC} — aucune action (no-op one-shot).', flush=True)
        sys.exit(0)

    attempt = 0
    while True:
        attempt += 1
        try:
            renewed, nb, na, days_left, tls_ver = check_live_cert()
            detail = f'notBefore={nb.strftime("%Y-%m-%d %H:%M:%S UTC")} notAfter={na.strftime("%Y-%m-%d %H:%M:%S UTC")} ({days_left:.1f} j restants, {tls_ver})'
            print(f'Tentative {attempt} ({datetime.now(timezone.utc).strftime("%H:%M:%S UTC")}) : renewed={renewed} — {detail}', flush=True)
        except Exception as e:
            renewed, detail = False, f'erreur lecture TLS en direct : {e}'
            print(f'Tentative {attempt} erreur : {detail}', flush=True)

        if renewed or attempt > MAX_RETRIES:
            break
        print(f'Certificat pas encore renouvelé ; nouvel essai dans {RETRY_INTERVAL_SEC} s…', flush=True)
        time.sleep(RETRY_INTERVAL_SEC)

    now_s = datetime.now(timezone.utc).strftime('%Y-%m-%d %H:%M:%S UTC')
    if renewed:
        subj = f'[OK] publish.medicalcity.ai — certificat TLS renouvelé automatiquement le 31/12'
        lines = [
            f'Date de vérification : {now_s}',
            'Résultat : RENOUVELLEMENT CONFIRMÉ (aucune intervention manuelle).',
            '',
            f'Nouveau certificat servi en direct sur https://{DOMAIN} :',
            f'  - {detail}',
            '',
            'Le cycle de renouvellement ACME Let’s Encrypt de Traefik (fenêtre des 30 jours, passage quotidien) a fonctionné comme prévu.',
            'Les contrôles quotidiens et hebdomadaires existants continueront de surveiller son expiration.',
            'Vous pouvez supprimer la tâche Coolify one-shot « publish-renewal-check-once » (elle ne se relancera de toute façon qu’en date de garde).',
        ]
    else:
        subj = f'[ALERTE] publish.medicalcity.ai — certificat NON renouvelé au 31/12 après passage 18:40 UTC'
        _, proxy_hits = [], []
        try:
            _, proxy_hits = collect_proxy_logs_since(18, 30)
        except Exception as e:
            proxy_hits = [f'lecture logs Traefik impossible : {e}']
        lines = [
            f'Date de vérification : {now_s} (après {MAX_RETRIES + 1} tentative(s)).',
            'Résultat : le certificat précédent est TOUJOURS servi en direct (aucun nouveau certificat émis par Traefik à l’issue de la fenêtre d’attente).',
            '',
            f'Certificat actuellement servi : {detail}',
            f'Jours restants : ~{days_left:.1f} j (échéance de sécurité : le monitoring alerte à 14 j restants).',
            '',
            'Extraits de logs coolify-proxy depuis 18:30 UTC (erreurs ACME / publish) :',
        ] + (proxy_hits[-30:] or ['(aucune ligne ACME/erreur trouvée dans cette fenêtre)']) + [
            '',
            'Action recommandée : vérifier les logs complets de Traefik (`docker logs coolify-proxy --since 2h | grep -i acme`),',
            'ou forcer une relance du client ACME par `docker restart coolify-proxy` puis re-tester en passant FORCE_RUN=1.',
        ]

    body = '\n'.join(lines)
    print(body, flush=True)

    if DRY_RUN:
        print('DRY_RUN=1 terminé : aucun e-mail envoyé.', flush=True)
        sys.exit(0)

    send_email(subj, body)
    sys.exit(0 if renewed else 1)


if __name__ == '__main__':
    main()
