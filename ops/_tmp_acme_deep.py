import http.client, base64, json, socket, time
from datetime import datetime, timezone

class U(http.client.HTTPConnection):
    def __init__(self):
        super().__init__('localhost', timeout=30)
    def connect(self):
        self.sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        self.sock.settimeout(30)
        self.sock.connect('/var/run/docker.sock')

def dget(p, raw=False):
    c = U()
    c.request('GET', p)
    r = c.getresponse()
    b = r.read()
    c.close()
    return b if raw else json.loads(b)

# 1) Full recent renewal errors (sanitized, no truncation)
since = int(time.time()) - 3*86400
raw = dget(f'/containers/coolify-proxy/logs?stdout=1&stderr=1&since={since}&timestamps=1', raw=True)
frames, i = [], 0
while i + 8 <= len(raw):
    if raw[i] in (0,1,2) and raw[i+1:i+4] == b'\x00\x00\x00':
        sz = int.from_bytes(raw[i+4:i+8], 'big')
        frames.append(raw[i+8:i+8+sz]); i += 8 + sz
    else:
        break
text = b''.join(frames).decode('utf-8', 'replace') if frames else raw.decode('utf-8', 'replace')
err_lines = [l for l in text.splitlines() if 'Error renewing ACME' in l]
print('Recent Error renewing lines (last 3d):', len(err_lines))
for l in err_lines[-4:]:
    # Keep only error message structure, strip any long URLs to keep readable
    print('  ERR FULL:', l[:1200].replace('https://', 'h::'))

# Successful ACME messages (lego/traefik wording)
ok_lines = [l for l in text.splitlines() if ('certificate' in l.lower() or 'acme' in l.lower()) and 'ERR' not in l and 'error' not in l.lower()]
print('Non-error certificate/acme log lines last 3d:', len(ok_lines))
for l in ok_lines[-20:]:
    print('  OK-LOG:', l[:300])

# 2) Labels referencing odoo or demo
conts = dget('/containers/json?all=0')
for item in conts:
    ins = dget('/containers/' + item['Id'] + '/json')
    labels = ins['Config'].get('Labels') or {}
    j = json.dumps(labels)
    hits = [d for d in ('odoo.medicalcity.ai', 'demo.medicalcity.ai') if d in j]
    if hits:
        print('Labels hit for', hits, 'container', ins['Name'])
        for k, v in sorted(labels.items()):
            if 'rule' in k or 'certresolver' in k or 'tls' in k.lower():
                print('  ', k, '=', v[:180])

# 3) acme.json entries for demo / odoo and recent notBefore distribution
data = json.load(open('/proxy/acme.json', encoding='utf-8'))
certs = data['letsencrypt']['Certificates']

def pem_to_der(pem_str):
    body = ''.join(l.strip() for l in pem_str.splitlines() if l.strip() and not l.startswith('---'))
    return base64.b64decode(body)

def _der_tlv(buf, pos):
    tag = buf[pos]; l = buf[pos+1]; pos += 2
    if l & 0x80:
        n = l & 0x7f; l = int.from_bytes(buf[pos:pos+n], 'big'); pos += n
    return tag, pos, pos + l

def _der_children(buf, s, e):
    out, p = [], s
    while p < e:
        t, cs, ce = _der_tlv(buf, p)
        out.append((t, cs, ce)); p = ce
    return out

def notbefore(pem_b64):
    pem_text = base64.b64decode(pem_b64).decode('utf-8')
    block = pem_text.split('-----END CERTIFICATE-----')[0] + '-----END CERTIFICATE-----'
    der = pem_to_der(block)
    _, cs, ce = _der_tlv(der, 0)
    _, tcs, tce = _der_children(der, cs, ce)[0]
    for tag, s, e in _der_children(der, tcs, tce):
        if tag == 0x30:
            sub = _der_children(der, s, e)
            if len(sub) == 2 and sub[0][0] in (0x17, 0x18):
                return datetime.strptime(der[sub[0][1]:sub[0][2]].decode(), '%y%m%d%H%M%SZ').replace(tzinfo=timezone.utc)
    return None

print('Entries in acme.json for demo/odoo and notBefore dates:')
recent_nb = []
for c in certs:
    dom = c.get('domain') or {}
    main = dom.get('main')
    nb = notbefore(c['certificate'])
    recent_nb.append((nb, main))
    if main in ('demo.medicalcity.ai', 'odoo.medicalcity.ai') or (dom.get('sans') and ('demo.medicalcity.ai' in dom['sans'] or 'odoo.medicalcity.ai' in dom['sans'])):
        print('  SPECIAL:', dom, 'notBefore=', nb)
recent_nb.sort(reverse=True)
print('Most recently issued certificates in acme.json (top 12):')
for nb, m in recent_nb[:12]:
    print('  ', nb.isoformat() if nb else None, m)
