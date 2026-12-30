#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Déploie / réapplique l'interface française sur doctor.medicalcity.ai (OpenAgent médecins).

Différences importantes avec care :
  - AUCUN auto-login invité : index.html conserve le tag <script defer="defer" src="/static/js/main.f2...js">
    classique. Le portail garde son SSO Casdoor MedicalCity Doctor (app-openagent) et son écran de connexion.
  - Persistance sur le volume /files/openagent/custom/ + script /files/openagent/custom/apply-doctor-fr.sh
    appelé par l'entrypoint Docker Coolify.
  - Sauvegarde des fichiers d'origine dans /files/openagent/custom/ (jamais écrasés).

Prérequis : python3 + client docker (ou exécution via conteneur backup disposant du socket Docker).
Variables optionnelles : DOCTOR_SERVICE_UUID (défaut p2adpgwruqihljyim9qpcsgm), DOCTOR_DOMAIN (défaut https://doctor.medicalcity.ai).
"""

import argparse
import hashlib
import json
import os
import re
import subprocess
import sys
import urllib.request

SERVICE_UUID = os.environ.get('DOCTOR_SERVICE_UUID', 'p2adpgwruqihljyim9qpcsgm')
DOMAIN = os.environ.get('DOCTOR_DOMAIN', 'https://doctor.medicalcity.ai').rstrip('/')
PATCH_MARKER = 'MC-FR-I18N-APPLIED'
ASSETS_DIR = os.path.dirname(os.path.abspath(__file__))


def build_patched_js(src_text, fr_nested):
    """Injecte fr + lng par défaut 'fr' (choix explicite en/zh respecté) + setLanguage assaini. Agnostique du hash."""
    init_pat = re.compile(r'resources:(?P<res>\w+),fallbackLng:"en",supportedLngs:(?P<lngs>\w+)')
    m_inits = list(init_pat.finditer(src_text))
    assert len(m_inits) == 1, f'init i18next non unique ({len(m_inits)})'
    res_var = m_inits[0].group('res')
    lngs_var = m_inits[0].group('lngs')

    i_lng = src_text.rfind('lng:function(){', max(0, m_inits[0].start() - 900), m_inits[0].start())
    assert i_lng != -1
    orig_lng = src_text[i_lng:m_inits[0].start()]
    assert orig_lng.endswith('(),') and 'localStorage.getItem("language")' in orig_lng and len(orig_lng) < 600
    new_lng = 'lng:function(){var e=localStorage.getItem("language");return ' + lngs_var + '.includes(e)?e:"fr"}(),'

    zh_pat = re.compile(r',zh:(?P<zh>\w+)\},' + re.escape(lngs_var) + r'=\["en","zh"\]')
    assert len(zh_pat.findall(src_text)) == 1, 'ancre zh/resources non unique'
    fr_json_text = json.dumps(fr_nested, ensure_ascii=False, separators=(',', ':'))
    js_str_lit = json.dumps(fr_json_text, ensure_ascii=False)
    js_str_lit = js_str_lit.replace(chr(0x2028), '\\u2028').replace(chr(0x2029), '\\u2029')
    patched = zh_pat.sub(lambda m: ',zh:' + m.group('zh') + ',fr:JSON.parse(' + js_str_lit + ')},' + lngs_var + '=["en","zh","fr"]', src_text, count=1)

    i_res2 = patched.find('resources:' + res_var + ',fallbackLng')
    i_lng2 = patched.rfind('lng:function(){', max(0, i_res2 - 900), i_res2)
    assert patched[i_lng2:i_res2] == orig_lng
    patched = patched[:i_lng2] + new_lng + patched[i_res2:]

    setlang_pat = re.compile(r'setLanguage",value:function\(e\)\{var t=localStorage\.getItem\("language"\);""!==t&&t!==(?P<i18n>\w+)\.language&&(?P<setfn>\w+)\(t\)\}')
    assert len(setlang_pat.findall(patched)) == 1, 'setLanguage non unique'
    patched = setlang_pat.sub(lambda m: 'setLanguage",value:function(e){var t=localStorage.getItem("language");("en"===t||"zh"===t||"fr"===t)&&t!==' + m.group('i18n') + '.language&&' + m.group('setfn') + '(t)}', patched, count=1)

    if '//# sourceMappingURL=' in patched:
        patched = patched.replace('//# sourceMappingURL=', '/* ' + PATCH_MARKER + ' */\n//# sourceMappingURL=', 1)
    else:
        patched += '\n/* ' + PATCH_MARKER + ' */\n'

    new_name = 'main.f2' + hashlib.sha256(patched.encode('utf-8')).hexdigest()[:12] + '.js'
    assert re.match(r'^main\.[a-f0-9]+\.js$', new_name)
    assert 'Nouvelle conversation' in patched
    return patched, new_name


def build_index_for_bundle(index_html, new_name):
    # Remplace uniquement la référence au script principal — aucun bootstrap invité !
    if '<!-- MC-FR-I18N-START -->' in index_html or 'code=guest-user' in index_html:
        raise RuntimeError('Sécurité : index.html contient du code invité inattendu sur doctor — refus de modifier')
    new_html = re.sub(
        r'<script defer="defer" src="/static/js/main\.[a-f0-9]+\.js"></script>',
        f'<script defer="defer" src="/static/js/{new_name}"></script>',
        index_html,
        count=1,
    )
    assert new_html != index_html or f'src="/static/js/{new_name}"' in new_html
    assert new_html.count('<script') == 1 and f'src="/static/js/{new_name}"' in new_html and 'code=guest-user' not in new_html
    return new_html


def sh(cmd, input_bytes=None, check=True):
    r = subprocess.run(cmd, input=input_bytes, capture_output=True)
    if check and r.returncode != 0:
        raise RuntimeError(f'{cmd[:5]} échoué: {r.stderr.decode("utf-8", "ignore")[:300]}')
    return r.stdout


def write_c(cont, path, content, mode='644'):
    b = content.encode('utf-8') if isinstance(content, str) else content
    sh(['docker', 'exec', '-i', cont, 'sh', '-c', f'mkdir -p "$(dirname {path})" && cat > {path} && chmod {mode} {path}'], input_bytes=b)


def read_c(cont, path):
    return sh(['docker', 'exec', cont, 'cat', path])


def file_exists_c(cont, path):
    return subprocess.run(['docker', 'exec', cont, 'test', '-f', path]).returncode == 0


def find_original_bundle(cont):
    paths = sh(['docker', 'exec', cont, 'sh', '-c', 'ls /web/build/static/js/main.*.js']).decode().splitlines()
    origs = []
    for p in paths:
        if subprocess.run(['docker', 'exec', cont, 'grep', '-q', PATCH_MARKER, p.strip()]).returncode != 0:
            origs.append(os.path.basename(p.strip()))
    assert len(origs) == 1, f'original main.js non unique: {origs}'
    return origs[0]


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--self-test', metavar='ORIG_MAIN_JS')
    args = ap.parse_args()

    fr_nested = json.load(open(os.path.join(ASSETS_DIR, 'fr_data.json'), encoding='utf-8'))

    if args.self_test:
        patched, new_name = build_patched_js(open(args.self_test, encoding='utf-8').read(), fr_nested)
        print('SELF-TEST DOCTOR OK ->', new_name)
        return

    names = sh(['docker', 'ps', '--format', '{{.Names}}']).decode().splitlines()
    oa = [n for n in names if n == 'openagent-' + SERVICE_UUID]
    assert len(oa) == 1, f'conteneur openagent doctor introuvable: {oa}'
    cont = oa[0]
    print('Conteneur doctor:', cont)

    orig_name = find_original_bundle(cont)
    orig_js = read_c(cont, '/web/build/static/js/' + orig_name).decode('utf-8')
    orig_index = read_c(cont, '/web/build/index.html').decode('utf-8')
    assert 'code=guest-user' not in orig_index

    # Sauvegardes persistantes (ne jamais écraser une sauvegarde d'origine existante)
    backup_js = f'/files/openagent/custom/backup-{orig_name}'
    backup_idx = '/files/openagent/custom/index.original.html'
    if not file_exists_c(cont, backup_js):
        write_c(cont, backup_js, orig_js.encode('utf-8'))
        print('[OK] Sauvegarde bundle original ->', backup_js)
    else:
        print('[OK] Sauvegarde bundle original déjà présente (conservée):', backup_js)
    if not file_exists_c(cont, backup_idx):
        write_c(cont, backup_idx, orig_index.encode('utf-8'))
        print('[OK] Sauvegarde index.html original ->', backup_idx)
    else:
        print('[OK] Sauvegarde index.html original déjà présente (conservée)')

    patched_js, new_name = build_patched_js(orig_js, fr_nested)
    custom_index = build_index_for_bundle(orig_index, new_name)

    # Nettoyage des anciens bundles FR listés dans l'ancien manifeste (sur volume et build live)
    manifest_path = '/files/openagent/custom/doctor-fr-manifest.json'
    if file_exists_c(cont, manifest_path):
        try:
            old = json.loads(read_c(cont, manifest_path).decode('utf-8'))
            old_name = old.get('patched_js_name')
            if old_name and old_name != new_name and re.match(r'^main\.f2[a-f0-9]+\.js$', old_name):
                sh(['docker', 'exec', cont, 'rm', '-f', '/files/openagent/custom/' + old_name, '/web/build/static/js/' + old_name], check=False)
        except Exception:
            pass

    # Écriture volume persistant + live immédiate (StaticFilter lit le disque à chaque requête -> pas de restart requis)
    write_c(cont, '/files/openagent/custom/' + new_name, patched_js)
    write_c(cont, '/web/build/static/js/' + new_name, patched_js)
    write_c(cont, '/files/openagent/custom/index.html', custom_index)
    write_c(cont, '/web/build/index.html', custom_index)

    apply_sh = f'''#!/bin/sh
# Réinstalle l'interface française de doctor au démarrage du conteneur (appelé par entrypoint Docker)
set -e
if [ -f /files/openagent/custom/index.html ]; then
  cp /files/openagent/custom/index.html /web/build/index.html
fi
if [ -f /files/openagent/custom/{new_name} ]; then
  cp /files/openagent/custom/{new_name} /web/build/static/js/{new_name}
  chmod 644 /web/build/static/js/{new_name}
fi
'''
    write_c(cont, '/files/openagent/custom/apply-doctor-fr.sh', apply_sh, mode='755')
    manifest = {'patched_js_name': new_name, 'original_js_name': orig_name, 'domain': DOMAIN}
    write_c(cont, manifest_path, json.dumps(manifest, indent=2))
    print(f'[OK] Bundle FR déployé: {new_name} (+ index.html pointant dessus en <script defer>)')

    # Vérifications HTTP immédiates (avant même le redémarrage de persistance)
    opener = urllib.request.build_opener()
    opener.addheaders = [('User-Agent', 'Mozilla/5.0')]
    html = opener.open(DOMAIN + '/', timeout=30).read().decode('utf-8')
    assert html.count('<script') == 1 and f'src="/static/js/{new_name}"' in html and 'code=guest-user' not in html
    js = opener.open(f'{DOMAIN}/static/js/{new_name}', timeout=60).read().decode('utf-8')
    assert 'Nouvelle conversation' in js and ',fr:JSON.parse(' in js and 'issuer:"https://auth.medicalcity.ai"' in js
    opts = json.loads(opener.open(DOMAIN + '/api/get-signin-options', timeout=20).read())['data']
    assert opts.get('casdoorAvailable') is True and opts.get('signinAvailable') is False
    print('[OK] HTTP : page d\'accueil référence le bundle FR (defer), dictionnaire FR servi, SSO Casdoor inchangé, aucun invité')


if __name__ == '__main__':
    main()
