"""The friends' submit flow in a real browser (headless Edge via Playwright, the installed
msedge channel), plus the screenshots of the submit page and the lab's "Friends' jokes" panel.

RUN IT ONLY AGAINST A DEMO COPY (`ha demo`), never the real database: it writes sample
entries. They are labelled as samples, not jokes and not a real friend's; the one real joke
it sends is a classic from the curated MIT stock list (seed/known_jokes.json), to show the
known-joke hold.

What it drives, all through the UI (no JavaScript is needed by these pages):
  1. the lab's "New invite" form -> reads the new link from the lab's table;
  2. the invite gate -> its "Got jokes of your own?" link -> /submit/<code>;
  3. four entries: a sample original (in the pool), the stock classic as "mine" (held, with
     the reason), the same as "classic" (shelf), and an exact repeat (not saved);
  4. screenshots at 1280 and 390 px (no sideways scroll asserted);
  5. a second invite: the rate limit (the 11th entry within the hour gets 429), then the
     lab's Revoke button, after which its submit page says the link doesn't work.

Usage: uv run --group e2e python scripts/e2e_submit.py BASE_URL OUT_DIR
"""

from __future__ import annotations

import json
import re
import sys
from pathlib import Path

from playwright.sync_api import Page, sync_playwright

ROOT = Path(__file__).resolve().parents[1]
SIZES = {1280: 900, 390: 844}
SAMPLE = "(Sample entry for the screenshot: not a joke, and not a real friend's. qzaa qzab qzac)"


def stock_classic() -> str:
    j = json.loads((ROOT / "seed" / "known_jokes.json").read_text(encoding="utf-8"))["jokes"][0]
    return f'{j["setup"]} {j["punchline"]}'


def new_invite(page: Page, base: str, label: str) -> str:
    page.goto(base + "/lab")
    page.fill("#friends input[name=label]", label)
    page.click("#friends button:has-text('New invite')")
    page.wait_for_url(re.compile(r"/lab"))
    row = page.locator("#friends tr", has_text=label).first
    link = row.locator("code").inner_text()
    code = link.rsplit("/join/", 1)[1]
    print("invite created in the lab:", label, "->", link)
    return code


def send(page: Page, text: str, claim: str) -> tuple[int | None, str]:
    page.fill("textarea[name=text]", text)
    page.check(f"input[name=claim][value={claim}]")
    with page.expect_navigation() as nav:
        page.click("button:has-text('Send it to the stage')")
    resp = nav.value
    return (resp.status if resp else None), page.url


def no_sideways_scroll(page: Page, w: int) -> None:
    assert page.evaluate("innerWidth") == w, "viewport emulation failed"
    sw = page.evaluate("document.documentElement.scrollWidth")
    assert sw <= w, f"sideways scroll at {w}: scrollWidth {sw}"


def main() -> int:
    base, out = sys.argv[1].rstrip("/"), Path(sys.argv[2])
    out.mkdir(parents=True, exist_ok=True)
    with sync_playwright() as p:
        browser = p.chromium.launch(channel="msedge", headless=True)
        ctx = browser.new_context(viewport={"width": 1280, "height": 900})
        page = ctx.new_page()

        code = new_invite(page, base, "Sample friend (screenshots, not a person)")
        page.goto(f"{base}/join/{code}")
        page.click("a:has-text('Got jokes of your own?')")
        assert page.url.endswith(f"/submit/{code}"), page.url
        page.screenshot(path=str(out / "submit-empty-1280.png"), full_page=True)

        classic = stock_classic()
        steps = [(SAMPLE, "mine", "r=active", "On the stage!"),
                 (classic, "mine", "r=held_known", "Held at the door."),
                 (classic, "classic", "r=classic", "Filed under classics."),
                 (SAMPLE, "mine", "r=duplicate", "Great minds.")]
        for text, claim, want, flash in steps:
            status, url = send(page, text, claim)
            assert want in url and page.locator(".flash-card", has_text=flash).count() == 1, (url, flash)
            print(f"sent ({claim}): {status} -> {url.split('?')[1]}")
        why = page.locator(".entry-why").all_inner_texts()
        print("held reason shown:", why)
        assert any("classic" in w for w in why)

        for w, h in SIZES.items():
            c2 = browser.new_context(viewport={"width": w, "height": h})
            pg = c2.new_page()
            pg.goto(f"{base}/submit/{code}?r=held_known")
            no_sideways_scroll(pg, w)
            pg.screenshot(path=str(out / f"submit-{w}.png"), full_page=True)
            pg.goto(base + "/lab")
            no_sideways_scroll(pg, w)
            pg.locator("#friends").screenshot(path=str(out / f"lab-friends-{w}.png"))
            print("ok", w)
            c2.close()

        # The rate limit and revocation, on a second invite.
        code2 = new_invite(page, base, "Rate-limit check (sample, not a person)")
        page.goto(f"{base}/submit/{code2}")
        for i in range(10):
            status, url = send(page, f"(Rate-limit sample {i}: not a joke. qzr{chr(97 + i)} qzs{chr(97 + i)} qzt{chr(97 + i)})", "mine")
            assert status == 200 and "r=active" in url, (i, status, url)
        status, url = send(page, "(Rate-limit sample 10: not a joke. qzrk qzsk qztk)", "mine")
        assert status == 429 and page.locator(".flash-card.err", has_text="Slow down").count() == 1, status
        assert "Rate-limit sample 10" in page.input_value("textarea[name=text]")
        print("11th entry within the hour:", status, "(kept in the box)")
        page.screenshot(path=str(out / "submit-rate-limited-1280.png"), full_page=True)
        page.goto(base + "/lab")
        page.locator("#friends tr", has_text="Rate-limit check").locator("button:has-text('Revoke')").click()
        page.wait_for_url(re.compile(r"/lab"))
        resp = page.goto(f"{base}/submit/{code2}")
        assert resp.status == 404 and "doesn't work" in page.content()
        print("after Revoke in the lab: /submit ->", resp.status)
        browser.close()
    return 0


if __name__ == "__main__":
    sys.exit(main())
