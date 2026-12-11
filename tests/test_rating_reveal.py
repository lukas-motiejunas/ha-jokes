import random

import pytest

from ha import analysis, config, rating, reveal

from .conftest import add_jokes, add_rater, add_score


def test_invite_required(conn):
    assert rating.join(conn, "nope") is None
    rating.create_invite(conn, "friends", "abc")
    assert rating.join(conn, "abc")


def test_never_the_same_joke_twice_and_progress(conn):
    add_jokes(conn, [f"Joke {i}." for i in range(25)])
    r = add_rater(conn)
    seen = set()
    for i in range(22):
        tok, text = rating.current_impression(conn, r)
        assert text not in seen
        seen.add(text)
        rating.answer(conn, r, tok, "skip" if i == 0 else "didnt" if i == 1 else "4")
    p = rating.progress(conn, r)
    assert p.scored == 20 and p.reveal_ready and p.round_done == 0 and p.position == 1


def test_reload_keeps_the_same_joke(conn):
    add_jokes(conn, ["A.", "B.", "C."])
    r = add_rater(conn)
    assert rating.current_impression(conn, r) == rating.current_impression(conn, r)


def test_token_is_single_use_and_per_rater(conn):
    add_jokes(conn, ["A.", "B."])
    a, b = add_rater(conn), add_rater(conn)
    tok, _ = rating.current_impression(conn, a)
    with pytest.raises(rating.BadToken):
        rating.answer(conn, b, tok, "5")
    rating.answer(conn, a, tok, "5")
    with pytest.raises(rating.BadToken):
        rating.answer(conn, a, tok, "5")


def test_fewest_ratings_first(conn):
    ids = add_jokes(conn, ["Old.", "New."])
    others = [add_rater(conn) for _ in range(3)]
    for o in others:
        add_score(conn, o, ids[0], 3)
    r = add_rater(conn)
    assert rating.pick_joke(conn, r, random.Random(1)) == ids[1]


def test_sources_balanced(conn):
    add_jokes(conn, [f"Claude {i}." for i in range(10)], "claude-haiku")
    add_jokes(conn, [f"Human {i}." for i in range(10)], "human-pd")
    r = add_rater(conn)
    kinds = []
    for _ in range(10):
        tok, text = rating.current_impression(conn, r)
        kinds.append(text.split()[0])
        rating.answer(conn, r, tok, "3")
    assert kinds.count("Claude") == kinds.count("Human") == 5


def test_reports_hide(conn):
    add_jokes(conn, ["Edgy."])
    a, b = add_rater(conn), add_rater(conn)
    rating.report(conn, a, rating.current_impression(conn, a)[0], "other")
    assert conn.execute("SELECT status FROM jokes").fetchone()[0] == "active"
    rating.report(conn, b, rating.current_impression(conn, b)[0], "hate")
    assert conn.execute("SELECT status FROM jokes").fetchone()[0] == "hidden"


def test_minors_report_hides_at_once(conn):
    add_jokes(conn, ["Something."])
    a = add_rater(conn)
    rating.report(conn, a, rating.current_impression(conn, a)[0], "minors")
    assert conn.execute("SELECT status FROM jokes").fetchone()[0] == "hidden"


def _critic(conn, slug):
    return conn.execute("SELECT id FROM critic_versions WHERE slug = ?", (slug,)).fetchone()[0]


def test_reveal_numbers(conn):
    ids = add_jokes(conn, [f"Joke {i}." for i in range(20)])
    me = add_rater(conn)
    other = add_rater(conn)
    for k, j in enumerate(ids):
        add_score(conn, me, j, 1 + k % 5)
        add_score(conn, other, j, 1 + k % 5)  # the crowd agrees perfectly
        conn.execute("INSERT INTO critic_scores(critic_version_id, joke_id, score, topic) VALUES (?, ?, ?, 'work')",
                     (_critic(conn, "grumpy-uncle"), j, 1 + k % 5))
        conn.execute("INSERT INTO critic_scores(critic_version_id, joke_id, score, topic) VALUES (?, ?, ?, 'work')",
                     (_critic(conn, "baseline"), j, 5 - k % 5))
    conn.commit()
    rv = reveal.build(conn, me)
    assert rv.ready and rv.crowd_rho == pytest.approx(1.0)
    assert rv.closest.name == "Grumpy Uncle" and rv.closest.rho == pytest.approx(1.0)
    assert rv.least.name == "Baseline" and rv.least.rho == pytest.approx(-1.0)
    assert len(rv.strips) == 8 and rv.by_author[0]["n"] == 20
    assert rv.badges


def test_reveal_locked_below_20(conn):
    ids = add_jokes(conn, ["A.", "B."])
    me = add_rater(conn)
    add_score(conn, me, ids[0], 3)
    rv = reveal.build(conn, me)
    assert not rv.ready and rv.to_go == 19 and rv.strips == []


def test_crowd_excludes_me(conn):
    ids = add_jokes(conn, [f"Joke {i}." for i in range(20)])
    me = add_rater(conn)
    for k, j in enumerate(ids):
        add_score(conn, me, j, 1 + k % 5)
    conn.commit()
    rv = reveal.build(conn, me)
    assert rv.crowd_rho is None and rv.crowd_pairs == 0


def test_leaderboard_uses_holdout_and_disagreements_use_train(conn):
    ids = add_jokes(conn, [f"Graded joke number {i}." for i in range(60)])
    raters = [add_rater(conn) for _ in range(config.GRADE_MIN_N)]
    cv = _critic(conn, "baseline")
    for k, j in enumerate(ids):
        for r in raters:
            add_score(conn, r, j, 1 + k % 5)
        conn.execute("INSERT INTO critic_scores(critic_version_id, joke_id, score) VALUES (?, ?, ?)", (cv, j, 1 + k % 5))
    conn.commit()
    stats = analysis.joke_stats(conn)
    rows, ceiling, n_holdout = analysis.leaderboard(conn, stats)
    holdout = [s for s in stats.values() if s.split == "holdout"]
    assert n_holdout == len(holdout) > 0
    top = next(r for r in rows if r.cv_id == cv)
    assert top.n == n_holdout and top.rho == pytest.approx(1.0) and ceiling == pytest.approx(1.0)
    train_texts = {s.text for s in stats.values() if s.split == "train"}
    # Perfect agreement -> no gaps, but the rows that do appear are train-only.
    for d in analysis.disagreements(conn, cv, stats, limit=100):
        assert d["text"] in train_texts


def test_verified_funny_rule(conn):
    ids = add_jokes(conn, ["Great.", "Fine."])
    raters = [add_rater(conn) for _ in range(config.VERIFIED_MIN_N)]
    for k, r in enumerate(raters):
        add_score(conn, r, ids[0], 5 if k % 4 else 4)  # mean 4.75, tight CI
        add_score(conn, r, ids[1], 3)
    conn.commit()
    stats = analysis.joke_stats(conn)
    assert stats[ids[0]].verified_funny and not stats[ids[1]].verified_funny


def test_leaderboard_withholds_rho_below_min_pairs(conn):
    ids = add_jokes(conn, [f"Few graded joke {i}." for i in range(12)])
    raters = [add_rater(conn) for _ in range(config.GRADE_MIN_N)]
    cv = _critic(conn, "baseline")
    for k, j in enumerate(ids):
        for r in raters:
            add_score(conn, r, j, 1 + k % 5)
        conn.execute("INSERT INTO critic_scores(critic_version_id, joke_id, score) VALUES (?, ?, ?)", (cv, j, 1 + k % 5))
    conn.commit()
    rows, _, n_holdout = analysis.leaderboard(conn)
    row = next(r for r in rows if r.cv_id == cv)
    assert n_holdout < config.LEADERBOARD_MIN_PAIRS and row.rho is None and row.n == n_holdout
