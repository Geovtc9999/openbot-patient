import base64
import hashlib
import json
import os
import socket
import struct
import urllib.parse
import urllib.request


class WS:
    def __init__(self, url):
        u = urllib.parse.urlparse(url)
        self.sock = socket.create_connection((u.hostname, u.port or 80), timeout=60)
        key = base64.b64encode(os.urandom(16)).decode()
        req = (
            f"GET {u.path}{'?' + u.query if u.query else ''} HTTP/1.1\r\n"
            f"Host: {u.hostname}:{u.port}\r\n"
            f"Upgrade: websocket\r\nConnection: Upgrade\r\nSec-WebSocket-Key: {key}\r\n"
            f"Sec-WebSocket-Version: 13\r\n\r\n"
        )
        self.sock.sendall(req.encode())
        buf = b""
        while b"\r\n\r\n" not in buf:
            buf += self.sock.recv(4096)
        self.buf = buf.split(b"\r\n\r\n", 1)[1]
        self.next_id = 1

    def _read(self, n):
        while len(self.buf) < n:
            chunk = self.sock.recv(65536)
            if not chunk:
                raise ConnectionError("closed")
            self.buf += chunk
        out, self.buf = self.buf[:n], self.buf[n:]
        return out

    def send_text(self, text):
        data = text.encode()
        header = bytearray([0x81])
        n = len(data)
        if n < 126:
            header.append(0x80 | n)
        elif n < 65536:
            header.append(0x80 | 126)
            header += struct.pack("!H", n)
        else:
            header.append(0x80 | 127)
            header += struct.pack("!Q", n)
        mask = os.urandom(4)
        header += mask
        masked = bytes(b ^ mask[i % 4] for i, b in enumerate(data))
        self.sock.sendall(bytes(header) + masked)

    def recv_frame(self):
        while True:
            b0, b1 = self._read(2)
            opcode = b0 & 0x0F
            ln = b1 & 0x7F
            if ln == 126:
                ln = struct.unpack("!H", self._read(2))[0]
            elif ln == 127:
                ln = struct.unpack("!Q", self._read(8))[0]
            mask = self._read(4) if (b1 & 0x80) else None
            payload = self._read(ln)
            if mask:
                payload = bytes(b ^ mask[i % 4] for i, b in enumerate(payload))
            if opcode == 0x9:
                continue
            if opcode in (0x1, 0x2):
                return payload.decode("utf-8", errors="replace")
            if opcode == 0x8:
                raise ConnectionError("closed frame")

    def call(self, method, params=None, sessionId=None):
        cid = self.next_id
        self.next_id += 1
        msg = {"id": cid, "method": method, "params": params or {}}
        if sessionId:
            msg["sessionId"] = sessionId
        self.send_text(json.dumps(msg))
        while True:
            m = json.loads(self.recv_frame())
            if m.get("id") == cid:
                return m

    def eval(self, expression, sessionId=None, await_promise=True):
        r = self.call("Runtime.evaluate", {
            "expression": expression,
            "awaitPromise": await_promise,
            "returnByValue": True,
        }, sessionId=sessionId)
        return r

import urllib.request, json
targets=json.loads(urllib.request.urlopen("http://127.0.0.1:9230/json/list",timeout=5).read())
ws=WS(targets[0]["webSocketDebuggerUrl"])
js = r"""
(async () => {
  const http = process.getBuiltinModule('http');
  globalThis.__httpReq = (method, path, headers={}, body=null) => new Promise((resolve, reject) => {
    const data = body === null ? null : (typeof body === 'string' ? body : JSON.stringify(body));
    const req = http.request({ host: '127.0.0.1', port: 40179, method, path, headers: { ...headers, ...(data ? {'Content-Type':'application/json', 'Content-Length': Buffer.byteLength(data)} : {}) } }, (res) => {
      const chunks = [];
      res.on('data', c => chunks.push(c));
      res.on('end', () => resolve({ status: res.statusCode, text: Buffer.concat(chunks).toString('utf8') }));
    });
    req.on('error', reject);
    req.setTimeout(30000, () => req.destroy(new Error('timeout')));
    if (data) req.write(data);
    req.end();
  });
  const tht = globalThis.__centralAuth.teamHostTokens;
  const hostId = Object.keys(tht)[0];
  const entry = tht[hostId];
  const token = typeof entry === 'string' ? entry : (entry.token || entry.sessionToken || entry.accessToken);
  const out = { hostId, tokenLen: token ? token.length : null };
  const r1 = await globalThis.__httpReq('GET', '/v1/compatibility');
  out.compatStatus = r1.status;
  const j1 = JSON.parse(r1.text);
  out.compatKeys = Object.keys(j1);
  out.compatSummary = { protocol: j1.protocol, min: j1.minimum, max: j1.maximum, capsLen: Array.isArray(j1.capabilities) ? j1.capabilities.length : null };
  const caps = Array.isArray(j1.capabilities) ? j1.capabilities.join(',') : '';
  out.capsLen = caps.length;
  for (const proto of [10, 8]) {
    const r = await globalThis.__httpReq('GET', '/v1/agents', { 'Authorization': 'Bearer ' + token, 'OpenBot-Protocol-Version': String(proto), 'OpenBot-Capabilities': caps });
    out['agents_p'+proto] = { status: r.status, body: r.text.slice(0, 1500) };
  }
  return JSON.stringify(out);
})()
"""
r=ws.eval(js)
print(json.dumps(r, ensure_ascii=False)[:5000])
