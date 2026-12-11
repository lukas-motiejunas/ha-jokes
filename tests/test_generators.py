import json
import os
import re
import sys
import time

import pytest

from ha import config, generators, safety
from ha.engines import FakeEngine, load_prompt
from ha.engines.base import RunHooks
from ha.engines.claude_engine import ClaudeEngine
from ha.engines.llama_engine import LOCAL_MODELS, LlamaServerEngine
from ha.claude_client import ClaudeClient

from ha.engines.fake import placeholder_lines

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
        return {"jokes": placeholder_lines("Claude placeholder", n)}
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

    def used_mib():
        # A stand-in nvidia-smi: 1000 MiB for the desktop, 7000 while the server is alive.
        return 7000 if pidfile.exists() and _alive(int(pidfile.read_text() or 0)) else 1000

    return LlamaServerEngine("qwen-abliterated", per_request=5, parallel=2, gpu_free=lambda: free_mib,
                             gpu_used=used_mib, startup_timeout_s=30), pidfile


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
    # The notes carry the VRAM readings around the server's life and the decode speed.
    assert "peak VRAM 7,000 MiB used (6,000 over the 1,000 MiB" in job["note"]
    assert "after stop 1,000 MiB used" in job["note"]
    assert "decode 50.0 tok/s per stream" in job["note"]
    assert "server ready in" in job["note"]


def test_stop_button_kills_the_server_and_keeps_what_was_made(conn, tmp_path, monkeypatch):
    """The lab's Stop: kill exactly the recorded PID; the batch keeps the jokes made so far."""
    import threading
    from ha import db
    eng, pidfile = _fake_llama(tmp_path, monkeypatch)
    monkeypatch.setenv("FAKE_LLAMA_DELAY", "0.4")
    result = {}

    def run():
        c = db.connect()
        try:
            result["bid"] = generators.run_batch(c, eng, 200)
        except Exception as e:  # pragma: no cover - reported by the assert below
            result["error"] = e
        finally:
            c.close()

    t = threading.Thread(target=run)
    t.start()
    deadline = time.time() + 30
    while time.time() < deadline:
        row = conn.execute("SELECT pid, progress FROM gpu_jobs WHERE status = 'running'").fetchone()
        if row and row["pid"] and row["progress"] >= 10:
            break
        time.sleep(0.05)
    assert "Stop sent" in generators.stop_gpu_batch(conn)
    t.join(timeout=30)
    assert "error" not in result, result
    b = conn.execute("SELECT * FROM batches WHERE id = ?", (result["bid"],)).fetchone()
    assert b["status"] == "done" and b["error"].split("; ")[0] == "stopped early"
    assert 10 <= b["kept"] < 200
    job = conn.execute("SELECT * FROM gpu_jobs").fetchone()
    assert job["status"] == "done" and not _alive(job["pid"])


def test_llama_engine_flags_exist_in_the_real_help(monkeypatch):
    """Every flag the engine passes must exist in the help of the pinned llama.cpp build
    (captured from the real binary). A new flag, or a new pinned build, fails here first."""
    help_text = (FIXTURES / f"llama_server_{config.LLAMA_CPP_TAG}_help.txt").read_text(encoding="utf-8")
    known = set(re.findall(r"(?<![\w-])(--?[a-z][a-z0-9-]*)", help_text))
    monkeypatch.setenv("HA_LLAMA_SERVER", "llama-server.exe")
    eng = LlamaServerEngine("qwen-abliterated")
    cmd = eng.command(1234, config.ROOT / "x.log")
    flags = [a for a in cmd if a.startswith("-") and not a.lstrip("-").isdigit()]
    assert flags, cmd
    assert [f for f in flags if f not in known] == []
    assert cmd[cmd.index("-rea") + 1] == "off"
    assert re.search(r"^-rea, +--reasoning \[on\|off\|auto\]", help_text, re.M)


def test_llama_server_comes_from_the_pinned_runtime_only(monkeypatch):
    from ha.engines.llama_engine import server_command
    assert server_command() is None  # nothing in the (empty, per-test) runtime dir; PATH is never used
    exe = config.RUNTIME_DIR / "llama.cpp" / config.LLAMA_CPP_TAG / (
        "llama-server.exe" if os.name == "nt" else "llama-server")
    exe.parent.mkdir(parents=True)
    exe.write_bytes(b"")
    assert server_command() == [str(exe)]
    monkeypatch.setenv("HA_LLAMA_SERVER", "C:/elsewhere/llama-server.exe")
    assert server_command() == ["C:/elsewhere/llama-server.exe"]


def test_tests_never_see_the_real_runtime():
    real_default = config.ROOT.parent / "ha-runtime"
    assert config.RUNTIME_DIR != real_default and config.MODELS_DIR != real_default / "models"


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
