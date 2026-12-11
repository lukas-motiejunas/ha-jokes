"""A deterministic engine for tests. It writes placeholder lines, not jokes, on purpose:
nothing it makes should ever be mistaken for real material (the owner's rule: jokes come
from real batches and real humans)."""

from __future__ import annotations

from .base import Engine, GenOutput, GeneratorPrompt, RunHooks


def tag(i: int) -> str:
    """Three made-up words unique to line i ('qzab qzac qzad'). Placeholder lines that differ
    only by a number are near-duplicates to the known-joke check (known.py), which would hold
    them; unique tags keep test lines apart the way real, different jokes are."""
    def word(n: int) -> str:
        return "qz" + chr(97 + n // 26 % 26) + chr(97 + n % 26)
    return " ".join(word(3 * i + k) for k in range(3))


def placeholder_lines(prefix: str, n: int, start: int = 0) -> list[str]:
    return [f"{prefix} {i}, {tag(i)}." for i in range(start, start + n)]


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
        lines = self.lines if self.lines is not None else placeholder_lines("Fake placeholder line", n)
        for i in range(len(lines)):
            hooks.progress(i + 1)
        return GenOutput(jokes=list(lines), tok_per_s=None, notes=["fake"])
