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
  const { app, BrowserWindow } = await import('electron');
  const path = await import('node:path');
  const out = { appPath: app.getAppPath(), existing: BrowserWindow.getAllWindows().map(w => ({id:w.id, url:w.webContents.getURL()})) };
  if (!globalThis.__mcwin || globalThis.__mcwin.isDestroyed()) {
    const w = new BrowserWindow({
      show: false, width: 1280, height: 800,
      webPreferences: {
        preload: path.join(app.getAppPath(), 'out/preload/index.cjs'),
        contextIsolation: true, devTools: true, sandbox: true, nodeIntegration: false, backgroundThrottling: false
      }
    });
    globalThis.__mcwin = w;
    w.webContents.on('console-message', (e, level, msg) => { if(level>=2) console.error('MCWIN-CONSOLE', msg); });
    try {
      await w.loadURL('openbot-app://app/index.html');
    } catch (e) { out.loadErr = String(e); }
  }
  const w = globalThis.__mcwin;
  out.url = w.webContents.getURL();
  try {
    out.bridge = await w.webContents.executeJavaScript(`JSON.stringify({ has: typeof window.openbot, topKeys: typeof window.openbot==='object' && window.openbot ? Object.keys(window.openbot).slice(0,60) : null, agentKeys: typeof window.openbot==='object' && window.openbot && window.openbot.agent ? Object.keys(window.openbot.agent).filter(k=>/agent|message|conversation|model|server/i.test(k)).slice(0,80) : null })`);
  } catch (e) { out.bridgeErr = String(e); }
  return JSON.stringify(out);
})()
"""
r=ws.eval(js)
print(json.dumps(r, ensure_ascii=False)[:4000])
