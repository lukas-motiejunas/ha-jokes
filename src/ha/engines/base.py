"""The Engine interface and the versioned generator prompt."""

from __future__ import annotations

import random
import re
import threading
from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable

from .. import config, safety

# Topics the generator is nudged across, a few per call, to fight monoculture (case study,
# lesson 7). Deliberately broad and everyday.
SEED_TOPICS = [
    "commuting", "office meetings", "group chats", "landlords", "gyms", "self-checkouts",
    "weddings", "neighbours", "airports", "dentists", "houseplants", "cats", "dogs",
    "cooking", "online shopping", "passwords", "weather", "job interviews", "holidays",
    "parking", "coffee", "sleep", "birthdays", "IKEA furniture", "customer service",
    "smart speakers", "the dentist", "budgeting", "running late", "being an adult",
]


@dataclass
class GeneratorPrompt:
    version: str  # e.g. "generator/v1"
    system: str
    user_template: str  # has {n} and {topics}

    def render(self, n: int, rng: random.Random | None = None) -> str:
        rng = rng or random.Random()
        topics = ", ".join(rng.sample(SEED_TOPICS, k=min(5, len(SEED_TOPICS))))
        return self.user_template.format(n=n, topics=topics)


def load_prompt(version: str = "v1", prompts_dir: Path | None = None) -> GeneratorPrompt:
    """prompts/generator/<version>.md: a system part and a user part split by '=== user ==='.

    Refuses a prompt that lacks the minors rule (safety.GENERATOR_RULE): that sentence must
    be in every generator prompt, for every engine, abliterated or not.
    """
    d = prompts_dir or (config.PROMPTS_DIR / "generator")
    raw = (d / f"{version}.md").read_text(encoding="utf-8").replace("\r\n", "\n")
    parts = re.split(r"^=== user ===\s*$", raw, flags=re.M)
    if len(parts) != 2:
        raise ValueError(f"{version}.md must have exactly one '=== user ===' line")
    system = parts[0].strip()
    if safety.GENERATOR_RULE not in system:
        raise ValueError(f"{version}.md is missing the hard rule sentence (safety.GENERATOR_RULE)")
    return GeneratorPrompt(version=f"generator/{version}", system=system, user_template=parts[1].strip())


@dataclass
class GenOutput:
    jokes: list[str]
    tok_per_s: float | None = None
    notes: list[str] = field(default_factory=list)


@dataclass
class RunHooks:
    """Callbacks an engine may use; all optional."""
    progress: Callable[[int], None] = lambda made: None  # jokes made so far
    pid: Callable[[int], None] = lambda pid: None  # a child process the lab can stop
    stop: threading.Event = field(default_factory=threading.Event)  # set = stop soon
    batch_id: int | None = None


class Engine(ABC):
    name: str  # stored in batches.engine, e.g. "claude:sonnet"
    source: str  # a pool.SOURCES key: who the jokes are attributed to
    uses_gpu: bool = False

    @abstractmethod
    def available(self) -> tuple[bool, str]:
        """(ready, reason shown in the lab when not ready)."""

    @abstractmethod
    def generate(self, n: int, prompt: GeneratorPrompt, hooks: RunHooks) -> GenOutput:
        """Make about n jokes. Raise on failure; partial output may be returned if stopped."""
