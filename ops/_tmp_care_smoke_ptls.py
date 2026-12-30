#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Smoke test quotidien de care.medicalcity.ai avec alertes e-mail Brevo et notification de rétablissement.

Contrôles effectués (via HTTPS public uniquement) :
  1. Page d'accueil HTTP 200, un seul <script>, bootstrap invité présent (code=guest-user)
  2. Bundle JS référencé servi en 200 avec le dictionnaire français (Nouvelle conversation / fr:JSON.parse) et config issuer
  3. Branding site : htmlTitle « MedicalCity — Espace Patient », themeColor #c73e26, logo et favicon accessibles (200 image),
     et certificat TLS public de care.medicalcity.ai valide avec expiration > 14 j (CASDOOR_TLS_MIN_DAYS)
  4. Options de connexion : Casdoor disponible, login mot de passe local désactivé
  5. Santé serveur Casdoor auth.medicalcity.ai (/api/health status=ok, clé JWKS cert-medicalcity-jwt présente,
     certificat JWT expirant dans > 30 j, et certificat TLS/HTTPS :443 valide avec SAN couvrant auth.medicalcity.ai
     et expiration dans > 14 j)
  6. Écran de connexion Casdoor (app-openagent-patient) : title/displayName « MedicalCity Espace Patient »,
     rouge #c73e26 (themeData + formCss bouton), sous-titre, logo et favicon accessibles (200 image), page authorize en 200
  7. Session invité E2E : /api/signin?code=guest-user -> get-account (owner=medicalcity, tag=guest-user)
  8. Store medicalcity-care accessible en session invité (et refusée sans session)
  9. Premier chat invité en français (« Nouvelle conversation », catégorie « Catégorie par défaut » — valide le trigger MySQL)

Sécurité secrets : la clé Brevo n'est JAMAIS inscrite dans le script ni dans la tâche Coolify.
Elle est lue soit depuis la variable d'environnement BREVO_API_KEY, soit directement auprès de Docker
sur le conteneur brevo-sync-* via `docker inspect` en mémoire.

Alerte envoyée uniquement en cas d'échec (1 e-mail max par exécution quotidienne en échec), puis
un e-mail de rétablissement au premier succès suivant un échec.
Variables optionnelles : ALERT_EMAIL_TO (défaut richard.yi@medicalcity.ai, liste séparée par des virgules acceptée),
ALERT_EMAIL_FROM (sinon premier expéditeur actif Brevo), ALERT_WEBHOOK_URL, SMOKE_FORCE_FAIL=1 (simulation de panne pour test).
"""

import html
import http.cookiejar
import json
import os
import re
import subprocess
import sys
import urllib.error
import urllib.request
from datetime import datetime, timezone

DOMAIN = os.environ.get('CARE_DOMAIN', 'https://care.medicalcity.ai').rstrip('/')
STORE_NAME = os.environ.get('CARE_STORE_NAME', 'medicalcity-care')
STATE_FILE = os.environ.get('SMOKE_STATE_FILE', '/tmp/care_smoke_state.json')
ALERT_TO = [e.strip() for e in os.environ.get('ALERT_EMAIL_TO', 'richard.yi@medicalcity.ai').split(',') if e.strip()]
FORCE_FAIL = os.environ.get('SMOKE_FORCE_FAIL') == '1'
CASDOOR_BASE = os.environ.get('CASDOOR_URL', 'https://auth.medicalcity.ai').rstrip('/')
CASDOOR_CLIENT_ID = os.environ.get('CARE_CASDOOR_CLIENT_ID', 'df2352b1c1a780ebdef11958')
CASDOOR_CERT_MIN_DAYS = int(os.environ.get('CASDOOR_CERT_MIN_DAYS', '30'))
CASDOOR_TLS_MIN_DAYS = int(os.environ.get('CASDOOR_TLS_MIN_DAYS', '14'))

passed = []
failures = []


def run_check(name, fn):
    try:
        detail = fn()
        passed.append(name)
        print(f'PASS {name}' + (f' — {detail}' if detail else ''), flush=True)
    except Exception as e:
        msg = str(e)[:400]
        failures.append((name, msg))
        print(f'FAIL {name} — {msg}', flush=True)


def http_open(url, method='GET', data=None, opener=None, timeout=30):
    o = opener or urllib.request.build_opener()
    hdrs = {'User-Agent': 'MedicalCity-Care-Smoke/1.0'}
    body = data
    if data is not None and not isinstance(data, bytes):
        body = json.dumps(data).encode('utf-8')
        hdrs['Content-Type'] = 'application/json'
    last_err = None
    for attempt in range(2):
        try:
            req = urllib.request.Request(url, data=body, headers=hdrs, method=method)
            with o.open(req, timeout=timeout) as resp:
                return resp.status, resp.headers.get('Content-Type', ''), resp.read()
        except urllib.error.HTTPError as e:
            return e.code, e.headers.get('Content-Type', '') if e.headers else '', e.read()
        except Exception as e:
            last_err = e
            if attempt == 0:
                import time
                time.sleep(4)
    raise RuntimeError(f'requête échouée vers {url}: {last_err}')


def check_homepage():
    st, ct, b = http_open(DOMAIN + '/')
    assert st == 200, f'HTTP {st} au lieu de 200'
    text = b.decode('utf-8', errors='replace')
    assert text.count('<script') == 1, f"nb balises <script> = {text.count('<script')} (attendu 1)"
    assert 'code=guest-user' in text, 'bootstrap invité absent de index.html'
    m = re.search(r'src\s*=\s*[\'\"](/static/js/main\.[a-f0-9]+\.js)[\'\"]', text)
    assert m, 'URL du bundle main.<hex>.js non trouvée dans index.html'
    return m.group(1)


_BUNDLE_URL_HOLDER = []


def check_bundle():
    path = _BUNDLE_URL_HOLDER[0] if _BUNDLE_URL_HOLDER else None
    assert path, 'URL bundle indisponible (check home en échec)'
    st, ct, b = http_open(DOMAIN + path, timeout=60)
    assert st == 200, f'bundle HTTP {st}'
    s = b.decode('utf-8', errors='replace')
    assert 'Nouvelle conversation' in s and ',fr:JSON.parse(' in s, 'dictionnaire français absent du bundle servi'
    assert 'issuer:"https://' in s, 'remplacement de configuration issuer absent du bundle'
    return f'{len(b)} octets'


def check_branding():
    st, ct, b = http_open(DOMAIN + '/api/get-built-in-site')
    assert st == 200, f'get-built-in-site HTTP {st}'
    j = json.loads(b)
    assert j.get('status') == 'ok', f'status API={j.get("status")}'
    d = j.get('data') or {}
    assert d.get('htmlTitle') == 'MedicalCity — Espace Patient', f'htmlTitle={d.get("htmlTitle")!r}'
    assert str(d.get('themeColor', '')).lower() == '#c73e26', f'themeColor={d.get("themeColor")!r}'
    for k in ('logoUrl', 'faviconUrl'):
        u = d.get(k)
        assert u, f'{k} vide'
        s2, ct2, b2 = http_open(u, timeout=20)
        assert s2 == 200 and ct2.startswith('image/') and len(b2) > 400, f'{k} invalide (HTTP {s2}, type {ct2}, {len(b2)}o)'
    portal_host = DOMAIN.split('://', 1)[-1].split('/')[0].split(':')[0]
    tls_end, tls_days = _check_tls_expiry(portal_host, CASDOOR_TLS_MIN_DAYS)
    return f'logo, favicon, titre et rouge MedicalCity conformes ; TLS {portal_host} valide jusqu’au {tls_end.strftime("%Y-%m-%d")} ({tls_days} j)'


def check_signin_options():
    st, ct, b = http_open(DOMAIN + '/api/get-signin-options')
    assert st == 200, f'HTTP {st}'
    d = (json.loads(b).get('data') or {})
    assert d.get('casdoorAvailable') is True, f'casdoorAvailable={d.get("casdoorAvailable")}'
    assert d.get('signinAvailable') is False, f'signinAvailable={d.get("signinAvailable")} (login local devrait être fermé)'


def check_casdoor_login_branding():
    import urllib.parse
    redirect_uri = DOMAIN + '/callback'
    qs = urllib.parse.urlencode({
        'type': 'code', 'clientId': CASDOOR_CLIENT_ID, 'responseType': 'code',
        'redirectUri': redirect_uri, 'scope': 'read', 'state': 'smoke-branding',
    })
    st, ct, b = http_open(CASDOOR_BASE + '/api/get-app-login?' + qs)
    assert st == 200, f'get-app-login HTTP {st}'
    j = json.loads(b)
    assert j.get('status') == 'ok' and j.get('data'), f'get-app-login status={j.get("status")} msg={j.get("msg")}'
    app = j['data']
    assert app.get('title') == 'MedicalCity Espace Patient', f"title Casdoor={app.get('title')!r}"
    assert app.get('displayName') == 'MedicalCity Espace Patient', f"displayName Casdoor={app.get('displayName')!r}"
    theme = app.get('themeData') or {}
    assert str(theme.get('colorPrimary', '')).lower() == '#c73e26', f"themeData.colorPrimary={theme.get('colorPrimary')!r}"
    css = app.get('formCss') or ''
    assert '#c73e26' in css and 'button[type="submit"]' in css, 'formCss bouton rouge #c73e26 absent'
    assert 'MedicalCity Espace Patient' in css and 'max-width: 250px' in css, 'formCss sous-titre ou largeur logo absents'
    for label, u in [('logo', app.get('logo')), ('favicon', app.get('favicon'))]:
        assert u, f'{label} Casdoor vide'
        s2, ct2, b2 = http_open(u, timeout=20)
        assert s2 == 200 and ct2.startswith('image/') and len(b2) > 400, f'{label} Casdoor invalide (HTTP {s2}, {ct2}, {len(b2)}o)'
    auth_qs = urllib.parse.urlencode({
        'client_id': CASDOOR_CLIENT_ID, 'response_type': 'code', 'redirect_uri': redirect_uri,
        'scope': 'read', 'state': 'smoke-branding',
    })
    st3, _, _ = http_open(CASDOOR_BASE + '/login/oauth/authorize?' + auth_qs)
    assert st3 == 200, f'/login/oauth/authorize HTTP {st3}'
    return 'titre « MedicalCity Espace Patient », rouge #c73e26, sous-titre, logo et favicon Casdoor conformes'


_SESSION = {}


def check_guest_session():
    cj = http.cookiejar.CookieJar()
    opener = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(cj))
    st, ct, b = http_open(DOMAIN + '/api/signin?code=guest-user&state=guest', method='POST', data=b'', opener=opener)
    assert st == 200, f'signin invité HTTP {st}'
    j = json.loads(b)
    assert j.get('status') == 'ok', f'signin invité refusé: {j.get("msg")}'
    st, ct, b = http_open(DOMAIN + '/api/get-account', opener=opener)
    acc = json.loads(b)
    assert acc.get('status') == 'ok', f'get-account status={acc.get("status")}'
    ad = acc.get('data') or {}
    u = ad.get('user') or ad
    assert u.get('owner') == 'medicalcity' and u.get('tag') == 'guest-user', f'utilisateur inattendu: owner={u.get("owner")} tag={u.get("tag")}'
    _SESSION['opener'] = opener
    return f'compte invité {str(u.get("name"))[:12]}… créé'


def check_store_and_security():
    opener = _SESSION.get('opener')
    assert opener is not None, 'pas de session invité (étape précédente en échec)'
    st, ct, b = http_open(DOMAIN + f'/api/get-store?id=admin/{STORE_NAME}', opener=opener)
    sto = json.loads(b)
    assert sto.get('status') == 'ok' and (sto.get('data') or {}).get('name') == STORE_NAME, f'get-store refusé en session invité: {sto.get("msg")}'
    st, ct, b = http_open(DOMAIN + f'/api/get-store?id=admin/{STORE_NAME}')
    anon = json.loads(b)
    assert anon.get('status') != 'ok', 'sécurité : get-store accessible sans session !'
    return f'Store {STORE_NAME} OK et API protégée des anonymes'


def check_initial_chat_fr():
    opener = _SESSION.get('opener')
    assert opener is not None, 'pas de session invité'
    st, ct, b = http_open(DOMAIN + '/api/get-chats', opener=opener)
    ch = json.loads(b)
    assert ch.get('status') == 'ok', f'get-chats status={ch.get("status")}'
    chats = ch.get('data') or []
    assert chats, 'aucun chat initial créé pour le nouvel invité'
    cat = chats[0].get('category')
    assert cat == 'Catégorie par défaut', f'catégorie non française : {cat!r} (trigger SQL inactif ou modifié ?)'
    return f'catégorie = {cat!r}'


def _der_tlv(buf, pos):
    tag = buf[pos]
    pos += 1
    l = buf[pos]
    pos += 1
    if l & 0x80:
        n = l & 0x7f
        l = int.from_bytes(buf[pos:pos + n], 'big')
        pos += n
    return tag, pos, pos + l


def _der_children(buf, start, end):
    out = []
    p = start
    while p < end:
        t, cs, ce = _der_tlv(buf, p)
        out.append((t, cs, ce))
        p = ce
    return out


def _x509_validity(der):
    from datetime import datetime, timezone
    _, cs, ce = _der_tlv(der, 0)
    _, tcs, tce = _der_children(der, cs, ce)[0]
    for tag, s, e in _der_children(der, tcs, tce):
        if tag == 0x30:
            sub = _der_children(der, s, e)
            if len(sub) == 2 and sub[0][0] in (0x17, 0x18) and sub[1][0] in (0x17, 0x18):
                vals = []
                for ttag, ss, ee in sub:
                    txt = der[ss:ee].decode('ascii')
                    if ttag == 0x17:
                        vals.append(datetime.strptime(txt, '%y%m%d%H%M%SZ').replace(tzinfo=timezone.utc))
                    else:
                        if '.' in txt:
                            txt = txt.split('.')[0] + 'Z'
                        vals.append(datetime.strptime(txt, '%Y%m%d%H%M%SZ').replace(tzinfo=timezone.utc))
                return vals[0], vals[1]
    raise RuntimeError('séquence validity non trouvée dans le certificat X.509')


def _check_tls_expiry(hostname, min_days):
    import socket
    import ssl
    from datetime import datetime, timezone
    now = datetime.now(timezone.utc)
    ctx = ssl.create_default_context()
    with socket.create_connection((hostname, 443), timeout=15) as raw:
        with ctx.wrap_socket(raw, server_hostname=hostname) as ssock:
            peercert = ssock.getpeercert()
    na_str = (peercert.get('notAfter') or '').replace('  ', ' ')
    tls_end = datetime.strptime(na_str, '%b %d %H:%M:%S %Y %Z').replace(tzinfo=timezone.utc)
    sans = [v for (t, v) in (peercert.get('subjectAltName') or []) if t == 'DNS']
    covered = hostname in sans or any(s.startswith('*.') and hostname.endswith(s[1:]) and hostname.count('.') == s.count('.') for s in sans)
    assert covered, f'le certificat TLS de {hostname} ne couvre pas ce domaine (SAN={sans})'
    tls_days = int((tls_end - now).total_seconds() // 86400)
    assert tls_days >= min_days, f'expiration du certificat TLS de {hostname} proche : {tls_end.strftime("%Y-%m-%d")} ({tls_days} j restants < {min_days} j)'
    return tls_end, tls_days


def check_casdoor_server_health():
    import base64
    from datetime import datetime, timezone
    st, ct, b = http_open(CASDOOR_BASE + '/api/health', timeout=20)
    assert st == 200, f'/api/health HTTP {st}'
    j = json.loads(b)
    assert j.get('status') == 'ok', f'/api/health status={j.get("status")} msg={j.get("msg")}'

    st2, ct2, b2 = http_open(CASDOOR_BASE + '/.well-known/jwks', timeout=20)
    assert st2 == 200, f'JWKS HTTP {st2}'
    keys = (json.loads(b2).get('keys') or [])
    match = [k for k in keys if k.get('kid') == 'cert-medicalcity-jwt']
    assert match and match[0].get('x5c'), 'clé cert-medicalcity-jwt absente du JWKS public (ou sans x5c) !'

    der = base64.b64decode(match[0]['x5c'][0])
    not_before, not_after = _x509_validity(der)
    now = datetime.now(timezone.utc)
    assert now >= not_before, f'certificat JWT pas encore valide (notBefore={not_before.isoformat()})'
    days_left = int((not_after - now).total_seconds() // 86400)
    assert days_left >= CASDOOR_CERT_MIN_DAYS, f'expiration du certificat JWT proche : {not_after.strftime("%Y-%m-%d")} ({days_left} j restants < {CASDOOR_CERT_MIN_DAYS} j)'

    casdoor_host = CASDOOR_BASE.split('://', 1)[-1].split('/')[0].split(':')[0]
    tls_end, tls_days = _check_tls_expiry(casdoor_host, CASDOOR_TLS_MIN_DAYS)
    return f'/api/health OK, JWT cert jusqu’au {not_after.strftime("%Y-%m-%d")} ({days_left} j), TLS {casdoor_host} jusqu’au {tls_end.strftime("%Y-%m-%d")} ({tls_days} j)'


import http.client
import socket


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
    # Lecture via l'API Docker sur le socket Unix (stdlib pur, aucun binaire docker requis)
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
    key = get_brevo_key()
    hdrs = {'api-key': key, 'Accept': 'application/json', 'User-Agent': 'MedicalCity-Care-Smoke/1.0'}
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
    st, data = brevo_request('senders?limit=50')
    active = [x for x in (data.get('senders') or []) if x.get('active') and x.get('email')]
    mc = [x for x in active if str(x.get('email', '')).endswith('@medicalcity.ai')]
    chosen = (mc or active)[0]['email']
    return chosen


def send_alert_email(subject, text_body, is_test=False):
    html_body = '<html><body style="font-family:Arial,sans-serif;font-size:14px;color:#1f2937;line-height:1.5">' + ''.join(
        f'<p>{html.escape(line)}</p>' for line in text_body.splitlines() if line.strip()
    ) + '</body></html>'
    sender = get_sender()
    payload = {
        'sender': {'name': 'MedicalCity Monitoring', 'email': sender},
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
        with urllib.request.urlopen(req, timeout=15) as r:
            print(f'Webhook alerte HTTP {r.status}', flush=True)
    except Exception as e:
        print(f'Erreur envoi webhook (non bloquant): {e}', flush=True)


def load_prev_status():
    try:
        return json.load(open(STATE_FILE, encoding='utf-8')).get('status')
    except Exception:
        return None


def save_status(status):
    try:
        json.dump({'status': status, 'checked_at': datetime.now(timezone.utc).isoformat(), 'failures': [f'{n}: {m}' for n, m in failures]}, open(STATE_FILE, 'w', encoding='utf-8'), ensure_ascii=False)
    except Exception as e:
        print('Avertissement écriture state file:', e)


def main():
    now = datetime.now(timezone.utc).strftime('%Y-%m-%d %H:%M:%S UTC')
    prev_status = load_prev_status()

    if FORCE_FAIL:
        failures.append(('SIMULATION_VOLONTAIRE', 'Échec simulé par SMOKE_FORCE_FAIL=1 pour tester la chaîne d’alerte (aucun incident réel)'))
        print('FAIL SIMULATION_VOLONTAIRE (déclenchement volontaire du test d’alerte)', flush=True)
    else:
        run_check('Page accueil HTTPS et bootstrap invité', lambda: (_BUNDLE_URL_HOLDER.append(check_homepage()) or _BUNDLE_URL_HOLDER[0]))
        run_check('Bundle JavaScript interface française', check_bundle)
        run_check('Branding MedicalCity (titre, rouge #c73e26, logo, favicon)', check_branding)
        run_check('Options de connexion Casdoor OAuth', check_signin_options)
        run_check('Santé serveur Casdoor (health, JWKS, expiration cert JWT)', check_casdoor_server_health)
        run_check('Branding écran connexion Casdoor (logo, rouge #c73e26, titre)', check_casdoor_login_branding)
        run_check('Session invité OAuth Casdoor (code=guest-user)', check_guest_session)
        run_check('Store medicalcity-care et sécurité anti-anonyme', check_store_and_security)
        run_check('Premier chat invité en français (trigger SQL)', check_initial_chat_fr)

    print(f'RESUMÉ: {len(passed)} contrôles OK, {len(failures)} en échec.', flush=True)

    if failures:
        is_sim = FORCE_FAIL
        tag = '[TEST ALERTE]' if is_sim else '[ALERTE]'
        subj = f'{tag} care.medicalcity.ai — smoke test en échec ({len(failures)} contrôle(s))'
        lines = [
            f'Date du contrôle : {now}',
            f'Portail surveillé : {DOMAIN}',
            '',
        ]
        if is_sim:
            lines += ['Ceci est un TEST VOLONTAIRE de la chaîne d’alerte : aucun incident réel sur care.medicalcity.ai.', '']
        lines += [f'Contrôles réussis ({len(passed)}) : ' + ', '.join(passed), '', 'Échecs détectés :']
        for n, m in failures:
            lines.append(f'  - {n} : {m}')
        lines += ['', 'Exécution planifiée : tâche Coolify « care-fr-smoke-test-daily » (06:00 UTC quotidien).',
                  'Runbook de réapplication : https://github.com/AIMEDICALCITY/medicalcity-deploy/blob/main/ops/openagent-care-i18n-fr/README.md']
        body = '\n'.join(lines)
        try:
            send_alert_email(subj, body)
        except Exception as e:
            print(f'ERREUR CRITIQUE : impossible d’envoyer l’e-mail d’alerte Brevo : {e}', flush=True)
        send_webhook(subj + '\n' + body)
        save_status('failed')
        sys.exit(1)

    if prev_status == 'failed':
        subj = '[RÉTABLI] care.medicalcity.ai — smoke test de nouveau au vert'
        body = (f'Date du contrôle : {now}\n\nLe smoke test quotidien de {DOMAIN} passe désormais à 100 % ({len(passed)} contrôles OK).\n'
                'Tous les points précédemment en échec sont résolus (interface française, branding, session invité OAuth et Store).')
        try:
            send_alert_email(subj, body)
        except Exception as e:
            print(f'Erreur envoi e-mail de rétablissement : {e}', flush=True)
        send_webhook(subj + '\n' + body)
    elif prev_status == 'ok' and not FORCE_FAIL:
        print('Pas d’e-mail envoyé (statut nominal inchangé, comme prévu).', flush=True)

    save_status('ok')
    sys.exit(0)


if __name__ == '__main__':
    main()
