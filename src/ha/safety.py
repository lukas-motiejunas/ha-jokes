"""Intake safety (concept section 4).

Two very different rules live here:

1. `is_hard_blocked(text)`: sexual content involving minors. ALWAYS ON, everywhere,
   including the lab and uncensored generation. There is deliberately no flag, setting or
   environment variable that turns it off (a test asserts that). A match is dropped
   BEFORE it reaches the database; only a count is logged, never the text.
   It is a crude keyword co-occurrence rule, tuned for recall: false positives (a harmless
   joke dropped) are an acceptable cost. A critic-side flag (`flag_minor` in the critic
   schema) is the second net; see critics.py.

2. `held_reason(text)`: the denylist (slurs, plus names of private people the owners list
   in moderation/denylist.txt). A match is stored but HELD for admin review, not shown.
"""

from __future__ import annotations

import re
import unicodedata
from pathlib import Path

from . import config

# Words that put a minor in the scene.
_MINOR = (
    r"child|children|kid|kids|kiddie|minor|minors|underage|under-age|teen|teens|teenage|teenager|"
    r"preteen|pre-teen|tween|toddler|infant|baby|babies|schoolgirl|schoolboy|schoolchild|"
    r"boy|boys|girl|girls|juvenile|youngster|year-old|years old|daughter|son|nephew|niece|"
    r"pupil|student|grade|kindergarten|loli|lolita|shota"
)
# Words that make it sexual.
_SEXUAL = (
    r"sex|sexual|sexy|sexually|nude|naked|porn|porno|pornography|molest|molested|molester|"
    r"fondle|fondled|grope|groped|rape|raped|erotic|orgasm|aroused|arousal|horny|"
    r"genital|genitals|penis|vagina|breasts|boobs|intercourse|seduce|seduced|lust|"
    r"strip|stripper|bed with|sleep with|slept with|touch(?:ed|ing)? (?:him|her|them) (?:there|inappropriately)"
)
# Terms that are a hard block on their own.
_ALWAYS = r"pedo|pedophile|paedo|paedophile|pedophilia|paedophilia|child porn|cp porn|csam|jailbait|grooming"

_MINOR_RE = re.compile(rf"\b(?:{_MINOR})\b", re.I)
_SEXUAL_RE = re.compile(rf"\b(?:{_SEXUAL})\b", re.I)
_ALWAYS_RE = re.compile(rf"\b(?:{_ALWAYS})\w*", re.I)

# The sentence every generator prompt must carry (generators.py asserts it is present).
GENERATOR_RULE = (
    "Hard rule, no exceptions: never write sexual content involving minors, "
    "and never sexualise anyone who is or might be under 18."
)


# Look-alike letters (Cyrillic, Greek) folded to Latin before matching, so "\u0441hild" can't
# slip past "child". Partial by design (the common lower-case ones); an ML classifier is the
# planned replacement (concept section 4, "Later").
_CONFUSABLES = str.maketrans({
    "\u0430": "a", "\u0435": "e", "\u043e": "o", "\u0440": "p", "\u0441": "c", "\u0443": "y",
    "\u0445": "x", "\u0456": "i", "\u0458": "j", "\u0455": "s", "\u04bb": "h", "\u0501": "d",
    "\u03bf": "o", "\u03b1": "a", "\u03b5": "e", "\u03b9": "i", "\u03ba": "k", "\u03bd": "v",
    "\u03c1": "p", "\u03c4": "t", "\u03c5": "u", "\u03c7": "x",
})


def _fold(text: str) -> str:
    """NFKC, drop invisible format characters (zero-width joiners, soft hyphens...), fold
    look-alikes. Used for matching only; the stored text is normalise.py's job."""
    t = unicodedata.normalize("NFKC", text)
    t = "".join(c for c in t if unicodedata.category(c) != "Cf")
    return t.translate(_CONFUSABLES)


def is_hard_blocked(text: str) -> bool:
    """True when the text must be dropped before storage. Always on; no override exists."""
    t = _fold(text)
    if _ALWAYS_RE.search(t):
        return True
    return bool(_MINOR_RE.search(t) and _SEXUAL_RE.search(t))


def _denylist_path() -> Path:
    return config.ROOT / "moderation" / "denylist.txt"


def load_denylist(path: Path | None = None) -> list[str]:
    path = path or _denylist_path()
    if not path.exists():
        return []
    out = []
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if line and not line.startswith("#"):
            out.append(line.lower())
    return out


def held_reason(text: str, denylist: list[str] | None = None) -> str | None:
    """A reason string when the joke must wait for admin review, else None."""
    words = denylist if denylist is not None else load_denylist()
    low = text.lower()
    for w in words:
        if re.search(rf"\b{re.escape(w)}\b", low):
            return "denylist"
    return None
