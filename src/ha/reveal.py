"""The Big Reveal: you vs the crowd vs the critics, authors revealed.

Blindness contract: sources appear ONLY for jokes this rater has already scored.
Crowd = every OTHER rater (you are excluded from your own crowd).
A rho needs at least MIN_PAIRS pairs; below that the card says so instead of a number.
"""

from __future__ import annotations

import sqlite3
from collections import defaultdict
from dataclasses import dataclass, field
from statistics import fmean

from . import analysis, config, metrics

MIN_PAIRS = 5


@dataclass
class CriticMatch:
    cv_id: int
    name: str
    version: int
    tagline: str
    rho: float | None
    pairs: int
    scores: dict[int, int]


@dataclass
class Reveal:
    scored: int
    ready: bool
    to_go: int
    crowd_rho: float | None = None
    crowd_pairs: int = 0
    crowd_say: str = ""
    closest: CriticMatch | None = None
    least: CriticMatch | None = None
    strips: list[dict] = field(default_factory=list)
    by_author: list[dict] = field(default_factory=list)
    badges: list[dict] = field(default_factory=list)
    wobble: float | None = None


def _crowd_say(rho: float | None, contrarian: int) -> str:
    if rho is None:
        return "You're early: too few of your jokes have been rated by anyone else yet. Check back once the crowd catches up."
    if rho >= 0.6:
        return "Very mainstream. You laugh where the room laughs, and the room is grateful."
    if rho >= 0.3:
        if contrarian:
            n = "two jokes" if contrarian == 2 else ("a joke" if contrarian == 1 else f"{contrarian} jokes")
            return f"Fairly mainstream, with a contrarian streak: you loved {n} the crowd shrugged at."
        return "Fairly mainstream. You and the crowd mostly agree, with a few polite disagreements."
    if rho >= 0:
        return "Independent. You and the crowd laugh at different things, and neither of you is sorry."
    return "Contrarian. When the crowd laughs, you check your watch."


def build(conn: sqlite3.Connection, rater_id: str) -> Reveal:
    mine = {r["joke_id"]: r["score"] for r in conn.execute(
        "SELECT joke_id, score FROM ratings WHERE rater_id = ? AND outcome = 'score'", (rater_id,))}
    didnt = conn.execute(
        "SELECT COUNT(*) FROM ratings WHERE rater_id = ? AND outcome = 'didnt_get'", (rater_id,)).fetchone()[0]
    rv = Reveal(scored=len(mine), ready=len(mine) >= config.ROUND_SIZE,
                to_go=max(0, config.ROUND_SIZE - len(mine)))
    if not rv.ready:
        return rv
    stats = analysis.joke_stats(conn)
    ids = sorted(mine)

    # Crowd: other raters only.
    crowd: dict[int, float] = {}
    for jid in ids:
        others = [s for r, s in stats[jid].by_rater.items() if r != rater_id]
        if others:
            crowd[jid] = fmean(others)
    cj = [j for j in ids if j in crowd]
    if len(cj) >= MIN_PAIRS:
        rv.crowd_rho = metrics.spearman([mine[j] for j in cj], [crowd[j] for j in cj])
    rv.crowd_pairs = len(cj)
    contrarian = sum(1 for j in cj if mine[j] == 5 and crowd[j] < 4)
    rv.crowd_say = _crowd_say(rv.crowd_rho, contrarian)

    # Critics.
    matches = []
    for cv in analysis.critic_versions(conn):
        cs = analysis.critic_scores(conn, cv["id"])
        common = [j for j in ids if j in cs]
        rho = metrics.spearman([mine[j] for j in common], [cs[j] for j in common]) if len(common) >= MIN_PAIRS else None
        matches.append(CriticMatch(cv["id"], cv["name"], cv["version"], cv["tagline"], rho, len(common), cs))
    rated = [m for m in matches if m.rho is not None]
    if rated:
        rated.sort(key=lambda m: m.rho, reverse=True)
        rv.closest = rated[0]
        if len(rated) > 1:
            rv.least = rated[-1]

    # Joke by joke: your 5 favourites and 3 least favourites, best first.
    order = sorted(ids, key=lambda j: (-mine[j], j))
    pick = order[:5] + [j for j in order[-3:] if j not in order[:5]]
    for jid in sorted(pick, key=lambda j: (-mine[j], j)):
        st = stats[jid]
        rv.strips.append({
            "text": st.text, "label": st.source_label, "you": mine[jid], "crowd": crowd.get(jid),
            "critic": rv.closest.scores.get(jid) if rv.closest else None,
        })

    # Your average by author (source label), most-loved first.
    groups: dict[str, list[int]] = defaultdict(list)
    for jid in ids:
        groups[stats[jid].source_label].append(mine[jid])
    rv.by_author = sorted(
        ({"label": k, "avg": fmean(v), "n": len(v)} for k, v in groups.items()), key=lambda d: -d["avg"])

    rv.badges = _badges(mine, crowd, stats, matches, didnt)
    rv.wobble = metrics.rho_wobble(len(ids))
    return rv


def _badges(mine: dict[int, int], crowd: dict[int, float], stats, matches: list[CriticMatch], didnt: int) -> list[dict]:
    out = []
    contrarian = sum(1 for j, s in mine.items() if s == 5 and j in crowd and crowd[j] < 4)
    if contrarian:
        out.append({"ico": "!?", "title": f"Contrarian \u00d7{contrarian}",
                    "text": "You gave 5s to jokes the crowd rated under 4."})
    # Topic immunity: a topic you scored low that the critics scored high.
    by_topic: dict[str, list[int]] = defaultdict(list)
    for j, s in mine.items():
        if stats[j].topic:
            by_topic[stats[j].topic].append(j)
    best = None
    for topic, js in by_topic.items():
        if len(js) < 2 or topic == "other":
            continue
        you = fmean(mine[j] for j in js)
        crit = [m.scores[j] for m in matches for j in js if j in m.scores]
        if crit and you <= 2.5 and fmean(crit) - you >= 1.5:
            gap = fmean(crit) - you
            if best is None or gap > best[0]:
                best = (gap, topic, you, fmean(crit))
    if best:
        _, topic, you, crit = best
        out.append({"ico": ":|", "title": f"{topic.capitalize()}-joke immune",
                    "text": f"{topic.capitalize()} jokes got {you:.1f} from you. Critics gave them {crit:.1f}."})
    avg = fmean(mine.values())
    if avg >= 4:
        out.append({"ico": ":D", "title": "Easy crowd",
                    "text": f"Your average is {avg:.1f}. Comedians want you in the front row."})
    elif avg <= 2:
        out.append({"ico": ":/", "title": "Tough room",
                    "text": f"Your average is {avg:.1f}. Comedians check whether you're in before they go on."})
    if didnt >= 2:
        out.append({"ico": "??", "title": f"Didn't get it \u00d7{didnt}",
                    "text": "Honest. Parse time is data the robots can't measure."})
    if not out:
        out.append({"ico": "~", "title": "Hard to read",
                    "text": f"Your average is {avg:.1f}, right where the jokes left it. A poker face, in rating form."})
    return out[:3]
