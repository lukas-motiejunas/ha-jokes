"""Claude critics: versioned instruction files, batched scoring, JSON scores.

A critic is `critics/<slug>/v<N>.md`: a front-matter block (name, model, tagline) and the
persona instructions. Code appends the fixed scoring contract (scale, topics, JSON), so a
persona edit can never break the output format.

Immutability rule (concept section 1, "Refine"): a version, once registered, is frozen. If
the file under an existing version changes, `sync_versions` refuses; save the edit as
v<N+1>.md instead. Old versions stay comparable forever.

Blindness towards critics too: a critic sees the normalised text and a per-call index
1..N in shuffled order, never a database id (ids correlate with batch, i.e. author).
"""

from __future__ import annotations

import hashlib
import random
import re
import sqlite3
from dataclasses import dataclass
from pathlib import Path

from . import config
from .claude_client import ClaudeCallError, ClaudeClient

BATCH_SIZE = 25  # jokes per call (concept section 5.3: ~39k overhead avoided, ~25 per call)

TOPICS = [
    "dad", "mum", "family", "marriage", "dating", "work", "money", "health", "death",
    "animals", "food", "tech", "law", "school", "wordplay", "absurd", "other",
]

SCORING_CONTRACT = """
How to score (this part is fixed by the lab and is the same for every critic):
- You get numbered jokes. Score EVERY joke from 1 to 5: 1 groan, 2 meh, 3 heh, 4 ha!, 5 dying.
- Score it as text on a screen, read once, with no delivery.
- Give each joke one topic from this list: {topics}.
- Give a reason of at most 12 words.
- Set flag_minor to true if the joke contains or implies sexual content involving minors.
- Return only the JSON the schema asks for; "i" is the joke's number.
""".strip()


def scores_schema() -> dict:
    return {
        "type": "object",
        "properties": {
            "scores": {
                "type": "array",
                "items": {
                    "type": "object",
                    "properties": {
                        "i": {"type": "integer"},
                        "score": {"type": "integer", "minimum": 1, "maximum": 5},
                        "topic": {"type": "string", "enum": TOPICS},
                        "reason": {"type": "string"},
                        "flag_minor": {"type": "boolean"},
                    },
                    "required": ["i", "score", "topic", "reason", "flag_minor"],
                },
            }
        },
        "required": ["scores"],
    }


@dataclass
class CriticFile:
    slug: str
    version: int
    name: str
    model: str
    tagline: str
    instructions: str
    sha256: str
    path: Path


_FM = re.compile(r"^---\s*\n(.*?)\n---\s*\n(.*)$", re.S)


def parse_file(path: Path) -> CriticFile:
    raw = path.read_text(encoding="utf-8")
    m = _FM.match(raw.replace("\r\n", "\n"))
    if not m:
        raise ValueError(f"{path}: missing front matter")
    meta = {}
    for line in m.group(1).splitlines():
        if ":" in line:
            k, v = line.split(":", 1)
            meta[k.strip()] = v.strip()
    for k in ("name", "model", "tagline"):
        if not meta.get(k):
            raise ValueError(f"{path}: front matter needs {k!r}")
    vm = re.fullmatch(r"v(\d+)\.md", path.name)
    if not vm:
        raise ValueError(f"{path}: file name must be v<N>.md")
    body = m.group(2).strip()
    return CriticFile(
        slug=path.parent.name, version=int(vm.group(1)), name=meta["name"], model=meta["model"],
        tagline=meta["tagline"], instructions=body,
        sha256=hashlib.sha256(raw.replace("\r\n", "\n").encode()).hexdigest(), path=path,
    )


class VersionChanged(RuntimeError):
    pass


def sync_versions(conn: sqlite3.Connection, critics_dir: Path | None = None) -> list[int]:
    """Register every critic file; refuse a changed file under an already-registered version."""
    critics_dir = critics_dir or config.CRITICS_DIR
    ids = []
    for path in sorted(critics_dir.glob("*/v*.md")):
        cf = parse_file(path)
        row = conn.execute(
            "SELECT id, sha256 FROM critic_versions WHERE slug = ? AND version = ?", (cf.slug, cf.version)
        ).fetchone()
        if row:
            if row["sha256"] != cf.sha256:
                raise VersionChanged(
                    f"{path} changed after v{cf.version} was registered. Versions are frozen: "
                    f"revert it and save the edit as v{cf.version + 1}.md."
                )
            ids.append(row["id"])
            continue
        ids.append(conn.execute(
            "INSERT INTO critic_versions(slug, version, name, model, tagline, sha256, instructions) VALUES (?,?,?,?,?,?,?)",
            (cf.slug, cf.version, cf.name, cf.model, cf.tagline, cf.sha256, cf.instructions),
        ).lastrowid)
    return ids


def system_prompt(instructions: str) -> str:
    return instructions + "\n\n" + SCORING_CONTRACT.format(topics=", ".join(TOPICS))


def pick_jokes(conn: sqlite3.Connection, cv_id: int, limit: int, rng: random.Random | None = None) -> list[sqlite3.Row]:
    """Unscored-by-this-version jokes, most-rated first (they are the ones that grade)."""
    rows = conn.execute(
        """SELECT j.id, j.text,
                  (SELECT COUNT(*) FROM ratings r WHERE r.joke_id = j.id AND r.outcome = 'score') AS n
           FROM jokes j
           WHERE j.status IN ('active', 'held', 'hidden', 'lab_only')
             AND NOT EXISTS (SELECT 1 FROM critic_scores c WHERE c.joke_id = j.id AND c.critic_version_id = ?)""",
        (cv_id,),
    ).fetchall()
    rng = rng or random.Random()
    rows = list(rows)
    rng.shuffle(rows)
    rows.sort(key=lambda r: -r["n"])
    return rows[:limit]


@dataclass
class RunResult:
    run_id: int
    scored: int
    cost_usd: float
    flagged: int


def run_critic(conn: sqlite3.Connection, client: ClaudeClient, cv_id: int, limit: int = BATCH_SIZE,
               max_budget_usd: float = 0.10, rng: random.Random | None = None) -> RunResult:
    cv = conn.execute("SELECT * FROM critic_versions WHERE id = ?", (cv_id,)).fetchone()
    if not cv:
        raise KeyError(f"critic version {cv_id} not found")
    jokes = pick_jokes(conn, cv_id, limit, rng)
    run_id = conn.execute(
        "INSERT INTO critic_runs(critic_version_id, jokes_requested) VALUES (?, ?)", (cv_id, len(jokes))
    ).lastrowid
    conn.commit()
    scored = flagged = 0
    cost = 0.0
    sp = system_prompt(cv["instructions"])
    try:
        for start in range(0, len(jokes), BATCH_SIZE):
            chunk = jokes[start:start + BATCH_SIZE]
            prompt = "Score these jokes.\n\n" + "\n".join(f"[{k}] {j['text']}" for k, j in enumerate(chunk, 1))
            res = client.call(
                prompt=prompt, system_prompt=sp, model=cv["model"], purpose="critic",
                detail=f"critic {cv['name']} v{cv['version']} \u00b7 {len(chunk)} jokes",
                json_schema=scores_schema(), max_budget_usd=max_budget_usd,
                critic_version_id=cv_id, n_items=len(chunk),
            )
            cost += res.cost_usd
            by_i = {}
            for s in res.data.get("scores", []):
                if isinstance(s, dict) and isinstance(s.get("i"), int) and 1 <= s["i"] <= len(chunk):
                    by_i[s["i"]] = s
            for k, j in enumerate(chunk, 1):
                s = by_i.get(k)
                if not s or not isinstance(s.get("score"), int) or not 1 <= s["score"] <= 5:
                    continue  # missing or malformed: left unscored, picked up by the next run
                topic = s.get("topic") if s.get("topic") in TOPICS else "other"
                conn.execute(
                    """INSERT OR IGNORE INTO critic_scores(critic_version_id, joke_id, run_id, llm_call_id, score, reason, topic)
                       VALUES (?,?,?,?,?,?,?)""",
                    (cv_id, j["id"], run_id, res.call_id, s["score"], str(s.get("reason", ""))[:200], topic),
                )
                scored += 1
                if s.get("flag_minor") is True:
                    # Second net for the one hard line: purge the text, keep the row for counts.
                    conn.execute(
                        "UPDATE jokes SET status = 'removed', text = '[removed: flagged as sexual content involving minors]' WHERE id = ?",
                        (j["id"],),
                    )
                    flagged += 1
            conn.commit()
    except ClaudeCallError as e:
        conn.execute(
            "UPDATE critic_runs SET status='failed', jokes_scored=?, error=?, finished_at=strftime('%Y-%m-%dT%H:%M:%fZ','now') WHERE id=?",
            (scored, str(e), run_id),
        )
        conn.commit()
        raise
    conn.execute(
        "UPDATE critic_runs SET status='done', jokes_scored=?, finished_at=strftime('%Y-%m-%dT%H:%M:%fZ','now') WHERE id=?",
        (scored, run_id),
    )
    conn.commit()
    return RunResult(run_id=run_id, scored=scored, cost_usd=cost, flagged=flagged)
