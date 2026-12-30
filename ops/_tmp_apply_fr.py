#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Réapplication de l'interface française + accès invité public sur OpenAgent (care.medicalcity.ai).

Prérequis : Python 3 standard (aucune dépendance pip) + client `docker` ayant accès aux
conteneurs OpenAgent care (sur l'hôte via SSH ou dans un conteneur outillé monté sur le socket Docker).

Usage :
  python3 apply_fr_i18n.py                     # applique (idempotent) et vérifie E2E
  python3 apply_fr_i18n.py --self-test main.js # teste uniquement la logique de patch sur un bundle local

Variables d'environnement optionnelles :
  CARE_SERVICE_UUID  (défaut : 3d8xdgl6naafli0jgpjhzgfn)
  CARE_DOMAIN        (défaut : https://care.medicalcity.ai)
  CARE_STORE_NAME    (défaut : medicalcity-care)
"""

import argparse
import hashlib
import http.cookiejar
import json
import os
import re
import subprocess
import sys
import urllib.request
from datetime import datetime, timezone

SERVICE_UUID = os.environ.get('CARE_SERVICE_UUID', '3d8xdgl6naafli0jgpjhzgfn')
DOMAIN = os.environ.get('CARE_DOMAIN', 'https://care.medicalcity.ai').rstrip('/')
STORE_NAME = os.environ.get('CARE_STORE_NAME', 'medicalcity-care')
PATCH_MARKER = 'MC-FR-I18N-APPLIED'
INDEX_START = '<!-- MC-FR-I18N-START -->'
INDEX_END = '<!-- MC-FR-I18N-END -->'
ASSETS_DIR = os.path.dirname(os.path.abspath(__file__))


def build_patched_js(src_text, fr_nested):
    """Injecte un dictionnaire fr, force lng='fr' par défaut et fiabilise setLanguage.
    Ne dépend ni du hash du bundle ni des noms de variables minifiés (résolus dynamiquement)."""
    init_pat = re.compile(r'resources:(?P<res>\w+),fallbackLng:"en",supportedLngs:(?P<lngs>\w+)')
    m_inits = list(init_pat.finditer(src_text))
    assert len(m_inits) == 1, f'init i18next non unique ({len(m_inits)})'
    m_init = m_inits[0]
    res_var = m_init.group('res')
    lngs_var = m_init.group('lngs')

    # 1) Expression lng: init
    i_lng = src_text.rfind('lng:function(){', max(0, m_init.start() - 900), m_init.start())
    assert i_lng != -1, 'fonction lng() non trouvée avant resources:'
    orig_lng = src_text[i_lng:m_init.start()]
    assert orig_lng.endswith('(),') and 'localStorage.getItem("language")' in orig_lng and len(orig_lng) < 600, f'lng inattendu: {orig_lng[:120]}'
    new_lng = 'lng:function(){var e=localStorage.getItem("language");return ' + lngs_var + '.includes(e)?e:"fr"}(),'

    # 2) Dictionnaire fr à côté de en / zh dans l'objet resources
    zh_pat = re.compile(r',zh:(?P<zh>\w+)\},' + re.escape(lngs_var) + r'=\["en","zh"\]')
    assert len(zh_pat.findall(src_text)) == 1, 'ancre zh/resources non unique'
    fr_json_text = json.dumps(fr_nested, ensure_ascii=False, separators=(',', ':'))
    js_str_lit = json.dumps(fr_json_text, ensure_ascii=False)
    js_str_lit = js_str_lit.replace(chr(0x2028), '\\u2028').replace(chr(0x2029), '\\u2029')
    patched = zh_pat.sub(lambda m: ',zh:' + m.group('zh') + ',fr:JSON.parse(' + js_str_lit + ')},' + lngs_var + '=["en","zh","fr"]', src_text, count=1)

    # Remplacement de lng via position sur patched (index inchangé car zh_pat est après lng)
    i_lng2 = patched.rfind('lng:function(){', max(0, patched.find('resources:' + res_var + ',fallbackLng') - 900), patched.find('resources:' + res_var + ',fallbackLng'))
    i_res2 = patched.find('resources:' + res_var + ',fallbackLng')
    assert patched[i_lng2:i_res2] == orig_lng, 'position lng non retrouvée après injection fr'
    patched = patched[:i_lng2] + new_lng + patched[i_res2:]

    # 3) setLanguage : ignorer les valeurs corrompues de localStorage (ex. chaîne "null")
    setlang_pat = re.compile(r'setLanguage",value:function\(e\)\{var t=localStorage\.getItem\("language"\);""!==t&&t!==(?P<i18n>\w+)\.language&&(?P<setfn>\w+)\(t\)\}')
    assert len(setlang_pat.findall(patched)) == 1, 'setLanguage non trouvé ou non unique'
    patched = setlang_pat.sub(lambda m: 'setLanguage",value:function(e){var t=localStorage.getItem("language");("en"===t||"zh"===t||"fr"===t)&&t!==' + m.group('i18n') + '.language&&' + m.group('setfn') + '(t)}', patched, count=1)

    # Marqueur pour identifier les bundles patchés (idempotence)
    if '//# sourceMappingURL=' in patched:
        patched = patched.replace('//# sourceMappingURL=', '/* ' + PATCH_MARKER + ' */\n//# sourceMappingURL=', 1)
    else:
        patched += '\n/* ' + PATCH_MARKER + ' */\n'

    new_name = 'main.f2' + hashlib.sha256(patched.encode('utf-8')).hexdigest()[:12] + '.js'
    assert re.match(r'^main\.[a-f0-9]+\.js$', new_name)
    assert 'Nouvelle conversation' in patched
    return patched, new_name


def build_custom_index(index_html, new_name, logo_url):
    # Retire toute ancienne version de notre bootstrap (avec marqueurs OU ancienne version non marquée)
    index_html = re.sub(re.escape(INDEX_START) + r'.*?' + re.escape(INDEX_END), '', index_html, flags=re.S)
    index_html = re.sub(r'<script>(?:(?!</script>).)*code=guest-user(?:(?!</script>).)*</script>', '', index_html, flags=re.S)
    # Retire le script principal d'origine (il sera chargé dynamiquement par le bootstrap)
    index_html = re.sub(r'<script[^>]*src="/static/js/main\.[a-f0-9]+\.js"[^>]*></script>', '', index_html)
    logo_img = f'<img src="{logo_url}" alt="MedicalCity" style="height:64px;max-width:280px;object-fit:contain;margin-bottom:20px"/>' if logo_url else ''
    bootstrap = f'''{INDEX_START}
<script>
(function () {{
  function bootApp() {{
    var s = document.createElement('script');
    s.src = '/static/js/{new_name}';
    s.defer = true;
    s.async = false;
    document.body.appendChild(s);
  }}
  var params = new URLSearchParams(window.location.search);
  var path = window.location.pathname;
  var bypass = params.get('sso') === '1' || path.indexOf('/signin') === 0 || path.indexOf('/callback') === 0;
  if (bypass) {{ bootApp(); return; }}
  var root = document.getElementById('root');
  if (root) {{
    root.innerHTML = '<div style="min-height:100vh;display:flex;flex-direction:column;align-items:center;justify-content:center;font-family:-apple-system,BlinkMacSystemFont,Segoe UI,Roboto,sans-serif;background:#fafafa">{logo_img}<div style="font-size:18px;font-weight:600;color:#c73e26;margin-bottom:10px">MedicalCity — Espace Patient</div><div style="font-size:14px;color:#6b7280">Ouverture de votre espace patient…</div></div>';
  }}
  fetch('/api/get-account', {{credentials: 'include'}}).then(function (r) {{ return r.json(); }}).then(function (res) {{
    if (res && res.status === 'ok') {{ bootApp(); return; }}
    return fetch('/api/signin?code=guest-user&state=guest', {{method: 'POST', credentials: 'include', headers: {{'Accept-Language': 'fr-FR'}}}})
      .then(function () {{ bootApp(); }}).catch(function () {{ bootApp(); }});
  }}).catch(function () {{ bootApp(); }});
}})();
</script>
{INDEX_END}'''
    assert '</body>' in index_html
    result = index_html.replace('</body>', bootstrap + '</body>')
    assert result.count('<script') == 1, f'nombre de balises script inattendu: {result.count("<script")}'
    return result


def sh(cmd, input_bytes=None, check=True):
    r = subprocess.run(cmd, input=input_bytes, capture_output=True)
    if check and r.returncode != 0:
        raise RuntimeError(f'Commande échouée: {cmd[:4]} -> {r.stderr.decode("utf-8", "ignore")[:400]}')
    return r.stdout


def write_container_file(cont, path, text, mode='644'):
    b = text.encode('utf-8') if isinstance(text, str) else text
    script = f'mkdir -p "$(dirname {path})" && cat > {path} && chmod {mode} {path}'
    sh(['docker', 'exec', '-i', cont, 'sh', '-c', script], input_bytes=b)


def read_container_file(cont, path):
    return sh(['docker', 'exec', cont, 'cat', path])


def find_containers():
    names = sh(['docker', 'ps', '--format', '{{.Names}}']).decode().splitlines()
    oa = [n for n in names if n.startswith('openagent-' + SERVICE_UUID)]
    db = [n for n in names if n.startswith('db-' + SERVICE_UUID)]
    assert len(oa) == 1 and len(db) == 1, f'conteneurs introuvables (oa={oa}, db={db})'
    return oa[0], db[0]


def find_original_bundle(cont):
    out = sh(['docker', 'exec', cont, 'sh', '-c', 'ls /web/build/static/js/main.*.js']).decode().splitlines()
    candidates = []
    for p in out:
        name = os.path.basename(p.strip())
        content = sh(['docker', 'exec', cont, 'grep', '-c', PATCH_MARKER, p], check=False)
        if content.decode().strip() == '0':
            candidates.append(name)
    assert len(candidates) == 1, f'original main.js non unique: {candidates}'
    return candidates[0]


def apply_sql(db_cont):
    sql = open(os.path.join(ASSETS_DIR, 'chat_category_fr.sql'), encoding='utf-8').read()
    env_list = json.loads(sh(['docker', 'inspect', db_cont, '--format', '{{json .Config.Env}}']).decode())
    pw = [e.split('=', 1)[1] for e in env_list if e.startswith('MYSQL_ROOT_PASSWORD=')][0]
    r = subprocess.run(['docker', 'exec', '-i', db_cont, 'mysql', '-uroot', '-p' + pw, '--default-character-set=utf8mb4', 'casibase'],
                       input=sql.encode('utf-8'), capture_output=True)
    if r.returncode != 0:
        raise RuntimeError('mysql SQL échec: ' + r.stderr.decode('utf-8', 'ignore')[:400])
    print('[OK] SQL trigger chat_category_fr appliqué et catégories normalisées')


def verify_e2e(new_name):
    opener = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(http.cookiejar.CookieJar()))
    opener.addheaders = [('User-Agent', 'Mozilla/5.0')]

    html = opener.open(DOMAIN + '/', timeout=30).read().decode('utf-8')
    assert f'/static/js/{new_name}' in html and INDEX_START in html and html.count('<script') == 1, 'index.html servi invalide (script multiple ou bundle non référencé)'
    print('[OK] GET / sert index.html avec le bundle', new_name)

    js = opener.open(f'{DOMAIN}/static/js/{new_name}', timeout=60).read().decode('utf-8')
    assert 'Nouvelle conversation' in js and ',fr:JSON.parse(' in js, 'bundle servi sans dictionnaire fr'
    assert 'issuer:"https://' in js, 'remplacement issuer par OpenAgent non appliqué sur le bundle'
    print('[OK] bundle JS servi avec dictionnaire fr et remplacement config OpenAgent actif')

    r = opener.open(urllib.request.Request(DOMAIN + '/api/signin?code=guest-user&state=guest', data=b'', method='POST'), timeout=30)
    sres = json.loads(r.read())
    assert sres.get('status') == 'ok', f'signin invité échec: {sres.get("msg")}'
    acc = json.loads(opener.open(DOMAIN + '/api/get-account', timeout=30).read())
    assert acc.get('status') == 'ok', 'get-account échoué'
    sto = json.loads(opener.open(DOMAIN + f'/api/get-store?id=admin/{STORE_NAME}', timeout=30).read())
    assert sto.get('status') == 'ok' and (sto.get('data') or {}).get('name') == STORE_NAME, 'get-store échoué'
    print('[OK] Session invité E2E : signin -> get-account -> get-store(' + STORE_NAME + ') OK')


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--self-test', metavar='ORIG_MAIN_JS', help='Teste uniquement le patch JS hors conteneur')
    ap.add_argument('--skip-sql', action='store_true')
    ap.add_argument('--skip-http-check', action='store_true')
    args = ap.parse_args()

    fr_nested = json.load(open(os.path.join(ASSETS_DIR, 'fr_data.json'), encoding='utf-8'))

    if args.self_test:
        src = open(args.self_test, encoding='utf-8').read()
        patched, new_name = build_patched_js(src, fr_nested)
        print(f'SELF-TEST OK -> {new_name} ({len(patched.encode("utf-8"))} octets)')
        return

    oa_cont, db_cont = find_containers()
    print('Conteneurs :', oa_cont, '/', db_cont)

    orig_name = find_original_bundle(oa_cont)
    orig_js = read_container_file(oa_cont, '/web/build/static/js/' + orig_name).decode('utf-8')
    patched_js, new_name = build_patched_js(orig_js, fr_nested)
    print(f'Bundle original {orig_name} -> bundle FR {new_name}')

    index_html = read_container_file(oa_cont, '/web/build/index.html').decode('utf-8')
    logo_url = ''
    try:
        site = json.loads(urllib.request.urlopen(DOMAIN + '/api/get-built-in-site', timeout=15).read())
        logo_url = (site.get('data') or {}).get('logoUrl') or ''
    except Exception as e:
        print('Avertissement lecture logoUrl:', e)
    custom_index = build_custom_index(index_html, new_name, logo_url)

    # Nettoyage de l'ancien bundle patché sur le volume pour éviter l'accumulation
    manifest_path = '/files/openagent/custom/fr-i18n-manifest.json'
    try:
        old_manifest = json.loads(read_container_file(oa_cont, manifest_path).decode('utf-8'))
        old_js = old_manifest.get('patched_js_name')
        if old_js and old_js != new_name and re.match(r'^main\.[a-f0-9]+\.js$', old_js):
            sh(['docker', 'exec', oa_cont, 'rm', '-f', '/files/openagent/custom/' + old_js, '/web/build/static/js/' + old_js], check=False)
    except Exception:
        pass

    # Écriture sur volume persistant ET système live du conteneur
    write_container_file(oa_cont, '/files/openagent/custom/' + orig_name, orig_js.encode('utf-8'))  # sauvegarde original
    write_container_file(oa_cont, '/files/openagent/custom/' + new_name, patched_js)
    write_container_file(oa_cont, '/web/build/static/js/' + new_name, patched_js)
    write_container_file(oa_cont, '/files/openagent/custom/index.html', custom_index)
    write_container_file(oa_cont, '/web/build/index.html', custom_index)

    start_sh = f'''#!/bin/sh
# Réinstalle l'interface française au démarrage du conteneur OpenAgent care (appelé par l'entrypoint Docker)
set -e
if [ -f /files/openagent/custom/index.html ]; then
  cp /files/openagent/custom/index.html /web/build/index.html
fi
if [ -f /files/openagent/custom/{new_name} ]; then
  cp /files/openagent/custom/{new_name} /web/build/static/js/{new_name}
  chmod 644 /web/build/static/js/{new_name}
fi
'''
    write_container_file(oa_cont, '/files/openagent/custom/apply-on-start.sh', start_sh, mode='755')
    manifest = {'patched_js_name': new_name, 'original_js_name': orig_name, 'applied_at': datetime.now(timezone.utc).isoformat()}
    write_container_file(oa_cont, manifest_path, json.dumps(manifest, indent=2))

    if not args.skip_sql:
        apply_sql(db_cont)

    # Vérifie que l'entrypoint du conteneur appelle bien apply-on-start.sh
    insp = json.loads(sh(['docker', 'inspect', oa_cont]).decode())[0]
    entry_str = ' '.join(insp.get('Config', {}).get('Entrypoint') or [])
    if 'apply-on-start.sh' not in entry_str:
        print('⚠️  ATTENTION : l’entrypoint Docker n’appelle pas encore apply-on-start.sh.')
        print('   Configurer dans Coolify (service openagent-care) la commande de démarrage pour exécuter :')
        print('   sh /files/openagent/custom/apply-on-start.sh   (avant exec /server --createDatabase=true)')
    else:
        print('[OK] Entrypoint conteneur appelle bien apply-on-start.sh (persistance garantie)')

    if not args.skip_http_check:
        verify_e2e(new_name)
    print('TERMINÉ : interface française + accès invité actifs sur', DOMAIN)


if __name__ == '__main__':
    main()
