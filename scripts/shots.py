"""Screenshot /, /reveal and /lab at 1280 and 390 px with headless Edge (Playwright, the
installed msedge channel; no browser download).

Why not the iframe frame page: headless Edge launched directly will not lay a window out
below ~492 px, so the mockup shots used an iframe harness. Playwright sets the viewport by
device-metrics emulation instead, which has no minimum: the script asserts innerWidth.

The rate and reveal pages need a rater cookie; the script reuses the rater who joined with
INVITE (default: the scripted e2e rater, which is not a human).

Usage: uv run --group e2e python scripts/shots.py BASE_URL OUT_DIR [INVITE] [DB]
"""

from __future__ import annotations

import sqlite3
import sys
from pathlib import Path

from playwright.sync_api import sync_playwright

PAGES = {"rate": "/", "reveal": "/reveal", "lab": "/lab"}
SIZES = {1280: 900, 390: 844}


def main() -> int:
    base, out = sys.argv[1], Path(sys.argv[2])
    invite = sys.argv[3] if len(sys.argv) > 3 else "e2e-script"
    dbfile = sys.argv[4] if len(sys.argv) > 4 else "data/ha.sqlite3"
    rid = sqlite3.connect(dbfile).execute(
        "SELECT id FROM raters WHERE invite_code = ? ORDER BY created_at LIMIT 1", (invite,)).fetchone()[0]
    out.mkdir(parents=True, exist_ok=True)
    with sync_playwright() as p:
        browser = p.chromium.launch(channel="msedge", headless=True)
        for w, h in SIZES.items():
            ctx = browser.new_context(viewport={"width": w, "height": h})
            ctx.add_cookies([{"name": "ha_rater", "value": rid, "url": base}])
            page = ctx.new_page()
            for name, path in PAGES.items():
                page.goto(base + path)
                page.wait_for_load_state("networkidle")
                assert page.evaluate("innerWidth") == w, "viewport emulation failed"
                f = out / f"{name}-{w}.png"
                page.screenshot(path=str(f), full_page=True)
                print("ok", f)
            ctx.close()
        browser.close()
    return 0


if __name__ == "__main__":
    sys.exit(main())
