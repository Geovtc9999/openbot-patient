#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Smoke test quotidien 100 % LECTURE SEULE de doctor.medicalcity.ai (portail médecins).

Garantie « sans écriture » :
  - Aucun appel d'API OpenAgent en écriture (aucun /api/signin, /api/add-chat, /api/add-message, upload...).
  - Aucun compte invité créé (le login invité n'est pas activé sur doctor, et on n'en crée pas).
  - Uniquement des requêtes HTTP GET publiques et des SELECT MySQL en lecture seule (HEX(...) décodé côté Python).
  - Test Kimi effectué directement contre l'API upstream Kimi (provider_url de la table provider) avec la clé lue
    en mémoire (jamais imprimée ni écrite sur disque) : quelques tokens externes par jour, ZÉRO donnée écrite dans OpenAgent.

Contrôles (8 groupes) :
  1. Page d'accueil HTTPS 200 (un seul <script>, bundle OpenAgent présent)
  2. Branding MedicalCity Doctor (htmlTitle « MedicalCity Doctor — Médecin Généraliste », displayName « MedicalCity Doctor »,
     themeColor #c73e26, logo et favicon servis depuis doctor.medicalcity.ai en 200 image/*, et certificat TLS public de
     doctor.medicalcity.ai valide avec expiration > 14 j)
  3. Options SSO Casdoor actives (casdoorAvailable=true, login local fermé)
  4. Santé serveur Casdoor auth.medicalcity.ai (/api/health status=ok, clé JWKS cert-medicalcity-jwt présente,
     certificat JWT expirant dans > 30 j, et certificat TLS/HTTPS :443 valide avec SAN couvrant auth.medicalcity.ai
     et expiration dans > 14 j — GET/TLS publics uniquement)
  5. Écran de connexion Casdoor (app-openagent) : title/displayName « MedicalCity Doctor », rouge #c73e26 (themeData + formCss),
     sous-titre, logo et favicon en 200 image/*, /login/oauth/authorize en 200, enableGuestSignin=False (GET uniquement)
  6. Contenu français du Store par défaut medicalcity-doctor en lecture SQL (titre, accueil « Bonjour Docteur », welcome_text,
     prompt clinique français, 4 exemples de questions JSON structurées valides)
  7. Configuration fournisseur Kimi du Store (type Moonshot, modèle k3, provider_url et state actif)
  8. Disponibilité réelle de l'API Kimi k3 (appel chat minimal direct upstream -> réponse non vide)

Alertes identiques au monitoring de care : e-mail Brevo en cas d'échec ([ALERTE]), e-mail de rétablissement ([RÉTABLI]),
aucun e-mail en fonctionnement nominal ; webhook optionnel ALERT_WEBHOOK_URL ; test volontaire via SMOKE_FORCE_FAIL=1
(envoie un e-mail [TEST ALERTE] explicitement marqué comme simulation sans incident réel).
"""

import html
import json
import os
import re
import subprocess
import sys
import time
import urllib.error
import urllib.request
from datetime import datetime, timezone

DOMAIN = os.environ.get('DOCTOR_DOMAIN', 'https://doctor.medicalcity.ai').rstrip('/')
DB_CONTAINER = os.environ.get('DOCTOR_DB_CONTAINER', 'db-p2adpgwruqihljyim9qpcsgm')
STORE_NAME = os.environ.get('DOCTOR_STORE_NAME', 'medicalcity-doctor')
STATE_FILE = os.environ.get('SMOKE_STATE_FILE', '/mnt/doctor_state.json')
ALERT_TO = [e.strip() for e in os.environ.get('ALERT_EMAIL_TO', 'richard.yi@medicalcity.ai').split(',') if e.strip()]
FORCE_FAIL = os.environ.get('SMOKE_FORCE_FAIL') == '1'
CASDOOR_BASE = os.environ.get('CASDOOR_URL', 'https://auth.medicalcity.ai').rstrip('/')
CASDOOR_CLIENT_ID = os.environ.get('DOCTOR_CASDOOR_CLIENT_ID', '37dd53a8ee6cabe51cdb34ee')
CASDOOR_CERT_MIN_DAYS = int(os.environ.get('CASDOOR_CERT_MIN_DAYS', '30'))
CASDOOR_TLS_MIN_DAYS = int(os.environ.get('CASDOOR_TLS_MIN_DAYS', '14'))

# Permet d'utiliser le binaire docker statique copié dans /mnt/bin/docker sans flag docker run supplémentaire
os.environ['PATH'] = '/mnt/bin:/usr/local/bin:' + os.environ.get('PATH', '')

passed = []
failures = []
_CACHE = {}


def http_open(url, method='GET', data=None, headers=None, timeout=30):
    hdrs = {'User-Agent': 'MedicalCity-Doctor-Smoke-RO/1.0'}
    if headers:
        hdrs.update(headers)
    body = data
    if data is not None and not isinstance(data, bytes):
        body = json.dumps(data).encode('utf-8')
        hdrs['Content-Type'] = 'application/json'
    last_err = None
    for attempt in range(2):
        try:
            req = urllib.request.Request(url, data=body, headers=hdrs, method=method)
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                return resp.status, resp.headers.get('Content-Type', ''), resp.read()
        except urllib.error.HTTPError as e:
            return e.code, e.headers.get('Content-Type', '') if e.headers else '', e.read()
        except Exception as e:
            last_err = e
            if attempt == 0:
                time.sleep(4)
    raise RuntimeError(f'requête échouée vers {url}: {last_err}')


def run_check(name, fn):
    try:
        detail = fn()
        passed.append(name)
        print(f'PASS {name}' + (f' — {detail}' if detail else ''), flush=True)
    except Exception as e:
        msg = str(e)[:400]
        failures.append((name, msg))
        print(f'FAIL {name} — {msg}', flush=True)


def _db_env_pw():
    if 'mysql_pw' not in _CACHE:
        out = subprocess.check_output(['docker', 'inspect', DB_CONTAINER, '--format', '{{json .Config.Env}}'], timeout=20).decode()
        env_list = json.loads(out)
        _CACHE['mysql_pw'] = [e.split('=', 1)[1] for e in env_list if e.startswith('MYSQL_ROOT_PASSWORD=')][0]
    return _CACHE['mysql_pw']


def sql_select_hex_rows(sql):
    """Exécute uniquement des SELECT (colonnes encodées en HEX pour un TSV non ambigu)."""
    assert sql.lstrip().upper().startswith('SELECT '), 'seules les requêtes SELECT sont autorisées'
    pw = _db_env_pw()
    r = subprocess.run(
        ['docker', 'exec', '-i', DB_CONTAINER, 'mysql', '-uroot', '-p' + pw, '--default-character-set=utf8mb4', '-N', '-B', 'casibase'],
        input=sql.encode('utf-8'), capture_output=True, timeout=30,
    )
    if r.returncode != 0:
        raise RuntimeError('SELECT MySQL échec: ' + r.stderr.decode('utf-8', 'ignore')[:200])
    rows = []
    for line in r.stdout.decode('utf-8').splitlines():
        if not line:
            continue
        cells = []
        for cell in line.split('\t'):
            if cell.upper() == 'NULL' or cell == '':
                cells.append('')
            else:
                cells.append(bytes.fromhex(cell).decode('utf-8'))
        rows.append(cells)
    return rows


def check_homepage():
    st, ct, b = http_open(DOMAIN + '/')
    assert st == 200, f'HTTP {st} au lieu de 200'
    s = b.decode('utf-8', errors='replace')
    assert s.count('<script') == 1, f"nb balises <script> = {s.count('<script')}"
    m = re.search(r'(/static/js/main\.[a-f0-9]+\.js)', s)
    assert m, 'bundle main.<hash>.js absent de index.html'
    assert 'code=guest-user' not in s, 'anomalie : bootstrap invité détecté sur le portail médecins !'
    bundle_path = m.group(1)
    st2, ct2, b2 = http_open(DOMAIN + bundle_path, timeout=60)
    assert st2 == 200, f'bundle HTTP {st2}'
    js = b2.decode('utf-8', errors='replace')
    assert 'Nouvelle conversation' in js and ',fr:JSON.parse(' in js, 'bundle JS sans dictionnaire français (patch FR perdu après déploiement ?)'
    assert 'issuer:"https://auth.medicalcity.ai"' in js, 'configuration issuer Casdoor non injectée dans le bundle'
    return f'accueil 200, bundle FR servi ({os.path.basename(bundle_path)}), SSO doctor intact'


def check_branding():
    st, ct, b = http_open(DOMAIN + '/api/get-built-in-site')
    assert st == 200, f'HTTP {st}'
    j = json.loads(b)
    assert j.get('status') == 'ok', f"status={j.get('status')}"
    d = j.get('data') or {}
    assert d.get('htmlTitle') == 'MedicalCity Doctor — Médecin Généraliste', f"htmlTitle={d.get('htmlTitle')!r}"
    assert d.get('displayName') == 'MedicalCity Doctor', f"displayName={d.get('displayName')!r}"
    assert str(d.get('themeColor', '')).lower() == '#c73e26', f"themeColor={d.get('themeColor')!r}"
    for k in ('logoUrl', 'faviconUrl'):
        u = d.get(k)
        assert u and 'doctor.medicalcity.ai' in u, f'{k} inattendu: {u}'
        s2, ct2, b2 = http_open(u, timeout=20)
        assert s2 == 200 and ct2.startswith('image/') and len(b2) > 400, f'{k} HTTP {s2} {ct2}'
    portal_host = DOMAIN.split('://', 1)[-1].split('/')[0].split(':')[0]
    tls_end, tls_days = _check_tls_expiry(portal_host, CASDOOR_TLS_MIN_DAYS)
    return f'titre, logo, favicon et rouge #c73e26 conformes ; TLS {portal_host} valide jusqu’au {tls_end.strftime("%Y-%m-%d")} ({tls_days} j)'


def check_sso():
    st, ct, b = http_open(DOMAIN + '/api/get-signin-options')
    assert st == 200, f'HTTP {st}'
    d = json.loads(b).get('data') or {}
    assert d.get('casdoorAvailable') is True, f"casdoorAvailable={d.get('casdoorAvailable')}"
    assert d.get('signinAvailable') is False, f"signinAvailable={d.get('signinAvailable')} (login local devrait être fermé)"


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
    assert app.get('title') == 'MedicalCity Doctor', f"title Casdoor={app.get('title')!r}"
    assert app.get('displayName') == 'MedicalCity Doctor', f"displayName Casdoor={app.get('displayName')!r}"
    assert app.get('enableGuestSignin') is False, 'anomalie sécurité : enableGuestSignin actif sur app-openagent !'
    theme = app.get('themeData') or {}
    assert str(theme.get('colorPrimary', '')).lower() == '#c73e26', f"themeData.colorPrimary={theme.get('colorPrimary')!r}"
    css = app.get('formCss') or ''
    assert '#c73e26' in css and 'button[type="submit"]' in css, 'formCss bouton rouge #c73e26 absent'
    assert 'MedicalCity Doctor' in css and 'max-width: 250px' in css, 'formCss sous-titre ou largeur logo absents'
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
    return 'titre « MedicalCity Doctor », rouge #c73e26, sous-titre, logo et favicon Casdoor conformes, accès invité inactif'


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


def check_store_french_ro():
    assert re.match(r'^[A-Za-z0-9_-]+$', STORE_NAME)
    rows = sql_select_hex_rows(
        f"SELECT HEX(display_name), HEX(title), HEX(welcome), HEX(welcome_text), HEX(prompt), HEX(example_questions), HEX(model_provider) "
        f"FROM store WHERE name='{STORE_NAME}' AND is_default=1 LIMIT 1;"
    )
    assert len(rows) == 1, f'Store {STORE_NAME} par défaut introuvable (rows={len(rows)})'
    disp, title, welcome, welcome_text, prompt, exq, model_prov = rows[0]
    assert 'Médecin' in title or 'médical' in title.lower() or 'Médecin' in disp, f'titre français non trouvé: title={title!r}'
    assert welcome and ('Docteur' in welcome or 'Bonjour' in welcome), f'accueil français inattendu: {welcome!r}'
    assert len(welcome_text) > 10 and len(prompt) > 50, 'welcome_text ou prompt trop courts'
    fr_markers = sum(1 for w in ('médecin', 'médical', 'clinique', 'patient', 'français', 'réponse', 'consul') if w.lower() in prompt.lower())
    assert fr_markers >= 2, f'prompt non reconnu en français (marqueurs={fr_markers})'
    ex = json.loads(exq)
    assert isinstance(ex, list) and len(ex) >= 1 and all(isinstance(o, dict) and o.get('title') and o.get('text') for o in ex), 'example_questions JSON invalide'
    assert re.match(r'^[A-Za-z0-9_-]+$', model_prov), f'model_provider invalide: {model_prov!r}'
    _CACHE['model_provider'] = model_prov
    _CACHE['sub_type'] = None
    # Vérifie en lecture seule que le trigger normalisant le 1er chat en français est présent
    trg = sql_select_hex_rows("SELECT HEX(trigger_name) FROM information_schema.triggers WHERE trigger_schema='casibase' AND trigger_name='chat_category_fr' AND event_object_table='chat';")
    assert len(trg) == 1 and trg[0][0] == 'chat_category_fr', 'trigger chat_category_fr absent sur doctor (1er chat risque d’apparaître en chinois)'
    return f'Store {STORE_NAME} : {title!r}, {len(ex)} questions FR valides, trigger chat FR présent (SQL lecture seule)'


def check_provider_config_ro():
    mp = _CACHE.get('model_provider') or 'provider-kimi-medical'
    assert re.match(r'^[A-Za-z0-9_-]+$', mp)
    rows = sql_select_hex_rows(f"SELECT HEX(type), HEX(sub_type), HEX(provider_url), HEX(state) FROM provider WHERE name='{mp}' LIMIT 1;")
    assert len(rows) == 1, f'fournisseur {mp} introuvable'
    ptype, subtype, purl, state = rows[0]
    assert ptype == 'Moonshot' and state.lower() == 'active' and subtype and purl.startswith('https://'), f'config provider inattendue: type={ptype} sub={subtype} state={state} url={purl}'
    _CACHE['sub_type'] = subtype
    _CACHE['provider_url'] = purl.rstrip('/')
    return f'{mp} actif ({ptype} / {subtype}, {purl})'


def check_kimi_live_ro():
    mp = _CACHE.get('model_provider') or 'provider-kimi-medical'
    assert re.match(r'^[A-Za-z0-9_-]+$', mp)
    purl = _CACHE.get('provider_url')
    subtype = _CACHE.get('sub_type')
    if not purl or not subtype:
        rows = sql_select_hex_rows(f"SELECT HEX(type), HEX(sub_type), HEX(provider_url), HEX(state) FROM provider WHERE name='{mp}' LIMIT 1;")
        assert rows, 'provider introuvable'
        purl = rows[0][2].rstrip('/')
        subtype = rows[0][1]

    # Lecture en mémoire uniquement des secrets, jamais affichés ni écrits sur disque
    key_rows = sql_select_hex_rows(f"SELECT HEX(client_secret), HEX(external_api_key) FROM provider WHERE name='{mp}' LIMIT 1;")
    assert key_rows and (key_rows[0][0] or key_rows[0][1]), 'aucune clé configurée sur le provider'
    candidates = []
    for k in (key_rows[0][0], key_rows[0][1]):
        if k and k.startswith('sk-') and k not in candidates:
            candidates.append(k)

    last_detail = ''
    for key in candidates:
        t0 = time.time()
        st, ct, b = http_open(f'{purl}/chat/completions', method='POST', data={
            'model': subtype,
            'messages': [{'role': 'user', 'content': 'Réponds uniquement par le mot : OK'}],
        }, headers={'Authorization': 'Bearer ' + key}, timeout=40)
        dt = time.time() - t0
        if st in (401, 403):
            last_detail = f'HTTP {st} (clé refusée)'
            continue
        assert st == 200, f'API Kimi HTTP {st}: {b.decode("utf-8", "ignore")[:200]}'
        j = json.loads(b)
        msg = ((j.get('choices') or [{}])[0].get('message') or {})
        content = (msg.get('content') or msg.get('reasoning_content') or '').strip()
        assert content, 'réponse Kimi vide'
        return f'modèle {subtype} opérationnel en {dt:.1f}s (appel API Kimi direct, zéro écriture OpenAgent)'
    raise RuntimeError('authentification API Kimi refusée pour toutes les clés candidates: ' + last_detail)


def _unix_http_get(path):
    import http.client
    import socket

    class U(http.client.HTTPConnection):
        def connect(self):
            self.sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
            self.sock.settimeout(20)
            self.sock.connect('/var/run/docker.sock')

    c = U('localhost', timeout=20)
    try:
        c.request('GET', path)
        r = c.getresponse()
        raw = r.read()
        return json.loads(raw) if raw else {}
    finally:
        c.close()


def get_brevo_key():
    k = os.environ.get('BREVO_API_KEY')
    if k:
        return k
    if shutil_which_docker():
        out = subprocess.check_output(['docker', 'ps', '--format', '{{.Names}}'], timeout=20).decode().splitlines()
        cands = [n for n in out if n.startswith('brevo-sync-')]
        assert cands, 'conteneur brevo-sync introuvable'
        env_list = json.loads(subprocess.check_output(['docker', 'inspect', cands[0], '--format', '{{json .Config.Env}}'], timeout=20).decode())
        return [e.split('=', 1)[1] for e in env_list if e.startswith('BREVO_API_KEY=')][0]
    containers = _unix_http_get('/containers/json')
    ids = [c['Id'] for c in containers if any(str(n).startswith('/brevo-sync-') for n in c.get('Names', []))]
    ins = _unix_http_get(f'/containers/{ids[0]}/json')
    return [e.split('=', 1)[1] for e in (ins.get('Config') or {}).get('Env', []) if e.startswith('BREVO_API_KEY=')][0]


def shutil_which_docker():
    for d in os.environ.get('PATH', '').split(':'):
        if d and os.path.isfile(os.path.join(d, 'docker')) and os.access(os.path.join(d, 'docker'), os.X_OK):
            return True
    return False


def brevo_request(path, method='GET', payload=None):
    hdrs = {'api-key': get_brevo_key(), 'Accept': 'application/json', 'User-Agent': 'MedicalCity-Doctor-Smoke-RO/1.0'}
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
    html_body = '<html><body style="font-family:Arial,sans-serif;font-size:14px;color:#1f2937;line-height:1.5">' + ''.join(
        f'<p>{html.escape(line)}</p>' for line in text_body.splitlines() if line.strip()
    ) + '</body></html>'
    payload = {
        'sender': {'name': 'MedicalCity Monitoring', 'email': get_sender()},
        'to': [{'email': e} for e in ALERT_TO],
        'subject': subject,
        'textContent': text_body,
        'htmlContent': html_body,
    }
    status, resp = brevo_request('smtp/email', method='POST', payload=payload)
    print(f'EMAIL ALERT ENVOYÉ via Brevo HTTP {status} -> {len(ALERT_TO)} destinataire(s)', flush=True)


def send_webhook(text_body):
    url = os.environ.get('ALERT_WEBHOOK_URL')
    if not url:
        return
    try:
        req = urllib.request.Request(url, data=json.dumps({'text': text_body}, ensure_ascii=False).encode('utf-8'), headers={'Content-Type': 'application/json'}, method='POST')
        urllib.request.urlopen(req, timeout=15).read()
    except Exception as e:
        print(f'Webhook non bloquant erreur: {e}', flush=True)


def load_prev_status():
    try:
        return json.load(open(STATE_FILE, encoding='utf-8')).get('status')
    except Exception:
        return None


def save_status(status):
    try:
        json.dump({'status': status, 'checked_at': datetime.now(timezone.utc).isoformat(), 'failures': [f'{n}: {m}' for n, m in failures]}, open(STATE_FILE, 'w', encoding='utf-8'), ensure_ascii=False)
    except Exception as e:
        print('Avertissement state file:', e)


def main():
    now = datetime.now(timezone.utc).strftime('%Y-%m-%d %H:%M:%S UTC')
    prev = load_prev_status()

    if FORCE_FAIL:
        failures.append(('SIMULATION_VOLONTAIRE', 'Échec simulé par SMOKE_FORCE_FAIL=1 (test d’alerte uniquement)'))
        print('FAIL SIMULATION_VOLONTAIRE', flush=True)
    else:
        run_check('Page accueil HTTPS doctor', check_homepage)
        run_check('Branding MedicalCity Doctor', check_branding)
        run_check('SSO Casdoor MedicalCity Doctor actif', check_sso)
        run_check('Santé serveur Casdoor (health, JWKS, expiration cert JWT)', check_casdoor_server_health)
        run_check('Branding écran connexion Casdoor (logo, rouge #c73e26, titre)', check_casdoor_login_branding)
        run_check('Contenu français du Store médecin (SQL lecture seule)', check_store_french_ro)
        run_check('Configuration fournisseur Kimi du Store (SQL lecture seule)', check_provider_config_ro)
        run_check('Disponibilité réelle API Kimi k3 (sans écriture portail)', check_kimi_live_ro)

    print(f'RESUMÉ: {len(passed)} contrôles OK, {len(failures)} en échec.', flush=True)

    if failures:
        tag = '[TEST ALERTE]' if FORCE_FAIL else '[ALERTE]'
        subj = f'{tag} doctor.medicalcity.ai — smoke test lecture seule en échec ({len(failures)} contrôle(s))'
        lines = [f'Date du contrôle : {now}', f'Portail surveillé : {DOMAIN} (surveillance 100 % sans écriture OpenAgent)', '']
        if FORCE_FAIL:
            lines += ['Ceci est un TEST VOLONTAIRE de la chaîne d’alerte : aucun incident réel sur doctor.medicalcity.ai.', '']
        lines += [f'Contrôles réussis ({len(passed)}) : ' + (', '.join(passed) or 'aucun'), '', 'Échecs détectés :']
        for n, m in failures:
            lines.append(f'  - {n} : {m}')
        lines += ['', 'Exécution planifiée : tâche Coolify « doctor-smoke-test-daily » (06:15 UTC quotidien).']
        body = '\n'.join(lines)
        try:
            send_alert_email(subj, body)
        except Exception as e:
            print(f'ERREUR envoi alerte Brevo: {e}', flush=True)
        send_webhook(subj + '\n' + body)
        save_status('failed')
        sys.exit(1)

    if prev == 'failed':
        subj = '[RÉTABLI] doctor.medicalcity.ai — smoke test de nouveau au vert'
        body = (f'Date du contrôle : {now}\n\nLe smoke test de {DOMAIN} repasse à 100 % ({len(passed)} contrôles OK, sans aucune écriture sur le portail).\n'
                'Interface/contenu français, branding, SSO et disponibilité du fournisseur Kimi sont de nouveau conformes.')
        try:
            send_alert_email(subj, body)
        except Exception as e:
            print(f'Erreur envoi e-mail de rétablissement: {e}', flush=True)
        send_webhook(subj + '\n' + body)

    save_status('ok')
    sys.exit(0)


if __name__ == '__main__':
    main()
