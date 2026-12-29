import os
import http.client
import json
import urllib.parse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

API_KEY = os.environ.get("KIMI_API_KEY", "").strip()
UPSTREAM_HOST = "api.kimi.com"
UPSTREAM_PREFIX = "/coding"  # /v1/... -> https://api.kimi.com/coding/v1/...

class Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, fmt, *args):
        # Do not log request bodies or auth headers
        pass

    def _send_json(self, code, obj):
        body = json.dumps(obj).encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        if self.path == "/health":
            self._send_json(200, {"status": "ok"})
            return
        self._proxy("GET", None)

    def do_POST(self):
        length = int(self.headers.get("Content-Length") or 0)
        data = self.rfile.read(length) if length > 0 else None
        self._proxy("POST", data)

    def _proxy(self, method, body):
        if not self.path.startswith("/v1"):
            self._send_json(404, {"error": "not_found"})
            return
        conn = http.client.HTTPSConnection(UPSTREAM_HOST, 443, timeout=300)
        try:
            headers = {
                "Authorization": "Bearer " + API_KEY,
                "Accept": self.headers.get("Accept") or "application/json",
            }
            if body is not None:
                headers["Content-Type"] = self.headers.get("Content-Type") or "application/json"
            upstream_path = UPSTREAM_PREFIX + self.path
            conn.request(method, upstream_path, body=body, headers=headers)
            resp = conn.getresponse()
            # Stream chunked back to caller so SSE tokens arrive in real time
            self.send_response(resp.status)
            ctype = resp.getheader("Content-Type") or "application/json"
            self.send_header("Content-Type", ctype)
            self.send_header("Cache-Control", "no-cache")
            self.send_header("Transfer-Encoding", "chunked")
            self.end_headers()
            while True:
                chunk = resp.read(4096)
                if not chunk:
                    break
                self.wfile.write(f"{len(chunk):x}\r\n".encode("ascii") + chunk + b"\r\n")
                self.wfile.flush()
            self.wfile.write(b"0\r\n\r\n")
            self.wfile.flush()
            self.close_connection = True
        except Exception as e:
            if not self.wfile.closed:
                try:
                    self._send_json(502, {"error": {"message": "proxy upstream error: " + type(e).__name__, "type": "bad_gateway"}})
                except Exception:
                    pass
            self.close_connection = True
        finally:
            conn.close()

if __name__ == "__main__":
    ThreadingHTTPServer(("0.0.0.0", 8765), Handler).serve_forever()
