"""The in-process job runner behind the lab's buttons.

Two single-worker queues: 'gpu' (local generation; one at a time, on top of the database
lock) and 'claude' (critic runs and Claude batches; serial, so the ledger reads in order
and a runaway loop cannot fan out). Each job opens its own database connection.
"""

from __future__ import annotations

import logging
import traceback
from concurrent.futures import Future, ThreadPoolExecutor
from typing import Callable

from . import db

log = logging.getLogger("ha.jobs")

_QUEUES = {
    "gpu": ThreadPoolExecutor(max_workers=1, thread_name_prefix="ha-gpu"),
    "claude": ThreadPoolExecutor(max_workers=1, thread_name_prefix="ha-claude"),
}
# Last few job outcomes, shown as a flash line in the lab.
RECENT: list[str] = []


def submit(queue: str, label: str, fn: Callable[[object], object]) -> Future:
    def run():
        conn = db.connect()
        try:
            fn(conn)
            RECENT.insert(0, f"{label}: done")
        except Exception as e:  # recorded, never swallowed silently
            log.error("%s failed: %s\n%s", label, e, traceback.format_exc())
            RECENT.insert(0, f"{label}: failed ({e})")
        finally:
            conn.close()
            del RECENT[10:]

    return _QUEUES[queue].submit(run)
