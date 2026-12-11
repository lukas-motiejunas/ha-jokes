"""The joke pool: sources, intake and the train/holdout split.

Intake order for every joke from every source (concept section 1, "Intake"):
  normalise -> hard block (dropped, counted, never stored) -> dedup -> length cap
  (stored as 'lab_only') -> denylist (stored as 'held') -> known-joke check, local layer
  (stored as 'held', hold_reason 'known'; known.py) -> 'active' (raters can see it).
The Claude layer of the known-joke check runs after intake, once per batch
(generators.run_batch), because it is one call for the whole batch.
"""

from __future__ import annotations

import hashlib
import sqlite3
from dataclasses import dataclass, field

from . import config, known, safety
from .normalise import dedup_key, normalise

# The known authors. `kind` drives self-preference; `label` is what the reveal shows.
SOURCES = {
    "human-pd": ("human", "human, public domain"),
    "human-owner": ("human", "human, written for Ha?"),
    # A friend's ORIGINAL, sent through /submit/<code> (submit.py). Never the invite's label:
    # who sent it is the lab's business, and the reveal shows only this.
    "human-friend": ("human", "human, a friend of Ha?"),
    "claude-haiku": ("claude", "claude haiku"),
    "claude-sonnet": ("claude", "claude sonnet"),
    "claude-opus": ("claude", "claude opus"),
    "qwen-abliterated": ("local", "qwen, uncensored"),
    "qwen-stock": ("local", "qwen, stock"),
    "fake": ("local", "fake engine"),
}


def source_id(conn: sqlite3.Connection, name: str) -> int:
    if name not in SOURCES:
        raise KeyError(f"unknown source {name!r}; add it to pool.SOURCES")
    kind, label = SOURCES[name]
    row = conn.execute("SELECT id FROM sources WHERE name = ?", (name,)).fetchone()
    if row:
        return row["id"]
    return conn.execute("INSERT INTO sources(kind, name, label) VALUES (?, ?, ?)", (kind, name, label)).lastrowid


def split_for(norm_key: str) -> str:
    """Deterministic 70/30 split from the text itself, stable as the pool grows.

    Keyed on the dedup key (not the row id) so the split cannot correlate with insertion
    order, which correlates with the batch and therefore with the author.
    """
    h = int(hashlib.sha256(("split:" + norm_key).encode()).hexdigest(), 16)
    return "holdout" if h % 100 < config.HOLDOUT_PERCENT else "train"


@dataclass
class IntakeReport:
    made: int = 0
    kept: int = 0
    duplicates: int = 0
    over_length: int = 0
    held: int = 0
    known: int = 0
    dropped_hard: int = 0
    joke_ids: list[int] = field(default_factory=list)


def intake(conn: sqlite3.Connection, texts: list[str], source: str, batch_id: int | None = None,
           refs: list[str | None] | None = None) -> IntakeReport:
    """Run texts through the intake pipeline and insert survivors. Commits nothing itself."""
    sid = source_id(conn, source)
    rep = IntakeReport()
    matcher = known.matcher_for(conn)  # the pool as it is now; each new joke is added below
    exempt = source in known.EXEMPT_SOURCES
    denylist = safety.load_denylist()
    seen: set[str] = set()
    for i, raw in enumerate(texts):
        rep.made += 1
        text = normalise(raw)
        if not text:
            rep.duplicates += 1  # an empty line is nothing new
            continue
        if safety.is_hard_blocked(text):
            rep.dropped_hard += 1  # count only; the text goes nowhere
            continue
        key = dedup_key(text)
        if key in seen or conn.execute("SELECT 1 FROM jokes WHERE norm_key = ?", (key,)).fetchone():
            rep.duplicates += 1
            continue
        seen.add(key)
        matches = matcher.check(text)
        hold_reason = None
        if len(text) > config.MAX_JOKE_CHARS:
            status = "lab_only"
            rep.over_length += 1
        elif safety.held_reason(text, denylist):
            status, hold_reason = "held", "denylist"
            rep.held += 1
        elif matches and not exempt:
            status, hold_reason = "held", "known"
            rep.known += 1
        else:
            status = "active"
            rep.kept += 1
        ref = refs[i] if refs else None
        jid = conn.execute(
            "INSERT INTO jokes(batch_id, source_id, text, norm_key, status, hold_reason, split, source_ref) VALUES (?,?,?,?,?,?,?,?)",
            (batch_id, sid, text, key, status, hold_reason, split_for(key), ref),
        ).lastrowid
        known.record(conn, jid, matches)
        matcher.add(jid, text)
        rep.joke_ids.append(jid)
    return rep
