"""End-to-end check: one SCRIPTED rater rates 20 jokes through the real UI (headless Edge),
using the keyboard shortcuts, until the site sends it to the reveal.

THIS RATER IS NOT A HUMAN. Its scores are a deterministic hash of the joke text, so they
say nothing about taste. It joins through its own invite code so it can be removed with
`uv run ha purge-invite e2e-script` before real raters are invited.

Usage (server running: `uv run ha serve`):
  uv run ha invite "e2e script, NOT human" --code e2e-script
  uv run --group e2e python scripts/e2e_rate.py
"""

from __future__ import annotations

import hashlib
import sys

from playwright.sync_api import sync_playwright

BASE = "http://127.0.0.1:8772"
CODE = sys.argv[1] if len(sys.argv) > 1 else "e2e-script"


def score_for(text: str) -> str:
    return str(1 + int(hashlib.sha256(text.encode()).hexdigest(), 16) % 5)


def main() -> int:
    with sync_playwright() as p:
        browser = p.chromium.launch(channel="msedge", headless=True)
        page = browser.new_page(viewport={"width": 1280, "height": 900})
        page.goto(f"{BASE}/join/{CODE}")
        page.click("text=I'm in")
        page.wait_for_selector("#joke")
        # Exercise G and S once each: recorded, but they do not advance the round.
        for key in ("g", "s"):
            before = page.text_content("#joke")
            page.keyboard.press(key)
            page.wait_for_function("t => document.querySelector('#joke').textContent !== t", arg=before)
            print(f"pressed {key.upper()}: count still {page.text_content('#count')}")
        for i in range(20):
            text = page.text_content("#joke")
            key = score_for(text)
            if i < 19:
                page.keyboard.press(key)
                page.wait_for_function("t => document.querySelector('#joke').textContent !== t", arg=text)
                print(f"{i + 1:2d}. scored {key}; now 'Joke {page.text_content('#count')} of 20'")
            else:
                with page.expect_navigation(url=f"{BASE}/reveal"):
                    page.keyboard.press(key)
                print(f"{i + 1:2d}. scored {key}; redirected to {page.url}")
        h1 = page.text_content("h1")
        print("reveal h1:", " ".join(h1.split()))
        browser.close()
    return 0


if __name__ == "__main__":
    sys.exit(main())
