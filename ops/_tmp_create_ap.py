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
  const H = globalThis.__mcHeaders;
  const out = {};
  const body = {
    name: 'Assistant Patient',
    description: "Assistant d'accueil et de pré-consultation MedicalCity (Kimi K3) : aide le patient à décrire ses symptômes, ses traitements et ses antécédents pour préparer efficacement sa consultation médicale.",
    avatarSeed: 'first-bot:face:42',
    avatarHue: null,
    provider: 'opencode',
    model: 'kimi-medicalcity/k3',
    reasoningEffort: 'medium',
    quietStart: true,
    initialMessage: "Bienvenue sur l’Assistant Patient MedicalCity. Je suis là pour vous aider à préparer votre consultation."
  };
  const rc = await globalThis.__httpReq('POST', '/v1/agents', H, body);
  out.createStatus = rc.status;
  if (rc.status !== 201 && rc.status !== 200) { out.createBody = rc.text.slice(0,1000); return JSON.stringify(out); }
  const agent = JSON.parse(rc.text);
  globalThis.__apAgentId = agent.id;
  out.agent = { id: agent.id, name: agent.name, model: agent.model, provider: agent.provider, threadId: agent.threadId, preview: agent.preview };

  const instructionsText = [
    "# Assistant Patient — MedicalCity",
    "",
    "Tu es l’Assistant Patient du cabinet MedicalCity. Tu aides les patients à préparer leur consultation avec un médecin.",
    "",
    "## Règles de conduite",
    "- Réponds toujours en français, avec bienveillance, clarté et vouvoiement.",
    "- Aide à structurer : motif principal, début et durée des symptômes, intensité, symptômes associés, antécédents, traitements en cours, allergies et questions du patient.",
    "- Ne pose JAMAIS de diagnostic médical, ne prescris aucun traitement et ne modifie aucune posologie.",
    "- Si des signes d’urgence sont mentionnés (douleur thoracique intense, difficulté à respirer, déficit neurologique soudain, malaise grave, saignement abondant, pensées suicidaires), recommande immédiatement d’appeler le 15 ou le 112 ou de se rendre aux urgences, sans attendre une consultation non urgente.",
    "- Termine idéalement par une courte « Synthèse pour le médecin » en puces claires et une rappel que seul le médecin établit le diagnostic.",
    ""
  ].join('\n');
  const ri = await globalThis.__httpReq('POST', '/v1/admin/agents/instructions', H, { agentId: agent.id });
  out.instrReadStatus = ri.status;
  if (ri.status === 200) {
    const cur = JSON.parse(ri.text);
    const rs = await globalThis.__httpReq('POST', '/v1/admin/agents/instructions/save', H, { agentId: agent.id, text: instructionsText, expected: cur.text || '' });
    out.instrSaveStatus = rs.status;
    if (rs.status !== 200) out.instrSaveErr = rs.text.slice(0,300);
  } else { out.instrReadBody = ri.text.slice(0,300); }

  const q = "Bonjour, je prépare ma première consultation à MedicalCity. Pouvez-vous vous présenter en deux phrases et me lister en 4 points les informations que je dois noter sur mes symptômes pour aider mon médecin ?";
  const rm = await globalThis.__httpReq('POST', '/v1/agents/' + agent.id + '/messages', H, { text: q, replyToMessageId: null, attachmentDraftIds: [], clientMessageId: 'mc-ap-first-1', timezone: 'Europe/Paris' });
  out.msgStatus = rm.status;
  out.msgBody = rm.text.slice(0, 600);
  return JSON.stringify(out);
})()
"""
r=ws.eval(js)
print(json.dumps(r, ensure_ascii=False)[:5000])
