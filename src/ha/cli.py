"""`uv run ha <command>`: every lab action is scriptable (concept section 5.1).

  ha init                      create/migrate the database, register critics, load the seed jokes
  ha serve                     run the site on http://127.0.0.1:8772
  ha invite LABEL              make an invite link (label = who it's for); the one link lets
                               them rate AND submit their own jokes (/submit/<code>)
  ha revoke CODE               revoke an invite: no more joining, no more submitting
  ha gen ENGINE --count N      run a generator batch (claude:sonnet, claude:haiku,
                               llama:qwen-abliterated, llama:qwen-stock)
  ha critic [--slug S] [--limit N]   run critic versions on unscored jokes (real Claude calls)
  ha demo OUT.sqlite3          copy the database and add SYNTHETIC raters, for layout checks only
  ha stats                     a short text summary
  ha purge-invite CODE         delete every rater (and their ratings) who joined via CODE,
                               e.g. the scripted end-to-end rater, which is NOT a human
  ha known-check [--claude]    run the known-joke check over the whole pool (local layer;
                               --claude adds one real haiku call per batch). Holds, never deletes
  ha known-release ID [--note] release a joke held as known ("it's actually original")
"""

from __future__ import annotations

import argparse
from pathlib import Path
import random
import shutil
import sqlite3
import sys

from . import analysis, config, critics, db, generators, known, rating, seed, submit


def _conn() -> sqlite3.Connection:
    conn = db.connect()
    db.migrate(conn)
    critics.sync_versions(conn)
    conn.commit()
    return conn


def cmd_init(args) -> int:
    conn = _conn()
    have = conn.execute("SELECT COUNT(*) FROM batches WHERE engine = 'seed:gutenberg'").fetchone()[0]
    if have:
        print("Seed jokes already loaded.")
    else:
        rep = seed.load_human_seed(conn)
        conn.commit()
        print(f"Seed jokes: {rep.made} read, {rep.kept} active, {rep.duplicates} duplicates, "
              f"{rep.over_length} over length, {rep.held} held, {rep.dropped_hard} hard-dropped.")
    print(f"Database: {config.db_path()}")
    return 0


def cmd_serve(args) -> int:
    import uvicorn
    _conn().close()
    # access_log=False: uvicorn's access log prints every client IP and every URL, and a
    # /submit/<code> URL carries an invite code. The privacy rule (submit.py) is: no IPs.
    uvicorn.run("ha.web:app", host=config.HOST, port=args.port, log_level="info", access_log=False)
    return 0


def cmd_invite(args) -> int:
    conn = _conn()
    code = rating.create_invite(conn, args.label, args.code)
    conn.commit()
    print(f"http://{config.HOST}:{config.PORT}/join/{code}")
    print(f"(their submit page: http://{config.HOST}:{config.PORT}/submit/{code})")
    return 0


def cmd_revoke(args) -> int:
    conn = _conn()
    if not submit.revoke(conn, args.code):
        print(f"No active invite {args.code!r}.", file=sys.stderr)
        return 1
    conn.commit()
    print(f"Invite {args.code!r} revoked: it can no longer join or submit. Its jokes and ratings stay.")
    return 0


def _engine(conn, name: str):
    from .engines.claude_engine import ClaudeEngine
    from .engines.llama_engine import LlamaServerEngine
    kind, _, model = name.partition(":")
    if kind == "claude":
        return ClaudeEngine(conn, model=model or "sonnet")
    if kind == "llama":
        return LlamaServerEngine(model)
    raise SystemExit(f"unknown engine {name!r}")


def cmd_gen(args) -> int:
    conn = _conn()
    eng = _engine(conn, args.engine)
    ok, why = eng.available()
    if not ok:
        print(f"Not available: {why}", file=sys.stderr)
        return 2
    from .claude_client import ClaudeClient
    bid = generators.run_batch(conn, eng, args.count, known_client=ClaudeClient(conn))
    b = conn.execute("SELECT * FROM batches WHERE id = ?", (bid,)).fetchone()
    cost = conn.execute("SELECT COALESCE(SUM(total_cost_usd),0) FROM llm_calls WHERE batch_id = ?", (bid,)).fetchone()[0]
    print(f"B-{bid:03d} {b['engine']}: made {b['made']}, kept {b['kept']}, duplicates {b['duplicates']}, "
          f"over length {b['over_length']}, held {b['held']}, known {b['known']}, hard-dropped {b['dropped_hard']}; "
          f"API-equivalent ${cost:.4f}")
    job = conn.execute("SELECT note FROM gpu_jobs WHERE batch_id = ?", (bid,)).fetchone()
    if job and job["note"]:
        print(f"GPU: {job['note']}")
    return 0


def cmd_critic(args) -> int:
    from .claude_client import ClaudeClient
    conn = _conn()
    rows = analysis.critic_versions(conn)
    if args.slug:
        rows = [r for r in rows if r["slug"] == args.slug]
    client = ClaudeClient(conn)
    for r in rows:
        res = critics.run_critic(conn, client, r["id"], limit=args.limit)
        print(f"{r['name']} v{r['version']} ({r['model']}): scored {res.scored}, flagged {res.flagged}, "
              f"API-equivalent ${res.cost_usd:.4f}")
    return 0


def cmd_demo(args) -> int:
    """Copy the database and add synthetic raters. NEVER run against the real file."""
    src = config.db_path()
    if str(args.out) == str(src):
        raise SystemExit("refusing: the demo copy must be a different file")
    with db.session() as c:
        c.execute("PRAGMA wal_checkpoint(TRUNCATE)")
    shutil.copyfile(src, args.out)
    conn = db.connect(Path(args.out))
    db.set_meta(conn, "demo", "1")
    rng = random.Random(42)
    code = rating.create_invite(conn, "demo-synthetic", "demo-synthetic")
    jokes = [r["id"] for r in conn.execute("SELECT id FROM jokes WHERE status = 'active'")]
    # Latent funniness per joke, loosely tied to the critics' mean so the demo layout has
    # some agreement to draw. Synthetic: these numbers prove nothing about real taste.
    crit = {r[0]: r[1] for r in conn.execute("SELECT joke_id, AVG(score) FROM critic_scores GROUP BY joke_id")}
    latent = {j: 0.5 * crit.get(j, 3.0) + 0.5 * rng.uniform(1.5, 4.5) for j in jokes}
    for _ in range(args.raters):
        rid = rating.join(conn, code)
        bias = rng.gauss(0, 0.4)
        for j in rng.sample(jokes, k=min(len(jokes), args.per_rater)):
            s = max(1, min(5, round(latent[j] + bias + rng.gauss(0, 0.9))))
            conn.execute("INSERT INTO ratings(rater_id, joke_id, outcome, score) VALUES (?, ?, 'score', ?)", (rid, j, s))
    if args.synthetic_critics:
        # Layout checks only: fill the critic scores the real pass did not make, with noisy
        # copies of the latent score. Flagged so the pages say "critic scores synthetic".
        db.set_meta(conn, "demo_critics", "1")
        topics = ["dad", "work", "animals", "money", "death", "food", "marriage"]
        for cv_id, in conn.execute("SELECT id FROM critic_versions").fetchall():
            noise = rng.uniform(0.6, 1.6)
            for j in jokes:
                s = max(1, min(5, round(latent[j] + rng.gauss(0, noise))))
                conn.execute("INSERT OR IGNORE INTO critic_scores(critic_version_id, joke_id, score, topic) VALUES (?, ?, ?, ?)",
                             (cv_id, j, s, rng.choice(topics)))
    conn.commit()
    print(f"Demo database written: {args.out} ({args.raters} synthetic raters x {args.per_rater} ratings"
          f"{', synthetic critic scores' if args.synthetic_critics else ''})")
    return 0


def cmd_stats(args) -> int:
    conn = _conn()
    stats = analysis.joke_stats(conn)
    t = analysis.tiles(conn, stats)
    cost = analysis.cost_summary(conn)
    print(f"pool {t['pool']} active jokes; {t['ratings']} ratings from {t['raters']} raters; "
          f"graded {t['graded']} (held-out {t['holdout']}), verified funny {t['verified']}; "
          f"Claude API-equivalent total ${cost['total']['usd']:.4f} over {cost['total']['calls']} calls")
    rows, ceiling, n = analysis.leaderboard(conn, stats)
    for r in rows:
        print(f"  {r.name} v{r.version}: rho={r.rho} n={r.n} scored={r.scored_total}")
    return 0


def cmd_purge_invite(args) -> int:
    conn = _conn()
    raters = [r[0] for r in conn.execute("SELECT id FROM raters WHERE invite_code = ?", (args.code,))]
    for t in ("ratings", "reports", "impressions"):
        conn.executemany(f"DELETE FROM {t} WHERE rater_id = ?", [(r,) for r in raters])
    conn.executemany("DELETE FROM raters WHERE id = ?", [(r,) for r in raters])
    conn.execute("UPDATE invites SET revoked = 1 WHERE code = ?", (args.code,))
    conn.commit()
    print(f"Purged {len(raters)} rater(s) from invite {args.code!r}; the invite is revoked.")
    return 0


def cmd_known_check(args) -> int:
    from .claude_client import ClaudeClient
    conn = _conn()
    before = conn.execute("SELECT COUNT(*) FROM jokes").fetchone()[0]
    scans = known.scan(conn, ClaudeClient(conn) if args.claude else None)
    after = conn.execute("SELECT COUNT(*) FROM jokes").fetchone()[0]
    assert before == after, "the known-joke check must never delete a joke"
    print(f"Known-joke check over {before} jokes (fuzzy >= {config.KNOWN_FUZZY_MIN}, "
          f"Claude confidence >= {config.KNOWN_CLAUDE_MIN_CONFIDENCE}).")
    if not args.claude:
        print("Claude layer: not run (add --claude for one real haiku call per batch).")
    total = 0.0
    for s in scans:
        name = f"B-{s.batch_id:03d}" if s.batch_id is not None else "no batch"
        layers = ", ".join(f"{k} {len(v)}" for k, v in sorted(s.by_layer.items())) or "none"
        line = f"{name} {s.engine}: checked {s.checked}; local {len(s.local)} ({layers})"
        if s.claude is not None:
            both = s.local & s.claude
            line += (f"; Claude {len(s.claude)}; both {len(both)}, local only {len(s.local - s.claude)}, "
                     f"Claude only {len(s.claude - s.local)}; ${s.cost:.4f} API-equivalent")
        elif s.error:
            line += f"; Claude FAILED: {s.error}"
        line += f"; held now {s.held_now}" + (" (human controls: recorded, never held)" if s.exempt else "")
        total += s.cost
        print(line)
    if args.claude:
        print(f"Claude total: ${total:.4f} API-equivalent (see the ledger, purpose 'known-check').")
    print(f"Jokes before and after: {before} = {after}. Nothing deleted.")
    return 0


def cmd_known_release(args) -> int:
    conn = _conn()
    if not known.release(conn, args.joke_id, args.note or ""):
        print(f"Joke {args.joke_id} is not held as a known joke.", file=sys.stderr)
        return 1
    conn.commit()
    print(f"Released joke {args.joke_id}; the decision is recorded.")
    return 0


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(prog="ha", description="Ha? - the blind joke test")
    sub = p.add_subparsers(dest="cmd", required=True)
    sub.add_parser("init").set_defaults(fn=cmd_init)
    s = sub.add_parser("serve")
    s.add_argument("--port", type=int, default=config.PORT)
    s.set_defaults(fn=cmd_serve)
    s = sub.add_parser("invite")
    s.add_argument("label")
    s.add_argument("--code", help="a fixed code instead of a random one")
    s.set_defaults(fn=cmd_invite)
    s = sub.add_parser("revoke")
    s.add_argument("code")
    s.set_defaults(fn=cmd_revoke)
    s = sub.add_parser("gen")
    s.add_argument("engine")
    s.add_argument("--count", type=int, default=20)
    s.set_defaults(fn=cmd_gen)
    s = sub.add_parser("critic")
    s.add_argument("--slug")
    s.add_argument("--limit", type=int, default=critics.BATCH_SIZE)
    s.set_defaults(fn=cmd_critic)
    s = sub.add_parser("demo")
    s.add_argument("out")
    s.add_argument("--raters", type=int, default=12)
    s.add_argument("--per-rater", type=int, default=40)
    s.add_argument("--synthetic-critics", action="store_true", help="also fake the missing critic scores")
    s.set_defaults(fn=cmd_demo)
    sub.add_parser("stats").set_defaults(fn=cmd_stats)
    s = sub.add_parser("purge-invite")
    s.add_argument("code")
    s.set_defaults(fn=cmd_purge_invite)
    s = sub.add_parser("known-check")
    s.add_argument("--claude", action="store_true", help="also run the Claude layer (real calls, recorded cost)")
    s.set_defaults(fn=cmd_known_check)
    s = sub.add_parser("known-release")
    s.add_argument("joke_id", type=int)
    s.add_argument("--note")
    s.set_defaults(fn=cmd_known_release)
    args = p.parse_args(argv)
    return args.fn(args)


if __name__ == "__main__":
    sys.exit(main())
