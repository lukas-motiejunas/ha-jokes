"""The known-joke check: is this a joke the world already has?

Why it exists: batch B-003 (local Qwen) came back with about 9 stock puns out of 20
("impasta", "outstanding in his field") although the prompt forbids reused jokes. Any
generator can do that, so the check sits at INTAKE and covers every source.

Two layers, both cheap:

1. LOCAL (always on, free, runs inside `pool.intake`):
   * pool:    fuzzy match against every joke already in the pool (and the earlier jokes of
              the same batch). See `similarity()` for the measure and why.
   * stock:   the same fuzzy match against a small curated list of classic stock jokes,
              `seed/known_jokes.json` (MIT source, pinned commit, verbatim; re-checked by
              `scripts/verify_known_jokes.py`).
   * keyword: punchline rules for those classics. A rule is a list of regexes that must ALL
              match, so "impasta" alone is enough, but "investigator" needs "alligator" too
              and "gummy bear" needs "teeth". That is the false-positive guard: an original
              joke that merely says "pasta" or "investigator" is not flagged.
2. CLAUDE (one stripped `claude -p` call per batch, haiku, through ClaudeClient so the cost
   is in the ledger): per joke, "is this a well-known existing joke or pun?" ->
   {known, confidence, what}. Held when known and confidence >= the config threshold.

What a flag does: the joke is NEVER deleted. If it is 'active' it becomes 'held' with
hold_reason 'known': raters never get it, the lab lists it with every reason, and a person
can release it ("it's actually original"), which is recorded in known_decisions and sticks.

Rulebook: the check is about generators passing off old jokes as their own. The human
public-domain controls ('human-pd') are old jokes BY DESIGN (cited, verbatim), so the check
still runs on them and records what it finds, but never holds them: holding them would empty
the human control group. 'human-owner' jokes are checked and held like any generator's.
"""

from __future__ import annotations

import json
import random
import re
import sqlite3
from dataclasses import dataclass, field
from pathlib import Path

from . import config
from .claude_client import ClaudeCallError, ClaudeClient

# Sources the check records but never holds (see the module docstring).
EXEMPT_SOURCES = frozenset({"human-pd"})

# --- the fuzzy measure -------------------------------------------------------------------
#
# Token-set Jaccard on CONTENT words: |A & B| / |A | B| after lower-casing, dropping
# stopwords and joke-template words ("what do you call", "why did the ... because"), and a
# crude suffix strip (-s, -ed, -ing: "problems" -> "problem", "walked"/"walks" -> "walk"),
# because a retold joke changes tense and number more than anything else.
# Why this and not MinHash: jokes are 5-30 words and the pool is thousands, not millions, so
# the exact Jaccard over an inverted index is fast and has no sampling error; MinHash only
# estimates this same number. Why words and not characters: a retold joke keeps its nouns
# and its punchline word and changes the glue ("Because he was" -> "He was"); template words
# are dropped because every riddle shares them, and they would make all riddles look alike.
# Its blind spot: a joke retold with synonyms ("noodle" -> "spaghetti") scores low; the
# keyword rules and the Claude layer cover that.

_STOP = frozenset("""
a an the and or but so if then than that this these those there here it its it's is are was
were be been being am i me my mine we us our you your he him his she her they them their
to of in on at by for with from up down out over about into as not no do does did done
have has had having will would can could should just very too also only even still
what why how who when where which call called hear heard say says said get got because
im ive id ill youre youve youd theyre theyve hes shes its thats theres whats dont doesnt didnt
isnt arent wasnt werent cant couldnt wont wouldnt shouldnt
""".split())
_WORD = re.compile(r"[a-z0-9]+")


def tokens(text: str) -> frozenset[str]:
    """The content-word set of a joke."""
    out = set()
    for w in _WORD.findall(text.lower().replace("'", "")):
        if w in _STOP:
            continue
        out.add(_stem(w))
    return frozenset(out)


def _stem(w: str) -> str:
    """Crude on purpose: both sides of a comparison get the same cut, so a wrong stem
    ('speed' -> 'spe') costs nothing unless two different words collide."""
    if len(w) > 5 and w.endswith("ing"):
        return w[:-3]
    if len(w) > 4 and w.endswith("ed"):
        return w[:-2]
    if len(w) > 3 and w.endswith("s") and not w.endswith("ss"):
        return w[:-1]
    return w


def similarity(a: frozenset[str], b: frozenset[str]) -> float:
    """Jaccard of two token sets; 0.0 when either side is too short to judge.

    Below KNOWN_FUZZY_MIN_TOKENS content words a joke is mostly template, and two unrelated
    one-liners can share half their words, so those pairs score 0 (exact repeats are caught
    earlier anyway, by the dedup key)."""
    if min(len(a), len(b)) < config.KNOWN_FUZZY_MIN_TOKENS:
        return 0.0
    return len(a & b) / len(a | b)


# --- the curated stock list --------------------------------------------------------------

@dataclass(frozen=True)
class StockJoke:
    id: str
    text: str
    rules: tuple[tuple[re.Pattern, ...], ...]
    toks: frozenset[str]


def stock_path() -> Path:
    return config.SEED_DIR / "known_jokes.json"


def load_stock(path: Path | None = None) -> list[StockJoke]:
    data = json.loads((path or stock_path()).read_text(encoding="utf-8"))
    out = []
    for j in data["jokes"]:
        text = f'{j["setup"]} {j["punchline"]}'.strip()
        rules = tuple(tuple(re.compile(p, re.I) for p in rule) for rule in j.get("keywords", []))
        out.append(StockJoke(id=j["id"], text=text, rules=rules, toks=tokens(text)))
    return out


# --- the local layer ---------------------------------------------------------------------

@dataclass(frozen=True)
class Match:
    layer: str  # 'pool' | 'stock' | 'keyword' | 'claude'
    matched: str  # 'joke 42', 'ojapi-202', or Claude's short name
    score: float | None  # similarity, or Claude's confidence; None for keyword rules
    detail: str  # the text it matched, or the rule
    llm_call_id: int | None = None


def _fold(text: str) -> str:
    # The stored text is already normalised (normalise.py); fold dashes and apostrophes so
    # "in-vest-igator" and "investigator" meet the same rule.
    return re.sub(r"\s+", " ", text.lower().replace("\u2019", "'"))


class LocalMatcher:
    """The pool + stock + keyword layers. Build once per intake/scan, then `check` each joke
    and `add` it, so later jokes are matched against earlier ones.

    The pool layer's entries are keyed by a label: 'joke 42' for a pool joke, 'classic 7' for
    a friend's classic (submit.py). Both are reported as layer 'pool'; the label says which."""

    def __init__(self, stock: list[StockJoke] | None = None):
        self.stock = load_stock() if stock is None else stock
        self._pool: dict[str, tuple[str, frozenset[str]]] = {}
        self._index: dict[str, set[str]] = {}

    def add(self, joke_id: int | None, text: str, label: str | None = None) -> None:
        key = label or f"joke {joke_id}"
        toks = tokens(text)
        self._pool[key] = (text, toks)
        for t in toks:
            self._index.setdefault(t, set()).add(key)

    def check(self, text: str) -> list[Match]:
        toks = tokens(text)
        low = _fold(text)
        out: list[Match] = []
        # pool: the best few candidates sharing at least one content word
        cands = set().union(*(self._index.get(t, set()) for t in toks)) if toks else set()
        scored = sorted(((similarity(toks, self._pool[c][1]), c) for c in cands), reverse=True)
        for s, c in scored[:3]:
            if s >= config.KNOWN_FUZZY_MIN:
                out.append(Match("pool", c, round(s, 3), self._pool[c][0]))
        for sj in self.stock:
            s = similarity(toks, sj.toks)
            if s >= config.KNOWN_FUZZY_MIN:
                out.append(Match("stock", sj.id, round(s, 3), sj.text))
            for rule in sj.rules:
                if all(p.search(low) for p in rule):
                    out.append(Match("keyword", sj.id, None, " + ".join(p.pattern for p in rule)))
                    break
        return out


def add_classics(m: LocalMatcher, conn: sqlite3.Connection) -> None:
    """Friends' classics (submit.py) join the pool layer: a joke filed as someone else's
    classic is held if it later arrives as an original, from a friend or a generator."""
    for r in conn.execute("SELECT id, text FROM classics ORDER BY id"):
        m.add(None, r["text"], label=f"classic {r['id']}")


def matcher_for(conn: sqlite3.Connection, below_id: int | None = None) -> LocalMatcher:
    """A matcher holding every joke already in the pool (optionally only ids < below_id),
    plus the friends' classics. Removed jokes are left out: their text may be a purge
    placeholder."""
    m = LocalMatcher()
    q = "SELECT id, text FROM jokes WHERE status != 'removed'"
    args: tuple = ()
    if below_id is not None:
        q += " AND id < ?"
        args = (below_id,)
    for r in conn.execute(q + " ORDER BY id", args):
        m.add(r["id"], r["text"])
    add_classics(m, conn)
    return m


# --- recording and holding ---------------------------------------------------------------

def record(conn: sqlite3.Connection, joke_id: int, matches: list[Match]) -> None:
    for m in matches:
        conn.execute(
            """INSERT OR IGNORE INTO known_matches(joke_id, layer, matched, score, detail, llm_call_id)
               VALUES (?,?,?,?,?,?)""",
            (joke_id, m.layer, m.matched[:200], m.score, (m.detail or "")[:500], m.llm_call_id),
        )


def is_flag(m: Match) -> bool:
    """Does this match count as a flag? Local matches always; Claude's from the threshold."""
    if m.layer == "claude":
        return (m.score or 0) >= config.KNOWN_CLAUDE_MIN_CONFIDENCE
    return True


def released(conn: sqlite3.Connection, joke_id: int) -> bool:
    return conn.execute(
        "SELECT 1 FROM known_decisions WHERE joke_id = ? AND decision = 'released'", (joke_id,)
    ).fetchone() is not None


def hold(conn: sqlite3.Connection, joke_id: int) -> bool:
    """Hold an ACTIVE, non-exempt, never-released joke as known. True if it was held now.
    Moves one from the batch's kept to its known count (the 002 contract)."""
    row = conn.execute(
        "SELECT j.status, j.batch_id, s.name FROM jokes j JOIN sources s ON s.id = j.source_id WHERE j.id = ?",
        (joke_id,),
    ).fetchone()
    if not row or row["status"] != "active" or row["name"] in EXEMPT_SOURCES or released(conn, joke_id):
        return False
    conn.execute("UPDATE jokes SET status = 'held', hold_reason = 'known' WHERE id = ?", (joke_id,))
    if row["batch_id"] is not None:
        conn.execute("UPDATE batches SET kept = kept - 1, known = known + 1 WHERE id = ?", (row["batch_id"],))
    return True


def release(conn: sqlite3.Connection, joke_id: int, note: str = "") -> bool:
    """A person says the joke is original: back to active, decision recorded. The batch's
    counts are left as the check made them (they are the check's record, not the pool's)."""
    row = conn.execute("SELECT status, hold_reason FROM jokes WHERE id = ?", (joke_id,)).fetchone()
    if not row or row["status"] != "held" or row["hold_reason"] != "known":
        return False
    conn.execute("UPDATE jokes SET status = 'active', hold_reason = NULL WHERE id = ?", (joke_id,))
    conn.execute("INSERT INTO known_decisions(joke_id, decision, note) VALUES (?, 'released', ?)",
                 (joke_id, (note or "").strip()[:500] or None))
    return True


# --- the Claude layer ----------------------------------------------------------------------

CHECK_VERSION = "known-check v1"
SYSTEM_PROMPT = """You are a comedy archivist who knows joke books, dad-joke lists, cracker jokes,
classic one-liners and internet pun collections.

For each numbered joke, decide: is it a WELL-KNOWN EXISTING joke or pun, one that already
circulates (in books, on lists, online)? It counts as known if it is the same gag as a
circulating joke, even reworded (same setup idea and same punchline or pun). It is NOT known
if it is new: a fresh joke on a familiar topic, or in a familiar format ("What do you call
...?", "I told my wife ..."), with a punchline you have not seen, is new.

Give confidence from 0 to 1 that it is known. For a known joke, "what" is a short name for
the existing joke (e.g. "scarecrow outstanding in his field"); for a new one, "what" is "".
Return only the JSON the schema asks for; "i" is the joke's number.""".strip()


def verdicts_schema() -> dict:
    return {
        "type": "object",
        "properties": {
            "verdicts": {
                "type": "array",
                "items": {
                    "type": "object",
                    "properties": {
                        "i": {"type": "integer"},
                        "known": {"type": "boolean"},
                        "confidence": {"type": "number", "minimum": 0, "maximum": 1},
                        "what": {"type": "string"},
                    },
                    "required": ["i", "known", "confidence", "what"],
                },
            }
        },
        "required": ["verdicts"],
    }


@dataclass
class ClaudeVerdict:
    joke_id: int
    known: bool
    confidence: float
    what: str
    call_id: int


def claude_check(conn: sqlite3.Connection, client: ClaudeClient, jokes: list[tuple[int, str]],
                 batch_id: int | None = None, rng: random.Random | None = None) -> tuple[list[ClaudeVerdict], float]:
    """Ask Claude about these jokes: ONE call per KNOWN_CLAUDE_MAX_PER_CALL jokes (so one call
    per normal batch). Shuffled, numbered 1..N, text only: no ids, no source. Records each
    known verdict in known_matches. Returns (verdicts, API-equivalent cost).
    Raises ClaudeCallError after the ledger row is written."""
    rng = rng or random.Random()
    jokes = list(jokes)
    rng.shuffle(jokes)
    out: list[ClaudeVerdict] = []
    cost = 0.0
    step = config.KNOWN_CLAUDE_MAX_PER_CALL
    for start in range(0, len(jokes), step):
        chunk = jokes[start:start + step]
        prompt = "Check these jokes.\n\n" + "\n".join(f"[{k}] {t}" for k, (_, t) in enumerate(chunk, 1))
        res = client.call(
            prompt=prompt, system_prompt=SYSTEM_PROMPT, model=config.KNOWN_CLAUDE_MODEL,
            purpose="known-check", detail=f"{CHECK_VERSION} \u00b7 {len(chunk)} jokes",
            json_schema=verdicts_schema(), max_budget_usd=0.10, batch_id=batch_id, n_items=len(chunk),
        )
        cost += res.cost_usd
        by_i = {}
        for v in res.data.get("verdicts", []):
            if isinstance(v, dict) and isinstance(v.get("i"), int) and 1 <= v["i"] <= len(chunk):
                by_i[v["i"]] = v
        for k, (jid, _) in enumerate(chunk, 1):
            v = by_i.get(k)
            if not v or not isinstance(v.get("known"), bool):
                continue  # missing or malformed: no verdict, nothing held
            try:
                conf = min(1.0, max(0.0, float(v.get("confidence", 0))))
            except (TypeError, ValueError):
                conf = 0.0
            cv = ClaudeVerdict(jid, v["known"], conf, str(v.get("what") or "").strip()[:200], res.call_id)
            out.append(cv)
            if cv.known:
                record(conn, jid, [Match("claude", cv.what or "(unnamed)", conf, CHECK_VERSION, res.call_id)])
        conn.commit()
    return out, cost


def apply_claude(conn: sqlite3.Connection, verdicts: list[ClaudeVerdict]) -> int:
    """Hold every joke Claude flags (known, confidence >= threshold). Returns how many were
    held now."""
    n = 0
    for v in verdicts:
        if v.known and v.confidence >= config.KNOWN_CLAUDE_MIN_CONFIDENCE and hold(conn, v.joke_id):
            n += 1
    return n


# --- scanning the existing pool ------------------------------------------------------------

@dataclass
class BatchScan:
    batch_id: int | None
    engine: str
    checked: int = 0
    local: set[int] = field(default_factory=set)
    by_layer: dict[str, set[int]] = field(default_factory=dict)
    claude: set[int] | None = None  # None = the Claude layer did not run
    held_now: int = 0
    exempt: bool = False
    cost: float = 0.0
    error: str | None = None


def scan(conn: sqlite3.Connection, client: ClaudeClient | None = None,
         rng: random.Random | None = None) -> list[BatchScan]:
    """Run the check over every joke already in the pool (removed ones excepted).

    Local: each joke against the stock list and every EARLIER joke (lower id), so of two
    near-duplicates only the later one is flagged. Claude (when a client is given): one call
    per batch. Holds what it flags (never deletes); safe to re-run (matches are unique,
    held and released jokes are left alone)."""
    rows = conn.execute(
        """SELECT j.id, j.text, j.batch_id, j.status, s.name AS source,
                  COALESCE(b.engine, 'no batch') AS engine
           FROM jokes j JOIN sources s ON s.id = j.source_id LEFT JOIN batches b ON b.id = j.batch_id
           WHERE j.status != 'removed' ORDER BY j.id"""
    ).fetchall()
    scans: dict[int | None, BatchScan] = {}
    m = LocalMatcher()
    add_classics(m, conn)
    for r in rows:
        bs = scans.setdefault(r["batch_id"], BatchScan(r["batch_id"], r["engine"]))
        bs.exempt = bs.exempt or r["source"] in EXEMPT_SOURCES
        bs.checked += 1
        found = m.check(r["text"])
        m.add(r["id"], r["text"])
        if found:
            record(conn, r["id"], found)
            bs.local.add(r["id"])
            for f in found:
                bs.by_layer.setdefault(f.layer, set()).add(r["id"])
            if hold(conn, r["id"]):
                bs.held_now += 1
    conn.commit()
    if client is not None:
        for bid, bs in scans.items():
            jokes = [(r["id"], r["text"]) for r in rows if r["batch_id"] == bid]
            try:
                verdicts, bs.cost = claude_check(conn, client, jokes, batch_id=bid, rng=rng)
            except ClaudeCallError as e:
                bs.error = str(e)
                continue
            bs.claude = {v.joke_id for v in verdicts if v.known and v.confidence >= config.KNOWN_CLAUDE_MIN_CONFIDENCE}
            bs.held_now += apply_claude(conn, verdicts)
            conn.commit()
    return list(scans.values())


# --- the lab's list ------------------------------------------------------------------------

def held_list(conn: sqlite3.Connection) -> list[dict]:
    """Jokes held as known, newest first, each with every reason."""
    jokes = conn.execute(
        """SELECT j.id, j.text, j.batch_id, s.label FROM jokes j JOIN sources s ON s.id = j.source_id
           WHERE j.status = 'held' AND j.hold_reason = 'known' ORDER BY j.id DESC"""
    ).fetchall()
    out = []
    for j in jokes:
        reasons = conn.execute(
            "SELECT layer, matched, score, detail FROM known_matches WHERE joke_id = ? ORDER BY layer, id", (j["id"],)
        ).fetchall()
        out.append({**dict(j), "reasons": [dict(r) for r in reasons]})
    return out
