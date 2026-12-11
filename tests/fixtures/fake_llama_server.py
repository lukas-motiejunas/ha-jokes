"""A stand-in for llama.cpp's llama-server, speaking the small HTTP surface the engine uses,
in the shapes the real b13146 server returned on 2026-12-11 (STATUS.md):
  GET /health: 503 {"error": {"message": "Loading model", ...}} while "loading" (the first
  two polls here), then 200 {"status": "ok"};
  POST /v1/chat/completions: OpenAI shape, JSON content, `usage` and `timings`.
It refuses to start without the flags the engine must pass (`-rea off`, the model, the
port). It writes its PID to $FAKE_LLAMA_PIDFILE so the test can check the engine stopped
it. Placeholder output only: these are not jokes."""

import json
import os
import sys
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

args = sys.argv[1:]
port = int(args[args.index("--port") + 1])
model = args[args.index("-m") + 1]
if not os.path.exists(model):
    sys.exit(3)
if args[args.index("-rea") + 1] != "off":
    sys.exit(4)
pidfile = os.environ.get("FAKE_LLAMA_PIDFILE")
if pidfile:
    with open(pidfile, "w") as f:
        f.write(str(os.getpid()))
counter = {"n": 0, "health": 0}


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
        if self.path != "/health":
            self._send(404, {})
            return
        counter["health"] += 1
        if counter["health"] <= 2:
            self._send(503, {"error": {"message": "Loading model", "type": "unavailable_error", "code": 503}})
        else:
            self._send(200, {"status": "ok"})

    def do_POST(self):
        body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        time.sleep(float(os.environ.get("FAKE_LLAMA_DELAY", "0")))  # lets a test press Stop mid-batch
        assert body["response_format"]["type"] == "json_schema"
        want = int(body["max_tokens"]) // 120
        lines = []
        for _ in range(want):
            counter["n"] += 1
            k = counter["n"]  # unique made-up tag words: lines differing only by a number are
            # near-duplicates to the known-joke check, which would hold them
            tag = " ".join("qz" + chr(97 + (3 * k + j) // 26 % 26) + chr(97 + (3 * k + j) % 26) for j in range(3))
            lines.append(f"Placeholder output {k} from the fake server, {tag}.")
        self._send(200, {"choices": [{"message": {"role": "assistant", "content": json.dumps({"jokes": lines})},
                                      "finish_reason": "stop"}],
                         "usage": {"completion_tokens": 20 * want},
                         "timings": {"predicted_n": 20 * want, "predicted_per_second": 50.0}})


ThreadingHTTPServer(("127.0.0.1", port), H).serve_forever()
