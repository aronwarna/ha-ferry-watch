"""0.85.13: Home Assistant copies the databases while the app writes to them, so they are kept
still for as long as the copy takes."""

import asyncio
import logging
import os
import re
import shlex
import shutil
import sqlite3
import subprocess
from pathlib import Path
from types import SimpleNamespace

import pytest
from aiohttp.test_utils import TestClient, TestServer, make_mocked_request

import ferrywatch.web as webmod
from ferrywatch import backup
from ferrywatch.logbook import Logbook
from ferrywatch.store import Position, Store

ROOT = Path(__file__).resolve().parents[1] / "ferry_watch"


def write(store: Store, n: int, start: int = 0) -> None:
    for i in range(start, start + n):
        store.insert_position(Position(230184000 + i % 50, i, 60.0, 24.5, 17.0, 90.0, 90))


def rows_in(copy: Path) -> int:
    db = sqlite3.connect(copy)
    try:
        assert db.execute("PRAGMA integrity_check").fetchone()[0] == "ok"
        return db.execute("SELECT COUNT(*) FROM positions").fetchone()[0]
    finally:
        db.close()


def test_the_database_keeps_still_until_the_copy_is_made(tmp_path):
    path, wal, out = tmp_path / "ferrywatch.db", tmp_path / "ferrywatch.db-wal", tmp_path / "copy"
    out.mkdir()

    async def main():
        store = Store(path)
        hold = backup.Hold(store.db)
        write(store, 200)
        assert await hold.begin()
        assert wal.stat().st_size == 0  # all of it is in the database by now
        before = path.read_bytes()
        write(store, 1500, 200)
        shutil.copy(path, out)
        write(store, 1500, 1700)  # far more than SQLite lets wait by itself
        shutil.copy(wal, out)
        assert path.read_bytes() == before
        write(store, 100, 3200)
        assert rows_in(out / path.name) == 3200

        assert hold.end() and not hold.end()
        write(store, 5, 3300)
        assert path.read_bytes() != before  # moved in as usual again
        assert rows_in(path) == 3305
        store.close()
    asyncio.run(main())


def test_waits_for_a_thread_that_is_writing(tmp_path, monkeypatch, caplog):
    monkeypatch.setattr(backup, "RETRY", 0.01)

    async def main():
        logbook = Logbook(tmp_path / "logbook.db")
        hold = backup.Hold(logbook.db)
        logbook.db.execute("INSERT INTO hidden (start_ts, end_ts) VALUES (1, 2)")  # not committed yet
        begun = asyncio.create_task(hold.begin())
        await asyncio.sleep(0.05)
        assert not begun.done()
        logbook.db.commit()
        assert await begun

        logbook.db.execute("INSERT INTO hidden (start_ts, end_ts) VALUES (3, 4)")
        monkeypatch.setattr(backup, "TRIES", 3)
        assert not await hold.begin() and "one of them was busy" in caplog.text
        logbook.db.commit()
        assert hold.end()
        logbook.close()
    asyncio.run(main())


def test_goes_on_by_itself_when_the_end_never_comes(tmp_path, monkeypatch, caplog):
    monkeypatch.setattr(backup, "MAX_HOLD", 0.05)

    async def main():
        store = Store(tmp_path / "t.db")
        hold = backup.Hold(store.db)
        await hold.begin()
        assert store.db.execute("PRAGMA wal_autocheckpoint").fetchone()[0] == 0
        await asyncio.sleep(0.2)
        assert store.db.execute("PRAGMA wal_autocheckpoint").fetchone()[0] == backup.AUTO_CHECKPOINT
        assert "didn't say when it was done" in caplog.text and not hold.end()
        store.close()
    asyncio.run(main())


def commands() -> list[list[str]]:
    """The commands as the Supervisor runs them, in this checkout instead of the container."""
    text = (ROOT / "config.yaml").read_text().replace("cd /app ", f"cd {shlex.quote(str(ROOT / 'app'))} ")
    return [shlex.split(re.search(rf"^backup_{when}: (.+)$", text, re.M).group(1)) for when in ("pre", "post")]


def test_the_commands_home_assistant_runs(tmp_path, monkeypatch, caplog):
    caplog.set_level(logging.INFO)

    async def main():
        store = Store(tmp_path / "t.db")
        hold = backup.Hold(store.db)
        client = TestClient(TestServer(webmod.Web(SimpleNamespace(store=store, backup_hold=hold)).app))
        await client.start_server()

        env = {**os.environ, "FW_PORT": str(client.port)}

        async def run(command):
            done = await asyncio.to_thread(subprocess.run, command, env=env, capture_output=True, text=True)
            return done.returncode, done.stdout.strip()
        pre, post = commands()
        assert await run(pre) == (0, '{"begin": true}')
        assert store.db.execute("PRAGMA wal_autocheckpoint").fetchone()[0] == 0
        assert await run(post) == (0, '{"end": true}')
        assert store.db.execute("PRAGMA wal_autocheckpoint").fetchone()[0] == backup.AUTO_CHECKPOINT
        assert "Backup: keeping the databases still" in caplog.text and "Backup: done after" in caplog.text
        assert (await client.post("/api/backup/other")).status == 404
        await client.close()
        # Nobody there (the app is just starting): said, but never a failed backup.
        code, said = await run(pre)
        assert code == 0 and "didn't answer" in said
        store.close()
    asyncio.run(main())


def test_only_from_inside_the_container():
    request = make_mocked_request("POST", "/api/backup/begin", match_info={"step": "begin"})
    request = request.clone(remote=webmod.INGRESS_PROXY)
    with pytest.raises(webmod.web.HTTPForbidden):
        asyncio.run(webmod.Web.backup(SimpleNamespace(), request))
