"""The forecast for one place (forecastview.js): FMI's point forecast for the exact spot,
Open-Meteo's when FMI fails, the marine model's waves by the sea only, the nearest
station's last 24 hours, and the endpoint that puts them together."""

import asyncio
import time
from types import SimpleNamespace

import aiohttp
from aiohttp.test_utils import TestClient, TestServer

import ferrywatch.web as webmod
from ferrywatch import forecast, marine
from ferrywatch.simsea import fake_stations_fetch
from ferrywatch.simweather import _om, fake_fmi_fetch, fake_marine_json, weather_at
from ferrywatch.stations import Stations
from ferrywatch.store import Store


def test_the_point_forecast_is_asked_for_the_spot_and_kept_a_while():
    asked = []

    async def fetch(url, params):
        asked.append(dict(params)["latlon"] if "latlon" in dict(params) else None)
        return await fake_fmi_fetch(url, params)

    async def main():
        pf = forecast.PointForecasts(None, fetch, None, fake_marine_json)
        now = time.time()
        d = await pf.at(60.0512, 24.4488, now)
        assert d["source"] == "fmi" and len(d["times"]) == 49 and d["times"][0] == int(now // 3600) * 3600
        assert asked == ["60.05,24.45"]  # the spot itself, not the layers' 33 km grid
        for f in ("t", "ms", "gust", "dir", "rain", "cloud", "low", "mid", "high"):
            assert len(d[f]) == 49 and all(v is not None for v in d[f]), f
        w = weather_at(60.05, 24.45, d["times"][3])
        assert abs(d["t"][3] - w["Temperature"]) < 0.2 and abs(d["ms"][3] - w["WindSpeedMS"]) < 0.2
        assert d["sea"]["times"][0] == d["times"][0] and len(d["sea"]["wave"]) == 49
        assert all(0 < v < 10 for v in d["sea"]["wave"])
        # kept half an hour for that kilometre
        assert await pf.at(60.0549, 24.4511, now + 60) is d and len(asked) == 1
        assert (await pf.at(60.0512, 24.4488, now + forecast.POINT_KEEP + 1)) is not d and len(asked) == 2

    asyncio.run(main())


def test_open_meteo_stands_in_and_inland_has_no_waves():
    async def broken(url, params):
        raise aiohttp.ClientConnectionError("FMI is down")

    async def om(url, params):
        return _om(params, lambda la, lo, ts: {"temperature_2m": 1.5, "wind_speed_10m": 4.0, "wind_gusts_10m": 7.0,
                                               "wind_direction_10m": 200, "precipitation": 0.4, "cloud_cover": 90})

    async def far_sea(url, params):
        answer = await fake_marine_json(url, params)
        return {**answer, "latitude": float(params["latitude"]) + 0.5}  # the nearest sea cell is 55 km off

    async def main():
        pf = forecast.PointForecasts(None, broken, om, far_sea)
        d = await pf.at(61.5, 23.8)  # Tampere
        assert d["source"] == "open-meteo" and d["t"][0] == 1.5 and d["rain"][5] == 0.4 and d["sea"] is None
        # both sources down: nothing (the endpoint says so), and nothing kept
        pf2 = forecast.PointForecasts(None, broken, broken, far_sea)
        assert await pf2.at(61.5, 23.8) is None and not pf2._kept

    asyncio.run(main())


def test_the_nearest_station_gives_the_past_day():
    async def main():
        s = Stations(None, fake_stations_fetch)
        o = await s.observed(60.05, 24.45)
        assert o["name"] and 0 < o["km"] <= 40 and o["n"] == 24 and len(o["t"]) == 24
        assert o["t0"] % 3600 == 0 and o["t0"] + 23 * 3600 <= time.time()
        assert sum(v is not None for v in o["ws"]) >= 20 and sum(v is not None for v in o["t"]) >= 20
        assert await s.observed(64.5, 29.5) is None  # Kainuu's forests: nothing within 40 km in the simulator

    asyncio.run(main())


def test_the_endpoint(tmp_path):
    async def main():
        store = Store(tmp_path / "t.db")
        fw = SimpleNamespace(store=store, stations=Stations(None, fake_stations_fetch),
                             points=forecast.PointForecasts(None, fake_fmi_fetch, None, fake_marine_json))
        client = TestClient(TestServer(webmod.Web(fw).app))
        await client.start_server()
        try:
            r = await client.get("/api/forecast-here?lat=60.05&lon=24.45")
            assert r.status == 200 and "max-age" in r.headers["Cache-Control"]
            d = await r.json()
            assert d["lat"] == 60.05 and len(d["times"]) == 49 and d["sea"] and d["obs"]["n"] == 24
            assert (await client.get("/api/forecast-here?lat=x&lon=1")).status == 400
            assert (await client.get("/api/forecast-here?lat=48.1&lon=11.6")).status == 404  # Munich
        finally:
            await client.close()
            store.close()

    asyncio.run(main())


# --- the view's own sums (static/forecastview.js), under Node ------------------------------

import json  # noqa: E402
import shutil  # noqa: E402
import subprocess  # noqa: E402
from pathlib import Path  # noqa: E402

import pytest  # noqa: E402

VIEW = Path(__file__).resolve().parents[1] / "ferry_watch" / "app" / "ferrywatch" / "static" / "forecastview.js"
NODE = shutil.which("node")

VIEW_SCRIPT = """
globalThis.document = undefined;
require(process.argv[1]);
const V = globalThis.FerryForecastView;
const H = 3600, t0 = 1797600000; // 2026-12-18 12:00 UTC
const d = { lat: 60.05, lon: 24.45, times: [t0, t0 + H, t0 + 2 * H], t: [1, 2, 3], ms: [5, 6, 7], gust: [8, 9, 10],
  dir: [180, 190, 200], rain: [0, 0.5, 0], cloud: [10, 50, 90], low: [0, 20, 40], mid: [0, 0, 0], high: [10, 30, 50],
  sea: { times: [t0 + H, t0 + 2 * H, t0 + 3 * H], wave: [0.5, 0.6, 0.7], period: [3, 3, 3], sst: [4, 4, 4] },
  obs: { name: "Harmaja", km: 6, t0: t0 - 2 * H, n: 3, t: [-1, 0, 0.5], ws: [3, null, 4], wg: [5, null, 6], wd: [170, null, 175] } };
const h = V.hours(d);
const svg = V.chart(d, 600);
const scrub = JSON.parse(svg.match(/data-scrub="([^"]*)"/)[1].replace(/&quot;/g, '"').replace(/&amp;/g, "&"));
console.log(JSON.stringify({
  t0: h.t0 - t0, n: h.n, t: h.t, ot: h.ot, ows: h.ows, wave: h.wave,
  // Helsinki: midwinter noon about 6.6 degrees up, midnight far down, midsummer noon about 53
  noon: V.sunAlt(Date.UTC(2026, 11, 21, 10, 15) / 1000, 60.17, 24.94),
  midnight: V.sunAlt(Date.UTC(2026, 11, 21, 22, 15) / 1000, 60.17, 24.94),
  summer: V.sunAlt(Date.UTC(2026, 5, 21, 10, 15) / 1000, 60.17, 24.94),
  rain: (svg.match(/class="fc-rain"/g) || []).length, snow: (svg.match(/class="fc-snow"/g) || []).length,
  scrub: scrub.map((s) => s[1]),
}));
"""


@pytest.mark.skipif(NODE is None, reason="needs Node")
def test_the_view_puts_the_past_and_the_forecast_on_one_line():
    out = json.loads(subprocess.run([NODE, "-e", VIEW_SCRIPT, str(VIEW)], capture_output=True, text=True,
                                    check=True).stdout)
    assert out["t0"] == -2 * 3600 and out["n"] == 5  # 2 measured hours, then 3 forecast ones
    assert out["t"] == [None, None, 1, 2, 3] and out["ot"] == [-1, 0, 0.5, None, None]
    assert out["ows"] == [3, None, 4, None, None] and out["wave"] == [None, None, None, 0.5, 0.6]
    assert out["noon"] == pytest.approx(6.6, abs=0.4) and out["midnight"] < -40 and out["summer"] == pytest.approx(53.3, abs=0.6)
    assert out["rain"] == 1 and out["snow"] == 0  # 0.5 mm at 2°: rain
    assert out["scrub"][0].endswith("measured at Harmaja: −1.0° · wind 3.0 m/s S, gusts 5.0")
    assert "1.0° · wind 5.0 m/s S, gusts 8.0 · cloud 10%" in out["scrub"][2]
    assert "rain 0.5 mm" in out["scrub"][3] and "waves 0.5 m" in out["scrub"][3]
