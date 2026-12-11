import json
import os
import sys
import time

import pytest

from ha import config, generators, safety
from ha.engines import FakeEngine, load_prompt
from ha.engines.base import RunHooks
from ha.engines.claude_engine import ClaudeEngine
from ha.engines.llama_engine import LOCAL_MODELS, LlamaServerEngine
from ha.claude_client import ClaudeClient

from .conftest import FIXTURES, fake_runner


def test_prompt_must_carry_the_hard_rule(tmp_path):
    p = load_prompt("v1")
    assert safety.GENERATOR_RULE in p.system
    (tmp_path / "bad.md").write_text("Write jokes.\n=== user ===\nWrite {n}.", encoding="utf-8")
    with pytest.raises(ValueError, match="hard rule"):
        load_prompt("bad", tmp_path)


def test_fake_batch_runs_intake(conn):
    eng = FakeEngine(lines=["One fake line.", "one FAKE line", "Another fake line."])
    bid = generators.run_batch(conn, eng, 3)
    b = conn.execute("SELECT * FROM batches WHERE id = ?", (bid,)).fetchone()
    assert (b["status"], b["made"], b["kept"], b["duplicates"]) == ("done", 3, 2, 1)


def test_failed_batch_is_marked(conn):
    with pytest.raises(RuntimeError):
        generators.run_batch(conn, FakeEngine(fail=True), 3)
    assert conn.execute("SELECT status FROM batches").fetchone()[0] == "failed"


def test_gpu_slot_is_exclusive(conn):
    eng = FakeEngine(uses_gpu=True)
    bid = generators.create_batch(conn, eng, 1)
    generators._acquire_gpu(conn, bid, eng, 1)
    with pytest.raises(generators.GpuBusy):
        generators.run_batch(conn, FakeEngine(uses_gpu=True), 1)
    # Lock released after a finished batch: mark the first done, then a new one runs.
    conn.execute("UPDATE gpu_jobs SET status = 'done'")
    conn.commit()
    generators.run_batch(conn, FakeEngine(uses_gpu=True), 2)
    assert conn.execute("SELECT COUNT(*) FROM gpu_jobs WHERE status = 'running'").fetchone()[0] == 0


def test_claude_engine_through_the_one_client(conn):
    def respond(argv, prompt):
        n = int(prompt.split()[1])
        return {"jokes": [f"Claude placeholder {i}." for i in range(n)]}
    eng = ClaudeEngine(conn, model="haiku", client=ClaudeClient(conn, runner=fake_runner(respond)))
    bid = generators.run_batch(conn, eng, 25)
    assert conn.execute("SELECT kept FROM batches WHERE id = ?", (bid,)).fetchone()[0] >= 20
    assert conn.execute("SELECT COUNT(*) FROM llm_calls WHERE batch_id = ? AND purpose = 'generate'", (bid,)).fetchone()[0] == 2


def _fake_llama(tmp_path, monkeypatch, free_mib=11000):
    models = config.MODELS_DIR
    models.mkdir(parents=True, exist_ok=True)
    (models / LOCAL_MODELS["qwen-abliterated"]).write_bytes(b"not a model")
    # The base interpreter, not the venv's python.exe: on Windows that one is a launcher that
    # spawns the real interpreter as a child, so the PID we record would be the launcher's.
    # The fake server needs only the stdlib. (A real llama-server.exe has no launcher.)
    py = getattr(sys, "_base_executable", None) or sys.executable
    monkeypatch.setenv("HA_LLAMA_SERVER", json.dumps([py, "-I", str(FIXTURES / "fake_llama_server.py")]))
    pidfile = tmp_path / "pid"
    monkeypatch.setenv("FAKE_LLAMA_PIDFILE", str(pidfile))
    return LlamaServerEngine("qwen-abliterated", per_request=5, parallel=2, gpu_free=lambda: free_mib,
                             startup_timeout_s=30), pidfile


def _alive(pid: int) -> bool:
    if os.name == "nt":
        import ctypes
        h = ctypes.windll.kernel32.OpenProcess(0x1000, False, pid)  # QUERY_LIMITED_INFORMATION
        if not h:
            return False
        code = ctypes.c_ulong()
        ctypes.windll.kernel32.GetExitCodeProcess(h, ctypes.byref(code))
        ctypes.windll.kernel32.CloseHandle(h)
        return code.value == 259  # STILL_ACTIVE
    try:
        os.kill(pid, 0)
        return True
    except OSError:
        return False


def test_llama_engine_lifecycle_against_fake_server(conn, tmp_path, monkeypatch):
    eng, pidfile = _fake_llama(tmp_path, monkeypatch)
    assert eng.available() == (True, "")
    bid = generators.run_batch(conn, eng, 12)
    b = conn.execute("SELECT * FROM batches WHERE id = ?", (bid,)).fetchone()
    assert b["status"] == "done" and b["kept"] == 12 and b["tok_per_s"] > 0
    job = conn.execute("SELECT * FROM gpu_jobs").fetchone()
    assert job["status"] == "done" and job["pid"] == int(pidfile.read_text())
    deadline = time.time() + 10
    while _alive(job["pid"]) and time.time() < deadline:
        time.sleep(0.1)
    assert not _alive(job["pid"]), "llama-server must be stopped after the batch"


def test_llama_engine_refuses_low_vram(conn, tmp_path, monkeypatch):
    eng, _ = _fake_llama(tmp_path, monkeypatch, free_mib=4000)
    with pytest.raises(RuntimeError, match="VRAM"):
        generators.run_batch(conn, eng, 5)
    assert conn.execute("SELECT status FROM gpu_jobs").fetchone()[0] == "failed"


def test_llama_engine_unavailable_without_model(monkeypatch):
    monkeypatch.setenv("HA_LLAMA_SERVER", "llama-server")
    ok, why = LlamaServerEngine("qwen-stock").available()
    assert not ok and "model-download.md" in why


def test_stop_hook_stops_claude_engine(conn):
    calls = []
    eng = ClaudeEngine(conn, model="haiku", client=ClaudeClient(conn, runner=fake_runner(lambda a, p: {"jokes": ["x"]}, calls)))
    hooks = RunHooks()
    hooks.stop.set()
    assert eng.generate(20, load_prompt("v1"), hooks).jokes == [] and calls == []
