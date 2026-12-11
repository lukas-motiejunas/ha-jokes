"""Batch runner: engine -> intake -> pool, with the single GPU slot for local engines.

GPU lock contract: a `gpu_jobs` row with status 'running' IS the lock; a partial unique
index makes a second one impossible at the database level, so two batches can never both
hold the GPU, even from two processes (the web app and the CLI).
"""

from __future__ import annotations

import os
import signal
import sqlite3
import threading

from . import known, pool
from .claude_client import ClaudeCallError, ClaudeClient
from .engines.base import Engine, GeneratorPrompt, RunHooks, load_prompt


class GpuBusy(RuntimeError):
    pass


# Stop events for batches running in THIS process, by batch id.
_STOPS: dict[int, threading.Event] = {}


def create_batch(conn: sqlite3.Connection, engine: Engine, n: int, prompt_version: str = "generator/v1") -> int:
    sid = pool.source_id(conn, engine.source)
    bid = conn.execute(
        "INSERT INTO batches(source_id, engine, prompt_version, requested) VALUES (?, ?, ?, ?)",
        (sid, engine.name, prompt_version, n),
    ).lastrowid
    conn.commit()
    return bid


def _acquire_gpu(conn: sqlite3.Connection, batch_id: int, engine: Engine, n: int) -> int:
    try:
        jid = conn.execute(
            "INSERT INTO gpu_jobs(batch_id, engine, status, target) VALUES (?, ?, 'running', ?)",
            (batch_id, engine.name, n),
        ).lastrowid
        conn.commit()
        return jid
    except sqlite3.IntegrityError:
        conn.rollback()
        raise GpuBusy("The GPU is busy with another batch.")


def run_batch(conn: sqlite3.Connection, engine: Engine, n: int, prompt: GeneratorPrompt | None = None,
              batch_id: int | None = None, known_client: ClaudeClient | None = None) -> int:
    """Run one batch to completion (blocking). Returns the batch id. Raises on failure,
    after marking the batch 'failed'.

    known_client: the Claude layer of the known-joke check (one call for the batch, after
    intake). The lab and the CLI always pass one; None skips that layer (tests, offline), and
    the batch row then says so in `error`. A failed check call does not fail the batch: the
    local layer has already run, the failure is in the ledger and in `error`, and
    `ha known-check --claude` re-runs it."""
    prompt = prompt or load_prompt("v1")
    if batch_id is None:
        batch_id = create_batch(conn, engine, n, prompt.version)
    stop = _STOPS.setdefault(batch_id, threading.Event())
    gpu_job = None
    try:
        if engine.uses_gpu:
            gpu_job = _acquire_gpu(conn, batch_id, engine, n)
        conn.execute("UPDATE batches SET status = 'running' WHERE id = ?", (batch_id,))
        conn.commit()

        def on_progress(made: int) -> None:
            conn.execute("UPDATE batches SET made = ? WHERE id = ?", (made, batch_id))
            if gpu_job:
                conn.execute("UPDATE gpu_jobs SET progress = ? WHERE id = ?", (made, gpu_job))
            conn.commit()

        def on_pid(pid: int) -> None:
            if gpu_job:
                conn.execute("UPDATE gpu_jobs SET pid = ? WHERE id = ?", (pid, gpu_job))
                conn.commit()

        out = engine.generate(n, prompt, RunHooks(progress=on_progress, pid=on_pid, stop=stop, batch_id=batch_id))
        rep = pool.intake(conn, out.jokes, engine.source, batch_id=batch_id)
        notes = ["stopped early"] if stop.is_set() else []
        conn.execute(
            """UPDATE batches SET made=?, kept=?, duplicates=?, over_length=?, held=?, known=?, dropped_hard=?,
                 tok_per_s=? WHERE id=?""",
            (rep.made, rep.kept, rep.duplicates, rep.over_length, rep.held, rep.known, rep.dropped_hard,
             out.tok_per_s, batch_id),
        )
        conn.commit()
        if known_client is None:
            notes.append("known check: Claude layer not run")
        elif rep.joke_ids:
            texts = conn.execute(
                f"SELECT id, text FROM jokes WHERE id IN ({','.join('?' * len(rep.joke_ids))})", rep.joke_ids
            ).fetchall()
            try:
                verdicts, _ = known.claude_check(conn, known_client, [(r["id"], r["text"]) for r in texts], batch_id=batch_id)
                known.apply_claude(conn, verdicts)
            except ClaudeCallError as e:
                notes.append(f"known check (Claude) failed: {e}")
        conn.execute(
            """UPDATE batches SET status='done', error=?, finished_at=strftime('%Y-%m-%dT%H:%M:%fZ','now')
               WHERE id=?""",
            ("; ".join(notes) or None, batch_id),
        )
        if gpu_job:
            conn.execute(
                "UPDATE gpu_jobs SET status='done', note=?, ended_at=strftime('%Y-%m-%dT%H:%M:%fZ','now') WHERE id=?",
                ("; ".join(out.notes) or None, gpu_job),  # peak VRAM, decode speed (llama_engine)
            )
        conn.commit()
        return batch_id
    except BaseException as e:
        conn.rollback()
        conn.execute(
            "UPDATE batches SET status='failed', error=?, finished_at=strftime('%Y-%m-%dT%H:%M:%fZ','now') WHERE id=?",
            (str(e)[:500], batch_id),
        )
        if gpu_job:
            conn.execute(
                "UPDATE gpu_jobs SET status='failed', note=?, ended_at=strftime('%Y-%m-%dT%H:%M:%fZ','now') WHERE id=?",
                (str(e)[:500], gpu_job),
            )
        conn.commit()
        raise
    finally:
        _STOPS.pop(batch_id, None)


def stop_gpu_batch(conn: sqlite3.Connection) -> str:
    """The lab's Stop button: signal the batch, then kill exactly the recorded PID."""
    row = conn.execute("SELECT id, batch_id, pid FROM gpu_jobs WHERE status = 'running'").fetchone()
    if not row:
        return "No GPU batch is running."
    ev = _STOPS.get(row["batch_id"])
    if ev:
        ev.set()
    if row["pid"]:
        try:
            os.kill(row["pid"], signal.SIGTERM)  # on Windows: TerminateProcess on that PID only
        except OSError:
            pass
    if not ev:
        # The batch is not owned by this process (e.g. a crashed run); release the lock.
        conn.execute(
            "UPDATE gpu_jobs SET status='failed', note='released by Stop', ended_at=strftime('%Y-%m-%dT%H:%M:%fZ','now') WHERE id=?",
            (row["id"],),
        )
        conn.execute("UPDATE batches SET status='failed', error='stopped' WHERE id=? AND status='running'", (row["batch_id"],))
        conn.commit()
    return f"Stop sent to batch B-{row['batch_id']:03d}."
