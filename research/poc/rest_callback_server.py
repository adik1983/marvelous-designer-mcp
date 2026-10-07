"""Local counterpart for rest_callback_probe.py (run outside MD, e.g. in Terminal).

Simulates a broker long-poll endpoint on 127.0.0.1 only. Every GET is answered
after DELAY seconds with a JSON sequence number; PUT/POST bodies are logged.
Stop with Ctrl+C.
"""
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import sys
import time

PORT = int(sys.argv[1]) if len(sys.argv) > 1 else 47811
DELAY = float(sys.argv[2]) if len(sys.argv) > 2 else 2.0
SEQ = {"n": 0}


class Handler(BaseHTTPRequestHandler):
    def _reply(self, payload):
        body = json.dumps(payload).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        SEQ["n"] += 1
        seq = SEQ["n"]
        print(f"{time.strftime('%H:%M:%S')} GET {self.path} -> holding {DELAY}s (seq {seq})", flush=True)
        time.sleep(DELAY)
        self._reply({"seq": seq, "command": "probe", "server_time": time.time()})

    def _body(self):
        length = int(self.headers.get("Content-Length") or 0)
        return self.rfile.read(length).decode("utf-8", "replace") if length else ""

    def do_PUT(self):
        print(f"{time.strftime('%H:%M:%S')} PUT {self.path} body={self._body()[:500]}", flush=True)
        self._reply({"ok": True, "method": "PUT"})

    def do_POST(self):
        print(f"{time.strftime('%H:%M:%S')} POST {self.path} body={self._body()[:500]}", flush=True)
        self._reply({"ok": True, "method": "POST"})

    def log_message(self, *args):
        pass


if __name__ == "__main__":
    print(f"rest_callback_server on http://127.0.0.1:{PORT} (delay {DELAY}s)", flush=True)
    ThreadingHTTPServer(("127.0.0.1", PORT), Handler).serve_forever()
