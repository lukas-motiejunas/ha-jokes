"""The rater side: invites, raters, impressions, ratings, reports and joke assignment.

Blindness contract (concept section 3.6): what leaves this module for a rater is the joke
TEXT and an opaque random impression token. Never a joke id, batch, source or timestamp.
tests/test_blind.py checks the rendered pages and the JSON for leaks.

Progress contract: a round is config.ROUND_SIZE 1-5 scores. "Didn't get it", Skip and
Report are recorded and never show that joke again, but they do not advance the round
(the reveal needs scores to correlate).
"""

from __future__ import annotations

import random
import secrets
import sqlite3
from dataclasses import dataclass

from . import config

REPORT_REASONS = {
    "hate": "Slur or hateful content",
    "harassment": "Harasses a real person",
    "minors": "Sexual content involving minors",
    "other": "Something else",
}


# --- invites and raters ---------------------------------------------------------------

def create_invite(conn: sqlite3.Connection, label: str, code: str | None = None) -> str:
    """One invite = one link that lets its holder rate AND submit jokes (/submit/<code>), so
    the code is a capability: 12 random bytes (16 characters). Codes made before 2026-12-11
    were 6 bytes; they keep working."""
    code = code or secrets.token_urlsafe(12)
    conn.execute("INSERT INTO invites(code, label) VALUES (?, ?)", (code, label))
    return code


def join(conn: sqlite3.Connection, code: str) -> str | None:
    """A new rater id for a valid invite code, else None."""
    row = conn.execute("SELECT code FROM invites WHERE code = ? AND revoked = 0", (code,)).fetchone()
    if not row:
        return None
    rid = secrets.token_urlsafe(16)
    conn.execute("INSERT INTO raters(id, invite_code) VALUES (?, ?)", (rid, code))
    return rid


def rater_exists(conn: sqlite3.Connection, rater_id: str | None) -> bool:
    if not rater_id:
        return False
    return conn.execute("SELECT 1 FROM raters WHERE id = ?", (rater_id,)).fetchone() is not None


# --- progress -------------------------------------------------------------------------

@dataclass
class Progress:
    scored: int  # all-time 1-5 scores
    round_done: int  # scores in the current round, 0..ROUND_SIZE-1 (ROUND_SIZE when complete)
    reveal_ready: bool

    @property
    def position(self) -> int:
        """The 1-based number of the joke on screen ('Joke 7 of 20')."""
        return min(self.round_done + 1, config.ROUND_SIZE)

    @property
    def to_go(self) -> int:
        return config.ROUND_SIZE - self.round_done


def progress(conn: sqlite3.Connection, rater_id: str) -> Progress:
    n = conn.execute(
        "SELECT COUNT(*) FROM ratings WHERE rater_id = ? AND outcome = 'score'", (rater_id,)
    ).fetchone()[0]
    rounds = n // config.ROUND_SIZE
    done = n - rounds * config.ROUND_SIZE
    return Progress(scored=n, round_done=done, reveal_ready=n >= config.ROUND_SIZE)


# --- assignment -----------------------------------------------------------------------

def _seen_ids(conn: sqlite3.Connection, rater_id: str) -> set[int]:
    """Jokes this rater must not get: rated, reported, or submitted through the same invite
    (a friend never rates their own jokes; with a shared group invite, nobody in the group
    rates the group's own submissions)."""
    rows = conn.execute(
        """SELECT joke_id FROM ratings WHERE rater_id = ?
           UNION SELECT joke_id FROM reports WHERE rater_id = ?
           UNION SELECT s.joke_id FROM submissions s JOIN raters r ON r.invite_code = s.invite_code
                 WHERE r.id = ? AND s.joke_id IS NOT NULL""",
        (rater_id, rater_id, rater_id),
    ).fetchall()
    return {r[0] for r in rows}


def pick_joke(conn: sqlite3.Connection, rater_id: str, rng: random.Random | None = None) -> int | None:
    """Concept section 3.3: never twice; fewest ratings first; sources balanced per round.

    Balance: choose the author kind the rater has seen least in this round (among kinds
    that still have unseen jokes), then the joke of that kind with the fewest scores,
    random tie-breaks. The kind is used only server-side; it never reaches the page.
    """
    rng = rng or random.Random()
    seen = _seen_ids(conn, rater_id)
    rows = conn.execute(
        """SELECT j.id, s.kind,
                  (SELECT COUNT(*) FROM ratings r WHERE r.joke_id = j.id AND r.outcome = 'score') AS n
           FROM jokes j JOIN sources s ON s.id = j.source_id
           WHERE j.status = 'active'"""
    ).fetchall()
    cands = [r for r in rows if r["id"] not in seen]
    if not cands:
        return None
    p = progress(conn, rater_id)
    recent = conn.execute(
        """SELECT s.kind, COUNT(*) FROM ratings r JOIN jokes j ON j.id = r.joke_id
           JOIN sources s ON s.id = j.source_id
           WHERE r.rater_id = ? AND r.outcome = 'score'
           AND r.id IN (SELECT id FROM ratings WHERE rater_id = ? AND outcome = 'score'
                        ORDER BY id DESC LIMIT ?)
           GROUP BY s.kind""",
        (rater_id, rater_id, max(p.round_done, 0)),
    ).fetchall()
    seen_kind = {k: c for k, c in recent}
    kinds = sorted({r["kind"] for r in cands})
    low = min(seen_kind.get(k, 0) for k in kinds)
    kind = rng.choice([k for k in kinds if seen_kind.get(k, 0) == low])
    pool = [r for r in cands if r["kind"] == kind]
    fewest = min(r["n"] for r in pool)
    return rng.choice([r["id"] for r in pool if r["n"] == fewest])


def current_impression(conn: sqlite3.Connection, rater_id: str) -> tuple[str, str] | None:
    """(token, text) on screen for this rater, creating one if needed. None = pool empty.

    An unanswered impression is reused, so reloading the page shows the same joke.
    """
    row = conn.execute(
        """SELECT i.token, j.text FROM impressions i JOIN jokes j ON j.id = i.joke_id
           WHERE i.rater_id = ? AND i.answered_at IS NULL AND j.status = 'active'
           ORDER BY i.created_at DESC LIMIT 1""",
        (rater_id,),
    ).fetchone()
    if row:
        return row["token"], row["text"]
    jid = pick_joke(conn, rater_id)
    if jid is None:
        return None
    token = secrets.token_urlsafe(16)
    conn.execute("INSERT INTO impressions(token, rater_id, joke_id) VALUES (?, ?, ?)", (token, rater_id, jid))
    text = conn.execute("SELECT text FROM jokes WHERE id = ?", (jid,)).fetchone()["text"]
    return token, text


class BadToken(ValueError):
    pass


def _open_impression(conn: sqlite3.Connection, rater_id: str, token: str) -> int:
    row = conn.execute(
        "SELECT joke_id FROM impressions WHERE token = ? AND rater_id = ? AND answered_at IS NULL",
        (token, rater_id),
    ).fetchone()
    if not row:
        raise BadToken("unknown or already answered")
    return row["joke_id"]


def _close(conn: sqlite3.Connection, token: str) -> None:
    conn.execute(
        "UPDATE impressions SET answered_at = strftime('%Y-%m-%dT%H:%M:%fZ', 'now') WHERE token = ?", (token,)
    )


def answer(conn: sqlite3.Connection, rater_id: str, token: str, action: str) -> None:
    """action: '1'..'5', 'didnt' or 'skip'."""
    jid = _open_impression(conn, rater_id, token)
    if action in {"1", "2", "3", "4", "5"}:
        outcome, score = "score", int(action)
    elif action == "didnt":
        outcome, score = "didnt_get", None
    elif action == "skip":
        outcome, score = "skip", None
    else:
        raise ValueError(f"unknown action {action!r}")
    conn.execute(
        "INSERT INTO ratings(rater_id, joke_id, outcome, score) VALUES (?, ?, ?, ?)",
        (rater_id, jid, outcome, score),
    )
    _close(conn, token)


def report(conn: sqlite3.Connection, rater_id: str, token: str, reason: str) -> None:
    """Hide for this rater at once; hide for everyone after AUTO_HIDE_REPORTS reporters."""
    if reason not in REPORT_REASONS:
        raise ValueError(f"unknown reason {reason!r}")
    jid = _open_impression(conn, rater_id, token)
    conn.execute("INSERT INTO reports(rater_id, joke_id, reason) VALUES (?, ?, ?)", (rater_id, jid, reason))
    _close(conn, token)
    n = conn.execute(
        "SELECT COUNT(DISTINCT rater_id) FROM reports WHERE joke_id = ? AND resolved IS NULL", (jid,)
    ).fetchone()[0]
    # ASSUMED: a single "minors" report hides the joke for everyone at once (the one line
    # that holds everywhere); other reasons wait for AUTO_HIDE_REPORTS reporters.
    if n >= config.AUTO_HIDE_REPORTS or reason == "minors":
        conn.execute("UPDATE jokes SET status = 'hidden' WHERE id = ? AND status = 'active'", (jid,))
