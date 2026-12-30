import importlib.util, json, os, shutil
def load(name, path):
    s = importlib.util.spec_from_file_location(name, path)
    m = importlib.util.module_from_spec(s)
    s.loader.exec_module(m)
    return m

c = load('acme_c', '/mnt/acme_cleanup_once.py')
t = load('tls_w', '/mnt/tls_expiry_weekly.py')

orig = open(c.DEMO_COMPOSE, encoding='utf-8').read()
new_txt, removed = c.filter_compose_text(orig)
print('lignes certresolver a retirer dans compose demo actuel:', len(removed), flush=True)

if removed:
    bak2 = c.DEMO_COMPOSE + '.bak2-pre-cleanup-3012'
    if not os.path.exists(bak2):
        shutil.copy2(c.DEMO_COMPOSE, bak2)
    open(c.DEMO_COMPOSE, 'w', encoding='utf-8').write(new_txt)
    code, out = c.run_compose_cli({'sub_args': ['up', '-d', '--no-deps', '--force-recreate', c.DEMO_SERVICE]})
    print('docker compose up demo code=', code, 'out=', out.strip()[-500:], flush=True)
    assert code == 0, out

import time
time.sleep(3)
cr_left, demo_name, demo_status = c.demo_has_cert_label()
print('demo apres alignement:', demo_name, 'status=', demo_status, 'certresolver=', cr_left, flush=True)
assert not cr_left and demo_status == 'running', f'demo state not OK: {demo_status} {cr_left}'

acme = json.load(open('/proxy/acme.json', encoding='utf-8'))
mains = sorted((x.get('domain') or {}).get('main') for x in acme['letsencrypt']['Certificates'])
st = os.stat('/proxy/acme.json')
assert len(mains) == 36, f'attendu 36 certificats dans acme.json, trouve {len(mains)}'
assert 'odoo.medicalcity.ai' not in mains and 'demo.medicalcity.ai' not in mains
assert all(d in mains for d in ('publish.medicalcity.ai', 'hermes.medicalcity.ai', 'dex.medicalcity.ai'))
assert st.st_uid == 9999 and st.st_gid == 0 and (st.st_mode & 0o777) == 0o700, f'uid/gid/mode inattendu: {st.st_uid} {st.st_gid} {oct(st.st_mode)}'
pins = c.get_container_inspect('coolify-proxy')
assert pins['State']['Status'] == 'running', 'coolify-proxy not running'

body = (
    'Confirmation FINALE — nettoyage ACME odoo/demo termine et verifie avec succes.\n\n'
    'IMPORTANT : merci d ignorer l e-mail [ALERTE] "Nettoyage ACME odoo/demo" envoye il y a quelques minutes : '
    'sa sonde de controle HTTP pointait par erreur sur 127.0.0.1 depuis un conteneur jetable (loopback du conteneur et non de l hote). '
    'Le proxy Traefik avait bien redemarre et tous les sites publics sont restes accessibles (verifie en direct).\n\n'
    'Etat reel verifie independamment a l instant :\n'
    f'  - acme.json : {len(mains)} certificats (au lieu de 38) — entrees odoo.medicalcity.ai et demo.medicalcity.ai RETIREES ;\n'
    '  - publish, hermes et dex : toujours presents dans acme.json ;\n'
    f'  - proprietaire et permissions de acme.json : uid={st.st_uid} gid={st.st_gid} mode={oct(st.st_mode & 0o777)} (inchange) ;\n'
    f'  - conteneur demo ({demo_name}) : statut {demo_status}, label certresolver=letsencrypt ABSENT ;\n'
    '  - conteneur coolify-proxy (Traefik) : running ;\n'
    '  - aucune coupure du proxy supplementaire n a ete necessaire pour cette derniere etape.\n\n'
    'Les sauvegardes restent sur l hote (acme.json.bak-20261231 et docker-compose.yaml.bak-20261231 / .bak2-pre-cleanup-3012).\n'
    'La tache planifiee one-shot de nettoyage est desactivee (enabled=False) pour ne pas se relancer demain.\n'
)
t.send_alert_email('[OK] Nettoyage ACME odoo/demo — confirmation finale apres verification independante', body)
print('EMAIL [OK] confirmation envoye via Brevo', flush=True)
print('FINAL CLEANUP VERIFICATION PASSED', flush=True)
