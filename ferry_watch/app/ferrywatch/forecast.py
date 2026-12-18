"""The weather model behind the Windy-style colour layers: wind, temperature, gusts, clouds,
rain, fog and pressure from southern Sweden and the Baltic states to the Bay of Bothnia and
Karelia, for the next 48 hours. It reaches well beyond Finland on purpose: a sunset there
depends on the clouds up to 450 km towards the sun.

FMI's HARMONIE forecast (MEPS) from the open WFS, the same point query the wind layer
uses: a regular grid of 1287 points about 33 km apart (0.3 degrees of latitude, 0.6 of
longitude), over land and sea alike, in requests of 64 points one after the other. One run
is fetched at most every 3 hours, only while a panel shows one of its layers, and kept as
one small binary file per forecast hour (about 33 KB each), so the NAS never holds more
than the hours it is reading.

If FMI doesn't answer (or knows neither stored query), the same fields come from
Open-Meteo's forecast API instead (free for non-commercial use, CC BY 4.0), which blends
the same Nordic HARMONIE model with others, on every other point of the grid (Open-Meteo
counts every place as a call).

The run is registered once, hidden; each colour layer is an overlay sharing it and sending
the panel only its own fields.
"""

from __future__ import annotations

import asyncio
import logging
import math
import time
from typing import Any, Awaitable, Callable

import aiohttp

from .config import USER_AGENT
from .overlays import Overlay, Overlays, RunBuilder
from .stations import parse_coverage
from .weather import WFS

_LOGGER = logging.getLogger(__name__)

RUN_ID = "forecast"
QUERIES = ("fmi::forecast::harmonie::surface::point::multipointcoverage",
           "fmi::forecast::meps::surface::point::multipointcoverage")
# FMI's names, then ours. Visibility is asked for first; if FMI refuses it, without.
FMI_PARAMS = [("Temperature", "t"), ("Pressure", "p"), ("WindSpeedMS", "ms"), ("WindGust", "gust"),
              ("WindDirection", "dir"),
              ("TotalCloudCover", "cloud"), ("LowCloudCover", "low"), ("MediumCloudCover", "mid"),
              ("HighCloudCover", "high"), ("Precipitation1h", "rain"), ("Humidity", "rh"),
              ("DewPoint", "td"), ("Visibility", "vis")]
FIELDS = [f for _, f in FMI_PARAMS]
# Values are kept as tenths, pressure too (10132 for 1013.2 hPa); visibility as km.
SCALE = [10.0] * len(FIELDS)
SCALE[FIELDS.index("dir")] = 1.0  # whole degrees
OPEN_METEO = "https://api.open-meteo.com/v1/forecast"
OM_PARAMS = {"t": "temperature_2m", "p": "pressure_msl", "ms": "wind_speed_10m", "gust": "wind_gusts_10m",
             "dir": "wind_direction_10m",
             "cloud": "cloud_cover", "low": "cloud_cover_low", "mid": "cloud_cover_mid", "high": "cloud_cover_high",
             "rain": "precipitation", "rh": "relative_humidity_2m", "td": "dew_point_2m", "vis": "visibility"}
HOURS = 48
RUN_EVERY = 3 * 3600
BATCH = 64
OM_BATCH = 100
TIMEOUT = 30
MAX_BYTES = 4 * 1024 * 1024
MATCH = 0.06
ATTRIBUTION = "Weather: Finnish Meteorological Institute, HARMONIE (CC BY 4.0)"
OM_ATTRIBUTION = "Weather: Open-Meteo.com (CC BY 4.0)"

LATS = [round(55.5 + 0.3 * i, 2) for i in range(39)]  # 55.5-66.9 N
LONS = [round(13.4 + 0.6 * j, 2) for j in range(33)]  # 13.4-32.6 E
GRID = [(lat, lon) for lat in LATS for lon in LONS]
OM_GRID = [(lat, lon) for lat in LATS[::2] for lon in LONS[::2]]  # 20 x 17, 1.2 degrees apart
BOUNDS = (LATS[0], LONS[0], LATS[-1], LONS[-1])

Fetch = Callable[[str, list[tuple[str, str]]], Awaitable[str]]


def request_params(query: str, names: list[str], points: list[tuple[float, float]],
                   now: float) -> list[tuple[str, str]]:
    start = int(now // 3600 * 3600)
    params = [("service", "WFS"), ("version", "2.0.0"), ("request", "getFeature"), ("storedquery_id", query),
              ("parameters", ",".join(names)), ("timestep", "60"),
              ("starttime", time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(start))),
              ("endtime", time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(start + HOURS * 3600)))]
    return params + [("latlon", f"{lat:.2f},{lon:.2f}") for lat, lon in points]


def hours(now: float) -> list[int]:
    start = int(now // 3600 * 3600)
    return [start + i * 3600 for i in range(HOURS + 1)]


def _nearest(lat: float, lon: float, wanted: list[tuple[float, float]]) -> int | None:
    k = math.cos(math.radians(lat))
    best = min(range(len(wanted)), key=lambda i: (wanted[i][0] - lat) ** 2 + ((wanted[i][1] - lon) * k) ** 2)
    if (wanted[best][0] - lat) ** 2 + ((wanted[best][1] - lon) * k) ** 2 > MATCH ** 2:
        return None
    return best


def add_answer(b: RunBuilder, first: int, batch: list[tuple[float, float]], fields: list[str],
               rows: list[tuple[float, float, int, list[float | None]]], names: list[tuple[str, str]]) -> None:
    """One FMI answer into the run: rows matched to the asked points by their coordinates
    (or, if FMI gives other coordinates but one place per point, in the asked order)."""
    order = [(FIELDS.index(ours), fields.index(fmi.lower())) for fmi, ours in names if fmi.lower() in fields]
    places: dict[tuple[float, float], int] = {}
    seen: list[tuple[float, float]] = []
    for lat, lon, _, _ in rows:
        key = (round(lat, 4), round(lon, 4))
        if key not in places:
            places[key] = len(seen)
            seen.append(key)
    index: dict[tuple[float, float], int] = {}
    for key in seen:
        i = _nearest(key[0], key[1], batch)
        if i is None or i in index.values():
            index = {key: n for n, key in enumerate(seen)} if len(seen) == len(batch) else {}
            break
        index[key] = i
    for lat, lon, ts, values in rows:
        i = index.get((round(lat, 4), round(lon, 4)))
        if i is None:
            continue
        for ours, theirs in order:
            v = values[theirs]
            if v is not None and FIELDS[ours] == "vis":
                v = v / 1000  # m -> km
            b.set(first + i, ts, ours, v)


async def fetch_fmi(session: aiohttp.ClientSession | None, now: float, fetch: Fetch,
                    queries: list[str]) -> dict[str, Any]:
    batches = [GRID[i:i + BATCH] for i in range(0, len(GRID), BATCH)]
    err: Exception | None = None
    for query in list(queries):
        for names in (FMI_PARAMS, FMI_PARAMS[:-1]):
            b = RunBuilder(hours(now), FIELDS, GRID, SCALE)
            first = 0
            try:
                for batch in batches:
                    text = await fetch(WFS, request_params(query, [n for n, _ in names], batch, now))
                    fields, rows = parse_coverage(text, ",".join(n for n, _ in names))
                    del text
                    add_answer(b, first, batch, fields, rows, names)
                    first += len(batch)
            except aiohttp.ClientResponseError as e:
                err = e
                if e.status != 400:
                    raise
                _LOGGER.debug("Weather model: %s with %s refused", query, names[-1][0])
                continue
            if query != queries[0]:
                queries.remove(query)
                queries.insert(0, query)
            return b.run(info={"source": "fmi", "vis": len(names) == len(FMI_PARAMS)})
    raise err or ValueError("no stored query answered")


def add_open_meteo(b: RunBuilder, first: int, answer: Any) -> None:
    """One Open-Meteo answer (a list of locations, or one) into the run."""
    places = answer if isinstance(answer, list) else [answer]
    for n, place in enumerate(places):
        hourly = place.get("hourly") or {}
        times = hourly.get("time") or []
        for f, name in OM_PARAMS.items():
            column = hourly.get(name)
            if not column:
                continue
            j = FIELDS.index(f)
            for ts, v in zip(times, column):
                if v is not None and f == "vis":
                    v = v / 1000
                b.set(first + n, int(ts), j, v)


async def fetch_open_meteo(now: float, get_json: Callable[[str, dict[str, str]], Awaitable[Any]]) -> dict[str, Any]:
    b = RunBuilder(hours(now), FIELDS, OM_GRID, SCALE)
    for i in range(0, len(OM_GRID), OM_BATCH):
        batch = OM_GRID[i:i + OM_BATCH]
        params = {"latitude": ",".join(f"{p[0]:.2f}" for p in batch),
                  "longitude": ",".join(f"{p[1]:.2f}" for p in batch),
                  "hourly": ",".join(OM_PARAMS.values()), "wind_speed_unit": "ms", "timeformat": "unixtime",
                  "forecast_hours": str(HOURS + 1), "timezone": "GMT"}
        add_open_meteo(b, i, await get_json(OPEN_METEO, params))
    return b.run(info={"source": "open-meteo", "vis": True})


def http_getters(session: aiohttp.ClientSession | None):
    async def text(url: str, params: Any) -> str:
        if session is None:
            raise ValueError("no connection")
        async with session.get(url, params=params, headers={"User-Agent": USER_AGENT},
                               timeout=aiohttp.ClientTimeout(total=TIMEOUT)) as resp:
            resp.raise_for_status()
            chunks, size = [], 0
            async for chunk in resp.content.iter_chunked(65536):
                size += len(chunk)
                if size > MAX_BYTES:
                    raise ValueError("answer too big")
                chunks.append(chunk)
        return b"".join(chunks).decode("utf-8", "replace")

    async def json_(url: str, params: Any) -> Any:
        import json
        return json.loads(await text(url, params))

    return text, json_


async def fetch_run(session: aiohttp.ClientSession | None, now: float, fetch: Fetch | None = None,
                    get_json: Callable | None = None, queries: list[str] | None = None) -> dict[str, Any]:
    """FMI first; Open-Meteo if FMI fails in any way."""
    text, js = http_getters(session)
    queries = queries if queries is not None else list(QUERIES)
    try:
        return await fetch_fmi(session, now, fetch or text, queries)
    except Exception as err:  # noqa: BLE001 - the other source usually still works
        _LOGGER.info("Weather model: FMI failed (%s), trying Open-Meteo", err)
        try:
            return await fetch_open_meteo(now, get_json or js)
        except Exception as err2:  # noqa: BLE001
            raise ValueError(f"FMI: {err}; Open-Meteo: {err2}") from err2


# --- the layers ---------------------------------------------------------------------------

LAYERS = [
    # id, title, fields sent, colour, icon, note
    ("temperature", "Temperature", ["t"], "#f97316", "temp",
     "Air temperature at 2 m from the weather model, hour by hour for two days."),
    ("gusts", "Wind gusts", ["gust", "ms"], "#7c3aed", "gust",
     "The strongest gusts expected in each hour, in m/s."),
    ("clouds", "Clouds", ["cloud", "low", "mid", "high"], "#64748b", "cloud",
     "Total cloud cover; tap the map for low, middle and high clouds."),
    ("rain", "Rain and snow", ["rain", "t"], "#2563eb", "rain",
     "Forecast precipitation per hour (mm), snow where it's below freezing. The rain radar shows what falls now."),
    ("fog", "Fog and visibility", ["vis", "rh", "td", "t", "ms", "low"], "#94a3b8", "fog",
     "How far you can see. Where the model has no visibility, the fog risk from humidity and low cloud."),
    ("pressure", "Pressure (isobars)", ["p"], "#475569", "pressure",
     "Air pressure at sea level as isobars every 2 hPa, with the highs and lows marked."),
]


# What each colours (see Overlay.surface): rain and fog only colour where it rains or is
# misty, so they mix with anything; the temperature can step back to isotherms.
SURFACES = {"temperature": ("all", True), "gusts": ("all", False), "clouds": ("all", False)}


def overlays(fetch: Fetch | None = None, get_json: Callable | None = None, **changes: Any) -> list[Overlay]:
    queries = list(QUERIES)

    async def points(session: aiohttp.ClientSession | None, now: float) -> dict[str, Any]:
        return await fetch_run(session, now, fetch, get_json, queries)

    base = Overlay(id=RUN_ID, title="Weather model", kind="points", points=points, hidden=True,
                   max_age=RUN_EVERY, refresh=1800, attribution=ATTRIBUTION, bounds=BOUNDS, valid_for=3600,
                   **changes)
    out = [base]
    for oid, title, fields, color, icon, note in LAYERS:
        surface, lines = SURFACES.get(oid, ("", False))
        out.append(Overlay(id=oid, title=title, kind="points", run_of=RUN_ID, fields=fields, color=color,
                           icon=icon, note=note, group="top" if oid == "pressure" else "field",
                           surface=surface, lines=lines,
                           max_age=RUN_EVERY, refresh=1800, frame_ms=700, opacity=0.75 if oid != "pressure" else 0.9,
                           min_zoom=3, bounds=BOUNDS, valid_for=3600, attribution=ATTRIBUTION))
    return out


def register(registry: Overlays, fetch: Fetch | None = None, get_json: Callable | None = None, **changes: Any) -> None:
    for o in overlays(fetch, get_json, **changes):
        registry.register(o)


# --- one place: the "Forecast here" view ------------------------------------------------------

POINT_KEEP = 1800  # s a place's forecast is kept (FMI's runs come every 3 hours)
POINT_PLACES = 40  # places kept at most


async def fetch_fmi_point(lat: float, lon: float, now: float, fetch: Fetch, queries: list[str]) -> dict[str, Any]:
    """FMI's own forecast for one place: the model at its 2.5 km grid point, not the colour
    layers' points 33 km apart (an island's wind, a bay's temperature)."""
    where = [(round(lat, 4), round(lon, 4))]
    err: Exception | None = None
    for query in list(queries):
        for names in (FMI_PARAMS, FMI_PARAMS[:-1]):
            b = RunBuilder(hours(now), FIELDS, where, SCALE)
            try:
                text = await fetch(WFS, request_params(query, [n for n, _ in names], where, now))
                fields, rows = parse_coverage(text, ",".join(n for n, _ in names))
                add_answer(b, 0, where, fields, rows, names)
            except aiohttp.ClientResponseError as e:
                err = e
                if e.status != 400:
                    raise
                continue
            return b.run(info={"source": "fmi"})
    raise err or ValueError("no stored query answered")


async def fetch_open_meteo_point(lat: float, lon: float, now: float, get_json: Callable) -> dict[str, Any]:
    b = RunBuilder(hours(now), FIELDS, [(lat, lon)], SCALE)
    params = {"latitude": f"{lat:.3f}", "longitude": f"{lon:.3f}", "hourly": ",".join(OM_PARAMS.values()),
              "wind_speed_unit": "ms", "timeformat": "unixtime", "forecast_hours": str(HOURS + 1), "timezone": "GMT"}
    add_open_meteo(b, 0, await get_json(OPEN_METEO, params))
    return b.run(info={"source": "open-meteo"})


def columns(run: dict[str, Any]) -> dict[str, Any]:
    """A one-place run as {"times": [...], field: [value per time]} (None where missing)."""
    from .overlays import MISSING
    out: dict[str, Any] = {"times": list(run["times"])}
    for j, f in enumerate(run["fields"]):
        col = []
        for t in run["times"]:
            v = run["values"][str(t)][j]
            col.append(None if v == MISSING else round(v / run["scale"][j], 2))
        out[f] = col
    return out


class PointForecasts:
    """The weather model's next 48 hours at one place, for the forecast view: FMI's point
    forecast, Open-Meteo's if FMI fails, and the marine model's waves and sea temperature
    when the place is on or by the sea. Asked only when the view opens; kept half an hour."""

    def __init__(self, session: aiohttp.ClientSession | None, fetch: Fetch | None = None,
                 get_json: Callable | None = None, marine_get: Callable | None = None):
        text, js = http_getters(session)
        self._fetch = fetch or text
        self._get_json = get_json or js
        self._marine_get = marine_get or js
        self._queries = list(QUERIES)
        self._kept: dict[tuple[float, float], tuple[float, dict[str, Any]]] = {}

    async def at(self, lat: float, lon: float, now: float | None = None) -> dict[str, Any] | None:
        now = now or time.time()
        key = (round(lat, 2), round(lon, 2))  # about a kilometre
        kept = self._kept.get(key)
        if kept and now - kept[0] < POINT_KEEP:
            return kept[1]
        from . import marine
        weather, sea = await asyncio.gather(self._weather(lat, lon, now), marine.point(lat, lon, now, self._marine_get),
                                            return_exceptions=True)
        if isinstance(weather, BaseException):
            _LOGGER.info("Forecast for %.3f, %.3f: %s", lat, lon, weather)
            return kept[1] if kept else None
        if isinstance(sea, BaseException):
            _LOGGER.debug("Marine forecast for %.3f, %.3f: %s", lat, lon, sea)
            sea = None
        out = {**weather, "sea": sea, "fetched": int(now)}
        if len(self._kept) >= POINT_PLACES:
            self._kept.pop(min(self._kept, key=lambda k: self._kept[k][0]))
        self._kept[key] = (now, out)
        return out

    async def _weather(self, lat: float, lon: float, now: float) -> dict[str, Any]:
        try:
            run = await fetch_fmi_point(lat, lon, now, self._fetch, self._queries)
        except Exception as err:  # noqa: BLE001 - the other source usually still works
            _LOGGER.info("Forecast here: FMI failed (%s), trying Open-Meteo", err)
            run = await fetch_open_meteo_point(lat, lon, now, self._get_json)
        out = columns(run)
        out["source"] = run["info"]["source"]
        return out

