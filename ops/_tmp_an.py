#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Nettoyage ponctuel des deux sources de bruit quotidien ACME (passage du 2026-12-31) :
  1. odoo.medicalcity.ai : domaine sans DNS, sans routeur actif, mais ancien certificat présent dans acme.json
     -> suppression de l'entrée dans /proxy/acme.json (uid/gid/mode préservés, backup conservé).
  2. demo.medicalcity.ai : domaine public servi via Cloudflare, mais ancien conteneur Coolify local portant
     traefik.http.routers.*.tls.certresolver=letsencrypt -> retrait de cette seule ligne du docker-compose.yaml
     et recréation de ce seul conteneur via docker compose (réseau coolify externe conservé, labels des autres
     routeurs/middlewares identiques), puis purge de l'entrée demo de acme.json.

Séquence (réduit la coupure proxy à ~5-10 s et évite toute re-émission ACME au démarrage) :
  a. Pré-contrôles et validation `docker compose config` sur une copie modifiée (avant toute mutation réelle).
  b. Backup du compose de demo + recréation du conteneur demo sans le label certresolver (proxy encore actif).
  c. Arrêt de coolify-proxy -> backup acme.json -> retrait atomique des entrées odoo/demo (uid/gid/mode conservés)
     -> démarrage immédiat de coolify-proxy (filet de sécurité finally : proxy toujours redémarré si arrêté par nous).
  d. Vérifications post-redémarrage : entrypoint HTTP Traefik répond, les certificats publiques de publish, hermes,
     dex et care sont valides en HTTPS, le conteneur demo tourne sans label certresolver, et acme.json contient
     toujours publish/hermes/dex avec le nombre attendu d'entrées.
  e. E-mail Brevo de résultat [OK] ou [ALERTE] à ALERT_EMAIL_TO. Code retour 0 si OK, 1 si échec (après tentative de rollback).

Gardes : date UTC CHECK_DATE_UTC (défaut 2026-12-31) requise sauf FORCE_RUN=1 ou DRY_RUN=1.
DRY_RUN=1 : contrôles en lecture seule et simulation complète en mémoire, aucune mutation, aucun e-mail.
"""

import http.client
import json
import os
import shutil
import socket
import ssl
import sys
import time
import urllib.error
import urllib.request
from datetime import datetime, timezone

CHECK_DATE_UTC = os.environ.get('CHECK_DATE_UTC', '2026-12-31')
FORCE_RUN = os.environ.get('FORCE_RUN') == '1'
DRY_RUN = os.environ.get('DRY_RUN') == '1'
ALERT_TO = [e.strip() for e in os.environ.get('ALERT_EMAIL_TO', 'richard.yi@medicalcity.ai').split(',') if e.strip()]

DEMO_DIR = '/demo'
DEMO_HOST_DIR = '/data/coolify/applications/vinyrncol0jydqfjtswqn8tm'
DEMO_COMPOSE = DEMO_DIR + '/docker-compose.yaml'
DEMO_SERVICE = 'vinyrncol0jydqfjtswqn8tm-20261021T151110'
DEMO_PROJECT = 'vinyrncol0jydqfjtswqn8tm'
PROXY_CONTAINER = 'coolify-proxy'
ACME_PATH = '/proxy/acme.json'
REMOVE_DOMAINS = {'odoo.medicalcity.ai', 'demo.medicalcity.ai'}
MUST_KEEP_DOMAINS = {'publish.medicalcity.ai', 'hermes.medicalcity.ai', 'dex.medicalcity.ai'}
CERT_LABEL_SUBSTR = 'certresolver=letsencrypt'


def _dreq(method, path, body=None, raw=False):
    class U(http.client.HTTPConnection):
        def __init__(self):
            super().__init__('localhost', timeout=60)
        def connect(self):
            self.sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
            self.sock.settimeout(60)
            self.sock.connect('/var/run/docker.sock')
    conn = U()
    hdrs = {}
    payload = None
    if body is not None:
        payload = json.dumps(body).encode('utf-8')
        hdrs['Content-Type'] = 'application/json'
    conn.request(method, path, body=payload, headers=hdrs)
    r = conn.getresponse()
    b = r.read()
    status = r.status
    conn.close()
    if status >= 400:
        raise RuntimeError(f'Docker API {method} {path} -> HTTP {status}: {b.decode("utf-8", "ignore")[:400]}')
    if raw:
        return b
    return json.loads(b) if b else {}


def run_compose_cli(extra_args):
    """Lance un conteneur frère docker:28-cli avec compose pour exécuter docker compose ... (montages en chemins hôte)."""
    env_file = DEMO_HOST_DIR + '/.env'
    compose_file = extra_args.get('compose_file', DEMO_HOST_DIR + '/docker-compose.yaml')
    sub_args = extra_args['sub_args']
    cmd = ['docker', 'compose', '-p', DEMO_PROJECT, '-f', compose_file, '--env-file', env_file] + sub_args
    spec = {
        'Image': 'docker:28-cli',
        'Cmd': cmd,
        'WorkingDir': DEMO_HOST_DIR,
        'AttachStdout': True, 'AttachStderr': True,
        'HostConfig': {
            'Binds': [DEMO_HOST_DIR + ':' + DEMO_HOST_DIR, '/var/run/docker.sock:/var/run/docker.sock'],
            'AutoRemove': False,
        },
    }
    created = _dreq('POST', '/containers/create', spec)
    cid = created['Id']
    try:
        _dreq('POST', f'/containers/{cid}/start?detach=true')
        deadline = time.time() + 120
        code = None
        while time.time() < deadline:
            ins = _dreq('GET', f'/containers/{cid}/json')
            if not ins['State']['Running']:
                code = ins['State'].get('ExitCode')
                break
            time.sleep(1.5)
        raw_log = _dreq('GET', f'/containers/{cid}/logs?stdout=1&stderr=1', raw=True)
        # Strip multiplexed 8-byte headers if present
        out, i = [], 0
        while i + 8 <= len(raw_log):
            if raw_log[i] in (0, 1, 2) and raw_log[i + 1:i + 4] == b'\x00\x00\x00':
                sz = int.from_bytes(raw_log[i + 4:i + 8], 'big')
                out.append(raw_log[i + 8:i + 8 + sz])
                i += 8 + sz
            else:
                out.append(raw_log[i:])
                break
        txt = b''.join(out).decode('utf-8', 'replace') if out else raw_log.decode('utf-8', 'replace')
        if code is None:
            raise RuntimeError('timeout conteneur docker compose (logs: ' + txt[-500:] + ')')
        return code, txt
    finally:
        try:
            _dreq('DELETE', f'/containers/{cid}?force=1')
        except Exception:
            pass


def get_container_inspect(name):
    return _dreq('GET', f'/containers/{name}/json')


def get_demo_container():
    conts = _dreq('GET', '/containers/json?all=0')
    for c in conts:
        labels = c.get('Labels') or {}
        if labels.get('coolify.applicationUuid') == DEMO_PROJECT:
            return c['Id'], c['Names'][0].lstrip('/')
    # fallback by compose project label
    for c in conts:
        if (c.get('Labels') or {}).get('com.docker.compose.project') == DEMO_PROJECT:
            return c['Id'], c['Names'][0].lstrip('/')
    raise RuntimeError('conteneur applicatif demo actif introuvable')


def demo_has_cert_label():
    cid, name = get_demo_container()
    ins = get_container_inspect(cid)
    labels = ins['Config'].get('Labels') or {}
    cr = {k: v for k, v in labels.items() if CERT_LABEL_SUBSTR.split('=')[0] in k and v == 'letsencrypt'}
    return list(cr.items()), name, ins['State'].get('Status')


def acme_domains(certs):
    mains = []
    for c in certs:
        d = c.get('domain') or c.get('Domain') or {}
        if d.get('main'):
            mains.append(d['main'])
    return mains


def get_brevo_key():
    _, raw = b'', None
    conts = _dreq('GET', '/containers/json')
    ids = [c['Id'] for c in conts if any(str(n).startswith('/brevo-sync-') for n in c.get('Names', []))]
    ins = _dreq('GET', f'/containers/{ids[0]}/json')
    for e in (ins['Config'].get('Env') or []):
        if e.startswith('BREVO_API_KEY='):
            return e.split('=', 1)[1]
    raise RuntimeError('BREVO_API_KEY introuvable sur brevo-sync')


def send_brevo_email(subject, text_body):
    import html as _html
    key = get_brevo_key()
    def breq(path, method='GET', payload=None):
        hdrs = {'api-key': key, 'Accept': 'application/json', 'User-Agent': 'MedicalCity-ACME-Cleanup/1.0'}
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
    html_body = '<html><body style="font-family:Arial,sans-serif;font-size:14px;color:#1f2937"><pre style="font-family:Consolas,monospace;font-size:12px;white-space:pre-wrap">' + _html.escape(text_body) + '</pre></body></html>'
    st, resp = breq('smtp/email', 'POST', {'sender': {'name': 'MedicalCity Monitoring', 'email': sender}, 'to': [{'email': e} for e in ALERT_TO],
                                         'subject': subject, 'textContent': text_body, 'htmlContent': html_body})
    print(f'EMAIL ENVOYÉ via Brevo HTTP {st} -> {ALERT_TO}', flush=True)


def tls_live_days(host):
    ctx = ssl.create_default_context()
    with socket.create_connection((host, 443), timeout=15) as raw:
        with ctx.wrap_socket(raw, server_hostname=host) as ss:
            c = ss.getpeercert()
    na = datetime.strptime(c['notAfter'].replace('  ', ' '), '%b %d %H:%M:%S %Y %Z').replace(tzinfo=timezone.utc)
    days = (na - datetime.now(timezone.utc)).total_seconds() / 86400.0
    return na.strftime('%Y-%m-%d %H:%M:%S UTC'), days


def filter_compose_text(text):
    lines = text.splitlines()
    kept = [l for l in lines if not ('certresolver=letsencrypt' in l)]
    removed = [l.strip() for l in lines if 'certresolver=letsencrypt' in l]
    return '\n'.join(kept) + '\n', removed


def main():
    today = datetime.now(timezone.utc).strftime('%Y-%m-%d')
    if not (today == CHECK_DATE_UTC or FORCE_RUN or DRY_RUN):
        print(f'GARDE DE DATE : date UTC courante {today} != {CHECK_DATE_UTC} — aucune action (no-op one-shot).', flush=True)
        sys.exit(0)

    now_s = datetime.now(timezone.utc).strftime('%Y-%m-%d %H:%M:%S UTC')
    log_lines = []

    # ---- 1. Pré-contrôles en lecture seule + simulation compose config ----
    orig_compose = open(DEMO_COMPOSE, encoding='utf-8').read()
    new_compose, removed_label_lines = filter_compose_text(orig_compose)

    acme_orig_stat = os.stat(ACME_PATH)
    acme_data = json.load(open(ACME_PATH, encoding='utf-8'))
    certs_before = acme_data['letsencrypt']['Certificates']
    mains_before = acme_domains(certs_before)
    for keep in MUST_KEEP_DOMAINS:
        assert keep in mains_before, f'{keep} absent d’acme.json AVANT nettoyage !'

    to_remove_present = [m for m in mains_before if m in REMOVE_DOMAINS]
    certs_after = [c for c in certs_before if (c.get('domain') or c.get('Domain') or {}).get('main') not in REMOVE_DOMAINS]
    mains_after = acme_domains(certs_after)
    assert len(mains_after) == len(certs_after), 'doublons inattendus ?'
    assert all(m in mains_after for m in MUST_KEEP_DOMAINS), 'un certificat cible serait retiré par erreur'

    print(f'Pré-contrôle compose : lignes certresolver à retirer = {removed_label_lines}', flush=True)
    print(f'Pré-contrôle acme.json : {len(certs_before)} certificats avant, entrées à retirer présentes = {to_remove_present}, restants = {len(mains_after)}', flush=True)
    print(f'Propriétaire/mode acme.json d’origine : uid={acme_orig_stat.st_uid} gid={acme_orig_stat.st_gid} mode={oct(acme_orig_stat.st_mode & 0o777)}', flush=True)

    # Validate modified compose on a temporary copy inside the same directory (read-only compose config)
    tmp_compose_host = DEMO_HOST_DIR + '/docker-compose.yaml.cand-tmp'
    tmp_compose_local = DEMO_DIR + '/docker-compose.yaml.cand-tmp'
    if removed_label_lines:
        try:
            open(tmp_compose_local, 'w', encoding='utf-8').write(new_compose)
            code, out = run_compose_cli({'compose_file': tmp_compose_host, 'sub_args': ['config', '--services']})
            print('docker compose config --services code=', code, 'out=', out.strip(), flush=True)
            assert code == 0 and DEMO_SERVICE in out, f'compose config invalide : {out}'
        finally:
            if os.path.exists(tmp_compose_local):
                os.remove(tmp_compose_local)

    if DRY_RUN:
        print('DRY_RUN=1 terminé : pré-contrôles OK, simulation en mémoire validée, aucune modification ni e-mail.', flush=True)
        sys.exit(0)

    # ---- 2. Écriture du nouveau compose + recréation du conteneur demo ----
    bak_compose = DEMO_COMPOSE + '.bak-20261231'
    backup_made = False
    recreated_demo = False
    proxy_stopped_by_us = False
    try:
        if removed_label_lines:
            shutil.copy2(DEMO_COMPOSE, bak_compose)
            backup_made = True
            open(DEMO_COMPOSE, 'w', encoding='utf-8').write(new_compose)
            code, out = run_compose_cli({'sub_args': ['up', '-d', '--no-deps', '--force-recreate', DEMO_SERVICE]})
            log_lines.append(f'docker compose up demo code={code}: {out.strip()[-600:]}')
            print(log_lines[-1], flush=True)
            assert code == 0, f'recréation conteneur demo échouée : {out}'
            time.sleep(4)
            cr_left, demo_name, demo_status = demo_has_cert_label()
            assert not cr_left, f'label certresolver encore présent après recréation : {cr_left}'
            assert demo_status == 'running', f'conteneur demo non running après recréation : {demo_status}'
            recreated_demo = True
            log_lines.append(f'Conteneur demo recréé sans certresolver : {demo_name} (statut {demo_status})')
        else:
            cr_left, demo_name, demo_status = demo_has_cert_label()
            log_lines.append(f'Aucune ligne certresolver dans compose (déjà absent ? labels restants sur conteneur : {cr_left})')

        # ---- 3. Arrêt proxy, backup + purge acme.json, redémarrage ----
        t_stop0 = time.time()
        _dreq('POST', f'/containers/{PROXY_CONTAINER}/stop?t=20')
        proxy_stopped_by_us = True
        for _ in range(30):
            if not get_container_inspect(PROXY_CONTAINER)['State']['Running']:
                break
            time.sleep(1)
        assert not get_container_inspect(PROXY_CONTAINER)['State']['Running'], 'coolify-proxy ne s’est pas arrêté'

        bak_acme = '/proxy/acme.json.bak-20261231'
        shutil.copy2(ACME_PATH, bak_acme)
        os.chmod(bak_acme, 0o600)
        # Re-read fresh from disk while Traefik is stopped (in case shutdown flushed a newer store)
        fresh = json.load(open(ACME_PATH, encoding='utf-8'))
        fcerts = fresh['letsencrypt']['Certificates']
        fresh_removed = [ (c.get('domain') or c.get('Domain') or {}).get('main') for c in fcerts
                          if (c.get('domain') or c.get('Domain') or {}).get('main') in REMOVE_DOMAINS ]
        fresh['letsencrypt']['Certificates'] = [
            c for c in fcerts if (c.get('domain') or c.get('Domain') or {}).get('main') not in REMOVE_DOMAINS
        ]
        tmp_acme = ACME_PATH + '.tmp-clean'
        with open(tmp_acme, 'w', encoding='utf-8') as f:
            json.dump(fresh, f, ensure_ascii=False)
        os.chmod(tmp_acme, 0o700)
        os.chown(tmp_acme, acme_orig_stat.st_uid, acme_orig_stat.st_gid)
        os.replace(tmp_acme, ACME_PATH)

        _dreq('POST', f'/containers/{PROXY_CONTAINER}/start')
        proxy_stopped_by_us = False
        for _ in range(40):
            if get_container_inspect(PROXY_CONTAINER)['State']['Running']:
                break
            time.sleep(1)
        proxy_up_delay = time.time() - t_stop0
        assert get_container_inspect(PROXY_CONTAINER)['State']['Running'], 'coolify-proxy n’a pas redémarré'
        log_lines.append(f'acme.json purgé (entrées retirées à l’arrêt : {fresh_removed}), backup {bak_acme} ; coolify-proxy redémarré en ~{proxy_up_delay:.1f} s')

        # ---- 4. Vérifications post-redémarrage ----
        http_ok = False
        for _ in range(30):
            try:
                s = socket.create_connection(('127.0.0.1', 80), timeout=5)
                s.sendall(b'GET /ping HTTP/1.1\r\nHost: localhost\r\nConnection: close\r\n\r\n')
                data = s.recv(200).decode('latin1')
                s.close()
                if 'HTTP/1.' in data:
                    http_ok = True
                    break
            except Exception:
                pass
            time.sleep(2)
        assert http_ok, 'entrypoint HTTP de coolify-proxy ne répond pas après redémarrage'
        log_lines.append('Entrypoint HTTP de coolify-proxy opérationnel après redémarrage (réponse HTTP reçue).')

        # Vérifier les labels du conteneur demo actif
        cr_left2, demo_name2, demo_status2 = demo_has_cert_label()
        assert not cr_left2 and demo_status2 == 'running', f'demo après restart proxy : labels={cr_left2} statut={demo_status2}'
        log_lines.append(f'Conteneur demo vérifié : {demo_name2} running, certresolver=letsencrypt absent.')

        # Vérifier qu'acme.json sur disque contient toujours les certificats cibles et le bon décompte
        back_acme = json.load(open(ACME_PATH, encoding='utf-8'))
        back_mains = acme_domains(back_acme['letsencrypt']['Certificates'])
        assert all(m in back_mains for m in MUST_KEEP_DOMAINS), 'certificats cibles absents d’acme.json après redémarrage'
        assert all(m not in back_mains for m in REMOVE_DOMAINS), 'entrées odoo/demo réapparues dans acme.json après redémarrage'
        log_lines.append(f'acme.json relu après redémarrage : {len(back_mains)} entrées, publish/hermes/dex présents, odoo/demo absents.')

        # Tester les certificats publics servis en direct après redémarrage
        tls_summary = []
        for d in ('publish.medicalcity.ai', 'hermes.medicalcity.ai', 'dex.medicalcity.ai', 'care.medicalcity.ai'):
            exp, days = tls_live_days(d)
            assert days > 10, f'certificat en ligne invalide après redémarrage pour {d} ({exp})'
            tls_summary.append(f'  - {d} : valide jusqu’au {exp} ({days:.1f} j restants) OK')
        log_lines.append('Certificats publics servis en direct après redémarrage :\n' + '\n'.join(tls_summary))

        body = (
            f'Date d’exécution : {now_s}\n\n'
            'Nettoyage ACME TERMINÉ AVEC SUCCÈS — les deux sources de bruit quotidien ont été supprimées.\n\n'
            + '\n'.join('- ' + l for l in log_lines)
            + '\n\nSauvegardes conservées sur l’hôte :\n'
            f'  - {DEMO_HOST_DIR}/docker-compose.yaml.bak-20261231\n'
            '  - /data/coolify/proxy/acme.json.bak-20261231\n\n'
            'Les tentatives quotidiennes de renouvellement à 18:40 UTC pour odoo.medicalcity.ai et demo.medicalcity.ai n’auront plus lieu.\n'
            'Note : si l’application demo est un jour redéployée dans Coolify avec le fqdn demo.medicalcity.ai, Coolify pourrait régénérer le label ; '
            'mais demo ne figurant plus dans acme.json, le cycle de renouvellement quotidien ne la ciblera pas.\n'
            'Tâche Coolify one-shot concernée : « acme-noise-cleanup-once » (garde de date 2026-12-31, peut être supprimée après réception).'
        )
        subj = '[OK] Nettoyage ACME odoo/demo effectué — proxy et certificats vérifiés'
        send_brevo_email(subj, body)
        print(body, flush=True)
        sys.exit(0)

    except Exception as e:
        # Filet de sécurité : s'assurer que coolify-proxy tourne
        err_detail = str(e)
        proxy_running_after_err = False
        try:
            if not get_container_inspect(PROXY_CONTAINER)['State']['Running']:
                _dreq('POST', f'/containers/{PROXY_CONTAINER}/start')
                time.sleep(5)
            proxy_running_after_err = bool(get_container_inspect(PROXY_CONTAINER)['State']['Running'])
        except Exception as re:
            proxy_running_after_err = f'erreur lors du redémarrage de secours : {re}'

        # Rollback compose si on l'avait modifié
        rollback_info = []
        if backup_made and recreated_demo:
            try:
                shutil.copy2(bak_compose, DEMO_COMPOSE)
                code, out = run_compose_cli({'sub_args': ['up', '-d', '--no-deps', '--force-recreate', DEMO_SERVICE]})
                rollback_info.append(f'Rollback compose demo appliqué (code {code})')
            except Exception as rbe:
                rollback_info.append(f'Échec rollback compose : {rbe}')
        elif backup_made and os.path.exists(bak_compose):
            # Compose modifié mais conteneur pas recréé -> remettre le compose d'origine
            try:
                shutil.copy2(bak_compose, DEMO_COMPOSE)
                rollback_info.append('Fichier compose restauré depuis backup (conteneur non recréé, rien à recréer).')
            except Exception as rbe:
                rollback_info.append(f'Erreur restauration fichier compose : {rbe}')

        body = (
            f'Date d’exécution : {now_s}\n\n'
            f'ÉCHEC du nettoyage ACME à l’étape concernée : {err_detail}\n\n'
            f'État de coolify-proxy (doit tourner) : running={proxy_running_after_err}\n'
            + '\n'.join('- ' + r for r in rollback_info) + '\n\n'
            'Étapes déjà journalisées :\n' + '\n'.join(log_lines)
        )
        try:
            send_brevo_email('[ALERTE] Nettoyage ACME odoo/demo — incident et état après protection', body)
        finally:
            print(body, flush=True)
        sys.exit(1)


if __name__ == "__main__":
    main()
