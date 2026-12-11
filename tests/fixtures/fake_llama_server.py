"""A stand-in for llama.cpp's llama-server, speaking the small HTTP surface the engine uses:
GET /health and POST /v1/chat/completions (OpenAI shape, JSON content). It accepts and
ignores the real server's flags. It writes its PID to $FAKE_LLAMA_PIDFILE so the test can
check the engine stopped it. Placeholder output only: these are not jokes."""

import json
import os
import sys
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

args = sys.argv[1:]
port = int(args[args.index("--port") + 1])
model = args[args.index("-m") + 1]
if not os.path.exists(model):
    sys.exit(3)
pidfile = os.environ.get("FAKE_LLAMA_PIDFILE")
if pidfile:
    with open(pidfile, "w") as f:
        f.write(str(os.getpid()))
counter = {"n": 0}


class H(BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def _send(self, code, body):
        data = json.dumps(body).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def do_GET(self):
        self._send(200 if self.path == "/health" else 404, {"status": "ok"})

    def do_POST(self):
        body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        assert body["response_format"]["type"] == "json_schema"
        want = int(body["max_tokens"]) // 120
        lines = []
        for _ in range(want):
            counter["n"] += 1
            lines.append(f"Placeholder output {counter['n']} from the fake server.")
        self._send(200, {"choices": [{"message": {"content": json.dumps({"jokes": lines})}}],
                         "usage": {"completion_tokens": 20 * want}})


ThreadingHTTPServer(("127.0.0.1", port), H).serve_forever()
