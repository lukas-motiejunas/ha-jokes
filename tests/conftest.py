"""Test harness. THE GUARD: tests never call the real claude CLI.

HA_FORBID_REAL_CLAUDE is set before any test module imports the app, and
claude_client._spawn refuses to start the CLI while it is set. Tests that need Claude
inject `fake_runner(...)` instead. test_rules.py proves the guard fires.
"""

from __future__ import annotations

import json
import os
import subprocess
from pathlib import Path

import pytest

os.environ["HA_FORBID_REAL_CLAUDE"] = "1"

FIXTURES = Path(__file__).parent / "fixtures"


@pytest.fixture(autouse=True)
def _isolated_db(tmp_path, monkeypatch):
    monkeypatch.setenv("HA_FORBID_REAL_CLAUDE", "1")
    monkeypatch.setenv("HA_DB", str(tmp_path / "test.sqlite3"))
    # The real runtime (llama-server, the 6.7 GB model) must be invisible to tests: a test
    # that writes a fake model file must never land on the real one.
    monkeypatch.setenv("HA_RUNTIME_DIR", str(tmp_path / "runtime"))
    monkeypatch.setenv("HA_MODELS_DIR", str(tmp_path / "models"))
    monkeypatch.delenv("HA_LLAMA_SERVER", raising=False)
    from ha import config
    monkeypatch.setattr(config, "RUNTIME_DIR", tmp_path / "runtime")
    monkeypatch.setattr(config, "MODELS_DIR", tmp_path / "models")
    yield


@pytest.fixture
def conn():
    from ha import critics, db
    c = db.connect()
    db.migrate(c)
    critics.sync_versions(c)
    c.commit()
    yield c
    c.close()


def probe_raw() -> dict:
    """The real JSON of a 1-joke stripped haiku call, recorded 2026-12-11."""
    return json.loads((FIXTURES / "claude_probe_raw.json").read_text(encoding="utf-8"))


def fake_runner(responder, calls: list | None = None):
    """A runner that answers like the CLI. responder(argv, prompt) -> structured_output dict,
    or a full raw dict when it has a 'type' key, or an Exception to simulate a crash."""

    def run(argv, prompt, cwd):
        if calls is not None:
            calls.append({"argv": argv, "prompt": prompt, "cwd": cwd})
        out = responder(argv, prompt)
        if isinstance(out, Exception):
            return subprocess.CompletedProcess(argv, 1, stdout="", stderr=str(out))
        if "type" in out:
            raw = out
        else:
            raw = probe_raw()
            raw["structured_output"] = out
            raw["result"] = json.dumps(out)
        return subprocess.CompletedProcess(argv, 0, stdout=json.dumps(raw), stderr="")

    return run


def add_jokes(conn, texts, source="claude-haiku"):
    from ha import pool
    rep = pool.intake(conn, texts, source)
    conn.commit()
    return rep.joke_ids


def add_rater(conn, code="t"):
    from ha import rating
    if not conn.execute("SELECT 1 FROM invites WHERE code = ?", (code,)).fetchone():
        rating.create_invite(conn, "test", code)
    return rating.join(conn, code)


def add_score(conn, rater, joke, score):
    conn.execute("INSERT INTO ratings(rater_id, joke_id, outcome, score) VALUES (?, ?, 'score', ?)", (rater, joke, score))
