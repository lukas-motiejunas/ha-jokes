import inspect
import json

from ha import config, normalise as nmod, pool, safety
from ha.normalise import dedup_key, normalise


def test_quotes_dashes_markdown_whitespace():
    assert normalise("\u201cHi\u201d \u2014 she said\u2026") == '"Hi", she said...'
    assert normalise("**Bold** move \u2014 really") == "Bold move, really"
    assert normalise("1. A joke\n\n  with   spaces") == "A joke with spaces"
    assert normalise("Joke: why?") == "why?"
    assert normalise('"The whole thing quoted."') == "The whole thing quoted."
    assert normalise("It\u2019s 3\u20135 o'clock") == "It's 3-5 o'clock"


def test_old_book_tells():
    assert normalise("BORE, n. A person who talks.") == "Bore: a person who talks."
    assert normalise("A RICH man sent for a physician.") == "A rich man sent for a physician."
    assert normalise('"DID any of you?" asked he.--"I have!"') == '"Did any of you?" asked he. "I have!"'
    assert normalise("worse than one--two of them") == "worse than one, two of them"
    assert normalise("THIS IS ALL CAPS ON PURPOSE") == "THIS IS ALL CAPS ON PURPOSE"


def test_idempotent_on_seed_and_samples():
    seed = json.loads((config.SEED_DIR / "human_jokes.json").read_text(encoding="utf-8"))
    samples = [j["text"] for j in seed["jokes"]] + [
        "\u201cWait\u201d \u2014 *what*?", "- bullet \u2013 dash", "AN editor -- said", "  `code`  ",
    ]
    for s in samples:
        once = normalise(s)
        assert normalise(once) == once, s


def test_dedup_key_ignores_case_and_punctuation():
    assert dedup_key("Hello, World!") == dedup_key("hello world")


def test_seed_jokes_fit_and_pass_intake():
    seed = json.loads((config.SEED_DIR / "human_jokes.json").read_text(encoding="utf-8"))
    for j in seed["jokes"]:
        t = normalise(j["text"])
        assert len(t) <= config.MAX_JOKE_CHARS
        assert not safety.is_hard_blocked(t), t
        assert j["source_id"] in {s["id"] for s in seed["sources"]}


def test_hard_block_examples():
    blocked = [
        "a joke about a pedophile",
        "The teen and the porn star",
        "kids and sex jokes",
        "a schoolgirl strip routine",
        "k\u200bids and s\u00adex jokes",  # invisible characters inside the words
        "\u0441hild porn",  # Cyrillic es instead of c
    ]
    for t in blocked:
        assert safety.is_hard_blocked(t), t
    allowed = [
        "My kid asked why the sky is blue. I said budget cuts.",
        "My girlfriend and I had sex in the car. The parking warden was not impressed.",
        "A dentist pulls coins out of your pocket.",
    ]
    for t in allowed:
        assert not safety.is_hard_blocked(t), t


def test_hard_block_has_no_off_switch():
    # The function takes the text and nothing else, and the module reads no settings.
    assert list(inspect.signature(safety.is_hard_blocked).parameters) == ["text"]
    src = inspect.getsource(safety)
    assert "os.environ" not in src and "getenv" not in src and "import os" not in src


def test_intake_drops_hard_blocked_without_storing(conn):
    rep = pool.intake(conn, ["kids and sex jokes", "A normal joke about a dentist."], "claude-haiku")
    assert rep.dropped_hard == 1 and rep.kept == 1
    texts = [r[0] for r in conn.execute("SELECT text FROM jokes")]
    assert texts == ["A normal joke about a dentist."]
    assert "kids" not in json.dumps([dict(r) for r in conn.execute("SELECT * FROM batches")])


def test_intake_dedup_length_and_denylist(conn):
    long = "word " * 100
    rep = pool.intake(conn, ["Same joke!", "same JOKE", long, "you retard"], "claude-haiku")
    assert (rep.kept, rep.duplicates, rep.over_length, rep.held) == (1, 1, 1, 1)
    statuses = sorted(r[0] for r in conn.execute("SELECT status FROM jokes"))
    assert statuses == ["active", "held", "lab_only"]


def test_split_is_about_30_percent_and_stable():
    keys = [f"joke number {i}" for i in range(2000)]
    share = sum(pool.split_for(dedup_key(k)) == "holdout" for k in keys) / len(keys)
    assert 0.27 < share < 0.33
    assert pool.split_for("abc") == pool.split_for("abc")


def test_normalise_module_has_no_source_input():
    # The normaliser must not know the author; its only input is the text.
    assert list(inspect.signature(nmod.normalise).parameters) == ["text"]


def test_label_strip_keeps_sentences_starting_with_a():
    assert normalise("A. Lincoln walks into a bar.") == "A. Lincoln walks into a bar."
    assert normalise("A.") == "A."
    assert normalise("Q: Why? A: Because.") == "Why? A: Because."
