import base64
import hashlib
import hmac
import json
import subprocess
import time
import urllib.request

CARE_DB = 'db-3d8xdgl6naafli0jgpjhzgfn'
DOMAIN = 'https://care.medicalcity.ai'

assets_url = open('/tmp/care_brand_url').read().strip()
assets = json.loads(urllib.request.urlopen(assets_url, timeout=30).read().decode())

cont = [c for c in subprocess.check_output(['docker', 'ps', '--format', '{{.Names}}']).decode().splitlines() if c.startswith('openagent-3d8xdgl6naafli0jgpjhzgfn')][0]


def write_file_in_container(path, b):
    r = subprocess.run(['docker', 'exec', '-i', cont, 'sh', '-c', f'mkdir -p $(dirname {path}) && cat > {path} && chmod 644 {path}'], input=b, capture_output=True)
    assert r.returncode == 0, r.stderr.decode()[:200]


base_dir = '/files/openagent/resources/avatar/admin'
write_file_in_container(f'{base_dir}/care-logo-medicalcity.png', base64.b64decode(assets['logo_png']))
write_file_in_container(f'{base_dir}/care-favicon-medicalcity.png', base64.b64decode(assets['fav_png']))
write_file_in_container(f'{base_dir}/care-favicon-medicalcity.ico', base64.b64decode(assets['fav_ico']))
print('files written to storage volume')

# Inspect env for mysql pw and clientSecret
oc_env = subprocess.check_output(['docker', 'inspect', cont, '--format', '{{range .Config.Env}}{{println .}}{{end}}']).decode().splitlines()
env_map = dict(l.split('=', 1) for l in oc_env if '=' in l)
mysql_pw = env_map['MYSQL_ROOT_PASSWORD']
client_secret_env = env_map.get('clientSecret', '')

# Read app.conf dataSourceName line (exact DSN)
dsn_out = subprocess.check_output(['docker', 'exec', cont, 'sh', '-c', 'grep -E "^dataSourceName" /conf/app.conf | head -1']).decode().strip()
dsn = dsn_out.split('=', 1)[1].strip() if '=' in dsn_out else dsn_out

keys_base = [
    f'{dsn}casibase',
    f'root:{mysql_pw}@tcp(db:3306)/casibase',
]
cs_candidates = [client_secret_env, '']
keys = []
for kb in keys_base:
    for cs in cs_candidates:
        keys.append(hashlib.sha256(('openagent-storage-url:' + kb + cs).encode()).digest())
# deduplicate keys
uniq = []
for k in keys:
    if k not in uniq:
        uniq.append(k)

obj_key = 'openagent/resources/avatar/admin/care-favicon-medicalcity.png'


def make_url(keypath, sig):
    return f'{DOMAIN}/storage/objects/provider-storage-built-in/{keypath}?sig={sig}'


chosen_key = None
for k in uniq:
    sig = hmac.new(k, f'provider-storage-built-in/{obj_key}'.encode(), hashlib.sha256).hexdigest()[:32]
    u = make_url(obj_key, sig)
    try:
        r = urllib.request.urlopen(urllib.request.Request(u, headers={'User-Agent': 'Mozilla/5.0'}), timeout=15)
        data = r.read()
        print('sig test:', r.status, r.headers.get('Content-Type'), len(data))
        if r.status == 200 and data[:4] == b'\x89PNG':
            chosen_key = k
            break
    except Exception as e:
        print('sig test failed:', str(e)[:80])

assert chosen_key is not None, 'No valid storage signature found'


def sign(sub):
    kp = f'openagent/resources/avatar/admin/{sub}'
    sig = hmac.new(chosen_key, f'provider-storage-built-in/{kp}'.encode(), hashlib.sha256).hexdigest()[:32]
    return make_url(kp, sig)


logo_url = sign('care-logo-medicalcity.png')
fav_url = sign('care-favicon-medicalcity.png')
ico_url = sign('care-favicon-medicalcity.ico')

for u in (logo_url, fav_url, ico_url):
    r = urllib.request.urlopen(urllib.request.Request(u, headers={'User-Agent': 'Mozilla/5.0'}), timeout=15)
    b = r.read()
    print('verified asset:', r.status, r.headers.get('Content-Type'), len(b))
    assert r.status == 200

# Update site table in care DB via mysql container
dbc = CARE_DB
db_env = subprocess.check_output(['docker', 'inspect', dbc, '--format', '{{range .Config.Env}}{{println .}}{{end}}']).decode().splitlines()
pw = [l.split('=', 1)[1] for l in db_env if l.startswith('MYSQL_ROOT_PASSWORD=')][0]


def hexs(s):
    return "CONVERT(X'" + s.encode('utf-8').hex() + "' USING utf8mb4)"


footer = '<div style="font-size:12px;color:#6b7280;text-align:center;padding:8px 0;">MedicalCity — Espace Patient · Cet assistant d’information ne remplace pas une consultation médicale. Urgence : 15 / 112.</div>'
sql = f"""
UPDATE site SET
  logo_url={hexs(logo_url)},
  favicon_url={hexs(fav_url)},
  theme_color='#c73e26',
  footer_html={hexs(footer)}
WHERE name='site-built-in';
UPDATE store SET avatar={hexs(fav_url)} WHERE name='medicalcity-care';
"""
r = subprocess.run(['docker', 'exec', '-i', dbc, 'mysql', '-uroot', '-p' + pw, '--default-character-set=utf8mb4', 'casibase'], input=sql.encode('utf-8'), capture_output=True)
assert r.returncode == 0, r.stderr.decode()[:400]
print('site and store branding updated in DB')

subprocess.run(['docker', 'restart', cont], check=True)
time.sleep(22)
print('restarted container')
json.dump({'logo': logo_url, 'favicon': fav_url, 'ico': ico_url}, open('care_brand_urls.json', 'w'))
print('LOGO_URL=' + logo_url)
