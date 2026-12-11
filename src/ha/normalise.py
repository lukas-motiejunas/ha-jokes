"""The authorship-tell normaliser (concept section 3.6).

Every joke, from every source, passes through `normalise()` before it is stored, so raters
cannot guess the author from typography: curly quotes, em dashes and markdown are typical
model tells; straight quotes and hard line wraps are typical old-book tells.

Contract: normalise(normalise(x)) == normalise(x) (idempotent; tested).
"""

from __future__ import annotations

import re
import unicodedata

_QUOTES = {
    "\u2018": "'", "\u2019": "'", "\u201a": "'", "\u201b": "'", "\u2032": "'",
    "\u201c": '"', "\u201d": '"', "\u201e": '"', "\u201f": '"', "\u2033": '"',
    "\u00ab": '"', "\u00bb": '"',
}
_SPACES = re.compile(r"[ \t\r\n\u00a0\u2000-\u200b\u202f\u205f\u3000]+")


def normalise(text: str) -> str:
    t = unicodedata.normalize("NFKC", text)
    # Invisible format characters (zero-width space/joiner, soft hyphen, BOM): never content.
    t = "".join(c for c in t if unicodedata.category(c) != "Cf")
    for k, v in _QUOTES.items():
        t = t.replace(k, v)
    t = t.replace("\u2026", "...")
    # Em dash / horizontal bar: a comma reads naturally in both "wait - what" and "wait-what".
    t = re.sub(r"\s*[\u2014\u2015]\s*", ", ", t)
    # En dash between digits is a range; elsewhere it is a dash.
    t = re.sub(r"(?<=\d)\u2013(?=\d)", "-", t)
    t = re.sub(r"\s*\u2013\s*", " - ", t)
    t = t.replace("\u2010", "-").replace("\u2011", "-")
    # Markdown: emphasis, code ticks, headings, list bullets and numbering.
    t = re.sub(r"(\*\*|__)(.+?)\1", r"\2", t)
    t = re.sub(r"(?<![\w*])\*(?!\s)(.+?)(?<!\s)\*(?![\w*])", r"\1", t)
    t = re.sub(r"(?<![\w_])_(?!\s)(.+?)(?<!\s)_(?![\w_])", r"\1", t)
    t = t.replace("`", "")
    t = re.sub(r"(?m)^\s*(#{1,6}\s+|[-*\u2022]\s+|\d{1,3}[.)]\s+)", "", t)
    t = re.sub(r"^(joke|q|a)\s*:\s*", "", t.strip(), flags=re.I)  # "Joke:", "Q:" labels
    t = _SPACES.sub(" ", t).strip()
    # Old-book tells (the public-domain human controls): "--" dashes, an ALL-CAPS opening
    # word ("A RICH man", "AN editor"), and the dictionary form "BORE, n. A person...".
    t = re.sub(r"(?<=[.?!,;:\"'])\s*--\s*", " ", t)
    t = re.sub(r"\s*--\s*", ", ", t)
    t = re.sub(r"^([A-Z]{2,}), (?:n|v|adj|adv|pp|x)\.\s+([A-Z])",
               lambda m: m.group(1).capitalize() + ": " + m.group(2).lower(), t)
    t = _sentence_case_opening(t)
    # One pair of wrapping quotes around the whole joke is a tell too.
    if len(t) >= 2 and t[0] == t[-1] == '"' and t.count('"') == 2:
        t = t[1:-1].strip()
    t = re.sub(r",\s*,", ",", t)
    t = re.sub(r"\s+([,.!?;:])", r"\1", t)
    return t


def _sentence_case_opening(t: str) -> str:
    """'A RICH man' -> 'A rich man', '"DID any' -> '"Did any'. Only when the next word is
    lower case, so a joke in ALL CAPS on purpose stays. Known cost: an acronym opening a
    joke is sentence-cased too ('NASA called' -> 'Nasa called')."""
    m = re.match(r"^([\"']?)((?:[A-Z]\s+)?)([A-Z]{2,})(?=\s+[a-z])", t)
    if not m:
        return t
    quote, single, caps = m.groups()
    word = caps.lower() if single else caps.capitalize()
    return quote + single + word + t[m.end():]


def dedup_key(text: str) -> str:
    """Two jokes with the same key are the same joke (case, punctuation and spacing ignored)."""
    return re.sub(r"[^a-z0-9]+", "", normalise(text).lower())
