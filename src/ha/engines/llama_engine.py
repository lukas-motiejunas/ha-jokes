"""A local GGUF model through llama.cpp's `llama-server`, one process per batch.

Lifecycle contract (concept section 5.4):
  1. refuse unless the binary and the model file exist (see docs/model-download.md);
  2. refuse unless nvidia-smi reports >= config.GPU_MIN_FREE_MIB free;
  3. start llama-server on 127.0.0.1 and a free port, report its PID (the lab's Stop
     button kills exactly that PID), wait for GET /health = 200 (it answers 503 while the
     model loads);
  4. request jokes in parallel slots with JSON-schema-constrained output and reasoning off;
  5. ALWAYS stop the server in `finally` by its PID, then check with nvidia-smi that the
     VRAM came back. The batch notes record the peak and the after-stop reading.

Rulebook: checked against the real llama.cpp build config.LLAMA_CPP_TAG (b13146, Windows
CUDA 12.4) with Qwen3-8B on 2026-12-11, see STATUS.md. Verified there:
  * `-rea off` (`--reasoning off`) exists; with it (and `enable_thinking: false` in
    chat_template_kwargs, sent as well) the reply has no reasoning and no <think> text;
  * `response_format: {type: json_schema}` is honoured: `message.content` is the JSON;
  * `usage.completion_tokens` and `timings.predicted_per_second` are present.
The tests run the same lifecycle against tests/fixtures/fake_llama_server.py.
"""

from __future__ import annotations

import json
import os
import shutil
import socket
import subprocess
import threading
import time
import urllib.error
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Callable

from .. import config
from .base import Engine, GenOutput, GeneratorPrompt, RunHooks

# The app looks for these file names in config.MODELS_DIR. docs/model-download.md says
# where each file comes from, with its size and sha256.
LOCAL_MODELS = {
    # Downloaded and hash-checked (bartowski's GGUF quant of mlabonne/Qwen3-8B-abliterated).
    "qwen-abliterated": "mlabonne_Qwen3-8B-abliterated-Q6_K.gguf",
    # NOT downloaded yet. ASSUMED file name of the official Qwen/Qwen3-8B-GGUF Q6_K file;
    # check it on the file page when it is fetched.
    "qwen-stock": "Qwen3-8B-Q6_K.gguf",
}

JOKES_SCHEMA = {
    "type": "object",
    "properties": {"jokes": {"type": "array", "items": {"type": "string"}, "minItems": 1}},
    "required": ["jokes"],
}


def server_command() -> list[str] | None:
    """The llama-server to start, or None when it is not installed.

    HA_LLAMA_SERVER may hold a path, or a JSON list (tests use [python, fake_server.py]).
    Otherwise only the pinned build in the runtime directory is used, never a llama-server
    found on PATH: the flags below were checked against that build only.
    """
    env = os.environ.get("HA_LLAMA_SERVER")
    if env:
        if env.lstrip().startswith("["):
            return json.loads(env)
        return [env]
    exe = config.RUNTIME_DIR / "llama.cpp" / config.LLAMA_CPP_TAG / (
        "llama-server.exe" if os.name == "nt" else "llama-server")
    return [str(exe)] if exe.exists() else None


def _nvidia_smi(field: str) -> int | None:
    exe = shutil.which("nvidia-smi")
    if not exe:
        return None
    try:
        out = subprocess.run([exe, f"--query-gpu={field}", "--format=csv,noheader,nounits"],
                             capture_output=True, text=True, timeout=15).stdout
        return int(out.strip().splitlines()[0])
    except (subprocess.SubprocessError, ValueError, IndexError):
        return None


def gpu_free_mib() -> int | None:
    """Free VRAM in MiB (first GPU) from nvidia-smi, or None when nvidia-smi is missing."""
    return _nvidia_smi("memory.free")


def gpu_used_mib() -> int | None:
    """Used VRAM in MiB (first GPU, all processes, the desktop included)."""
    return _nvidia_smi("memory.used")


def _free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


class _VramSampler:
    """Samples used VRAM in the background while the server lives, keeping the peak.
    The readings include every process on the GPU, so the notes also give the reading
    from just before the start: peak minus that is roughly what the server took."""

    def __init__(self, read: Callable[[], int | None], every_s: float = 0.5):
        self.read, self.every_s = read, every_s
        self.before = read()
        self.peak = self.before
        self._stop = threading.Event()
        self._t = threading.Thread(target=self._run, daemon=True, name="ha-vram")

    def _run(self) -> None:
        while not self._stop.wait(self.every_s):
            v = self.read()
            if v is not None and (self.peak is None or v > self.peak):
                self.peak = v

    def __enter__(self) -> "_VramSampler":
        self._t.start()
        return self

    def __exit__(self, *exc) -> None:
        self._stop.set()
        self._t.join(timeout=5)


class LlamaServerEngine(Engine):
    uses_gpu = True

    def __init__(self, source: str, per_request: int = 10, parallel: int = 4, ctx: int = 8192,
                 gpu_free: Callable[[], int | None] = gpu_free_mib,
                 gpu_used: Callable[[], int | None] = gpu_used_mib,
                 startup_timeout_s: float = 300):
        # startup_timeout_s: a cold load of the 6.7 GB model from disk measured 99 s
        # (ha-runtime/llama-test.log); a warm one (file in the OS cache) 6 s.
        if source not in LOCAL_MODELS:
            raise KeyError(source)
        self.source = source
        self.name = f"llama:{source}"
        self.model_path = config.MODELS_DIR / LOCAL_MODELS[source]
        self.per_request = per_request
        self.parallel = parallel
        self.ctx = ctx
        self.gpu_free = gpu_free
        self.gpu_used = gpu_used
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

    def command(self, port: int, log_file: Path | None = None) -> list[str]:
        cmd = server_command() + [
            "-m", str(self.model_path), "--host", "127.0.0.1", "--port", str(port),
            "-c", str(self.ctx),  # shared by all slots (the KV cache is unified)
            "-ngl", "99",  # every layer on the GPU (measured: fits the 11 GB 2080 Ti)
            "-np", str(self.parallel),
            "-rea", "off",  # Qwen3 thinks by default; short jokes need no reasoning
            "--no-webui",
        ]
        if log_file is not None:
            cmd += ["--log-file", str(log_file), "--log-colors", "off"]  # no ANSI codes in the file
        return cmd

    def generate(self, n: int, prompt: GeneratorPrompt, hooks: RunHooks) -> GenOutput:
        ok, why = self.available()
        if not ok:
            raise RuntimeError(why)
        self._check_gpu()
        port = _free_port()
        log_dir = config.db_path().parent / "logs"
        log_dir.mkdir(parents=True, exist_ok=True)
        tag = f"B{hooks.batch_id:03d}" if hooks.batch_id is not None else time.strftime("%Y%m%d-%H%M%S")
        notes: list[str] = []
        with _VramSampler(self.gpu_used) as vram:
            t_start = time.monotonic()
            proc = subprocess.Popen(self.command(port, log_dir / f"llama-{tag}.log"),
                                    stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            hooks.pid(proc.pid)
            base = f"http://127.0.0.1:{port}"
            try:
                self._wait_healthy(base, proc, hooks)
                notes.append(f"server ready in {time.monotonic() - t_start:.1f} s")
                out = self._generate(base, n, prompt, hooks)
            finally:
                # Stop exactly the process we started, then wait so the VRAM is released.
                if proc.poll() is None:
                    proc.terminate()  # Windows: TerminateProcess on this PID only
                    try:
                        proc.wait(timeout=20)
                    except subprocess.TimeoutExpired:
                        proc.kill()
                        proc.wait(timeout=20)
        after = self._vram_after_stop(vram.before)
        if vram.peak is not None and vram.before is not None:
            notes.append(f"peak VRAM {vram.peak:,} MiB used ({vram.peak - vram.before:,} over the "
                         f"{vram.before:,} MiB in use before start)")
        if after is not None:
            notes.append(f"after stop {after:,} MiB used")
        out.notes = notes + out.notes
        return out

    def _vram_after_stop(self, before: int | None, wait_s: float = 10) -> int | None:
        """The used-VRAM reading once the server is gone. The driver can take a moment to
        give the memory back, so poll briefly until it is within 512 MiB of `before`."""
        deadline = time.monotonic() + wait_s
        v = self.gpu_used()
        while v is not None and before is not None and v > before + 512 and time.monotonic() < deadline:
            time.sleep(0.5)
            v = self.gpu_used()
        return v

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
            except urllib.error.HTTPError as e:  # 503 "Loading model" until the weights are in
                e.close()
            except (urllib.error.URLError, ConnectionError, TimeoutError):
                pass  # not listening yet
            time.sleep(0.25)
        raise RuntimeError(f"llama-server did not become healthy in {self.startup_timeout_s:.0f} s")

    def _one_request(self, base: str, k: int, prompt: GeneratorPrompt) -> tuple[list[str], int, float | None]:
        body = {
            "messages": [
                {"role": "system", "content": prompt.system},
                {"role": "user", "content": prompt.render(k)},
            ],
            "temperature": 1.0,
            "max_tokens": 120 * k,
            "response_format": {"type": "json_schema", "json_schema": {"name": "jokes", "schema": JOKES_SCHEMA}},
            # The server already runs with `-rea off`; this keeps the request explicit.
            "chat_template_kwargs": {"enable_thinking": False},
        }
        req = urllib.request.Request(base + "/v1/chat/completions", data=json.dumps(body).encode(),
                                     headers={"Content-Type": "application/json"})
        with urllib.request.urlopen(req, timeout=600) as r:
            data = json.loads(r.read())
        content = data["choices"][0]["message"]["content"]
        try:
            parsed = json.loads(content)
        except json.JSONDecodeError:
            # A reply cut off by max_tokens is not valid JSON. Count its tokens, keep nothing.
            parsed = {}
        jokes = [j for j in parsed.get("jokes", []) if isinstance(j, str) and j.strip()]
        tokens = int((data.get("usage") or {}).get("completion_tokens") or 0)
        decode_tps = (data.get("timings") or {}).get("predicted_per_second")
        return jokes, tokens, decode_tps

    def _generate(self, base: str, n: int, prompt: GeneratorPrompt, hooks: RunHooks) -> GenOutput:
        out: list[str] = []
        total_tokens = 0
        streams: list[float] = []
        t0 = time.monotonic()
        with ThreadPoolExecutor(max_workers=self.parallel) as pool:
            while len(out) < n and not hooks.stop.is_set():
                want = n - len(out)
                ks = []
                while want > 0 and len(ks) < self.parallel:
                    k = min(self.per_request, want)
                    ks.append(k)
                    want -= k
                try:
                    results = list(pool.map(lambda k: self._one_request(base, k, prompt), ks))
                except (urllib.error.URLError, ConnectionError, OSError):
                    if hooks.stop.is_set():
                        break  # Stop killed the server mid-request: keep what we have
                    raise
                got_any = False
                for jokes, toks, tps in results:
                    out.extend(jokes)
                    total_tokens += toks
                    if tps:
                        streams.append(float(tps))
                    got_any = got_any or bool(jokes)
                hooks.progress(min(len(out), n))
                if not got_any:
                    break
        wall = time.monotonic() - t0
        # tok_per_s is aggregate throughput across slots (tokens / wall time): what a batch
        # costs. The per-stream decode speed from the server's own timings goes in the notes.
        tps = total_tokens / wall if wall > 0 and total_tokens else None
        notes = [f"{total_tokens} completion tokens in {wall:.1f} s"]
        if streams:
            notes.append(f"decode {sum(streams) / len(streams):.1f} tok/s per stream "
                         f"(mean of {len(streams)} requests)")
        return GenOutput(jokes=out[:n], tok_per_s=tps, notes=notes)
