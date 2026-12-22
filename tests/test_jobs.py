"""Background jobs that go on after an error, one failed step at a time."""

import asyncio
from types import SimpleNamespace

from ferrywatch import jobs


def test_a_failed_job_starts_again_after_a_longer_wait_each_time(monkeypatch, caplog):
    waits, runs = [], []

    async def sleep(seconds):
        waits.append(seconds)
    monkeypatch.setattr(jobs.asyncio, "sleep", sleep)

    async def job():
        runs.append(1)
        if len(runs) < 4:
            raise KeyError("something nobody thought of")
    asyncio.run(jobs.keep_running("Aircraft", job))
    assert len(runs) == 4 and waits == [10, 60, 300]
    assert "Aircraft stopped on an error, starting it again in 10 s" in caplog.text
    assert "something nobody thought of" in caplog.text


def test_a_job_that_had_run_for_long_starts_again_soon(monkeypatch):
    waits, clock = [], [0.0]

    async def sleep(seconds):
        waits.append(seconds)
    monkeypatch.setattr(jobs.asyncio, "sleep", sleep)
    monkeypatch.setattr(jobs, "time", SimpleNamespace(monotonic=lambda: clock[0]))
    runs = []

    async def job():
        runs.append(1)
        clock[0] += 5 if len(runs) < 3 else 86400
        if len(runs) < 5:
            raise ValueError("no")
    asyncio.run(jobs.keep_running("Port calls", job))
    assert waits == [10, 60, 10, 10]


def test_a_cancelled_job_stays_stopped():
    async def run():
        async def job():
            await asyncio.sleep(100)
        task = asyncio.create_task(jobs.keep_running("Snow", job))
        await asyncio.sleep(0)
        task.cancel()
        await asyncio.wait([task], timeout=1)
        return task.cancelled()
    assert asyncio.run(run())


def test_housekeeping_goes_on_past_a_step_that_fails(tmp_path, monkeypatch, caplog):
    import ferrywatch.__main__ as main
    from ferrywatch.config import Options

    monkeypatch.setattr(main, "DATA_DIR", tmp_path)
    monkeypatch.setattr(main, "HOUSEKEEPING_INTERVAL", 0.01)
    fw = main.FerryWatch(Options())
    cleaned = []

    class Cache:
        def __init__(self, name):
            self.name = name

        def prune(self):
            cleaned.append(self.name)
            if self.name == "tiles":
                raise OSError(5, "I/O error")
    for name in ("tiles", "recent", "maps", "buildings", "parcels", "overlays", "vchart"):
        setattr(fw, name, Cache(name))
    fw.satellite = SimpleNamespace(cache=Cache("satellite"))
    fw.ports = SimpleNamespace(visits=Cache("visits"))
    fw.notifier.cleanup_pictures = lambda: None
    rounds = []

    async def nothing(*a):
        rounds.append(1)
    fw._ship_photos = fw._fleet_photos = nothing
    monkeypatch.setattr(fw.web, "broadcast_ships", nothing)

    async def run():
        task = asyncio.create_task(fw._housekeeping())
        while len(rounds) < 6:
            await asyncio.sleep(0.01)
        task.cancel()
    asyncio.run(asyncio.wait_for(run(), 10))
    assert cleaned[:9] == ["visits", "tiles", "satellite", "recent", "maps", "buildings", "parcels", "overlays",
                           "vchart"]
    assert cleaned.count("tiles") >= 2 and "Housekeeping: chart tiles failed" in caplog.text
