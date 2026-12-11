"""Load the human control jokes (seed/human_jokes.json) into the pool.

Every joke in that file is public domain, verbatim from a cited Project Gutenberg book
(see the file's `method` and `sources`). The citation is stored per joke in
jokes.source_ref and shown in the lab and on the reveal, never before a joke is rated.
"""

from __future__ import annotations

import json
import sqlite3
from pathlib import Path

from . import config, pool


def load_human_seed(conn: sqlite3.Connection, path: Path | None = None) -> pool.IntakeReport:
    path = path or (config.SEED_DIR / "human_jokes.json")
    data = json.loads(path.read_text(encoding="utf-8"))
    sources = {s["id"]: s for s in data["sources"]}
    texts, refs = [], []
    for j in data["jokes"]:
        s = sources[j["source_id"]]
        texts.append(j["text"])
        refs.append(f'{s["title"]}, {s["author"]} ({s["published"]}). {s["url"]}')
    sid = pool.source_id(conn, "human-pd")
    bid = conn.execute(
        "INSERT INTO batches(source_id, engine, prompt_version, requested, status) VALUES (?, 'seed:gutenberg', NULL, ?, 'running')",
        (sid, len(texts)),
    ).lastrowid
    rep = pool.intake(conn, texts, "human-pd", batch_id=bid, refs=refs)
    conn.execute(
        """UPDATE batches SET made=?, kept=?, duplicates=?, over_length=?, held=?, known=?, dropped_hard=?, status='done',
             finished_at=strftime('%Y-%m-%dT%H:%M:%fZ','now') WHERE id=?""",
        (rep.made, rep.kept, rep.duplicates, rep.over_length, rep.held, rep.known, rep.dropped_hard, bid),
    )
    return rep
