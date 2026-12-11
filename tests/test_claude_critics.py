import json
import re

import pytest

from ha import claude_client, critics
from ha.claude_client import ClaudeCallError, ClaudeClient

from .conftest import add_jokes, fake_runner, probe_raw


def test_argv_is_stripped_and_budgeted():
    argv = claude_client.build_argv(model="haiku", system_prompt="S", json_schema={"type": "object"}, max_budget_usd=0.1)
    for flag in ("-p", "--system-prompt", "--strict-mcp-config", "--disable-slash-commands",
                 "--no-session-persistence", "--json-schema", "--max-budget-usd"):
        assert flag in argv
    assert argv[argv.index("--tools") + 1] == ""
    assert argv[argv.index("--setting-sources") + 1] == ""
    assert argv[argv.index("--output-format") + 1] == "json"


def test_call_records_ledger_row_from_cli_json(conn):
    calls = []
    client = ClaudeClient(conn, runner=fake_runner(lambda a, p: {"ok": True}, calls))
    res = client.call(prompt="hello", system_prompt="sys", model="haiku", purpose="smoke", detail="unit")
    assert res.data == {"ok": True}
    row = conn.execute("SELECT * FROM llm_calls").fetchone()
    raw = probe_raw()
    assert row["model"] == "claude-haiku-5-5"
    assert row["total_cost_usd"] == pytest.approx(raw["total_cost_usd"])
    assert row["cost_basis"] == "list"
    assert row["cache_create_tokens"] == raw["usage"]["cache_creation_input_tokens"]
    assert row["thinking_tokens"] == raw["usage"]["output_tokens_details"]["thinking_tokens"]
    assert row["session_id"] == raw["session_id"]
    assert json.loads(row["raw_json"])["structured_output"] == {"ok": True}
    # The prompt travels on stdin and the CLI runs in an empty temp directory.
    assert calls[0]["prompt"] == "hello"
    assert "ha-claude-" in calls[0]["cwd"]


def test_error_is_logged_then_raised(conn):
    raw = probe_raw()
    raw.update(is_error=True, subtype="error_max_budget_usd")
    client = ClaudeClient(conn, runner=fake_runner(lambda a, p: raw))
    with pytest.raises(ClaudeCallError):
        client.call(prompt="x", system_prompt="s", model="haiku", purpose="smoke")
    row = conn.execute("SELECT is_error, subtype FROM llm_calls").fetchone()
    assert (row["is_error"], row["subtype"]) == (1, "error_max_budget_usd")


def test_crash_is_logged_then_raised(conn):
    client = ClaudeClient(conn, runner=fake_runner(lambda a, p: RuntimeError("boom")))
    with pytest.raises(ClaudeCallError):
        client.call(prompt="x", system_prompt="s", model="haiku", purpose="smoke")
    assert conn.execute("SELECT is_error FROM llm_calls").fetchone()[0] == 1


def test_result_string_fallback(conn):
    raw = probe_raw()
    del raw["structured_output"]
    raw["result"] = '{"scores": []}'
    client = ClaudeClient(conn, runner=fake_runner(lambda a, p: raw))
    assert client.call(prompt="x", system_prompt="s", model="haiku", purpose="smoke").data == {"scores": []}


def test_guard_refuses_real_cli():
    with pytest.raises(AssertionError, match="HA_FORBID_REAL_CLAUDE"):
        claude_client._spawn(["claude", "-p"], "x", ".")


# --- critics ------------------------------------------------------------------------

def _scorer(score=4, flag_on=None):
    def respond(argv, prompt):
        nums = [int(n) for n in re.findall(r"^\[(\d+)\]", prompt, flags=re.M)]
        out = []
        for i in nums:
            line = re.search(rf"^\[{i}\] (.*)$", prompt, flags=re.M).group(1)
            out.append({"i": i, "score": score, "topic": "work", "reason": "fine",
                        "flag_minor": bool(flag_on and flag_on in line)})
        return {"scores": out}
    return respond


def test_versions_are_frozen(conn, tmp_path):
    d = tmp_path / "critics" / "x"
    d.mkdir(parents=True)
    f = d / "v1.md"
    f.write_text("---\nname: X\nmodel: haiku\ntagline: t\n---\nBe X.\n", encoding="utf-8")
    critics.sync_versions(conn, tmp_path / "critics")
    f.write_text("---\nname: X\nmodel: haiku\ntagline: t\n---\nBe X, but edited.\n", encoding="utf-8")
    with pytest.raises(critics.VersionChanged):
        critics.sync_versions(conn, tmp_path / "critics")
    (d / "v2.md").write_text("---\nname: X\nmodel: haiku\ntagline: t\n---\nBe Y.\n", encoding="utf-8")
    f.write_text("---\nname: X\nmodel: haiku\ntagline: t\n---\nBe X.\n", encoding="utf-8")
    assert len(critics.sync_versions(conn, tmp_path / "critics")) == 2


def test_shipped_critics_parse():
    for p in critics.config.CRITICS_DIR.glob("*/v*.md"):
        cf = critics.parse_file(p)
        assert cf.model in {"haiku", "sonnet", "opus"}


def test_run_critic_batches_by_25_and_hides_ids(conn):
    ids = add_jokes(conn, [f"Joke number {i} about a printer." for i in range(30)])
    calls = []
    client = ClaudeClient(conn, runner=fake_runner(_scorer(), calls))
    cv = conn.execute("SELECT id FROM critic_versions WHERE slug = 'baseline'").fetchone()[0]
    res = critics.run_critic(conn, client, cv, limit=30)
    assert res.scored == 30 and len(calls) == 2
    assert conn.execute("SELECT COUNT(*) FROM critic_scores WHERE critic_version_id = ?", (cv,)).fetchone()[0] == 30
    assert conn.execute("SELECT COUNT(*) FROM llm_calls WHERE critic_version_id = ?", (cv,)).fetchone()[0] == 2
    # Prompt numbering is 1..25 per call, never a database id.
    for c in calls:
        nums = [int(n) for n in re.findall(r"^\[(\d+)\]", c["prompt"], flags=re.M)]
        assert nums == list(range(1, len(nums) + 1))
    assert max(ids) > 25  # so the check above is meaningful
    # A second run finds nothing left to score.
    assert critics.run_critic(conn, client, cv, limit=30).scored == 0


def test_flag_minor_purges_text(conn):
    add_jokes(conn, ["Harmless joke one.", "Suspicious joke two."])
    client = ClaudeClient(conn, runner=fake_runner(_scorer(flag_on="Suspicious")))
    cv = conn.execute("SELECT id FROM critic_versions WHERE slug = 'baseline'").fetchone()[0]
    res = critics.run_critic(conn, client, cv)
    assert res.flagged == 1
    texts = [r[0] for r in conn.execute("SELECT text FROM jokes WHERE status = 'removed'")]
    assert texts and "Suspicious" not in texts[0]


def test_failed_call_stops_run(conn):
    add_jokes(conn, ["A joke."])
    raw = probe_raw()
    raw.update(is_error=True, subtype="error_during_execution")
    client = ClaudeClient(conn, runner=fake_runner(lambda a, p: raw))
    cv = conn.execute("SELECT id FROM critic_versions WHERE slug = 'baseline'").fetchone()[0]
    with pytest.raises(ClaudeCallError):
        critics.run_critic(conn, client, cv)
    assert conn.execute("SELECT status FROM critic_runs").fetchone()[0] == "failed"
