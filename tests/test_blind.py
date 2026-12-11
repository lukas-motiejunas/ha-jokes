"""The blindness contract (concept section 3.6): nothing a rater receives before rating a
joke may depend on who wrote it. Checked on the HTML and on the JSON swap."""

import re

import pytest
from fastapi.testclient import TestClient

from ha import pool, rating
from ha.web import app

from .conftest import add_jokes

SAME_TEXT_LEN = "x" * 40
TELLS = ["claude", "qwen", "llama", "gutenberg", "public domain", "human-pd", "haiku", "sonnet",
         "batch", "source", "B-0", "data-id", "data-src", "data-joke"]


@pytest.fixture
def client(conn):
    rating.create_invite(conn, "friends", "inv1")
    conn.commit()
    with TestClient(app) as c:
        c.post("/join/inv1")
        yield c


def _strip(html: str, text: str, token: str) -> str:
    return html.replace(text, "JOKE").replace(token, "TOKEN")


def _page(c):
    html = c.get("/").text
    tok = re.search(r'id="token" value="([^"]+)"', html).group(1)
    text = re.search(r'<p class="joke[^"]*" id="joke">(.*?)</p>', html, re.S).group(1)
    return html, text, tok


def test_page_is_identical_whoever_wrote_the_joke(client, conn):
    # Rater A gets the only joke: machine-written.
    add_jokes(conn, ["Written by the machine, allegedly."], "claude-sonnet")
    html_a, text_a, tok_a = _page(client)
    # Swap the pool: now the only active joke is human-written; rater B gets it.
    conn.execute("UPDATE jokes SET status = 'held'")
    add_jokes(conn, ["Written by a person in 1865, allegedly."], "human-pd")
    with TestClient(app) as other:
        other.post("/join/inv1")
        html_b, text_b, tok_b = _page(other)
    assert "machine" in text_a and "person" in text_b
    for html in (html_a, html_b):
        lowered = html.lower()
        for t in TELLS:
            assert t.lower() not in lowered, f"rate page leaks {t!r}"
    assert _strip(html_a, text_a, tok_a) == _strip(html_b, text_b, tok_b)


def test_json_swap_carries_only_text_and_token(client, conn):
    add_jokes(conn, ["First.", "Second."], "qwen-abliterated")
    tok = re.search(r'id="token" value="([^"]+)"', client.get("/").text).group(1)
    d = client.post("/rate", data={"token": tok, "action": "2"}, headers={"Accept": "application/json"}).json()
    assert set(d["next"]) == {"token", "text"}
    blob = str(d).lower()
    for t in TELLS:
        assert t.lower() not in blob


def test_token_is_not_the_joke_id(client, conn):
    ids = add_jokes(conn, ["Only joke."])
    tok = re.search(r'id="token" value="([^"]+)"', client.get("/").text).group(1)
    assert tok != str(ids[0]) and len(tok) >= 20
