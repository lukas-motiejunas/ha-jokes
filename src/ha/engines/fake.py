"""A deterministic engine for tests. It writes placeholder lines, not jokes, on purpose:
nothing it makes should ever be mistaken for real material (the owner's rule: jokes come
from real batches and real humans)."""

from __future__ import annotations

from .base import Engine, GenOutput, GeneratorPrompt, RunHooks


class FakeEngine(Engine):
    name = "fake"
    source = "fake"
    uses_gpu = False

    def __init__(self, lines: list[str] | None = None, uses_gpu: bool = False, fail: bool = False):
        self.lines = lines
        self.uses_gpu = uses_gpu
        self.fail = fail
        self.calls: list[tuple[int, str]] = []

    def available(self) -> tuple[bool, str]:
        return True, ""

    def generate(self, n: int, prompt: GeneratorPrompt, hooks: RunHooks) -> GenOutput:
        self.calls.append((n, prompt.version))
        if self.fail:
            raise RuntimeError("fake engine failure")
        lines = self.lines if self.lines is not None else [f"Fake placeholder line number {i}." for i in range(n)]
        for i in range(len(lines)):
            hooks.progress(i + 1)
        return GenOutput(jokes=list(lines), tok_per_s=None, notes=["fake"])
