"""Paths, ports and the numbers the concept fixes.

Every threshold here is a rule from the approved concept
(`proposals/joke-site/concept.md`, sections 3.3 and 3.4). Change one only with the owner,
and say so in the commit message: the lab's numbers mean nothing if the yardstick drifts
silently.
"""

from __future__ import annotations

import os
from pathlib import Path

# The repo root: src/ha/config.py -> parents[2].
ROOT = Path(__file__).resolve().parents[2]

HOST = "127.0.0.1"  # local only: the MVP is not safe to expose (concept section 4)
PORT = 8772

# --- concept section 3.3: minimum ratings -------------------------------------------
GRADE_MIN_N = 8  # a joke enters critic grading (leaderboard, disagreement table) at n >= 8
VERIFIED_MIN_N = 20  # "verified funny" needs n >= 20 ...
VERIFIED_MIN_LOWER_CI = 3.5  # ... AND the lower bound of the 95% CI >= 3.5
ROUND_SIZE = 20  # ratings per round; the reveal unlocks after each full round

# --- concept section 3.2: aggregation -------------------------------------------------
SHRINK_K = 3  # shrunken mean = (sum + k*mu) / (n + k)
# ASSUMED (not in the concept): a critic gets a leaderboard rho only from >= 10 graded
# held-out jokes. Below that a rank correlation is noise (at n = 4 a single swap moves rho
# by 0.4+) and the bootstrap CI is not computable. Shown as "n graded, need 10".
LEADERBOARD_MIN_PAIRS = 10

# --- concept section 3.5: the 70/30 split --------------------------------------------
HOLDOUT_PERCENT = 30  # leaderboard numbers come from this share ONLY

# --- concept section 3.6: blindness --------------------------------------------------
MAX_JOKE_CHARS = 400  # longer jokes stay in the lab, raters never see them

# --- moderation (concept section 4) -------------------------------------------------
AUTO_HIDE_REPORTS = 2  # distinct reporters before a joke hides for everyone

# --- GPU (concept section 5.4) ---------------------------------------------------------
GPU_MIN_FREE_MIB = 9 * 1024


def db_path() -> Path:
    """The SQLite file. HA_DB overrides it (tests, the demo database)."""
    return Path(os.environ.get("HA_DB", str(ROOT / "data" / "ha.sqlite3")))


CRITICS_DIR = ROOT / "critics"
PROMPTS_DIR = ROOT / "prompts"
SEED_DIR = ROOT / "seed"

# --- the local generator runtime (docs/model-download.md) -------------------------------
# Binaries and weights live OUTSIDE the repo, in one runtime directory:
#   <RUNTIME_DIR>/llama.cpp/<LLAMA_CPP_TAG>/llama-server(.exe)   (+ the CUDA DLLs beside it)
#   <RUNTIME_DIR>/models/<the .gguf files named in engines/llama_engine.LOCAL_MODELS>
# HA_RUNTIME_DIR moves the whole thing; the default is the sibling folder `../ha-runtime`.
# HA_MODELS_DIR and HA_LLAMA_SERVER override the two halves separately.
RUNTIME_DIR = Path(os.environ.get("HA_RUNTIME_DIR", str(ROOT.parent / "ha-runtime")))
# The llama.cpp build whose flags (`-rea off`, `--no-webui`, `-np`, `--log-file`) and HTTP
# shapes (/health 503 -> 200, response_format json_schema, `timings`) the engine was
# checked against on 2026-12-11. A different build may rename flags: re-run the checks in
# STATUS.md before changing this.
LLAMA_CPP_TAG = "b13146"
MODELS_DIR = Path(os.environ.get("HA_MODELS_DIR", str(RUNTIME_DIR / "models")))
