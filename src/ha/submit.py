"""Friends submit their own jokes: /submit/<invite code>.

Why: the public-domain human controls (1739-1910) give the author away (Claude called 47 of
54 of them known). Real human jokes from the owner's friends are the better control.

The rules (each one is tested in tests/test_submit.py):
  * One invite = one link = rate AND submit. A revoked invite does neither.
  * One joke per entry. The friend says whether it is THEIRS or a CLASSIC they love:
      - 'mine'    -> pool.intake as source 'human-friend' (kind 'human'): the minors hard
                     block, dedup, the denylist and the known-joke check's local layer all
                     run, exactly as for a generator. Active originals are the human source
                     for the blind test.
      - 'classic' -> the `classics` table, never the pool: a classic never counts as a human
                     control. Only the hard block and dedup run on it.
  * The rate limit is per invite, SUBMIT_MAX_PER_WINDOW per SUBMIT_WINDOW_S, in memory.
  * Privacy: we store the invite code (its label says who it is for) and the joke. No IP,
    no email, no user agent. The limiter keeps only (invite code -> recent timestamps).
  * The Claude layer of the known-joke check does NOT run at submit time: a friend's click
    must never spend the owner's money (the same axiom as the lab's cross-site guard). The
    lab's "Check with Claude" button runs it over every unchecked original, one call.
  * A friend never rates their own jokes (rating._seen_ids).
"""

from __future__ import annotations

import re
import sqlite3
import threading
import time
from collections import deque
from dataclasses import dataclass
from typing import Callable

from . import config, known, pool, safety
from .claude_client import ClaudeClient
from .normalise import dedup_key, normalise

SOURCE = "human-friend"
CLAIMS = ("mine", "classic")
# What an invite code may look like (secrets.token_urlsafe, plus the fixed codes the CLI
# allows). Anything else is refused before the database is asked.
CODE_RE = re.compile(r"[A-Za-z0-9_-]{1,64}")


# --- the rate limit ----------------------------------------------------------------------

class RateLimiter:
    """A sliding window per key, in memory only. Thread-safe (FastAPI runs sync routes in a
    thread pool). A restart forgets everything, which is the privacy point."""

    def __init__(self, max_n: int | None = None, window_s: float | None = None,
                 clock: Callable[[], float] = time.monotonic):
        self._max = max_n
        self._window = window_s
        self._clock = clock
        self._hits: dict[str, deque[float]] = {}
        self._lock = threading.Lock()

    # config is read at call time, so a test (or the owner) can change it without a restart
    @property
    def max_n(self) -> int:
        return self._max if self._max is not None else config.SUBMIT_MAX_PER_WINDOW

    @property
    def window_s(self) -> float:
        return self._window if self._window is not None else config.SUBMIT_WINDOW_S

    def _trim(self, key: str, now: float) -> deque[float]:
        q = self._hits.setdefault(key, deque())
        while q and q[0] <= now - self.window_s:
            q.popleft()
        return q

    def allow(self, key: str) -> bool:
        """True and counted, or False and not counted."""
        with self._lock:
            now = self._clock()
            q = self._trim(key, now)
            if len(q) >= self.max_n:
                return False
            q.append(now)
            return True

    def retry_after(self, key: str) -> float:
        """Seconds until the next slot opens (0 when one is open now)."""
        with self._lock:
            now = self._clock()
            q = self._trim(key, now)
            if len(q) < self.max_n:
                return 0.0
            return max(0.0, q[0] + self.window_s - now)

    def keys(self) -> list[str]:
        with self._lock:
            return list(self._hits)

    def reset(self) -> None:
        with self._lock:
            self._hits.clear()


LIMITER = RateLimiter()


# --- invites -----------------------------------------------------------------------------

def valid_invite(conn: sqlite3.Connection, code: str) -> bool:
    if not CODE_RE.fullmatch(code or ""):
        return False
    return conn.execute("SELECT 1 FROM invites WHERE code = ? AND revoked = 0", (code,)).fetchone() is not None


def revoke(conn: sqlite3.Connection, code: str) -> bool:
    return conn.execute("UPDATE invites SET revoked = 1 WHERE code = ? AND revoked = 0", (code,)).rowcount > 0


# --- intake ------------------------------------------------------------------------------

class FormError(ValueError):
    """The entry never reached intake (empty, too long, no claim). Not counted anywhere."""


def check_form(text: str, claim: str) -> str:
    """The normalised text, or FormError with a message for the friend."""
    t = normalise(text or "")
    if not t:
        raise FormError("empty")
    if len(t) > config.MAX_JOKE_CHARS:
        raise FormError("too_long")
    if claim not in CLAIMS:
        raise FormError("claim")
    return t


@dataclass
class Result:
    outcome: str
    submission_id: int


def submit(conn: sqlite3.Connection, code: str, text: str, claim: str) -> Result:
    """Run one entry through intake and record the submission. The caller has checked the
    invite, the form and the rate limit. Commits nothing itself."""
    t = check_form(text, claim)
    joke_id = classic_id = None
    if claim == "mine":
        rep = pool.intake(conn, [t], SOURCE)
        if rep.dropped_hard:
            outcome = "blocked"
        elif rep.duplicates:
            outcome = "duplicate"
        elif rep.known:
            outcome = "held_known"
        elif rep.held:
            outcome = "held_denylist"
        elif rep.kept:
            outcome = "active"
        else:  # over length: check_form already refused it, so this is a broken invariant
            raise AssertionError(f"unexpected intake report {rep}")
        joke_id = rep.joke_ids[0] if rep.joke_ids else None
    else:
        if safety.is_hard_blocked(t):
            outcome = "blocked"  # dropped; the text goes nowhere
        else:
            key = dedup_key(t)
            if conn.execute("SELECT 1 FROM classics WHERE norm_key = ?", (key,)).fetchone():
                outcome = "classic_duplicate"
            else:
                classic_id = conn.execute("INSERT INTO classics(text, norm_key) VALUES (?, ?)", (t, key)).lastrowid
                outcome = "classic"
    sid = conn.execute(
        "INSERT INTO submissions(invite_code, claim, outcome, joke_id, classic_id) VALUES (?, ?, ?, ?, ?)",
        (code, claim, outcome, joke_id, classic_id),
    ).lastrowid
    return Result(outcome, sid)


# --- what the friend sees about their own entries ------------------------------------------

def _stock_texts() -> dict[str, str]:
    return {s.id: s.text for s in known.load_stock()}


def reasons_for(conn: sqlite3.Connection, joke_id: int, stock: dict[str, str] | None = None) -> list[str]:
    """Why a friend's joke is held, in friend words. Never the text of another pool joke
    (that could be a held-out joke, or tell them what else is in the pool); the stock list
    is public (MIT), so a classic's text may be shown."""
    stock = stock if stock is not None else _stock_texts()
    out: list[str] = []
    named: set[str] = set()  # stock ids already named (stock and keyword can both hit one)
    for r in conn.execute(
        "SELECT layer, matched, score, detail FROM known_matches WHERE joke_id = ? ORDER BY id", (joke_id,)
    ):
        if r["layer"] == "pool":
            if r["matched"].startswith("classic "):
                msg = "Someone filed a joke very like it as a classic."
            else:
                msg = "It's very close to a joke already in the pool."
        elif r["layer"] == "stock":
            if r["matched"] in named:
                continue
            named.add(r["matched"])
            msg = f"It's a near-copy of a classic: {r['detail']}"
        elif r["layer"] == "keyword":
            if r["matched"] in named:
                continue
            named.add(r["matched"])
            msg = f"It has the punchline of a classic: {stock.get(r['matched'], r['matched'])}"
        elif r["layer"] == "claude":
            if (r["score"] or 0) < config.KNOWN_CLAUDE_MIN_CONFIDENCE:
                continue  # recorded, but it did not hold the joke
            msg = f"Our robot archivist knows it as: {r['matched']}"
        else:
            continue
        if msg not in out:
            out.append(msg)
    return out


STATUS_WORDS = {
    "active": "In the pool. Raters get it blind, with no name on it.",
    "held_known": "Held at the door: it looks like a joke the world already has.",
    "held_denylist": "Held for a look: it has a word on our hold list. The host will check it.",
    "hidden": "Pulled for the host's review.",
    "removed": "Not used.",
    "lab_only": "Kept backstage.",
}


def entry_count(conn: sqlite3.Connection, code: str) -> int:
    return conn.execute("SELECT COUNT(*) FROM submissions WHERE invite_code = ?", (code,)).fetchone()[0]


def my_entries(conn: sqlite3.Connection, code: str, limit: int = 30) -> list[dict]:
    """This invite's submissions, newest first, each with its CURRENT state and the reasons."""
    stock = _stock_texts()
    rows = conn.execute(
        """SELECT s.id, s.claim, s.outcome, s.joke_id, s.created_at,
                  j.text AS joke_text, j.status, j.hold_reason, c.text AS classic_text
           FROM submissions s LEFT JOIN jokes j ON j.id = s.joke_id LEFT JOIN classics c ON c.id = s.classic_id
           WHERE s.invite_code = ? ORDER BY s.id DESC LIMIT ?""",
        (code, limit),
    ).fetchall()
    out = []
    for r in rows:
        e = {"text": r["joke_text"] or r["classic_text"], "claim": r["claim"], "reasons": [], "tone": "ok"}
        if r["outcome"] == "blocked":
            e.update(text=None, chip="not saved", state="Not saved: it crossed the hard line.", tone="fail")
        elif r["outcome"] == "duplicate":
            e.update(text=None, chip="not saved", state="Not saved: we already had that one, word for word.", tone="q")
        elif r["outcome"] == "classic_duplicate":
            e.update(text=None, chip="not saved", state="Not saved: that classic is already on the shelf.", tone="q")
        elif r["claim"] == "classic":
            e.update(chip="classic", state="On the classics shelf. It never plays as a human original.", tone="q")
        else:
            st = r["status"]
            key = f"held_{r['hold_reason'] or 'denylist'}" if st == "held" else st
            e["state"] = STATUS_WORDS.get(key, st)
            e["tone"] = "ok" if st == "active" else ("run" if st == "held" else "fail")
            e["chip"] = {"active": "in the pool", "held": "held"}.get(st, "out")
            if st == "held" and r["hold_reason"] == "known":
                e["reasons"] = reasons_for(conn, r["joke_id"], stock)
        out.append(e)
    return out


# --- the lab -----------------------------------------------------------------------------

def source_counts(conn: sqlite3.Connection) -> list[dict]:
    """Jokes per source and status, for the lab. Every source that has a joke."""
    rows = conn.execute(
        """SELECT s.name, s.kind, s.label,
                  SUM(j.status = 'active') AS active, SUM(j.status = 'held') AS held,
                  SUM(j.status IN ('hidden', 'removed', 'lab_only')) AS other, COUNT(*) AS total
           FROM sources s JOIN jokes j ON j.source_id = s.id
           GROUP BY s.id ORDER BY s.kind, s.name"""
    ).fetchall()
    return [dict(r) for r in rows]


def classics_count(conn: sqlite3.Connection) -> int:
    return conn.execute("SELECT COUNT(*) FROM classics").fetchone()[0]


def invites_overview(conn: sqlite3.Connection) -> list[dict]:
    rows = conn.execute(
        """SELECT i.code, i.label, i.revoked, i.created_at,
                  (SELECT COUNT(*) FROM raters r WHERE r.invite_code = i.code) AS raters,
                  (SELECT COUNT(*) FROM submissions s WHERE s.invite_code = i.code AND s.outcome = 'active') AS active,
                  (SELECT COUNT(*) FROM submissions s WHERE s.invite_code = i.code AND s.outcome LIKE 'held%') AS held,
                  (SELECT COUNT(*) FROM submissions s WHERE s.invite_code = i.code AND s.outcome = 'classic') AS classics,
                  (SELECT COUNT(*) FROM submissions s WHERE s.invite_code = i.code
                     AND s.outcome IN ('blocked', 'duplicate', 'classic_duplicate')) AS dropped
           FROM invites i ORDER BY i.revoked, i.created_at DESC"""
    ).fetchall()
    return [dict(r) for r in rows]


def unchecked(conn: sqlite3.Connection) -> list[tuple[int, int, str]]:
    """(submission id, joke id, text) of originals the Claude layer has not seen yet."""
    rows = conn.execute(
        """SELECT s.id, j.id AS joke_id, j.text FROM submissions s JOIN jokes j ON j.id = s.joke_id
           WHERE s.claim = 'mine' AND s.claude_checked_at IS NULL AND j.status != 'removed'
           ORDER BY s.id"""
    ).fetchall()
    return [(r["id"], r["joke_id"], r["text"]) for r in rows]


def claude_check(conn: sqlite3.Connection, client: ClaudeClient) -> tuple[int, int, float]:
    """The known-joke check's Claude layer over every unchecked original: one call per
    KNOWN_CLAUDE_MAX_PER_CALL jokes. Returns (checked, held now, API-equivalent cost).
    Raises ClaudeCallError (after the ledger row) and leaves them unchecked."""
    todo = unchecked(conn)
    if not todo:
        return 0, 0, 0.0
    verdicts, cost = known.claude_check(conn, client, [(jid, t) for _, jid, t in todo])
    held = known.apply_claude(conn, verdicts)
    conn.executemany(
        "UPDATE submissions SET claude_checked_at = strftime('%Y-%m-%dT%H:%M:%fZ', 'now') WHERE id = ?",
        [(sid,) for sid, _, _ in todo],
    )
    conn.commit()
    return len(todo), held, cost
