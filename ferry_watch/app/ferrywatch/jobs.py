"""Keeps the background jobs going.

Every job that should run for as long as the app does is started through keep_running. An
error nobody thought of used to end its job for good, without a word in the log: no aircraft,
no cleaning of the caches or no sensors until the app was next restarted.
"""

from __future__ import annotations

import asyncio
import logging
import time
from typing import Any, Awaitable, Callable

_LOGGER = logging.getLogger(__name__)

RESTART_WAITS = (10, 60, 300, 1800, 3600)  # seconds before a failed job starts again
CALM = 3600  # a job that ran this long before it failed starts from the first wait again


async def keep_running(name: str, job: Callable[[], Awaitable[Any]]) -> None:
    """Run a background job until it is done; if it fails, log why and start it again, after
    a longer wait each time it fails soon after."""
    failures = 0
    while True:
        started = time.monotonic()
        try:
            await job()
            return
        except Exception:  # noqa: BLE001 - whatever it was, the job has to go on
            if time.monotonic() - started >= CALM:
                failures = 0
            wait = RESTART_WAITS[min(failures, len(RESTART_WAITS) - 1)]
            failures += 1
            _LOGGER.exception("%s stopped on an error, starting it again in %s s", name, wait)
            await asyncio.sleep(wait)
