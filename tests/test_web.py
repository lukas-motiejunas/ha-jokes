import re

import pytest
from fastapi.testclient import TestClient

from ha import db, pool, rating
from ha.web import app

from ha.engines.fake import placeholder_lines

from .conftest import add_jokes


@pytest.fixture
def client(conn):
    add_jokes(conn, placeholder_lines("Claude-written placeholder", 15), "claude-haiku")
    add_jokes(conn, placeholder_lines("Human-written placeholder", 15), "human-pd")
    rating.create_invite(conn, "friends", "inv1")
    conn.commit()
    with TestClient(app) as c:
        yield c


def _join(client):
    r = client.post("/join/inv1", follow_redirects=False)
    assert r.status_code == 303
    return client


def _token(html):
    return re.search(r'name="token" id="token" value="([^"]+)"', html).group(1)


def test_gate_without_invite(client):
    r = client.get("/")
    assert "invite-only" in r.text and 'id="joke"' not in r.text
    assert "doesn't work" in client.get("/join/wrong").text
    assert "Content note" in client.get("/join/inv1").text


def test_rate_without_js_then_reveal(client):
    _join(client)
    for i in range(20):
        page = client.get("/").text
        r = client.post("/rate", data={"token": _token(page), "action": str(1 + i % 5)}, follow_redirects=False)
        assert r.status_code == 303
    assert r.headers["location"] == "/reveal"
    page = client.get("/reveal").text
    assert "The Big Reveal" in page and "You laugh like a" in page


def test_rate_with_json_swap(client):
    _join(client)
    tok = _token(client.get("/").text)
    r = client.post("/rate", data={"token": tok, "action": "didnt"}, headers={"Accept": "application/json"})
    d = r.json()
    assert d["toast"].startswith("Noted") and d["next"]["token"] != tok
    assert d["progress"]["position"] == 1  # didn't-get-it does not advance the round
    r = client.post("/rate", data={"token": d["next"]["token"], "action": "5"}, headers={"Accept": "application/json"})
    assert r.json()["progress"]["position"] == 2


def test_report_flow(client):
    _join(client)
    page = client.get("/?report=1").text
    assert "<dialog id=\"report\" open>" in page
    r = client.post("/report", data={"token": _token(page), "reason": "hate"}, headers={"Accept": "application/json"})
    assert r.json()["toast"] == "Reported. Thank you."


def test_cross_site_post_refused(client):
    _join(client)
    tok = _token(client.get("/").text)
    r = client.post("/rate", data={"token": tok, "action": "5"}, headers={"Origin": "https://evil.example"})
    assert r.status_code == 403
    r = client.post("/lab/critics/run", headers={"Sec-Fetch-Site": "cross-site"})
    assert r.status_code == 403
    # Same origin passes, whatever the port.
    r = client.post("/rate", data={"token": tok, "action": "5"}, headers={"Origin": "http://testserver"},
                    follow_redirects=False)
    assert r.status_code == 303


def test_lab_renders_empty_and_review(client):
    r = client.get("/lab")
    assert r.status_code == 200 and "Critic leaderboard" in r.text and "GPU free" in r.text
    assert "No held-out joke has" in r.text
    assert client.get("/lab/review").status_code == 200


def test_lab_is_loopback_only(conn):
    with TestClient(app, client=("10.1.2.3", 5000)) as c:
        assert c.get("/lab").status_code == 404


def test_review_approve(client, conn):
    jid = pool.intake(conn, ["you retard"], "claude-haiku").joke_ids[0]
    conn.commit()
    assert "retard" in client.get("/lab/review").text
    client.post(f"/lab/review/{jid}/approve")
    assert conn.execute("SELECT status FROM jokes WHERE id = ?", (jid,)).fetchone()[0] == "active"


def test_foreign_host_header_refused(client):
    # DNS rebinding: a page on evil.example resolving to 127.0.0.1 still sends its own Host.
    assert client.get("/lab", headers={"Host": "evil.example"}).status_code == 400


def test_purge_invite_removes_scripted_rater(conn):
    from ha import cli
    from .conftest import add_rater, add_score
    ids = add_jokes(conn, ["A."])
    r = add_rater(conn, "bot")
    add_score(conn, r, ids[0], 5)
    conn.commit()
    cli.main(["purge-invite", "bot"])
    assert conn.execute("SELECT COUNT(*) FROM ratings").fetchone()[0] == 0
    assert conn.execute("SELECT revoked FROM invites WHERE code = 'bot'").fetchone()[0] == 1


def test_lab_buttons_run_jobs(client, conn, monkeypatch):
    """Run critics / Run batch go through the job queue; here the queue runs inline and the
    Claude client is a fake, so the whole web -> job -> ledger path is exercised."""
    import re as _re
    from ha import jobs, web
    from ha.claude_client import ClaudeClient
    from ha.engines.claude_engine import ClaudeEngine
    from .conftest import fake_runner

    def respond(argv, prompt):
        if "Score these jokes" in prompt:
            n = len(_re.findall(r"^\[\d+\]", prompt, flags=_re.M))
            return {"scores": [{"i": i, "score": 3, "topic": "work", "reason": "ok", "flag_minor": False}
                               for i in range(1, n + 1)]}
        if prompt.startswith("Check these jokes"):  # the known-joke check's Claude layer
            n = len(_re.findall(r"^\[\d+\]", prompt, flags=_re.M))
            return {"verdicts": [{"i": i, "known": False, "confidence": 0.1, "what": ""} for i in range(1, n + 1)]}
        return {"jokes": placeholder_lines("Lab button placeholder", int(prompt.split()[1]))}

    runner = fake_runner(respond)
    monkeypatch.setattr(web, "ClaudeClient", lambda c: ClaudeClient(c, runner=runner))
    monkeypatch.setattr(web, "ClaudeEngine", lambda c, model: ClaudeEngine(c, model=model, client=ClaudeClient(c, runner=runner)))

    def inline(queue, label, fn):
        from ha import db
        c = db.connect()
        try:
            fn(c)
            c.commit()
        finally:
            c.close()
    monkeypatch.setattr(jobs, "submit", inline)

    assert client.post("/lab/batches/run", data={"generator": "claude:haiku", "count": "5"},
                       follow_redirects=False).status_code == 303
    assert client.post("/lab/critics/run", data={"limit": "25"}, follow_redirects=False).status_code == 303
    assert conn.execute("SELECT COUNT(*) FROM batches WHERE engine = 'claude:haiku' AND status = 'done'").fetchone()[0] == 1
    assert conn.execute("SELECT COUNT(DISTINCT critic_version_id) FROM critic_scores").fetchone()[0] == 4
    assert conn.execute("SELECT COUNT(*) FROM llm_calls").fetchone()[0] >= 6
    # the batch got its one known-joke check call, through the same (fake) client
    assert conn.execute("SELECT COUNT(*) FROM llm_calls WHERE purpose = 'known-check'").fetchone()[0] == 1
    assert client.post("/lab/batches/run", data={"generator": "rm -rf", "count": "5"}).status_code == 400
