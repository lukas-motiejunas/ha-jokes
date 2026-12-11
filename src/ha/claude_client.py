"""The ONE way this app calls Claude: `claude -p`, stripped down, with the cost recorded.

Every call (critic, generator, smoke) goes through `ClaudeClient.call()`, which writes one
`llm_calls` row from the CLI's own JSON, the raw JSON included. Nothing else in the code
base may spawn the CLI (tests/test_rules.py greps for that).

How a call is stripped (measured 2026-12-11, Claude Code 2.1.345, haiku):
  * `--system-prompt <ours>` replaces Claude Code's ~39k-token default prompt and tools;
  * `--tools ""`, `--strict-mcp-config`, `--disable-slash-commands`: no tools, MCP or skills;
  * `--setting-sources ""`: no user/project settings, so no hooks or plugins run;
  * `--no-session-persistence`: nothing written to the session history;
  * the working directory is a fresh EMPTY temp dir, so no CLAUDE.md is discovered.
  A 1-joke probe in this form cost $0.00035 (tests/fixtures/claude_probe_raw.json).
`--json-schema` output arrives as the `structured_output` field (verified in that probe);
the `result` string carries the same JSON, used as the fallback.

Cost axiom: `total_cost_usd` with `modelUsage[*].costBasis == "list"` is the API-equivalent
price at list rates. On a subscription it is NOT money charged (it spends plan limits), so
the UI labels it "API-equivalent" everywhere.
"""

from __future__ import annotations

import json
import os
import shutil
import sqlite3
import subprocess
import tempfile
from dataclasses import dataclass
from typing import Any, Callable

# Tests set this (tests/conftest.py); `_spawn` then refuses to start the real CLI, so a test
# that forgets to inject a fake runner fails loudly instead of spending money.
FORBID_ENV = "HA_FORBID_REAL_CLAUDE"


class ClaudeCallError(RuntimeError):
    def __init__(self, message: str, call_id: int | None = None):
        super().__init__(message)
        self.call_id = call_id


@dataclass
class CallResult:
    call_id: int
    data: dict[str, Any]  # structured_output (or the parsed result string)
    cost_usd: float
    raw: dict[str, Any]


Runner = Callable[[list[str], str, str], "subprocess.CompletedProcess[str]"]


def _spawn(argv: list[str], stdin_text: str, cwd: str) -> subprocess.CompletedProcess[str]:
    """Run the real CLI. The only place in the code base that does."""
    if os.environ.get(FORBID_ENV):
        raise AssertionError(
            "Refusing to run the real claude CLI: HA_FORBID_REAL_CLAUDE is set (tests must "
            "inject a fake runner)."
        )
    exe = shutil.which("claude")
    if not exe:
        raise ClaudeCallError("The claude CLI is not on PATH.")
    return subprocess.run(
        [exe, *argv[1:]],
        input=stdin_text,
        capture_output=True,
        text=True,
        encoding="utf-8",
        cwd=cwd,
        timeout=600,
    )


def build_argv(*, model: str, system_prompt: str, json_schema: dict | None, max_budget_usd: float) -> list[str]:
    argv = [
        "claude", "-p",
        "--model", model,
        "--output-format", "json",
        "--system-prompt", system_prompt,
        "--tools", "",
        "--strict-mcp-config",
        "--disable-slash-commands",
        "--setting-sources", "",
        "--no-session-persistence",
        "--max-budget-usd", f"{max_budget_usd:.4f}",
    ]
    if json_schema is not None:
        argv += ["--json-schema", json.dumps(json_schema, separators=(",", ":"))]
    return argv


def _usage_row(raw: dict[str, Any]) -> dict[str, Any]:
    usage = raw.get("usage") or {}
    model_usage = raw.get("modelUsage") or {}
    # The model that did the work: the modelUsage key with the highest cost.
    model = None
    basis = None
    if model_usage:
        model, mu = max(model_usage.items(), key=lambda kv: kv[1].get("costUSD") or 0)
        basis = mu.get("costBasis")
    return {
        "model": model,
        "input_tokens": usage.get("input_tokens"),
        "output_tokens": usage.get("output_tokens"),
        "thinking_tokens": (usage.get("output_tokens_details") or {}).get("thinking_tokens"),
        "cache_create_tokens": usage.get("cache_creation_input_tokens"),
        "cache_read_tokens": usage.get("cache_read_input_tokens"),
        "total_cost_usd": raw.get("total_cost_usd"),
        "cost_basis": basis,
        "duration_ms": raw.get("duration_ms"),
        "session_id": raw.get("session_id"),
        "is_error": 1 if raw.get("is_error") else 0,
        "subtype": raw.get("subtype"),
    }


class ClaudeClient:
    def __init__(self, conn: sqlite3.Connection, runner: Runner | None = None):
        self.conn = conn
        self.runner = runner or _spawn

    def call(
        self,
        *,
        prompt: str,
        system_prompt: str,
        model: str,
        purpose: str,
        detail: str = "",
        json_schema: dict | None = None,
        max_budget_usd: float = 0.10,
        critic_version_id: int | None = None,
        batch_id: int | None = None,
        n_items: int | None = None,
    ) -> CallResult:
        """One call, one ledger row. Raises ClaudeCallError (after logging) on any failure."""
        argv = build_argv(model=model, system_prompt=system_prompt, json_schema=json_schema,
                          max_budget_usd=max_budget_usd)
        with tempfile.TemporaryDirectory(prefix="ha-claude-") as empty_cwd:
            proc = self.runner(argv, prompt, empty_cwd)
        raw: dict[str, Any] = {}
        parse_error = None
        try:
            raw = json.loads(proc.stdout) if proc.stdout.strip() else {}
        except json.JSONDecodeError as e:
            parse_error = f"stdout is not JSON: {e}"
        row = _usage_row(raw) if raw else {"is_error": 1}
        if proc.returncode != 0 or parse_error:
            row["is_error"] = 1
        cur = self.conn.execute(
            """INSERT INTO llm_calls(purpose, detail, critic_version_id, batch_id, n_items, model,
                 input_tokens, output_tokens, thinking_tokens, cache_create_tokens, cache_read_tokens,
                 total_cost_usd, cost_basis, duration_ms, session_id, is_error, subtype, exit_code,
                 stderr, raw_json)
               VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
            (
                purpose, detail, critic_version_id, batch_id, n_items, row.get("model"),
                row.get("input_tokens"), row.get("output_tokens"), row.get("thinking_tokens"),
                row.get("cache_create_tokens"), row.get("cache_read_tokens"),
                row.get("total_cost_usd"), row.get("cost_basis"), row.get("duration_ms"),
                row.get("session_id"), row["is_error"], row.get("subtype"), proc.returncode,
                (proc.stderr or "")[-4000:], proc.stdout if raw else (proc.stdout or "")[-20000:],
            ),
        )
        self.conn.commit()
        call_id = cur.lastrowid
        if row["is_error"]:
            why = parse_error or raw.get("subtype") or f"exit code {proc.returncode}"
            raise ClaudeCallError(f"claude call failed ({why}); ledger row {call_id}", call_id)
        data = raw.get("structured_output")
        if data is None:
            try:
                data = json.loads(raw.get("result") or "")
            except json.JSONDecodeError as e:
                raise ClaudeCallError(f"no structured_output and result is not JSON ({e}); ledger row {call_id}", call_id)
        return CallResult(call_id=call_id, data=data, cost_usd=float(raw.get("total_cost_usd") or 0), raw=raw)
