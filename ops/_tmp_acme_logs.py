import http.client, json, socket, time
class U(http.client.HTTPConnection):
    def __init__(self):
        super().__init__('localhost', timeout=40)
    def connect(self):
        self.sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        self.sock.settimeout(40)
        self.sock.connect('/var/run/docker.sock')

c = U()
# Since 2026-12-01 (30 days of logs)
since = int(time.time()) - 30*86400
c.request('GET', f'/containers/coolify-proxy/logs?stdout=1&stderr=1&since={since}&timestamps=1')
r = c.getresponse()
raw = r.read()
c.close()
# Docker log stream has 8-byte header per frame (may be multiplexed or raw if tty)
frames = []
i = 0
if len(raw) > 0 and raw[0] in (0, 1, 2) and raw[1:4] == b'\x00\x00\x00':
    while i + 8 <= len(raw):
        sz = int.from_bytes(raw[i+4:i+8], 'big')
        frames.append(raw[i+8:i+8+sz])
        i += 8 + sz
else:
    frames = [raw]
text = b''.join(frames).decode('utf-8', 'replace')
lines = text.splitlines()
print('Total log lines over last 30d:', len(lines))

interesting = []
acme_errors = []
renew_mentions = []
for l in lines:
    ll = l.lower()
    if 'acme' in ll or 'letsencrypt' in ll:
        if 'error' in ll or 'failed' in ll or 'unable' in ll:
            acme_errors.append(l)
        if any(k in l for k in ('publish.medicalcity', 'hermes.medicalcity', 'dex.medicalcity')) or 'certificate obtained' in ll or 'renew' in ll:
            renew_mentions.append(l)

print('=== ACME-related ERROR/FAILED lines (last 30d):', len(acme_errors), '===')
for l in acme_errors[-25:]:
    print(l[:500])

print('=== Renewal / target domain ACME lines sample (last 40): ===')
for l in renew_mentions[-40:]:
    print(l[:500])

# Also count certificates obtained/renewed in last 7 days
w7 = time.strftime('%Y-%m-%d', time.gmtime(time.time() - 7*86400))
recent_ok = [l for l in renew_mentions if 'certificate obtained' in l.lower() and l[:10] >= w7]
print('Certificates obtained/renewed in last 7 days:', len(recent_ok))
for l in recent_ok[-10:]:
    print('  recent:', l[:350])
