#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Contrôle hebdomadaire des certificats TLS publics des sous-domaines *.medicalcity.ai (hors care, doctor et auth,
déjà contrôlés quotidiennement par leurs smoke tests respectifs).

Pour chaque domaine (32 par défaut, liste surchargeable via TLS_DOMAINS) :
  - résolution DNS et connexion HTTPS :443 (SNI) ;
  - validation de la chaîne de confiance et du nom d'hôte par ssl.create_default_context() ;
  - couverture du nom par le SAN (exact ou wildcard de même profondeur) ;
  - date d'expiration (notAfter) à au moins TLS_MIN_DAYS jours (14 jours par défaut).

Rapport trié par échéance la plus proche. Aucun e-mail en fonctionnement nominal ; e-mail [ALERTE] via Brevo
au premier échec, puis [RÉTABLI] au premier retour au vert (état mémorisé dans SMOKE_STATE_FILE).
Clé Brevo lue en mémoire via l'API Docker sur le socket Unix (/var/run/docker.sock) sur le conteneur brevo-sync-*,
ou variable d'environnement BREVO_API_KEY. Aucun secret n'est inscrit dans le script ou la tâche Coolify.

Variables : TLS_DOMAINS (séparés par des virgules), TLS_MIN_DAYS (défaut 14), ALERT_EMAIL_TO (défaut
richard.yi@medicalcity.ai), ALERT_EMAIL_FROM, ALERT_WEBHOOK_URL, SMOKE_STATE_FILE (défaut /mnt/tls_state.json),
SMOKE_FORCE_FAIL=1 (test de la chaîne d'alerte -> e-mail [TEST ALERTE]),
TLS_MONTHLY_DIGEST=1 (mode récapitulatif mensuel purement informatif et non bloquant : vérifie les 35 domaines publics
dont care/doctor/auth, envoie un e-mail HTML aux couleurs MedicalCity avec les 10 échéances les plus proches,
ne lit ni n'écrit aucun fichier d'état et quitte toujours en code 0).
"""

import html
import http.client
import json
import os
import socket
import ssl
import sys
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone

DEFAULT_DOMAINS = [
    'api.medicalcity.ai',
    'app.medicalcity.ai',
    'bayon.medicalcity.ai',
    'cal.medicalcity.ai',
    'casdoor.medicalcity.ai',
    'comms.medicalcity.ai',
    'coolify.medicalcity.ai',
    'deck.medicalcity.ai',
    'demo.medicalcity.ai',
    'dex.medicalcity.ai',
    'edu.medicalcity.ai',
    'hermes.medicalcity.ai',
    'hindsight-api.medicalcity.ai',
    'hindsight.medicalcity.ai',
    'infisical.medicalcity.ai',
    'learn.medicalcity.ai',
    'litellm.medicalcity.ai',
    'mcp.medicalcity.ai',
    'medicalcity.ai',
    'n8n.medicalcity.ai',
    'opik.medicalcity.ai',
    'paperclip.medicalcity.ai',
    'patient.medicalcity.ai',
    'publish.medicalcity.ai',
    'qdrant.medicalcity.ai',
    'scribe.medicalcity.ai',
    'secrets.medicalcity.ai',
    'stats.medicalcity.ai',
    'symptomes-test.medicalcity.ai',
    'traces.medicalcity.ai',
    'voice.medicalcity.ai',
    'www.medicalcity.ai',
]

DOMAINS = [d.strip().lower() for d in os.environ.get('TLS_DOMAINS', ','.join(DEFAULT_DOMAINS)).split(',') if d.strip()]
TLS_MIN_DAYS = int(os.environ.get('TLS_MIN_DAYS', '14'))
STATE_FILE = os.environ.get('SMOKE_STATE_FILE', '/mnt/tls_state.json')
ALERT_TO = [e.strip() for e in os.environ.get('ALERT_EMAIL_TO', 'richard.yi@medicalcity.ai').split(',') if e.strip()]
FORCE_FAIL = os.environ.get('SMOKE_FORCE_FAIL') == '1'


class _UnixHTTPConnection(http.client.HTTPConnection):
    def __init__(self, unix_path):
        super().__init__('localhost', timeout=20)
        self.unix_path = unix_path

    def connect(self):
        self.sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        self.sock.settimeout(self.timeout)
        self.sock.connect(self.unix_path)


def _docker_api_get(path):
    conn = _UnixHTTPConnection('/var/run/docker.sock')
    try:
        conn.request('GET', path)
        resp = conn.getresponse()
        raw = resp.read()
        if resp.status >= 400:
            raise RuntimeError(f'Docker API {path} -> HTTP {resp.status}')
        return json.loads(raw)
    finally:
        conn.close()


def get_brevo_key():
    k = os.environ.get('BREVO_API_KEY')
    if k:
        return k
    containers = _docker_api_get('/containers/json')
    ids = [c['Id'] for c in containers if any(str(n).startswith('/brevo-sync-') for n in c.get('Names', []))]
    if not ids:
        raise RuntimeError('conteneur brevo-sync introuvable via socket Docker')
    ins = _docker_api_get(f'/containers/{ids[0]}/json')
    for e in ((ins.get('Config') or {}).get('Env') or []):
        if e.startswith('BREVO_API_KEY='):
            return e.split('=', 1)[1]
    raise RuntimeError('BREVO_API_KEY absente de l’environnement du conteneur brevo-sync')


def brevo_request(path, method='GET', payload=None):
    hdrs = {'api-key': get_brevo_key(), 'Accept': 'application/json', 'User-Agent': 'MedicalCity-TLS-Weekly/1.0'}
    body = None
    if payload is not None:
        body = json.dumps(payload, ensure_ascii=False).encode('utf-8')
        hdrs['Content-Type'] = 'application/json'
    req = urllib.request.Request('https://api.brevo.com/v3/' + path, data=body, headers=hdrs, method=method)
    with urllib.request.urlopen(req, timeout=25) as r:
        raw = r.read()
        return r.status, json.loads(raw) if raw else {}


def get_sender():
    s = os.environ.get('ALERT_EMAIL_FROM')
    if s:
        return s
    _, data = brevo_request('senders?limit=50')
    active = [x for x in (data.get('senders') or []) if x.get('active') and x.get('email')]
    mc = [x for x in active if str(x.get('email', '')).endswith('@medicalcity.ai')]
    return (mc or active)[0]['email']


def send_alert_email(subject, text_body):
    html_body = '<html><body style="font-family:Arial,sans-serif;font-size:14px;color:#1f2937;line-height:1.5"><pre style="font-family:Consolas,monospace;font-size:12px;white-space:pre-wrap">' + html.escape(text_body) + '</pre></body></html>'
    payload = {
        'sender': {'name': 'MedicalCity Monitoring', 'email': get_sender()},
        'to': [{'email': e} for e in ALERT_TO],
        'subject': subject,
        'textContent': text_body,
        'htmlContent': html_body,
    }
    status, resp = brevo_request('smtp/email', method='POST', payload=payload)
    print(f'EMAIL ALERT ENVOYÉ via Brevo HTTP {status} -> {len(ALERT_TO)} destinataire(s) (messageId={resp.get("messageId", "")})', flush=True)


def send_webhook(text_body):
    url = os.environ.get('ALERT_WEBHOOK_URL')
    if not url:
        return
    try:
        req = urllib.request.Request(url, data=json.dumps({'text': text_body}, ensure_ascii=False).encode('utf-8'), headers={'Content-Type': 'application/json'}, method='POST')
        urllib.request.urlopen(req, timeout=15).read()
    except Exception as e:
        print(f'Webhook non bloquant erreur: {e}', flush=True)


def check_domain(domain, now):
    ctx = ssl.create_default_context()
    with socket.create_connection((domain, 443), timeout=15) as raw:
        with ctx.wrap_socket(raw, server_hostname=domain) as ssock:
            peercert = ssock.getpeercert()
            tls_ver = ssock.version()
    na_str = (peercert.get('notAfter') or '').replace('  ', ' ')
    tls_end = datetime.strptime(na_str, '%b %d %H:%M:%S %Y %Z').replace(tzinfo=timezone.utc)
    sans = [v for (t, v) in (peercert.get('subjectAltName') or []) if t == 'DNS']
    covered = domain in sans or any(s.startswith('*.') and domain.endswith(s[1:]) and domain.count('.') == s.count('.') for s in sans)
    issuer = ''
    for rdn in peercert.get('issuer') or ():
        for k, v in rdn:
            if k == 'commonName':
                issuer = v
    days_left = int((tls_end - now).total_seconds() // 86400)
    problems = []
    if not covered:
        problems.append(f'SAN non couvrant ({sans})')
    if days_left < TLS_MIN_DAYS:
        problems.append(f'échéance proche ({days_left} j < {TLS_MIN_DAYS} j)')
    ok = not problems
    return {
        'domain': domain, 'ok': ok, 'expiry': tls_end.strftime('%Y-%m-%d'),
        'days': days_left, 'issuer': issuer, 'tls': tls_ver,
        'detail': 'OK' if ok else '; '.join(problems),
    }


def collect_report():
    now = datetime.now(timezone.utc)
    results = []
    with ThreadPoolExecutor(max_workers=8) as pool:
        futs = {pool.submit(check_domain, d, now): d for d in DOMAINS}
        for fut, d in futs.items():
            try:
                results.append(fut.result())
            except Exception as e:
                results.append({'domain': d, 'ok': False, 'expiry': '-', 'days': 999999, 'issuer': '-', 'tls': '-', 'detail': f'erreur DNS/TLS/SSL : {str(e)[:160]}'})
    # Trier par urgence : échéance la plus proche ou erreur en premier
    results.sort(key=lambda r: (0 if not r['ok'] else 1, r['days'], r['domain']))
    return results


def load_prev_status():
    try:
        return json.load(open(STATE_FILE, encoding='utf-8')).get('status')
    except Exception:
        return None


def save_status(status, failures_count):
    try:
        json.dump({'status': status, 'failures_count': failures_count, 'checked_at': datetime.now(timezone.utc).isoformat()}, open(STATE_FILE, 'w', encoding='utf-8'))
    except Exception as e:
        print('Avertissement state file:', e)


def build_monthly_digest(results):
    now_s = datetime.now(timezone.utc).strftime('%Y-%m-%d %H:%M:%S UTC')
    top10 = sorted(results, key=lambda r: r['days'])[:10]
    nb_warn = sum(1 for r in results if r['days'] < TLS_MIN_DAYS or not r['ok'])
    subj = f"[SUIVI TLS] Récap mensuel MedicalCity — {len(results)} domaines, top 10 échéances"
    lines = [
        f'Date du rapport : {now_s}',
        f'Domaines TLS publics vérifiés : {len(results)} — {len(results) - nb_warn} conformes (>= {TLS_MIN_DAYS} j restants), {nb_warn} à surveiller.',
        '',
        'Les 10 certificats les plus proches de leur date d’échéance :',
        f'{"#":>2s}  {"Domaine":34s}  {"Échéance":10s}  {"Restant":>8s}  {"Émetteur":10s}  Statut',
    ]
    rows_html = []
    for i, r in enumerate(top10, 1):
        status = 'OK' if (r['ok'] and r['days'] >= TLS_MIN_DAYS) else 'À SURVEILLER'
        lines.append(f'{i:>2d}  {r["domain"]:34s}  {r["expiry"]:10s}  {str(r["days"]) + " j":>8s}  {r["issuer"]:10s}  {status}')
        bg = '#ffffff' if status == 'OK' else '#fdecea'
        rows_html.append(
            f'<tr style="background:{bg}"><td style="padding:6px 8px;border-bottom:1px solid #eee">{i}</td>'
            f'<td style="padding:6px 8px;border-bottom:1px solid #eee;font-weight:600">{html.escape(r["domain"])}</td>'
            f'<td style="padding:6px 8px;border-bottom:1px solid #eee">{r["expiry"]}</td>'
            f'<td style="padding:6px 8px;border-bottom:1px solid #eee;text-align:right">{r["days"]} j</td>'
            f'<td style="padding:6px 8px;border-bottom:1px solid #eee">{html.escape(r["issuer"])}</td>'
            f'<td style="padding:6px 8px;border-bottom:1px solid #eee">{status}</td></tr>'
        )
    lines += [
        '',
        'Rappel : les renouvellements Let’s Encrypt ont lieu automatiquement en général vers 30 jours avant l’échéance.',
        'Les alertes en cas d’échéance < 14 jours restent assurées par le contrôle hebdomadaire (lundis) et les smoke tests quotidiens.',
        'Ce récapitulatif mensuel est purement informatif (non bloquant, aucun changement de statut d’alerte).',
        'Runbook : https://github.com/AIMEDICALCITY/medicalcity-deploy/blob/main/ops/monitoring-portails/README.md',
    ]
    html_body = (
        '<html><body style="font-family:Arial,sans-serif;font-size:14px;color:#1f2937;line-height:1.5">'
        '<h2 style="color:#c73e26;margin-bottom:6px">Suivi mensuel des certificats TLS — MedicalCity</h2>'
        f'<p style="color:#6b7280;margin-top:0">{html.escape(now_s)}</p>'
        f'<p><strong>{len(results)} domaines publics vérifiés</strong> : {len(results) - nb_warn} conformes (≥ {TLS_MIN_DAYS} jours restants)'
        + (f', <span style="color:#c73e26;font-weight:600">{nb_warn} à surveiller</span>.' if nb_warn else ' — aucune anomalie détectée.') + '</p>'
        '<p>Les 10 certificats les plus proches de leur échéance :</p>'
        '<table style="border-collapse:collapse;font-size:13px"><thead><tr style="background:#c73e26;color:#ffffff">'
        '<th style="padding:7px 8px;text-align:left">#</th><th style="padding:7px 8px;text-align:left">Domaine</th>'
        '<th style="padding:7px 8px;text-align:left">Échéance</th><th style="padding:7px 8px;text-align:right">Jours restants</th>'
        '<th style="padding:7px 8px;text-align:left">Émetteur</th><th style="padding:7px 8px;text-align:left">Statut</th>'
        '</tr></thead><tbody>' + ''.join(rows_html) + '</tbody></table>'
        '<p style="font-size:12px;color:#6b7280;margin-top:16px">Rappel : les renouvellements Let’s Encrypt interviennent en général vers 30 jours avant l’échéance. '
        'Les alertes en cas d’échéance &lt; 14 jours restent gérées par le contrôle hebdomadaire (lundis) et les smoke tests quotidiens. '
        'Ce récapitulatif est purement informatif (non bloquant).</p>'
        '<p style="font-size:12px"><a href="https://github.com/AIMEDICALCITY/medicalcity-deploy/blob/main/ops/monitoring-portails/README.md">Runbook de monitoring MedicalCity</a></p>'
        '</body></html>'
    )
    return subj, '\n'.join(lines), html_body


def send_digest_email(subj, text_body, html_body):
    payload = {
        'sender': {'name': 'MedicalCity Monitoring', 'email': get_sender()},
        'to': [{'email': e} for e in ALERT_TO],
        'subject': subj,
        'textContent': text_body,
        'htmlContent': html_body,
    }
    status, resp = brevo_request('smtp/email', method='POST', payload=payload)
    print(f'EMAIL RÉCAP MENSUEL ENVOYÉ via Brevo HTTP {status} -> {len(ALERT_TO)} destinataire(s) (messageId={resp.get("messageId", "")})', flush=True)


def main():
    if os.environ.get('TLS_MONTHLY_DIGEST') == '1':
        all_domains = sorted(set(DOMAINS) | {'care.medicalcity.ai', 'doctor.medicalcity.ai', 'auth.medicalcity.ai'})
        saved = list(DOMAINS)
        try:
            DOMAINS[:] = all_domains
            results = collect_report()
        finally:
            DOMAINS[:] = saved
        for r in sorted(results, key=lambda r: r['days']):
            print(f"INFO {r['domain']:34s} expire={r['expiry']} ({r['days']:>4d} j) {r['issuer']}", flush=True)
        try:
            subj, txt, html_body = build_monthly_digest(results)
            send_digest_email(subj, txt, html_body)
        except Exception as e:
            print(f'ERREUR envoi récap mensuel Brevo (non bloquant, code retour 0 conservé) : {e}', flush=True)
        print('Mode récapitulatif mensuel terminé (non bloquant : aucun fichier d’état modifié, code retour 0).', flush=True)
        sys.exit(0)

    now_s = datetime.now(timezone.utc).strftime('%Y-%m-%d %H:%M:%S UTC')
    prev = load_prev_status()
    results = collect_report()

    bad = [r for r in results if not r['ok']]
    for r in results:
        flag = 'OK ' if r['ok'] else 'FAIL'
        print(f"{flag} {r['domain']:34s} expire={r['expiry']} ({r['days']:>4d} j) {r['tls']:7s} issuer={r['issuer']:<10s} {r['detail']}", flush=True)
    print(f'RESUMÉ: {len(results) - len(bad)}/{len(results)} domaines OK (seuil >= {TLS_MIN_DAYS} jours).', flush=True)

    lines_table = [
        f"{('OK ' if r['ok'] else 'ALERTE'):6s} {r['domain']:34s} {r['expiry']:10s} {str(r['days']) + ' j':>8s}  {r['issuer']}  {r['detail']}"
        for r in results
    ]

    if bad or FORCE_FAIL:
        tag = '[TEST ALERTE]' if FORCE_FAIL else '[ALERTE]'
        reason = 'simulation volontaire SMOKE_FORCE_FAIL=1' if (FORCE_FAIL and not bad) else f'{len(bad)} domaine(s) en anomalie'
        subj = f'{tag} TLS *.medicalcity.ai — {reason}'
        lines = [
            f'Date du contrôle : {now_s}',
            f'Périmètre : {len(DOMAINS)} domaines publics *.medicalcity.ai (hors care, doctor, auth surveillés quotidiennement).',
            f'Seuil minimal de validité restante : {TLS_MIN_DAYS} jours.',
            '',
        ]
        if FORCE_FAIL:
            lines += ['Ceci est un TEST VOLONTAIRE de la chaîne d’alerte hebdomadaire TLS (aucun certificat réellement en échec si tous les OK ci-dessus).', '']
        lines += ['Détail par domaine (trié par échéance la plus proche) :'] + lines_table
        lines += ['', 'Exécution : tâche Coolify « medicalcity-tls-expiry-weekly » (lundi 07:00 UTC).',
                  'Runbook : https://github.com/AIMEDICALCITY/medicalcity-deploy/blob/main/ops/monitoring-portails/README.md']
        body = '\n'.join(lines)
        try:
            send_alert_email(subj, body)
        except Exception as e:
            print(f'ERREUR envoi alerte Brevo: {e}', flush=True)
        send_webhook(subj + '\n' + body)
        save_status('failed', len(bad))
        sys.exit(1)

    if prev == 'failed':
        subj = '[RÉTABLI] TLS *.medicalcity.ai — tous les certificats sont à nouveau conformes'
        body = (f'Date du contrôle : {now_s}\n\nLes {len(results)} domaines publics surveillés ont tous un certificat TLS valide '
                f'avec au moins {TLS_MIN_DAYS} jours restants.\n\n' + '\n'.join(lines_table))
        try:
            send_alert_email(subj, body)
        except Exception as e:
            print(f'Erreur envoi e-mail de rétablissement: {e}', flush=True)
        send_webhook(subj + '\n' + body)
    else:
        print('Pas d’e-mail envoyé (statut nominal, comme prévu).', flush=True)

    save_status('ok', 0)
    sys.exit(0)


if __name__ == '__main__':
    main()
