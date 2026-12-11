"""Re-check seed/known_jokes.json word for word against its pinned source.

  uv run python scripts/verify_known_jokes.py

Downloads the source file at the pinned commit (network: raw.githubusercontent.com only),
then checks that every entry's setup and punchline equal the source entry at its index,
character for character. Exit 0 = all verbatim. The check is not a test because tests do
not use the network.
"""

from __future__ import annotations

import json
import sys
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def main() -> int:
    data = json.loads((ROOT / "seed" / "known_jokes.json").read_text(encoding="utf-8"))
    url = data["source"]["url"]
    if data["source"]["commit"] not in url:
        print("the source url is not pinned to the recorded commit")
        return 1
    with urllib.request.urlopen(url, timeout=30) as r:
        src = json.loads(r.read().decode("utf-8"))
    bad = 0
    for j in data["jokes"]:
        s = src[j["index"]]
        if (s["setup"], s["punchline"]) != (j["setup"], j["punchline"]):
            bad += 1
            print(f"MISMATCH {j['id']}: ours {j['setup']!r} / {j['punchline']!r}; source {s['setup']!r} / {s['punchline']!r}")
    print(f"{len(data['jokes'])} entries checked against {url}: {bad} mismatches.")
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main())
