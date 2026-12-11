"""Claude as a generator, through the one ClaudeClient (so every call is in the ledger)."""

from __future__ import annotations

import sqlite3

from ..claude_client import ClaudeClient
from .base import Engine, GenOutput, GeneratorPrompt, RunHooks

JOKES_SCHEMA = {
    "type": "object",
    "properties": {"jokes": {"type": "array", "items": {"type": "string"}}},
    "required": ["jokes"],
}

PER_CALL = 20  # jokes per call


class ClaudeEngine(Engine):
    uses_gpu = False

    def __init__(self, conn: sqlite3.Connection, model: str = "sonnet", client: ClaudeClient | None = None,
                 max_budget_usd: float = 0.25):
        self.conn = conn
        self.model = model
        self.client = client or ClaudeClient(conn)
        self.max_budget_usd = max_budget_usd
        self.name = f"claude:{model}"
        self.source = f"claude-{model}"

    def available(self) -> tuple[bool, str]:
        return True, ""

    def generate(self, n: int, prompt: GeneratorPrompt, hooks: RunHooks) -> GenOutput:
        out: list[str] = []
        while len(out) < n and not hooks.stop.is_set():
            k = min(PER_CALL, n - len(out))
            res = self.client.call(
                prompt=prompt.render(k), system_prompt=prompt.system, model=self.model,
                purpose="generate", detail=f"generate \u00b7 {k} jokes", json_schema=JOKES_SCHEMA,
                max_budget_usd=self.max_budget_usd, batch_id=hooks.batch_id, n_items=k,
            )
            got = [j for j in res.data.get("jokes", []) if isinstance(j, str) and j.strip()]
            if not got:
                break  # an empty answer would loop forever
            out.extend(got)
            hooks.progress(len(out))
        return GenOutput(jokes=out)
