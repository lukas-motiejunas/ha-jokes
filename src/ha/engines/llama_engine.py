"""A local GGUF model through llama.cpp's `llama-server`, one process per batch.

Lifecycle contract (concept section 5.4):
  1. refuse unless the binary and the model file exist (downloads need owner approval,
     see docs/model-download.md);
  2. refuse unless nvidia-smi reports >= config.GPU_MIN_FREE_MIB free;
  3. start llama-server on 127.0.0.1, report its PID (the lab's Stop button kills exactly
     that PID), wait for /health;
  4. request jokes in parallel slots with JSON-schema-constrained output;
  5. ALWAYS stop the server in `finally`, so the VRAM is free between batches.

PROVEN here only against tests/fixtures/fake_llama_server.py (a stand-in speaking the same
HTTP surface). The real llama-server flags and the `response_format` / `timings` shapes
are from llama.cpp's server documentation and are NOT yet checked against a real binary.
"""

from __future__ import annotations

import json
import os
import shutil
import socket
import subprocess
import time
import urllib.error
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Callable

from .. import config
from .base import Engine, GenOutput, GeneratorPrompt, RunHooks

# The app looks for these file names in config.MODELS_DIR (docs/model-download.md says
# which upstream file to save under each name).
LOCAL_MODELS = {
    "qwen-abliterated": "qwen-abliterated.Q6_K.gguf",
    "qwen-stock": "qwen-stock.Q6_K.gguf",
}

JOKES_SCHEMA = {
    "type": "object",
    "properties": {"jokes": {"type": "array", "items": {"type": "string"}, "minItems": 1}},
    "required": ["jokes"],
}


def server_command() -> list[str] | None:
    """HA_LLAMA_SERVER may hold a path, or a JSON list (tests use [python, fake_server.py])."""
    env = os.environ.get("HA_LLAMA_SERVER")
    if env:
        if env.lstrip().startswith("["):
            return json.loads(env)
        return [env]
    exe = shutil.which("llama-server")
    if exe:
        return [exe]
    local = config.ROOT / "tools" / "llama.cpp" / ("llama-server.exe" if os.name == "nt" else "llama-server")
    return [str(local)] if local.exists() else None


def gpu_free_mib() -> int | None:
    """Free VRAM in MiB from nvidia-smi, or None when nvidia-smi is missing."""
    exe = shutil.which("nvidia-smi")
    if not exe:
        return None
    try:
        out = subprocess.run([exe, "--query-gpu=memory.free", "--format=csv,noheader,nounits"],
                             capture_output=True, text=True, timeout=15).stdout
        return int(out.strip().splitlines()[0])
    except (subprocess.SubprocessError, ValueError, IndexError):
        return None


def _free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


class LlamaServerEngine(Engine):
    uses_gpu = True

    def __init__(self, source: str, per_request: int = 10, parallel: int = 4, ctx: int = 8192,
                 gpu_free: Callable[[], int | None] = gpu_free_mib, startup_timeout_s: float = 180):
        if source not in LOCAL_MODELS:
            raise KeyError(source)
        self.source = source
        self.name = f"llama:{source}"
        self.model_path = config.MODELS_DIR / LOCAL_MODELS[source]
        self.per_request = per_request
        self.parallel = parallel
        self.ctx = ctx
        self.gpu_free = gpu_free
        self.startup_timeout_s = startup_timeout_s

    def available(self) -> tuple[bool, str]:
        if server_command() is None:
            return False, "llama-server not installed (docs/model-download.md)"
        if not Path(self.model_path).exists():
            return False, f"model not downloaded: {self.model_path.name} (docs/model-download.md)"
        return True, ""

    def _check_gpu(self) -> None:
        free = self.gpu_free()
        if free is None:
            raise RuntimeError("nvidia-smi not found; refusing to start a GPU batch blind")
        if free < config.GPU_MIN_FREE_MIB:
            raise RuntimeError(
                f"Only {free:,} MiB of VRAM free; a batch needs {config.GPU_MIN_FREE_MIB:,}. "
                "Close the game or app holding the GPU and try again."
            )

    def generate(self, n: int, prompt: GeneratorPrompt, hooks: RunHooks) -> GenOutput:
        ok, why = self.available()
        if not ok:
            raise RuntimeError(why)
        self._check_gpu()
        port = _free_port()
        cmd = server_command() + [
            "-m", str(self.model_path), "--host", "127.0.0.1", "--port", str(port),
            "-c", str(self.ctx), "-ngl", "99", "--parallel", str(self.parallel),
        ]
        proc = subprocess.Popen(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        hooks.pid(proc.pid)
        base = f"http://127.0.0.1:{port}"
        try:
            self._wait_healthy(base, proc, hooks)
            return self._generate(base, n, prompt, hooks)
        finally:
            # Stop exactly the process we started; then wait so the VRAM is really released.
            if proc.poll() is None:
                proc.terminate()
                try:
                    proc.wait(timeout=20)
                except subprocess.TimeoutExpired:
                    proc.kill()
                    proc.wait(timeout=20)

    def _wait_healthy(self, base: str, proc: subprocess.Popen, hooks: RunHooks) -> None:
        deadline = time.monotonic() + self.startup_timeout_s
        while time.monotonic() < deadline:
            if proc.poll() is not None:
                raise RuntimeError(f"llama-server exited during start-up (code {proc.returncode})")
            if hooks.stop.is_set():
                raise RuntimeError("stopped during start-up")
            try:
                with urllib.request.urlopen(base + "/health", timeout=2) as r:
                    if r.status == 200:
                        return
            except (urllib.error.URLError, ConnectionError, TimeoutError):
                pass
            time.sleep(0.25)
        raise RuntimeError("llama-server did not become healthy in time")

    def _one_request(self, base: str, k: int, prompt: GeneratorPrompt) -> tuple[list[str], int, float]:
        body = {
            "messages": [
                {"role": "system", "content": prompt.system},
                {"role": "user", "content": prompt.render(k)},
            ],
            "temperature": 1.0,
            "max_tokens": 120 * k,
            "response_format": {"type": "json_schema", "json_schema": {"name": "jokes", "schema": JOKES_SCHEMA}},
            "chat_template_kwargs": {"enable_thinking": False},
        }
        req = urllib.request.Request(base + "/v1/chat/completions", data=json.dumps(body).encode(),
                                     headers={"Content-Type": "application/json"})
        t0 = time.monotonic()
        with urllib.request.urlopen(req, timeout=600) as r:
            data = json.loads(r.read())
        elapsed = time.monotonic() - t0
        content = data["choices"][0]["message"]["content"]
        jokes = [j for j in json.loads(content).get("jokes", []) if isinstance(j, str) and j.strip()]
        tokens = int((data.get("usage") or {}).get("completion_tokens") or 0)
        return jokes, tokens, elapsed

    def _generate(self, base: str, n: int, prompt: GeneratorPrompt, hooks: RunHooks) -> GenOutput:
        out: list[str] = []
        total_tokens = 0
        t0 = time.monotonic()
        with ThreadPoolExecutor(max_workers=self.parallel) as pool:
            while len(out) < n and not hooks.stop.is_set():
                want = n - len(out)
                ks = []
                while want > 0 and len(ks) < self.parallel:
                    k = min(self.per_request, want)
                    ks.append(k)
                    want -= k
                results = list(pool.map(lambda k: self._one_request(base, k, prompt), ks))
                got_any = False
                for jokes, toks, _ in results:
                    out.extend(jokes)
                    total_tokens += toks
                    got_any = got_any or bool(jokes)
                hooks.progress(min(len(out), n))
                if not got_any:
                    break
        wall = time.monotonic() - t0
        # Aggregate throughput across slots (tokens / wall time), which is what a batch costs.
        tps = total_tokens / wall if wall > 0 and total_tokens else None
        return GenOutput(jokes=out[:n], tok_per_s=tps, notes=[f"{total_tokens} completion tokens"])
