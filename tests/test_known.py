"""The known-joke check (src/ha/known.py): local matcher, Claude layer, holds and releases.

Joke texts here are test inputs, never pool content. The stock puns are quoted from the
curated list's MIT source (seed/known_jokes.json); the "original" lines are written for
these tests to probe false positives.
"""

import json
import re

import pytest

from ha import config, generators, known, rating
from ha.claude_client import ClaudeClient
from ha.engines import FakeEngine
from ha.engines.fake import placeholder_lines

from .conftest import add_jokes, add_rater, fake_runner


def _layers(text, matcher=None):
    m = matcher or known.LocalMatcher()
    return {x.layer for x in m.check(text)}


# --- the local matcher ----------------------------------------------------------------------

@pytest.mark.parametrize("text", [
    "What do you call a fake noodle? An impasta.",
    "Why did the scarecrow get promoted? He was outstanding in his field.",  # reworded setup
    "Why did the maths book look sad? Because it had too many problems.",  # maths vs math
    "What do you call an alligator in a vest? An investigator.",
    "What do you call a dog magician? A labracadabrador.",
    "Why don't skeletons ever tell jokes? They don't have the guts.",
    "How do you organise a space party? You planet!",
    "What do you call a bear with no teeth? A gummy bear.",
])
def test_classic_puns_are_flagged(text):
    assert _layers(text), text


@pytest.mark.parametrize("text", [
    # each one shares a word with a classic, but not the gag
    "I ordered pasta at the airport and it cost more than my flight.",
    "My pasta has trust issues: it keeps clinging to the colander.",
    "The investigator found my car keys in the fridge, next to my dignity.",
    "My aunt is outstanding at parallel parking and terrible at everything else.",
    "I bought gummy bears for the kids and ate them in the car park.",
    "The skeleton key opened every door except the one to my fridge.",
    "My maths teacher said I have potential. My bank says otherwise.",
    "I joined a space programme for introverts. Nobody launches.",
    "The dentist told me my teeth are fine but my jokes need a filling.",
])
def test_originals_that_share_a_word_are_not_flagged(text):
    assert _layers(text) == set(), text


def test_similarity_drops_template_words_and_plurals():
    a = known.tokens("Why did the maths book look sad? Because it had too many problems.")
    b = known.tokens("Why did the math book look sad? It had too many problems.")
    assert a == b
    assert "why" not in a and "because" not in a


def test_short_jokes_are_not_fuzzy_matched():
    # Two content words each: too little to judge, so similarity says nothing.
    assert known.similarity(known.tokens("Cat? Hat."), known.tokens("Cat hat!")) == 0.0


def test_pool_layer_finds_a_retold_pool_joke_but_not_a_same_template_one():
    m = known.LocalMatcher(stock=[])
    m.add(1, "My neighbour bakes bread every Sunday and the whole street smells like smugness.")
    near = m.check("My neighbour bakes bread every single Sunday, and the whole street smells of smugness.")
    assert [x.layer for x in near] == ["pool"] and near[0].matched == "joke 1"
    assert near[0].score >= config.KNOWN_FUZZY_MIN
    other = m.check("My neighbour washes his car every Sunday and the whole street smells like wax.")
    assert other == []


def test_every_keyword_rule_matches_its_own_stock_joke():
    """A typo in a rule would make it dead weight; each rule must at least catch its source."""
    for sj in known.load_stock():
        for rule in sj.rules:
            assert all(p.search(sj.text.lower()) for p in rule), (sj.id, [p.pattern for p in rule])


def test_stock_list_is_cited_and_permissive():
    data = json.loads(known.stock_path().read_text(encoding="utf-8"))
    src = data["source"]
    assert src["license"] == "MIT" and re.fullmatch(r"[0-9a-f]{40}", src["commit"])
    assert src["commit"] in src["url"]
    assert (config.SEED_DIR / "known_jokes_LICENCE.txt").read_text(encoding="utf-8").startswith("MIT License")
    ids = [j["id"] for j in data["jokes"]]
    assert len(ids) == len(set(ids)) and all(j["setup"] and j["punchline"] for j in data["jokes"])


# --- intake: the local layer holds, never deletes ---------------------------------------------

def _batch_counts_add_up(conn, bid):
    b = conn.execute("SELECT * FROM batches WHERE id = ?", (bid,)).fetchone()
    assert b["made"] == b["kept"] + b["duplicates"] + b["over_length"] + b["held"] + b["known"] + b["dropped_hard"]
    return b


def test_intake_holds_a_stock_pun_as_known_and_keeps_it_from_raters(conn):
    lines = placeholder_lines("Original test line", 3) + ["What do you call a fake noodle? An impasta."]
    bid = generators.run_batch(conn, FakeEngine(lines=lines), len(lines))
    b = _batch_counts_add_up(conn, bid)
    assert (b["kept"], b["known"]) == (3, 1)
    j = conn.execute("SELECT * FROM jokes WHERE text LIKE '%impasta%'").fetchone()
    assert (j["status"], j["hold_reason"]) == ("held", "known")
    layers = {r["layer"] for r in conn.execute("SELECT layer FROM known_matches WHERE joke_id = ?", (j["id"],))}
    assert {"stock", "keyword"} <= layers
    # a rater can go through every joke and never be served it
    rid = add_rater(conn)
    served = set()
    while (imp := rating.current_impression(conn, rid)):
        served.add(imp[1])
        rating.answer(conn, rid, imp[0], "3")
    assert len(served) == 3 and not any("impasta" in t for t in served)


def test_the_human_controls_are_checked_but_never_held(conn):
    add_jokes(conn, ["What do you call a fake noodle? An impasta."], "human-pd")
    j = conn.execute("SELECT id, status FROM jokes").fetchone()
    assert j["status"] == "active"
    assert conn.execute("SELECT COUNT(*) FROM known_matches WHERE joke_id = ?", (j["id"],)).fetchone()[0] >= 1


def test_a_generated_copy_of_a_pool_joke_is_held(conn):
    add_jokes(conn, ["A man walked into a library and asked for a book about paranoia. The librarian whispered: it's behind you."],
              "human-pd")
    bid = generators.run_batch(conn, FakeEngine(lines=[
        "A man walks into a library and asks for books about paranoia. The librarian whispers: they're behind you!"]), 1)
    assert _batch_counts_add_up(conn, bid)["known"] == 1
    assert conn.execute("SELECT layer FROM known_matches WHERE layer = 'pool'").fetchone()


# --- the Claude layer ------------------------------------------------------------------------

def _verdicts(rule):
    """A fake Claude: rule(text) -> (known, confidence, what) per numbered joke."""
    def respond(argv, prompt):
        out = []
        for i, text in re.findall(r"^\[(\d+)\] (.*)$", prompt, flags=re.M):
            k, c, w = rule(text)
            out.append({"i": int(i), "known": k, "confidence": c, "what": w})
        return {"verdicts": out}
    return respond


def test_claude_layer_is_one_stripped_haiku_call_per_batch(conn):
    calls = []
    client = ClaudeClient(conn, runner=fake_runner(
        _verdicts(lambda t: ("tag qzad" in t, 0.9, "the qzad one") if "tag" in t else (False, 0.1, "")), calls))
    lines = [f"Generated test line {i}, tag {w}." for i, w in enumerate(["qzaa qzab qzac", "qzad qzae qzaf", "qzag qzah qzai"])]
    bid = generators.run_batch(conn, FakeEngine(lines=lines), 3, known_client=client)
    assert len(calls) == 1
    argv = calls[0]["argv"]
    assert argv[argv.index("--model") + 1] == config.KNOWN_CLAUDE_MODEL == "haiku"
    for flag in ("--json-schema", "--system-prompt", "--strict-mcp-config", "--no-session-persistence"):
        assert flag in argv
    assert argv[argv.index("--tools") + 1] == ""
    # text only: no joke ids, no source, no batch
    assert "fake" not in calls[0]["prompt"].lower() and "B-" not in calls[0]["prompt"]
    row = conn.execute("SELECT purpose, batch_id, n_items, total_cost_usd FROM llm_calls").fetchone()
    assert (row["purpose"], row["batch_id"], row["n_items"]) == ("known-check", bid, 3) and row["total_cost_usd"] > 0
    b = _batch_counts_add_up(conn, bid)
    assert (b["kept"], b["known"], b["error"]) == (2, 1, None)
    held = conn.execute("SELECT j.text, m.matched, m.score FROM jokes j JOIN known_matches m ON m.joke_id = j.id "
                        "WHERE j.status = 'held' AND m.layer = 'claude'").fetchall()
    assert len(held) == 1 and "qzad" in held[0]["text"] and held[0]["matched"] == "the qzad one"


def test_low_confidence_claude_verdict_is_recorded_not_held(conn):
    client = ClaudeClient(conn, runner=fake_runner(_verdicts(lambda t: (True, 0.3, "maybe something"))))
    bid = generators.run_batch(conn, FakeEngine(lines=placeholder_lines("Unsure line", 2)), 2, known_client=client)
    b = _batch_counts_add_up(conn, bid)
    assert (b["kept"], b["known"]) == (2, 0)
    assert conn.execute("SELECT COUNT(*) FROM known_matches WHERE layer = 'claude' AND score = 0.3").fetchone()[0] == 2


def test_a_failed_claude_check_keeps_the_batch_and_says_so(conn):
    client = ClaudeClient(conn, runner=fake_runner(lambda a, p: RuntimeError("network down")))
    bid = generators.run_batch(conn, FakeEngine(lines=placeholder_lines("Kept line", 2)), 2, known_client=client)
    b = conn.execute("SELECT * FROM batches WHERE id = ?", (bid,)).fetchone()
    assert b["status"] == "done" and b["kept"] == 2 and "known check (Claude) failed" in b["error"]
    assert conn.execute("SELECT is_error FROM llm_calls").fetchone()[0] == 1


def test_no_client_means_the_batch_says_the_claude_layer_did_not_run(conn):
    bid = generators.run_batch(conn, FakeEngine(lines=placeholder_lines("Line", 1)), 1)
    assert "Claude layer not run" in conn.execute("SELECT error FROM batches WHERE id = ?", (bid,)).fetchone()[0]


# --- release and scan ------------------------------------------------------------------------

def test_release_is_recorded_and_sticks_through_a_rescan(conn):
    bid = generators.run_batch(conn, FakeEngine(lines=["What do you call a fake noodle? An impasta."]), 1)
    jid = conn.execute("SELECT id FROM jokes WHERE hold_reason = 'known'").fetchone()[0]
    assert known.release(conn, jid, "it's actually original")
    assert conn.execute("SELECT status, hold_reason FROM jokes WHERE id = ?", (jid,)).fetchone()[:] == ("active", None)
    d = conn.execute("SELECT decision, note FROM known_decisions WHERE joke_id = ?", (jid,)).fetchone()
    assert d[:] == ("released", "it's actually original")
    known.scan(conn)
    assert conn.execute("SELECT status FROM jokes WHERE id = ?", (jid,)).fetchone()[0] == "active"
    assert not known.release(conn, jid)  # only a held-known joke can be released
    _batch_counts_add_up(conn, bid)


def test_scan_holds_old_pool_jokes_never_deletes_and_reports_both_layers(conn):
    # Simulate a pool from before the check: insert straight into the table.
    from ha import pool
    sid = pool.source_id(conn, "qwen-abliterated")
    bid = conn.execute("INSERT INTO batches(source_id, engine, requested, made, kept, status) "
                       "VALUES (?, 'llama:qwen-abliterated', 3, 3, 3, 'done')", (sid,)).lastrowid
    texts = ["What do you call a fake noodle? An impasta.",
             "What do you call a fish wearing a bowtie? Sofishticated.",
             "Test original line, tag qzaa qzab qzac."]
    for t in texts:
        conn.execute("INSERT INTO jokes(batch_id, source_id, text, norm_key, split) VALUES (?, ?, ?, ?, 'train')",
                     (bid, sid, t, re.sub(r"[^a-z0-9]", "", t.lower())))
    conn.commit()
    client = ClaudeClient(conn, runner=fake_runner(_verdicts(
        lambda t: (True, 0.95, "classic") if ("noodle" in t or "fish" in t) else (False, 0.05, ""))))
    rep = {s.batch_id: s for s in known.scan(conn, client)}[bid]
    assert rep.checked == 3
    impasta, fish, _ = [r[0] for r in conn.execute("SELECT id FROM jokes ORDER BY id")]
    assert rep.local == {impasta} and rep.claude == {impasta, fish}
    assert rep.held_now == 2
    assert conn.execute("SELECT COUNT(*) FROM jokes").fetchone()[0] == 3  # nothing deleted
    b = _batch_counts_add_up(conn, bid)
    assert (b["kept"], b["known"]) == (1, 2)
    # a second scan changes nothing
    again = {s.batch_id: s for s in known.scan(conn)}[bid]
    assert again.held_now == 0 and _batch_counts_add_up(conn, bid)["known"] == 2


def _raw_batch(conn, source, texts):
    """A batch inserted straight into the tables, as if from before the check existed."""
    from ha import pool
    sid = pool.source_id(conn, source)
    bid = conn.execute("INSERT INTO batches(source_id, engine, requested, made, kept, status) "
                       "VALUES (?, 'old', ?, ?, ?, 'done')", (sid, len(texts), len(texts), len(texts))).lastrowid
    for t in texts:
        conn.execute("INSERT INTO jokes(batch_id, source_id, text, norm_key, split) VALUES (?, ?, ?, ?, 'train')",
                     (bid, sid, t, re.sub(r"[^a-z0-9]", "", t.lower())))
    conn.commit()
    return bid


def test_scan_flags_only_the_later_of_two_near_copies(conn):
    bid = _raw_batch(conn, "claude-haiku", [
        "My neighbour bakes bread every Sunday and the whole street smells like smugness.",
        "My neighbour bakes bread every single Sunday, and the whole street smells of smugness.",
    ])
    first, second = [r[0] for r in conn.execute("SELECT id FROM jokes ORDER BY id")]
    rep = {s.batch_id: s for s in known.scan(conn)}[bid]
    assert rep.by_layer.get("pool") == {second}
    assert conn.execute("SELECT status FROM jokes WHERE id = ?", (first,)).fetchone()[0] == "active"
    assert conn.execute("SELECT matched FROM known_matches WHERE joke_id = ?", (second,)).fetchone()[0] == f"joke {first}"


def test_scan_never_holds_the_human_controls(conn):
    bid = _raw_batch(conn, "human-pd", ["What do you call a fake noodle? An impasta."])
    client = ClaudeClient(conn, runner=fake_runner(_verdicts(lambda t: (True, 0.99, "classic"))))
    rep = {s.batch_id: s for s in known.scan(conn, client)}[bid]
    assert rep.exempt and rep.local and rep.claude and rep.held_now == 0
    assert conn.execute("SELECT status FROM jokes").fetchone()[0] == "active"


def test_denylist_holds_are_not_relabelled_known(conn, tmp_path, monkeypatch):
    from ha import safety
    monkeypatch.setattr(safety, "_denylist_path", lambda: tmp_path / "deny.txt")
    (tmp_path / "deny.txt").write_text("noodle\n", encoding="utf-8")
    generators.run_batch(conn, FakeEngine(lines=["What do you call a fake noodle? An impasta."]), 1)
    j = conn.execute("SELECT status, hold_reason FROM jokes").fetchone()
    assert j[:] == ("held", "denylist")


# --- the lab ---------------------------------------------------------------------------------

@pytest.fixture
def lab(conn):
    from fastapi.testclient import TestClient
    from ha.web import app
    with TestClient(app) as c:
        yield c


def test_lab_shows_known_counts_and_the_held_list_with_reasons(conn, lab):
    generators.run_batch(conn, FakeEngine(lines=["What do you call a fake noodle? An impasta."]
                                          + placeholder_lines("Lab line", 2)), 3)
    page = lab.get("/lab").text
    assert ">Known<" in page
    review = lab.get("/lab/review").text
    assert "Known jokes held" in review and "impasta" in review
    assert "keyword" in review and "ojapi-202" in review
    # the denylist/report queue itself does not list it
    queue_part = review.split("Known jokes held")[0]
    assert "impasta" not in queue_part


def test_release_button_records_the_decision(conn, lab):
    generators.run_batch(conn, FakeEngine(lines=["What do you call a fake noodle? An impasta."]), 1)
    jid = conn.execute("SELECT id FROM jokes").fetchone()[0]
    r = lab.post(f"/lab/known/{jid}/release", data={"note": "owner says original"}, follow_redirects=False)
    assert r.status_code == 303
    conn.commit()
    assert conn.execute("SELECT status FROM jokes WHERE id = ?", (jid,)).fetchone()[0] == "active"
    assert conn.execute("SELECT note FROM known_decisions").fetchone()[0] == "owner says original"


def test_release_refuses_cross_site_posts(conn, lab):
    generators.run_batch(conn, FakeEngine(lines=["What do you call a fake noodle? An impasta."]), 1)
    jid = conn.execute("SELECT id FROM jokes").fetchone()[0]
    r = lab.post(f"/lab/known/{jid}/release", headers={"Origin": "https://evil.example"})
    assert r.status_code == 403


def test_review_approve_cannot_bypass_the_known_release(conn, lab):
    generators.run_batch(conn, FakeEngine(lines=["What do you call a fake noodle? An impasta."]), 1)
    jid = conn.execute("SELECT id FROM jokes").fetchone()[0]
    lab.post(f"/lab/review/{jid}/approve", follow_redirects=False)
    conn.commit()
    assert conn.execute("SELECT status FROM jokes WHERE id = ?", (jid,)).fetchone()[0] == "held"


# --- the CLI ---------------------------------------------------------------------------------

def test_cli_known_check_runs_local_only_without_flag(conn, capsys):
    from ha import cli
    add_jokes(conn, ["What do you call a fake noodle? An impasta."], "qwen-abliterated")
    assert cli.main(["known-check"]) == 0
    out = capsys.readouterr().out
    assert "Claude layer: not run" in out
