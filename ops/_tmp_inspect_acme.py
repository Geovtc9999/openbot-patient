import base64
import http.client
import json
import os
import socket
from datetime import datetime, timezone


def _der_tlv(buf, pos):
    tag = buf[pos]
    l = buf[pos + 1]
    pos += 2
    if l & 0x80:
        n = l & 0x7f
        l = int.from_bytes(buf[pos:pos + n], 'big')
        pos += n
    return tag, pos, pos + l


def _der_children(buf, s, e):
    out, p = [], s
    while p < e:
        t, cs, ce = _der_tlv(buf, p)
        out.append((t, cs, ce))
        p = ce
    return out


def cert_dates(der):
    _, cs, ce = _der_tlv(der, 0)
    _, tcs, tce = _der_children(der, cs, ce)[0]
    for tag, s, e in _der_children(der, tcs, tce):
        if tag == 0x30:
            sub = _der_children(der, s, e)
            if len(sub) == 2 and sub[0][0] in (0x17, 0x18):
                vals = [datetime.strptime(der[ss:ee].decode(), '%y%m%d%H%M%SZ').replace(tzinfo=timezone.utc) for _, ss, ee in sub]
                return vals[0], vals[1]
    raise RuntimeError('no validity')


def pem_to_der(pem_str):
    body = ''.join(l.strip() for l in pem_str.splitlines() if l.strip() and not l.startswith('---'))
    return base64.b64decode(body)


targets = ['publish.medicalcity.ai', 'hermes.medicalcity.ai', 'dex.medicalcity.ai']

# 1) acme.json analysis
acme_path = '/proxy/acme.json'
st = os.stat(acme_path)
print(f'acme.json: size={st.st_size} mtime={datetime.fromtimestamp(st.st_mtime, timezone.utc).isoformat()} mode={oct(st.st_mode & 0o777)}')
data = json.load(open(acme_path, encoding='utf-8'))
print('Top-level resolver keys in acme.json:', list(data.keys()))
for rname, rdata in (data or {}).items():
    if not isinstance(rdata, dict):
        continue
    acc = (rdata.get('Account') or {})
    reg = acc.get('registration') or acc.get('Registration') or {}
    print(f'Resolver "{rname}":')
    print('  Account fields:', {k: acc.get(k) for k in acc if k not in ('key', 'registration')})
    print('  Registration status:', reg.get('status'), 'contact:', reg.get('contact'))
    certs = rdata.get('Certificates') or rdata.get('certificates') or []
    print('  Total certificates in this resolver store:', len(certs))
    for t in targets:
        found = []
        for c in certs:
            dom = c.get('domain') or c.get('Domain') or {}
            names = [dom.get('main')] + list(dom.get('sans') or [])
            if t in names:
                found.append(c)
        print(f'  [{t}] entries in acme.json: {len(found)}')
        for c in found:
            pem_b64 = c.get('certificate') or c.get('Certificate') or ''
            der = base64.b64decode(pem_b64)
            nb, na = cert_dates(der)
            now = datetime.now(timezone.utc)
            print('    domain entry:', c.get('domain'), 'notBefore=', nb.strftime('%Y-%m-%d %H:%M:%S'), 'notAfter=', na.strftime('%Y-%m-%d %H:%M:%S'), 'days_left=', int((na - now).total_seconds() // 86400))

# 2) Docker labels for target routers
class U(http.client.HTTPConnection):
    def __init__(self):
        super().__init__('localhost', timeout=20)
    def connect(self):
        self.sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        self.sock.connect('/var/run/docker.sock')

def dget(p):
    c = U()
    c.request('GET', p)
    r = c.getresponse()
    b = r.read()
    c.close()
    return json.loads(b)

conts = dget('/containers/json?all=0')
print('\nMatching router labels / file dynamic config:')
for item in conts:
    ins = dget(f"/containers/{item['Id']}/json")
    name = ins['Name'].lstrip('/')
    labels = ins['Config'].get('Labels') or {}
    joined = json.dumps(labels)
    if any(t in joined for t in targets):
        print(f'Container {name} (status={ins["State"]["Status"]}, health={(ins["State"].get("Health") or {}).get("Status")}):')
        for k, v in sorted(labels.items()):
            if 'traefik' in k.lower():
                print(f'  {k} = {v}')

# 3) Dynamic files in /proxy/dynamic
dyn_dir = '/proxy/dynamic'
if os.path.isdir(dyn_dir):
    print('\nFiles in /proxy/dynamic/:', sorted(os.listdir(dyn_dir)))
    for fn in sorted(os.listdir(dyn_dir)):
        p = os.path.join(dyn_dir, fn)
        if os.path.isfile(p):
            txt = open(p, encoding='utf-8', errors='ignore').read()
            hits = [t for t in targets if t in txt]
            if hits:
                print(f'  {fn} mentions: {hits}')
