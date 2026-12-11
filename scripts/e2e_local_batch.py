"""End-to-end check of the LOCAL generator through the lab's own "Run batch" button
(headless Edge), with a screenshot of the "GPU busy" banner while the batch runs.

What it does:
  1. opens /lab, picks GENERATOR and COUNT in the batch form, clicks "Run batch";
  2. reloads /lab until the busy banner shows, screenshots it to OUT (full page, 1280 px);
  3. waits until the banner is gone, then prints the batch row and the GPU job's note.
While it runs it samples nvidia-smi itself every 0.5 s, as a check on the engine's own
peak-VRAM note (both readings include every process on the GPU, the desktop too).

Edge runs with --disable-gpu so the browser does not take VRAM from the batch's
free-memory check (config.GPU_MIN_FREE_MIB).

The jokes go into the real pool: this is a real batch, not a demo.

Usage (server running: `uv run ha serve`):
  uv run --group e2e python scripts/e2e_local_batch.py [BASE] [GENERATOR] [COUNT] [OUT]
"""

from __future__ import annotations

import shutil
import sqlite3
import subprocess
import sys
import threading
import time
from pathlib import Path

from playwright.sync_api import sync_playwright

BASE = sys.argv[1] if len(sys.argv) > 1 else "http://127.0.0.1:8772"
GENERATOR = sys.argv[2] if len(sys.argv) > 2 else "llama:qwen-abliterated"
COUNT = sys.argv[3] if len(sys.argv) > 3 else "20"
OUT = Path(sys.argv[4] if len(sys.argv) > 4 else "docs/shots/real/lab-gpu-busy-1280.png")
DB = "data/ha.sqlite3"


def vram_sampler(stop: threading.Event, seen: list[int]) -> None:
    exe = shutil.which("nvidia-smi")
    while exe and not stop.wait(0.5):
        out = subprocess.run([exe, "--query-gpu=memory.used", "--format=csv,noheader,nounits"],
                             capture_output=True, text=True).stdout
        try:
            seen.append(int(out.strip().splitlines()[0]))
        except (ValueError, IndexError):
            pass


def main() -> int:
    stop, seen = threading.Event(), []
    sampler = threading.Thread(target=vram_sampler, args=(stop, seen), daemon=True)
    sampler.start()
    time.sleep(1.2)  # a reading or two from before the batch
    with sync_playwright() as p:
        browser = p.chromium.launch(channel="msedge", headless=True, args=["--disable-gpu"])
        page = browser.new_page(viewport={"width": 1280, "height": 900})
        page.goto(BASE + "/lab")
        form = page.locator("form[action='/lab/batches/run']")
        form.locator("select[name=generator]").select_option(GENERATOR)
        form.locator("input[name=count]").fill(COUNT)
        t0 = time.monotonic()
        form.locator("button").click()
        page.wait_for_load_state("networkidle")
        shot_at = None
        while time.monotonic() - t0 < 600:
            if page.locator(".gpu:not(.idle)").count():
                if shot_at is None:
                    OUT.parent.mkdir(parents=True, exist_ok=True)
                    page.screenshot(path=str(OUT), full_page=True)
                    shot_at = time.monotonic() - t0
                    print(f"busy banner at {shot_at:.1f} s: {page.locator('.gpu .meta').inner_text()}")
                    print("screenshot", OUT)
            elif shot_at is not None or time.monotonic() - t0 > 20:
                break  # banner gone again (or never came)
            time.sleep(0.3)
            page.reload()
            page.wait_for_load_state("networkidle")
        print(f"banner gone at {time.monotonic() - t0:.1f} s after the click")
        browser.close()
    time.sleep(3)  # a few readings after the stop
    stop.set()
    sampler.join()
    conn = sqlite3.connect(DB)
    conn.row_factory = sqlite3.Row
    b = conn.execute("SELECT * FROM batches ORDER BY id DESC LIMIT 1").fetchone()
    g = conn.execute("SELECT * FROM gpu_jobs WHERE batch_id = ?", (b["id"],)).fetchone()
    print({k: b[k] for k in b.keys()})
    if g:
        print({k: g[k] for k in g.keys()})
    if seen:
        print(f"script's own nvidia-smi: first {seen[0]} MiB, peak {max(seen)} MiB, last {seen[-1]} MiB "
              f"({len(seen)} readings)")
    return 0 if shot_at is not None and b["status"] == "done" else 1


if __name__ == "__main__":
    sys.exit(main())
