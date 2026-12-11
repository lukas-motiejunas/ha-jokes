"""Friends submit their own jokes (/submit/<code>): token checks, revocation, the rate limit,
the intake holds, blindness, escaping and privacy.

The joke texts here are test lines, not jokes (the owner's rule). The one exception is a
classic from the curated MIT stock list (seed/known_jokes.json), used verbatim because the
point of that test is that a known joke gets held.
"""

from __future__ import annotations

import json
import re

import pytest
from fastapi.testclient import TestClient

from ha import config, known, rating, submit
from ha.engines.fake import placeholder_lines
from ha.web import app

from .conftest import add_jokes, fake_runner

CODE = "friendToken123456"
LABEL = "Rimas (school friend)"


def _stock() -> str:
    """A real classic from the curated list, as one line."""
    j = json.loads((config.SEED_DIR / "known_jokes.json").read_text(encoding="utf-8"))["jokes"][0]
    return f'{j["setup"]} {j["punchline"]}'


@pytest.fixture(autouse=True)
def _fresh_limiter():
    submit.LIMITER.reset()
    yield
    submit.LIMITER.reset()


@pytest.fixture
def client(conn):
    rating.create_invite(conn, LABEL, CODE)
    conn.commit()
    with TestClient(app) as c:
        yield c


def _post(client, text, claim="mine", code=CODE, **kw):
    return client.post(f"/submit/{code}", data={"text": text, "claim": claim}, follow_redirects=False, **kw)


def _subs(conn):
    return conn.execute("SELECT * FROM submissions ORDER BY id").fetchall()


# --- token checks and revocation -------------------------------------------------------------

def test_valid_token_shows_the_form(client):
    r = client.get(f"/submit/{CODE}")
    assert r.status_code == 200
    page = r.text
    assert 'name="text"' in page and 'name="claim"' in page
    assert "Was this yours or a classic?" in page
    assert "your own" in page.lower()  # the note: it must be theirs, not copied
    assert LABEL not in page  # the label is the owner's note, not shown to the friend


@pytest.mark.parametrize("bad", ["nope", "friendToken12345", "a" * 65, "..%2Fx", "x y"])
def test_unknown_or_malformed_token_is_refused(client, conn, bad):
    r = client.get(f"/submit/{bad}")
    assert r.status_code == 404 and 'name="text"' not in r.text
    r = _post(client, "Test line one, qzaa qzab qzac.", code=bad)
    assert r.status_code == 404
    assert _subs(conn) == [] and conn.execute("SELECT COUNT(*) FROM jokes").fetchone()[0] == 0


def test_revoked_invite_cannot_submit_or_join(client, conn):
    assert _post(client, "Test line before revoke, qzaa qzab qzac.").status_code == 303
    r = client.post(f"/lab/invites/{CODE}/revoke", follow_redirects=False)
    assert r.status_code == 303
    assert conn.execute("SELECT revoked FROM invites WHERE code = ?", (CODE,)).fetchone()[0] == 1
    assert client.get(f"/submit/{CODE}").status_code == 404
    assert _post(client, "Test line after revoke, qzad qzae qzaf.").status_code == 404
    assert "doesn't work" in client.get(f"/join/{CODE}").text
    assert len(_subs(conn)) == 1  # only the one from before
    assert "revoked" in client.get("/lab").text.lower()


def test_revoke_is_lab_only_and_same_site_only(client, conn):
    with TestClient(app, client=("10.1.2.3", 5000)) as far:
        assert far.post(f"/lab/invites/{CODE}/revoke").status_code == 404
    r = client.post(f"/lab/invites/{CODE}/revoke", headers={"Origin": "https://evil.example"})
    assert r.status_code == 403
    assert conn.execute("SELECT revoked FROM invites WHERE code = ?", (CODE,)).fetchone()[0] == 0


def test_lab_creates_an_invite_with_a_strong_token(client, conn):
    r = client.post("/lab/invites", data={"label": "Egle"}, follow_redirects=False)
    assert r.status_code == 303
    code = conn.execute("SELECT code FROM invites WHERE label = 'Egle'").fetchone()[0]
    assert len(code) >= 16 and re.fullmatch(r"[A-Za-z0-9_-]+", code)
    lab = client.get("/lab").text
    assert "Egle" in lab and f"/join/{code}" in lab
    assert client.get(f"/submit/{code}").status_code == 200
    assert client.post("/lab/invites", data={"label": "   "}).status_code == 400


def test_one_link_does_both(client):
    gate = client.get(f"/join/{CODE}").text
    assert f'href="/submit/{CODE}"' in gate  # the invite link leads to the submit page ...
    sub = client.get(f"/submit/{CODE}").text
    assert f'href="/join/{CODE}"' in sub  # ... and the submit page back to rating


def test_cross_site_submit_refused(client, conn):
    r = _post(client, "Test line, qzaa qzab qzac.", headers={"Origin": "https://evil.example"})
    assert r.status_code == 403
    r = _post(client, "Test line, qzaa qzab qzac.", headers={"Sec-Fetch-Site": "cross-site"})
    assert r.status_code == 403
    assert _subs(conn) == []


# --- the rate limit --------------------------------------------------------------------------

def test_rate_limiter_window():
    now = [1000.0]
    lim = submit.RateLimiter(3, 60, clock=lambda: now[0])
    assert [lim.allow("a") for _ in range(4)] == [True, True, True, False]
    assert lim.allow("b")  # per key
    now[0] += 59.9
    assert not lim.allow("a")
    assert lim.retry_after("a") == pytest.approx(0.1, abs=0.01)
    now[0] += 0.2
    assert lim.allow("a")  # the oldest fell out of the window


def test_rate_limit_per_invite(client, conn, monkeypatch):
    monkeypatch.setattr(config, "SUBMIT_MAX_PER_WINDOW", 3)
    rating.create_invite(conn, "other", "otherToken123456")
    conn.commit()
    lines = placeholder_lines("Rate limit test line", 5)
    for t in lines[:3]:
        assert _post(client, t).status_code == 303
    r = _post(client, lines[3])
    assert r.status_code == 429 and "Slow down" in r.text
    assert lines[3] in r.text  # the text is kept in the box, not lost
    assert len(_subs(conn)) == 3
    assert _post(client, lines[4], code="otherToken123456").status_code == 303  # another invite is fine


def test_form_errors_do_not_use_up_the_limit(client, conn, monkeypatch):
    monkeypatch.setattr(config, "SUBMIT_MAX_PER_WINDOW", 1)
    assert _post(client, "   ").status_code == 400
    assert _post(client, "x" * (config.MAX_JOKE_CHARS + 1)).status_code == 400
    assert _post(client, "Test line, qzaa qzab qzac.", claim="").status_code == 400
    assert _post(client, "Test line, qzaa qzab qzac.", claim="both").status_code == 400
    assert _subs(conn) == []
    assert _post(client, "Test line, qzaa qzab qzac.").status_code == 303


# --- intake ----------------------------------------------------------------------------------

def test_original_goes_to_the_pool_as_a_human_friend_joke(client, conn):
    r = _post(client, "Test line one, qzaa qzab qzac.")
    assert r.status_code == 303 and r.headers["location"] == f"/submit/{CODE}?r=active"
    row = conn.execute(
        "SELECT j.status, s.name, s.kind, s.label FROM jokes j JOIN sources s ON s.id = j.source_id").fetchone()
    assert (row["status"], row["name"], row["kind"]) == ("active", "human-friend", "human")
    assert LABEL not in row["label"]
    sub = _subs(conn)[0]
    assert (sub["invite_code"], sub["claim"], sub["outcome"]) == (CODE, "mine", "active")
    page = client.get(r.headers["location"]).text
    assert "Test line one" in page and "In the pool" in page


def test_known_joke_is_held_and_says_why(client, conn):
    stock = _stock()
    r = _post(client, stock)
    assert r.headers["location"].endswith("?r=held_known")
    assert conn.execute("SELECT status, hold_reason FROM jokes").fetchone()[:] == ("held", "known")
    page = client.get(r.headers["location"]).text
    assert "Held" in page and "classic" in page.lower()
    # the matched stock joke is public (MIT list), so the friend may see which one it was
    assert "near-copy" in page or "punchline" in page
    # the joke itself once, and the classic it matched once (stock + keyword name one classic)
    assert page.count(stock) == 2
    # it is in the lab's known list too, releasable like any other
    assert len(known.held_list(conn)) == 1


def test_pool_match_reason_does_not_show_the_other_joke(client, conn):
    secret = "Pool joke about zorbles and the quindle machine, qzaa qzab qzac."
    add_jokes(conn, [secret], "claude-sonnet")
    r = _post(client, "Pool joke about zorbles and the quindle machine, qzaa qzab qzac!!")
    # same words, so the dedup key differs only by punctuation -> it is a duplicate
    # or a near-copy; either way the other joke's text must not appear on the page
    page = client.get(r.headers["location"]).text
    near = "Joke about zorbles, quindle machine and qzaa qzab qzac, retold."
    r2 = _post(client, near)
    page2 = client.get(r2.headers["location"]).text
    for p in (page, page2):
        assert secret not in p
    assert r2.headers["location"].endswith("?r=held_known")
    assert "already in the pool" in page2


def test_hard_block_drops_the_text_and_says_so(client, conn):
    text = "Test line about a child and sex, qzaa qzab qzac."
    r = _post(client, text)
    assert r.headers["location"].endswith("?r=blocked")
    assert conn.execute("SELECT COUNT(*) FROM jokes").fetchone()[0] == 0
    assert _subs(conn)[0]["outcome"] == "blocked" and _subs(conn)[0]["joke_id"] is None
    dump = "\n".join(conn.iterdump())
    assert "qzaa qzab qzac" not in dump  # stored nowhere
    page = client.get(r.headers["location"]).text
    assert "Not saved" in page and "minors" in page


def test_hard_block_applies_to_classics_too(client, conn):
    r = _post(client, "Test line about a child and sex, qzaa qzab qzac.", claim="classic")
    assert r.headers["location"].endswith("?r=blocked")
    assert conn.execute("SELECT COUNT(*) FROM classics").fetchone()[0] == 0


def test_denylist_hold_says_why_without_the_word(client, conn):
    r = _post(client, "Test line, you retard, qzaa qzab qzac.")
    assert r.headers["location"].endswith("?r=held_denylist")
    page = client.get(r.headers["location"]).text
    assert "hold list" in page


def test_duplicate_is_not_stored_twice(client, conn):
    _post(client, "Test line one, qzaa qzab qzac.")
    r = _post(client, "Test line one, qzaa qzab qzac.")
    assert r.headers["location"].endswith("?r=duplicate")
    assert conn.execute("SELECT COUNT(*) FROM jokes").fetchone()[0] == 1


def test_a_race_on_the_same_text_ends_as_a_duplicate(client, conn, monkeypatch):
    """Two requests with one text at once: the loser hits the unique key, and is retried
    once as a plain duplicate instead of a 500."""
    import sqlite3
    from ha import pool
    real, calls = pool.intake, []

    def racing(c, texts, source, **kw):
        if not calls:
            calls.append(1)
            real(c, texts, source, **kw)  # "the other request" stored it first ...
            c.commit()
            raise sqlite3.IntegrityError("UNIQUE constraint failed: jokes.norm_key")
        return real(c, texts, source, **kw)
    monkeypatch.setattr(pool, "intake", racing)
    r = _post(client, "Test line one, qzaa qzab qzac.")
    assert r.status_code == 303 and r.headers["location"].endswith("?r=duplicate")
    assert conn.execute("SELECT COUNT(*) FROM jokes").fetchone()[0] == 1


def test_sent_count_is_the_total_not_the_list(client, conn, monkeypatch):
    monkeypatch.setattr(config, "SUBMIT_MAX_PER_WINDOW", 50)
    for t in placeholder_lines("Count test line", 32):
        _post(client, t)
    assert "32 sent, newest 30 shown" in client.get(f"/submit/{CODE}").text


def test_classic_goes_to_its_own_shelf_never_to_the_pool(client, conn):
    r = _post(client, _stock(), claim="classic")
    assert r.headers["location"].endswith("?r=classic")
    assert conn.execute("SELECT COUNT(*) FROM jokes").fetchone()[0] == 0
    assert conn.execute("SELECT COUNT(*) FROM classics").fetchone()[0] == 1
    r = _post(client, _stock(), claim="classic")
    assert r.headers["location"].endswith("?r=classic_duplicate")
    assert conn.execute("SELECT COUNT(*) FROM classics").fetchone()[0] == 1
    # a rater never gets it, and no joke of kind 'human' exists
    rid = rating.join(conn, CODE)
    assert rating.current_impression(conn, rid) is None


def test_original_matching_a_friends_classic_is_held(client, conn):
    line = "Test line about zorbles, quindles and wumpets, qzaa qzab qzac."
    _post(client, line, claim="classic")
    r = _post(client, line, claim="mine")
    assert r.headers["location"].endswith("?r=held_known")
    page = client.get(r.headers["location"]).text
    assert "classic" in page.lower()


def test_lab_shows_counts_per_source(client, conn):
    add_jokes(conn, placeholder_lines("Lab count claude line", 3), "claude-haiku")
    add_jokes(conn, placeholder_lines("Lab count pd line", 2, start=10), "human-pd")
    _post(client, "Test line one, qzzz qzzy qzzx.")
    _post(client, _stock())
    _post(client, _stock(), claim="classic")
    counts = {r["name"]: r for r in submit.source_counts(conn)}
    assert counts["claude-haiku"]["active"] == 3
    assert counts["human-pd"]["active"] == 2
    assert counts["human-friend"]["active"] == 1 and counts["human-friend"]["held"] == 1
    lab = client.get("/lab").text
    assert "human, a friend" in lab and "Classics shelf" in lab
    assert LABEL in lab  # the lab (local only) shows who each invite is for


def test_claude_check_of_friend_originals(client, conn, monkeypatch):
    from ha import jobs, web
    from ha.claude_client import ClaudeClient
    _post(client, "Test line one, qzzz qzzy qzzx.")
    _post(client, "Test line two, qzzw qzzv qzzu.")
    calls = []

    def respond(argv, prompt):
        n = len(re.findall(r"^\[\d+\]", prompt, flags=re.M))
        return {"verdicts": [{"i": i, "known": "two" in line, "confidence": 0.9, "what": "a test classic"}
                             for i, line in enumerate(prompt.splitlines()[2:], 1) if i <= n]}

    runner = fake_runner(respond, calls)
    monkeypatch.setattr(web, "ClaudeClient", lambda c: ClaudeClient(c, runner=runner))

    def inline(queue, label, fn):
        from ha import db
        c = db.connect()
        try:
            fn(c)
            c.commit()
        finally:
            c.close()
    monkeypatch.setattr(jobs, "submit", inline)
    assert "2 friend jokes not checked by Claude" in client.get("/lab").text
    assert client.post("/lab/submissions/claude-check", follow_redirects=False).status_code == 303
    assert len(calls) == 1  # one call for both
    status = dict(conn.execute("SELECT text, status FROM jokes").fetchall())
    assert status["Test line one, qzzz qzzy qzzx."] == "active"
    assert status["Test line two, qzzw qzzv qzzu."] == "held"
    assert conn.execute("SELECT COUNT(*) FROM submissions WHERE claude_checked_at IS NULL").fetchone()[0] == 0
    page = client.get(f"/submit/{CODE}").text
    assert "a test classic" in page  # the friend sees why
    client.post("/lab/submissions/claude-check")
    assert len(calls) == 1  # nothing left to check, no call


# --- blindness -------------------------------------------------------------------------------

def test_friend_joke_rates_blind(client, conn):
    _post(client, "Written by a friend, allegedly, qzaa qzab qzac.")
    rating.create_invite(conn, "someone else", "rater-inv")
    conn.commit()
    with TestClient(app) as other:
        other.post("/join/rater-inv")
        html_f = other.get("/").text
        tok_f = re.search(r'id="token" value="([^"]+)"', html_f).group(1)
        txt_f = re.search(r'<p class="joke[^"]*" id="joke">(.*?)</p>', html_f, re.S).group(1)
    conn.execute("UPDATE jokes SET status = 'held'")
    add_jokes(conn, ["Written by the machine, allegedly, qzad qzae qzaf."], "claude-sonnet")
    with TestClient(app) as other2:
        other2.post("/join/rater-inv")
        html_c = other2.get("/").text
        tok_c = re.search(r'id="token" value="([^"]+)"', html_c).group(1)
        txt_c = re.search(r'<p class="joke[^"]*" id="joke">(.*?)</p>', html_c, re.S).group(1)
    assert "friend" in txt_f and "machine" in txt_c
    for t in ("Rimas", "school", CODE, "human-friend", "a friend of", "/submit/"):
        assert t.lower() not in html_f.replace(txt_f, "").lower(), f"rate page leaks {t!r}"
    assert html_f.replace(txt_f, "J").replace(tok_f, "T") == html_c.replace(txt_c, "J").replace(tok_c, "T")


def test_json_swap_for_friend_joke_carries_only_text_and_token(client, conn):
    _post(client, "Friend line one, qzaa qzab qzac.")
    _post(client, "Friend line two, qzad qzae qzaf.")
    rating.create_invite(conn, "someone else", "rater-inv")
    conn.commit()
    with TestClient(app) as other:
        other.post("/join/rater-inv")
        tok = re.search(r'id="token" value="([^"]+)"', other.get("/").text).group(1)
        d = other.post("/rate", data={"token": tok, "action": "3"}, headers={"Accept": "application/json"}).json()
    assert set(d["next"]) == {"token", "text"}
    blob = json.dumps(d).lower()
    for t in ("rimas", "friend-", CODE.lower(), "human", "/submit"):
        assert t not in blob


def test_a_friend_never_rates_their_own_jokes(client, conn):
    _post(client, "My own line, qzaa qzab qzac.")
    add_jokes(conn, ["Someone else's line, qzad qzae qzaf."], "claude-haiku")
    me = rating.join(conn, CODE)  # joined with the same invite link
    tok, text = rating.current_impression(conn, me)
    assert "Someone else" in text
    rating.answer(conn, me, tok, "4")
    assert rating.current_impression(conn, me) is None  # only my own is left: never shown


# --- escaping and privacy --------------------------------------------------------------------

def test_html_is_escaped_everywhere(client, conn):
    evil = '<script>alert("x")</script> <b>bold</b> qzaa qzab qzac'
    _post(client, evil)
    page = client.get(f"/submit/{CODE}").text
    assert "<script>alert" not in page and "&lt;script&gt;" in page
    rating.create_invite(conn, '<img src=x onerror=alert(1)>', "evil-label-inv")
    conn.commit()
    lab = client.get("/lab").text
    assert "<img src=x" not in lab and "&lt;img src=x" in lab
    with TestClient(app) as other:
        other.post("/join/evil-label-inv")
        html = other.get("/").text
    assert "<script>alert" not in html and "&lt;script&gt;" in html


def test_bad_flash_param_is_ignored(client):
    r = client.get(f"/submit/{CODE}?r=<script>x</script>")
    assert r.status_code == 200 and "<script>x" not in r.text


def test_no_personal_data_columns_anywhere(conn):
    tables = [r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type = 'table'")]
    for t in ("submissions", "classics"):
        assert t in tables
        cols = [r[1] for r in conn.execute(f"PRAGMA table_info({t})")]
        assert set(cols) <= {"id", "invite_code", "claim", "outcome", "joke_id", "classic_id",
                             "claude_checked_at", "created_at", "text", "norm_key"}, cols
    for t in tables:
        for col in (r[1] for r in conn.execute(f"PRAGMA table_info({t})")):
            if t in {"submissions", "classics"}:
                continue
            assert not re.fullmatch(r"(ip|ip_addr|remote_addr|email|user_agent|ua)", col), (t, col)


def test_rate_limiter_holds_only_the_invite_code(client):
    _post(client, "Test line one, qzaa qzab qzac.")
    assert set(submit.LIMITER.keys()) == {CODE}  # no IP address, nothing else


def test_serve_has_no_access_log(monkeypatch):
    """uvicorn's access log would print every client IP and every /submit/<token> URL."""
    import uvicorn
    from ha import cli
    seen = {}
    monkeypatch.setattr(uvicorn, "run", lambda *a, **kw: seen.update(kw))
    cli.main(["serve", "--port", "8799"])
    assert seen.get("access_log") is False and seen.get("host") == "127.0.0.1"
