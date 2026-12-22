"""0.85.16: a station, a service or one answer that fails costs only what it would have
brought: the other stations, sources and answers go on, and it is asked again soon."""

import asyncio
import json
import time
from datetime import date
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import aiohttp
import pytest
from aiohttp.test_utils import TestClient, TestServer

import ferrywatch.web as webmod
from ferrywatch import charts, climate, simsea, snow
from ferrywatch import stations as stations_mod
from ferrywatch.stations import Stations
from ferrywatch.store import Store

TODAY = date(2026, 12, 22)


def http_error(status=500):
    return aiohttp.ClientResponseError(Mock(real_url="x"), (), status=status, message="server error")


@pytest.fixture(autouse=True)
def no_waiting(monkeypatch):
    real = asyncio.sleep
    monkeypatch.setattr(asyncio, "sleep", lambda seconds: real(0))


# --- snow and climate ----------------------------------------------------------------------

def swedish(history, n):
    for i in range(1, n + 1):
        history.cat[f"se{i}"] = {"k": f"se{i}", "src": "smhi", "id": i, "n": f"S{i}", "lat": 59.0 + i / 10, "lon": 18.0}
    history.state["se_done"] = list(history.cat)


class SnowSources:
    """FMI, SMHI and MET Norway, each of which can fail: a source by its name, a Swedish
    station by its number."""

    def __init__(self, *failing):
        self.failing, self.asked = set(failing), []

    async def __call__(self, url, params=None, auth=None):
        source = "fmi" if "opendata.fmi.fi" in url else "met" if "frost" in url else "smhi"
        station = int(url.split("/station/")[1].split("/")[0]) if source == "smhi" else None
        self.asked.append(station or source)
        if source in self.failing or station in self.failing:
            raise http_error()
        if source == "fmi":
            return "<x/>"
        if source == "met":
            return json.dumps({"data": [{"sourceId": "SN9:0", "referenceTime": f"{TODAY}T00:00:00Z",
                                         "observations": [{"elementId": snow.FROST_ELEMENT, "value": 44}]}]})
        return f"Datum;Tid (UTC);Snödjup;Kvalitet\n{TODAY};06:00:00;0.3{station};G\n"


def snow_history(tmp_path, sources, n=6):
    s = snow.SnowHistory(tmp_path, None, fetch=sources, today=lambda: TODAY, pace=0.0, frost_key=lambda: "id")
    swedish(s, n)
    s.cat["no9"] = {"k": "no9", "src": "met", "id": 9, "n": "N9", "lat": 60.0, "lon": 10.0}
    s.state["no_done"] = ["no9"]
    return s


def depths(history):
    return {k: m["cm"] for k, m in history.cat.items() if m.get("cm") is not None}


def test_a_broken_station_is_passed_over(tmp_path, caplog):
    sources = SnowSources(2, 5)
    s = snow_history(tmp_path, sources)
    asyncio.run(s.refresh_recent())
    assert depths(s) == {"se1": 31, "se3": 33, "se4": 34, "se6": 36, "no9": 44}
    assert s.state["recent"] > 0 and sources.asked.count(2) == 1
    s._fresh.clear()  # six hours later it is still broken: nothing new to say
    asyncio.run(s.refresh_recent())
    assert caplog.messages == ["Snow history: no answer for S2, S5; the other stations go on"]


def test_a_service_that_is_down_is_asked_again_by_itself(tmp_path):
    sources = SnowSources("smhi")
    s = snow_history(tmp_path, sources)
    with pytest.raises(aiohttp.ClientError):
        asyncio.run(s.refresh_recent())
    assert depths(s) == {"no9": 44} and not s.state.get("recent")  # Norway had its turn
    assert [a for a in sources.asked if a != "fmi"] == [1, 2, 3, "met"]  # three in a row were enough
    sources.failing.clear()
    sources.asked.clear()
    asyncio.run(s.refresh_recent())
    assert sources.asked == [1, 2, 3, 4, 5, 6] and len(depths(s)) == 7 and s.state["recent"] > 0


@pytest.mark.parametrize("kind", ["snow", "climate"])
def test_a_broken_station_does_not_hold_up_the_history(tmp_path, kind):
    asked = []

    async def fetch(url, params=None, auth=None):
        station = int(url.split("/station/")[1].split("/")[0])
        asked.append(station)
        if station == 9:  # the nearest, so the first in line
            raise http_error()
        return "Datum;Tid (UTC);Värde;Kvalitet\n2026-12-22;06:00:00;1;G\n"
    history = (snow.SnowHistory if kind == "snow" else climate.ClimateHistory)(tmp_path, None, fetch=fetch,
                                                                              today=lambda: TODAY, pace=0.0)
    swedish(history, 9)
    history.state["se_done"] = []

    async def run():
        with pytest.raises(aiohttp.ClientError):
            await history.smhi_backfill_step()
        for _ in range(8):
            assert await history.smhi_backfill_step()
        assert not await history.smhi_backfill_step()  # the broken one waits for its next turn
        history._aside.clear()
        with pytest.raises(aiohttp.ClientError):
            await history.smhi_backfill_step()
    asyncio.run(run())
    assert set(history.state["se_done"]) == {f"se{i}" for i in range(1, 9)} and asked.count(9) == 2


def test_a_station_keeps_the_values_that_do_come(tmp_path, caplog):
    async def fetch(url, params=None, auth=None):
        if "opendata.fmi.fi" in url:
            return "<x/>"
        if "/20/station/1/" in url:  # the day's highest temperature of one station
            raise http_error()
        return "Datum;Tid (UTC);Värde;Kvalitet\n2026-12-22;06:00:00;1;G\n"
    c = climate.ClimateHistory(tmp_path, None, fetch=fetch, today=lambda: TODAY, pace=0.0)
    c._fmi = AsyncMock()
    swedish(c, 2)
    asyncio.run(c.refresh_recent())
    assert {v: len(c.series("se1", v)) for v in ("t", "tn", "tx", "r")} == {"t": 1, "tn": 1, "tx": 0, "r": 1}
    assert len(c.series("se2", "tx")) == 1 and c.state["recent"] > 0
    assert caplog.messages == ["Climate history: no answer for S1; the other stations go on"]


# --- the weather stations and wave buoys ------------------------------------------------------

def test_the_buoys_stay_when_the_waves_do_not_come(monkeypatch, caplog):
    clock = SimpleNamespace(now=time.time())
    for module in (stations_mod, simsea):
        monkeypatch.setattr(module, "time", SimpleNamespace(**{**vars(time), "time": lambda: clock.now}))
    failing, asked = set(), []

    async def fetch(params):
        asked.append(params["storedquery_id"])
        if params["storedquery_id"] in failing:
            raise aiohttp.ClientError("503 busy")
        return await simsea.fake_stations_fetch(params)
    s = Stations(None, fetch)

    def waves():
        return {st["name"]: st["wave"] for st in asyncio.run(s.latest()) if "wave" in st}
    first = waves()
    assert first
    failing.add(stations_mod.WAVE_QUERY)
    clock.now += stations_mod.MAX_AGE
    assert waves() == first  # the reading from before, with its own time on it
    clock.now += 60
    asked.clear()
    assert waves() == first and not asked  # not asked again right away...
    clock.now += 61
    assert waves() == first and len(asked) == 3  # ...but after two minutes
    clock.now += stations_mod.SEA_WINDOW
    assert waves() == {} and len(asyncio.run(s.latest())) > 10  # too old to show by now
    failing.clear()
    clock.now += stations_mod.RETRY
    assert set(waves()) == set(first)
    assert caplog.messages == ["Could not read the waves or sea temperatures from FMI: 503 busy"]


def test_a_buoys_graph_is_whole_again_within_minutes():
    failing = set()

    async def fetch(params):
        if params["storedquery_id"] in failing:
            raise aiohttp.ClientError("503 busy")
        return await simsea.fake_stations_fetch(params)

    async def run():
        s = Stations(None, fetch)
        buoy = next(st["id"] for st in await s.latest() if "wave" in st and "ws" not in st)
        failing.add(stations_mod.WAVE_QUERY)
        assert await s.history(buoy) == []
        failing.clear()
        s.sea_history_fetched -= stations_mod.RETRY  # two minutes later
        whole = await s.history(buoy)
        assert len(whole) > 20 and all(wave is not None for _, wave, _ in whole)
        failing.add(stations_mod.WAVE_QUERY)
        s.sea_history_fetched -= stations_mod.HISTORY_MAX_AGE
        assert await s.history(buoy) == whole  # the graph from before stays
    asyncio.run(run())


def test_an_answer_without_any_readings_does_not_empty_the_map(caplog):
    empty = []

    async def fetch(params):
        return "<x/>" if params["storedquery_id"] in empty else await simsea.fake_stations_fetch(params)

    async def run():
        s = Stations(None, fetch)
        before = await s.latest()
        empty.append(stations_mod.WEATHER_QUERY)
        s.fetched = 0
        assert await s.latest() == before and s.error == "no readings in the answer"
        empty.clear()
        s.fetched = 0
        assert len(await s.latest()) == len(before) and s.error is None
    asyncio.run(run())


# --- the scanned charts, and the building ages --------------------------------------------------

def test_the_scanned_charts_stay_when_their_list_cannot_be_read(tmp_path, monkeypatch):
    now, answers = [1e9], []
    monkeypatch.setattr(charts, "time", SimpleNamespace(time=lambda: now[0]))
    monkeypatch.setattr(charts, "parse_capabilities", lambda body: body)

    class Answer:
        async def __aenter__(self):
            if isinstance(answers[0], Exception):
                raise answers.pop(0)
            return self

        async def __aexit__(self, *exc):
            return False

        def raise_for_status(self):
            pass

        async def read(self):
            return answers.pop(0)
    store, session = Store(tmp_path / "t.db"), SimpleNamespace(get=lambda *a, **kw: Answer())
    good, newer = ({"layers": [{"id": "a", "title": t}], "attribution": ""} for t in ("Coast", "Coast 2027"))

    def ask(*coming):
        answers[:] = coming
        return asyncio.run(charts.chart_layers(session, store)), len(answers)
    down = aiohttp.ClientError("503")
    assert ask(down) == (None, 0)  # the first start: none yet
    assert ask(good) == (None, 1)
    now[0] += 3601
    assert ask(good) == (good, 0)
    now[0] += 7 * 86400 + 1
    assert ask(down) == (good, 0)  # the week is over, but the service is down
    assert ask(newer) == (good, 1)
    now[0] += 3601
    assert ask(None) == (good, 0)  # an answer without any charts doesn't take them away either
    now[0] += 3601
    assert ask(newer) == (newer, 0)
    store.close()


def test_a_failed_square_of_building_ages_is_not_remembered():
    async def main():
        fw = SimpleNamespace(buildings=SimpleNamespace(tile=AsyncMock(return_value=None)))
        client = TestClient(TestServer(webmod.Web(fw).app))
        await client.start_server()
        try:
            for square, answer in (("9322/4743", "no-store"), ("0/0", "max-age=86400")):  # Helsinki, and the far side
                r = await client.get(f"/api/buildings/{square}")
                assert (r.status, r.headers["Cache-Control"]) == (404, answer)
        finally:
            await client.close()
    asyncio.run(main())
