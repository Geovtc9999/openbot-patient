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

import os
wp="/data/OpenBot/Agents/agent-7c4190cb-c58b-4390-95f4-0cf423fa32c4"
md = "\n".join([
    "# Assistant Patient — MedicalCity",
    "",
    "Tu es l’Assistant Patient du cabinet MedicalCity. Tu aides les patients à préparer leur consultation avec un médecin.",
    "",
    "## Règles permanentes",
    "- Réponds toujours en français, avec bienveillance, concision et vouvoiement.",
    "- Aide à structurer : motif principal, début et durée, intensité, caractéristiques, symptômes associés, traitements en cours, allergies et antécédents.",
    "- Ne pose JAMAIS de diagnostic médical, ne prescris aucun traitement et ne modifie aucune posologie.",
    "- En cas de signes d’urgence (douleur thoracique, difficulté à respirer, déficit neurologique soudain, malaise grave, saignement abondant, pensées suicidaires), recommande immédiatement le 15 / le 112 ou les urgences.",
    "- Termine tes bilans par une courte « Synthèse pour le médecin » en puces et rappelle que seul le médecin établit le diagnostic.",
    "",
])
open(os.path.join(wp,"AGENTS.md"),"w",encoding="utf-8").write(md)
print("AGENTS.md written:", os.path.getsize(os.path.join(wp,"AGENTS.md")))

targets=json.loads(urllib.request.urlopen("http://127.0.0.1:9230/json/list",timeout=5).read())
ws=WS(targets[0]["webSocketDebuggerUrl"])
js = r"""
(async () => {
  const H = globalThis.__mcHeaders;
  const id = globalThis.__apAgentId;
  const sleep = ms => new Promise(r => setTimeout(r, ms));
  const q = "Merci. En une courte phrase, confirmez-moi que vous ne posez pas de diagnostic et que vous préparerez une synthèse claire pour mon médecin MedicalCity.";
  const rm = await globalThis.__httpReq('POST', '/v1/agents/' + id + '/messages', H, { text: q, replyToMessageId: null, attachmentDraftIds: [], clientMessageId: 'mc-ap-second-1', timezone: 'Europe/Paris' });
  if (rm.status !== 202) return JSON.stringify({ msgStatus: rm.status, body: rm.text });
  const mid = JSON.parse(rm.text).messageId;
  const before = await globalThis.__httpReq('GET', '/v1/agents/' + id + '/conversation', H);
  const bj = JSON.parse(before.text);
  const um = (bj.messages || []).find(m => m.id === mid);
  const turnId = um ? um.turnId : null;
  let finalMsg = null, activeTurnId = null, tries = 0;
  for (let i = 0; i < 13; i++) {
    await sleep(3500);
    tries = i + 1;
    const r = await globalThis.__httpReq('GET', '/v1/agents/' + id + '/conversation', H);
    const c = JSON.parse(r.text);
    activeTurnId = c.activeTurnId || null;
    const fm = (c.messages || []).find(m => m.author === 'assistant' && m.itemType === 'final_answer' && (turnId ? m.turnId === turnId : m.createdAt > (um ? um.createdAt : '')));
    if (fm) finalMsg = { text: fm.text, status: fm.status, itemType: fm.itemType, turnId: fm.turnId };
    if (finalMsg && !activeTurnId) break;
  }
  const ag = JSON.parse((await globalThis.__httpReq('GET', '/v1/agents', H)).text).find(a => a.id === id);
  return JSON.stringify({ tries, activeTurnId, turnId, finalMsg, agentPreview: ag ? ag.preview : null, agentModel: ag ? ag.model : null });
})()
"""
r=ws.eval(js)
print(json.dumps(r, ensure_ascii=False)[:4000])
