"""Read-side numbers for the lab and the reveal. All computed from the database, no caching.

Which jokes each number uses (the rulebook, concept sections 3.3-3.5):
  * leaderboard: jokes with n >= GRADE_MIN_N in the HOLDOUT split only;
  * disagreement table: the same threshold, TRAIN split only (it is the tuning view, and
    the person tuning must never read held-out jokes one by one);
  * human score for rho: the shrunken mean; for MAE and gaps: the raw mean;
  * "verified funny": n >= VERIFIED_MIN_N and lower 95% CI >= VERIFIED_MIN_LOWER_CI.
"""

from __future__ import annotations

import sqlite3
from collections import Counter, defaultdict
from dataclasses import dataclass, field
from statistics import fmean

from . import config, metrics


@dataclass
class JokeStat:
    id: int
    text: str
    status: str
    split: str
    source_name: str
    source_kind: str
    source_label: str
    source_ref: str | None
    scores: list[int] = field(default_factory=list)
    by_rater: dict[str, int] = field(default_factory=dict)
    didnt: int = 0
    topic: str | None = None
    shrunk: float | None = None

    @property
    def n(self) -> int:
        return len(self.scores)

    @property
    def mean(self) -> float | None:
        return fmean(self.scores) if self.scores else None

    @property
    def ci(self) -> tuple[float, float, float] | None:
        return metrics.mean_ci(self.scores)

    @property
    def graded(self) -> bool:
        return self.n >= config.GRADE_MIN_N

    @property
    def verified_funny(self) -> bool:
        ci = self.ci
        return self.n >= config.VERIFIED_MIN_N and ci is not None and ci[1] >= config.VERIFIED_MIN_LOWER_CI


def joke_stats(conn: sqlite3.Connection) -> dict[int, JokeStat]:
    stats: dict[int, JokeStat] = {}
    for r in conn.execute(
        """SELECT j.id, j.text, j.status, j.split, j.source_ref, s.name, s.kind, s.label
           FROM jokes j JOIN sources s ON s.id = j.source_id"""
    ):
        stats[r["id"]] = JokeStat(r["id"], r["text"], r["status"], r["split"], r["name"], r["kind"], r["label"], r["source_ref"])
    for r in conn.execute("SELECT joke_id, rater_id, outcome, score FROM ratings WHERE outcome IN ('score', 'didnt_get')"):
        st = stats.get(r["joke_id"])
        if not st:
            continue
        if r["outcome"] == "score":
            st.scores.append(r["score"])
            st.by_rater[r["rater_id"]] = r["score"]
        else:
            st.didnt += 1
    topics: dict[int, Counter] = defaultdict(Counter)
    for r in conn.execute("SELECT joke_id, topic FROM critic_scores WHERE topic IS NOT NULL"):
        topics[r["joke_id"]][r["topic"]] += 1
    for jid, c in topics.items():
        if jid in stats:
            stats[jid].topic = sorted(c.items(), key=lambda kv: (-kv[1], kv[0]))[0][0]
    all_scores = [s for st in stats.values() for s in st.scores]
    mu = fmean(all_scores) if all_scores else 3.0
    for st in stats.values():
        if st.scores:
            st.shrunk = metrics.shrunken_mean(st.scores, mu, config.SHRINK_K)
    return stats


def critic_versions(conn: sqlite3.Connection) -> list[sqlite3.Row]:
    return conn.execute("SELECT * FROM critic_versions ORDER BY slug, version").fetchall()


def critic_scores(conn: sqlite3.Connection, cv_id: int) -> dict[int, int]:
    return {r["joke_id"]: r["score"] for r in conn.execute(
        "SELECT joke_id, score FROM critic_scores WHERE critic_version_id = ?", (cv_id,))}


# --- leaderboard ----------------------------------------------------------------------

@dataclass
class LeaderRow:
    cv_id: int
    name: str
    version: int
    model: str
    n: int
    rho: float | None
    ci: tuple[float, float] | None
    pct_ceiling: float | None
    mae: float | None
    recall: tuple[int, int] | None
    self_pref: float | None
    usd_per_100: float | None
    scored_total: int


def _usd_per_100(conn: sqlite3.Connection, cv_id: int) -> tuple[float | None, int]:
    cost = conn.execute(
        "SELECT COALESCE(SUM(total_cost_usd), 0) FROM llm_calls WHERE critic_version_id = ?", (cv_id,)
    ).fetchone()[0]
    n = conn.execute("SELECT COUNT(*) FROM critic_scores WHERE critic_version_id = ?", (cv_id,)).fetchone()[0]
    return (cost / n * 100 if n else None), n


def holdout_graded(stats: dict[int, JokeStat]) -> list[JokeStat]:
    return [s for s in stats.values() if s.graded and s.split == "holdout" and s.status != "removed"]


def human_ceiling(stats: dict[int, JokeStat]) -> float | None:
    graded = holdout_graded(stats)
    return metrics.split_half_ceiling({s.id: s.by_rater for s in graded}, [s.id for s in graded])


def leaderboard(conn: sqlite3.Connection, stats: dict[int, JokeStat] | None = None) -> tuple[list[LeaderRow], float | None, int]:
    """(rows sorted best first, human ceiling, number of held-out graded jokes)."""
    stats = stats if stats is not None else joke_stats(conn)
    graded = holdout_graded(stats)
    ceiling = human_ceiling(stats)
    rows = []
    for cv in critic_versions(conn):
        cs = critic_scores(conn, cv["id"])
        pairs = [(s, cs[s.id]) for s in graded if s.id in cs]
        usd, scored_total = _usd_per_100(conn, cv["id"])
        rho = ci = mae = recall = sp = None
        if len(pairs) >= config.LEADERBOARD_MIN_PAIRS:
            human = [s.shrunk for s, _ in pairs]
            crit = [float(c) for _, c in pairs]
            rho = metrics.spearman(human, crit)
            ci = metrics.bootstrap_ci(human, crit)
            mae = metrics.mae([s.mean for s, _ in pairs], crit)
            recall = metrics.top_recall([s.id for s, _ in pairs], human, crit, 0.10)
            errs: dict[str, list[float]] = defaultdict(list)
            for s, c in pairs:
                errs[s.source_kind].append(c - s.mean)
            sp = metrics.self_preference(errs, "claude")
        pct = rho / ceiling if (rho is not None and ceiling) else None
        rows.append(LeaderRow(cv["id"], cv["name"], cv["version"], cv["model"], len(pairs), rho, ci, pct, mae,
                              recall, sp, usd, scored_total))
    rows.sort(key=lambda r: (r.rho is None, -(r.rho or 0), r.name))
    return rows, ceiling, len(graded)


# --- disagreements and monoculture -----------------------------------------------------

def disagreements(conn: sqlite3.Connection, cv_id: int, stats: dict[int, JokeStat], limit: int = 6) -> list[dict]:
    cs = critic_scores(conn, cv_id)
    out = []
    for s in stats.values():
        if s.graded and s.split == "train" and s.id in cs and s.status != "removed":
            ci = s.ci
            out.append({
                "text": s.text, "label": s.source_label, "kind": s.source_kind, "mean": s.mean, "n": s.n,
                "pm": (ci[2] - ci[0]) if ci else None, "critic": cs[s.id], "gap": cs[s.id] - s.mean,  # pm: CI half-width (ci = mean, lo, hi)
            })
    out.sort(key=lambda d: -abs(d["gap"]))
    return out[:limit]


def monoculture(conn: sqlite3.Connection, cv_id: int, stats: dict[int, JokeStat], top_n: int = 50) -> dict:
    """Topic share in the critic's top `top_n` vs the whole tagged pool. Hot = more than 2x."""
    cs = critic_scores(conn, cv_id)
    tagged = [s for s in stats.values() if s.topic and s.status != "removed"]
    if not tagged or not cs:
        return {"rows": [], "top_n": 0}
    pool_share = Counter(s.topic for s in tagged)
    ranked = sorted((s for s in tagged if s.id in cs), key=lambda s: (-cs[s.id], s.id))[:top_n]
    top_share = Counter(s.topic for s in ranked)
    total_top, total_pool = len(ranked), len(tagged)
    rows = []
    named = [(t, c) for t, c in top_share.most_common() if t != "other"][:4]
    for topic, c in named:
        share = c / total_top
        base = pool_share[topic] / total_pool
        rows.append({"topic": topic, "share": share, "pool": base, "hot": share > 2 * base})
    other = 1 - sum(r["share"] for r in rows)
    if other > 0.0001:
        rows.append({"topic": "other", "share": other, "pool": None, "hot": False})
    return {"rows": rows, "top_n": total_top}


# --- cost -------------------------------------------------------------------------------

def _short_model(model: str | None) -> str:
    if not model:
        return "unknown"
    for k in ("haiku", "sonnet", "opus", "fable"):
        if k in model:
            return k
    return model


def cost_summary(conn: sqlite3.Connection) -> dict:
    by: dict[str, dict] = {}
    for r in conn.execute(
        """SELECT model, COUNT(*) AS calls, SUM(COALESCE(input_tokens,0)+COALESCE(cache_create_tokens,0)+COALESCE(cache_read_tokens,0)) AS inp,
                  SUM(COALESCE(output_tokens,0)) AS out, SUM(COALESCE(total_cost_usd,0)) AS usd
           FROM llm_calls GROUP BY model"""
    ):
        m = _short_model(r["model"])
        d = by.setdefault(m, {"model": m, "calls": 0, "inp": 0, "out": 0, "usd": 0.0})
        d["calls"] += r["calls"]
        d["inp"] += r["inp"] or 0
        d["out"] += r["out"] or 0
        d["usd"] += r["usd"] or 0
    rows = sorted(by.values(), key=lambda d: d["model"])
    total = {"calls": sum(d["calls"] for d in rows), "inp": sum(d["inp"] for d in rows),
             "out": sum(d["out"] for d in rows), "usd": sum(d["usd"] for d in rows)}
    last = conn.execute(
        """SELECT created_at, detail, purpose, input_tokens, cache_create_tokens, cache_read_tokens, output_tokens,
                  total_cost_usd, is_error FROM llm_calls ORDER BY id DESC LIMIT 5"""
    ).fetchall()
    week = conn.execute(
        """SELECT COUNT(*) AS calls, COALESCE(SUM(total_cost_usd), 0) AS usd FROM llm_calls
           WHERE created_at >= strftime('%Y-%m-%dT%H:%M:%fZ', 'now', '-7 days')"""
    ).fetchone()
    return {"rows": rows, "total": total, "last": last, "week": week}


# --- tiles, batches, GPU ----------------------------------------------------------------

def tiles(conn: sqlite3.Connection, stats: dict[int, JokeStat]) -> dict:
    active = sum(1 for s in stats.values() if s.status == "active")
    last_batch = conn.execute("SELECT id, kept FROM batches WHERE status IN ('done','running') ORDER BY id DESC LIMIT 1").fetchone()
    ratings = conn.execute("SELECT COUNT(*) FROM ratings WHERE outcome = 'score'").fetchone()[0]
    raters = conn.execute("SELECT COUNT(DISTINCT rater_id) FROM ratings WHERE outcome = 'score'").fetchone()[0]
    today = conn.execute(
        "SELECT COUNT(*) FROM ratings WHERE outcome = 'score' AND created_at >= strftime('%Y-%m-%dT00:00:00Z', 'now')"
    ).fetchone()[0]
    graded = [s for s in stats.values() if s.graded and s.status != "removed"]
    return {
        "pool": active, "last_batch": last_batch, "ratings": ratings, "raters": raters, "today": today,
        "graded": len(graded), "holdout": sum(1 for s in graded if s.split == "holdout"),
        "verified": sum(1 for s in graded if s.verified_funny),
    }


def batches(conn: sqlite3.Connection, limit: int = 8) -> list[sqlite3.Row]:
    return conn.execute("SELECT * FROM batches ORDER BY id DESC LIMIT ?", (limit,)).fetchall()


def gpu_status(conn: sqlite3.Connection) -> sqlite3.Row | None:
    return conn.execute(
        """SELECT g.*, b.requested, b.made FROM gpu_jobs g LEFT JOIN batches b ON b.id = g.batch_id
           WHERE g.status = 'running' ORDER BY g.id DESC LIMIT 1"""
    ).fetchone()


def review_queue(conn: sqlite3.Connection) -> list[dict]:
    rows = conn.execute(
        """SELECT j.id, j.text, j.status, s.label,
                  (SELECT GROUP_CONCAT(reason, ', ') FROM reports r WHERE r.joke_id = j.id AND r.resolved IS NULL) AS reasons,
                  (SELECT COUNT(*) FROM reports r WHERE r.joke_id = j.id AND r.resolved IS NULL) AS n_reports
           FROM jokes j JOIN sources s ON s.id = j.source_id
           WHERE (j.status = 'held' AND COALESCE(j.hold_reason, 'denylist') != 'known')
              OR j.status = 'hidden'
              OR EXISTS (SELECT 1 FROM reports r WHERE r.joke_id = j.id AND r.resolved IS NULL)
           ORDER BY j.status = 'hidden' DESC, n_reports DESC, j.id"""
    ).fetchall()
    return [dict(r) for r in rows]
