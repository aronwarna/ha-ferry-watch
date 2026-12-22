"""Keeps the databases still while Home Assistant copies them for a backup.

New rows go into a second file beside a database (SQLite's write-ahead log), and now and then
they are moved into the database itself. Home Assistant copies /data while the app runs, so a
move in the middle of the copy gives a database that is half old and half new, which can come
back damaged. Around the copy, Home Assistant runs the two commands in config.yaml (backup_pre
and backup_post) in the app's container. They ask the app to move everything in, and then to
leave the databases alone: rows that come in meanwhile wait in the second file, where the copy
may miss the last ones but can't be harmed by them.
"""

from __future__ import annotations

import asyncio
import http.client
import logging
import sqlite3
import sys
import time

from .config import PORT

_LOGGER = logging.getLogger(__name__)

MAX_HOLD = 3600  # s: if the second command never comes, the app goes on by itself
TRIES, RETRY = 40, 0.25  # s: a move waits for whatever is writing at that moment
AUTO_CHECKPOINT = 1000  # pages of new rows before they are moved, SQLite's own default


class Hold:
    def __init__(self, *databases: sqlite3.Connection):
        self._databases = databases
        self._since: float | None = None
        self._timer: asyncio.TimerHandle | None = None

    async def begin(self) -> bool:
        """Moves the new rows into the databases and keeps them still from there on. False if
        one of them was too busy for that: it is kept still as it is."""
        self._stop_timer()
        self._since = time.monotonic()
        self._timer = asyncio.get_running_loop().call_later(MAX_HOLD, self._give_up)
        moved = True
        for db in self._databases:
            db.execute("PRAGMA wal_autocheckpoint=0")
            for _ in range(TRIES):
                if _move(db):
                    break
                await asyncio.sleep(RETRY)
            else:
                moved = False
        _LOGGER.log(logging.INFO if moved else logging.WARNING, "Backup: keeping the databases still%s",
                    "" if moved else ", though one of them was busy")
        return moved

    def end(self) -> bool:
        """The copy is made: the databases go on as usual. False if they weren't held."""
        if self._since is None:
            return False
        self._stop_timer()
        for db in self._databases:
            db.execute(f"PRAGMA wal_autocheckpoint={AUTO_CHECKPOINT}")
        _LOGGER.info("Backup: done after %.0f s", time.monotonic() - self._since)
        self._since = None
        return True

    def _give_up(self) -> None:
        _LOGGER.warning("Backup: Home Assistant didn't say when it was done")
        self.end()

    def _stop_timer(self) -> None:
        if self._timer:
            self._timer.cancel()
            self._timer = None


def _move(db: sqlite3.Connection) -> bool:
    try:
        return not db.execute("PRAGMA wal_checkpoint(TRUNCATE)").fetchone()[0]
    except sqlite3.OperationalError:  # a thread is writing to it right now
        return False


def main(step: str) -> None:
    """The commands in config.yaml. They never fail, as Home Assistant would then give up on
    the app's backup."""
    try:
        app = http.client.HTTPConnection("127.0.0.1", PORT, timeout=60)
        app.request("POST", f"/api/backup/{step}")
        print(app.getresponse().read().decode())
    except (OSError, http.client.HTTPException) as err:
        print(f"Ferry Watch didn't answer: {err!r}")


if __name__ == "__main__":
    main(sys.argv[1])
