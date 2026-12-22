"""Weather stations on the map: wind, gusts, direction and air temperature at every FMI
coastal and sea station, with sea temperature and wave height from the mareographs and wave
buoys, from the Finnish Meteorological Institute's open data (CC BY 4.0, no key needed).

Only the panel asks, while its "Weather stations" switch is on, and the answer is kept for
10 minutes: one bbox request covers all weather stations (multipointcoverage, the compact
format: one table for all stations), and two small ones the few buoys and mareographs. The
24-hour wind history behind the sparkline is one more bbox request at hourly steps, made
only when someone opens a station and kept for an hour. What is kept is small: a dozen
numbers per station and the history as short arrays (about 100 KB for 150 stations).
A failed request keeps the previous values and is logged once; it is made again after two
minutes, and the waves and sea temperatures it kept last no longer than they would have.
"""

from __future__ import annotations

import asyncio
import logging
import math
import time
import xml.etree.ElementTree as ET
from array import array
from typing import Any, Awaitable, Callable

import aiohttp

from .coast import near_sea
from .config import USER_AGENT
from .geo import distance_m
from .redact import reason
from .weather import WFS, _local

_LOGGER = logging.getLogger(__name__)

BBOX = "19,59.3,30,66"  # lon/lat: all Finnish coastal and sea waters
WEATHER_QUERY = "fmi::observations::weather::multipointcoverage"
WEATHER_PARAMS = "windspeedms,windgust,winddirection,temperature"
HISTORY_PARAMS = "windspeedms,windgust"
OBS_HOURS = 24  # hours of readings before the forecast view's "now"
OBS_NEAR_KM = 40  # how far a station may be to stand for a place's past
WAVE_QUERY = "fmi::observations::wave::multipointcoverage"
WAVE_PARAMS = "WaveHs,TWATER"
SEA_QUERY = "fmi::observations::mareograph::multipointcoverage"
SEA_PARAMS = "TW_PT1H_AVG"
LATEST_WINDOW = 60 * 60  # some stations only report hourly
SEA_WINDOW = 3 * 3600
HISTORY_WINDOW = 24 * 3600
MAX_AGE = 600
HISTORY_MAX_AGE = 3600
RETRY = 120
TEMP_MAX_AGE = 1800  # a card's hourly temperatures are asked for again after this
TEMP_KEEP = 40
TEMP_SPAN = 167 * 3600  # FMI's longest observation request is 168 hours
SERIES_HOURS = (24, 168, 720)  # the sea and wind view's spans: a day, a week, 30 days
SERIES_MAX_AGE = 1200  # a span's hours are asked for again after this
SERIES_KEEP = 30
NEAR_KM = 120  # the furthest a wind station (or buoy) is offered for the other's graph
TIMEOUT = 15
MAX_BYTES = 4 * 1024 * 1024
MERGE_M = 3000  # a buoy or mareograph this close to a weather station is shown on its marker
MISSING = -1  # in the history arrays (wind is never negative)

Fetch = Callable[[dict[str, Any]], Awaitable[str]]


def _attr(el: ET.Element, name: str) -> str:
    """An attribute by its local name (gml:id, xlink:href), whatever the namespace."""
    for key, value in el.attrib.items():
        if _local(key) == name:
            return value
    return ""


def _float(text: str) -> float | None:
    try:
        value = float(text)
    except ValueError:
        return None
    return None if math.isnan(value) else value


def parse_multipoint(text: str, expected: str = "") -> tuple[dict[int, tuple[str, float, float]],
                                                           dict[int, list[tuple[int, list[float | None]]]],
                                                           list[str]]:
    """An FMI multipointcoverage answer as (sites, series, fields).

    sites: {fmisid: (name, lat, lon)} from the location list; series: {fmisid: [(unix time,
    [value per field, None when NaN]), ...]}; fields: the parameter names (lower case).
    The coverage lists "lat lon time" rows in one block and the values in another, row for
    row; a row belongs to the station whose point has its coordinates.
    """
    root = ET.fromstring(text)
    sites: dict[int, tuple[str, float, float]] = {}
    refs: dict[str, int] = {}  # point id -> fmisid
    points: dict[str, tuple[float, float]] = {}
    coverages = []
    for el in root.iter():
        tag = _local(el.tag)
        if tag == "Location":
            fmisid, name, ref = None, "", ""
            for child in el:
                kind, space = _local(child.tag), child.get("codeSpace", "")
                if kind == "identifier" and space.endswith("fmisid"):
                    try:
                        fmisid = int((child.text or "").strip())
                    except ValueError:
                        fmisid = None
                elif kind == "name" and space.endswith("/name"):
                    name = (child.text or "").strip()
                elif kind == "representativePoint":
                    ref = _attr(child, "href").lstrip("#")
            if fmisid is not None:
                sites[fmisid] = (name or f"Station {fmisid}", math.nan, math.nan)
                if ref:
                    refs[ref] = fmisid
        elif tag == "Point":
            pos = next((c.text for c in el if _local(c.tag) == "pos"), None)
            parts = (pos or "").split()
            if len(parts) >= 2:
                points[_attr(el, "id")] = (float(parts[0]), float(parts[1]))
        elif tag == "MultiPointCoverage":
            coverages.append(el)

    by_place: dict[tuple[float, float], int] = {}
    for ref, fmisid in refs.items():
        if ref in points:
            lat, lon = points[ref]
            sites[fmisid] = (sites[fmisid][0], lat, lon)
            by_place[(round(lat, 4), round(lon, 4))] = fmisid
    sites = {k: v for k, v in sites.items() if not math.isnan(v[1])}

    series: dict[int, list[tuple[int, list[float | None]]]] = {}
    fields: list[str] = []
    for cov in coverages:
        names, rows = _coverage_rows(cov, expected)
        if names:
            fields = names
        for lat, lon, ts, values in rows:
            fmisid = by_place.get((round(lat, 4), round(lon, 4)))
            if fmisid is not None:
                series.setdefault(fmisid, []).append((ts, values))
    return sites, series, fields


def _coverage_rows(cov: ET.Element, expected: str = "") -> tuple[list[str], list[tuple[float, float, int, list[float | None]]]]:
    """One MultiPointCoverage as (fields, [(lat, lon, unix time, [value per field]), ...]):
    its "lat lon time" positions and its values, row for row."""
    positions = values = ""
    names = []
    for el in cov.iter():
        tag = _local(el.tag)
        if tag == "positions":
            positions = el.text or ""
        elif tag == "doubleOrNilReasonTupleList":
            values = el.text or ""
        elif tag == "field":
            names.append(el.get("name", "").lower())
    if not names:
        names = [p.strip().lower() for p in expected.split(",") if p.strip()]
    if not names:
        return [], []
    pos, vals = positions.split(), values.split()
    width = len(names)
    rows = []
    for row in range(min(len(pos) // 3, len(vals) // width)):
        lat, lon, ts = pos[3 * row: 3 * row + 3]
        rows.append((float(lat), float(lon), int(float(ts)), [_float(v) for v in vals[width * row: width * row + width]]))
    return names, rows


def parse_coverage(text: str, expected: str = "") -> tuple[list[str], list[tuple[float, float, int, list[float | None]]]]:
    """The values of an FMI multipointcoverage answer without its station list, for point
    forecasts asked for by coordinates: (fields, [(lat, lon, unix time, [value per
    field]), ...]), every coverage in it."""
    fields: list[str] = []
    rows: list[tuple[float, float, int, list[float | None]]] = []
    for el in ET.fromstring(text).iter():
        if _local(el.tag) == "MultiPointCoverage":
            names, more = _coverage_rows(el, expected)
            fields = names or fields
            rows.extend(more)
    return fields, rows


def latest_values(fields: list[str], rows: list[tuple[int, list[float | None]]]) -> dict[str, tuple[float, int]]:
    """{field: (value, time)}: the latest value of each field that has one."""
    out: dict[str, tuple[float, int]] = {}
    for ts, values in rows:
        for name, value in zip(fields, values):
            if value is not None and (name not in out or ts >= out[name][1]):
                out[name] = (value, ts)
    return out


def _wind_arrays(fields: list[str], rows: list[tuple[int, list[float | None]]]) -> tuple[array, array, array]:
    """(times, wind ×10, gust ×10) as compact arrays, oldest first."""
    iw = fields.index("windspeedms") if "windspeedms" in fields else None
    ig = fields.index("windgust") if "windgust" in fields else None
    ts, ws, wg = array("i"), array("h"), array("h")
    for t, values in sorted(rows, key=lambda r: r[0]):
        w = values[iw] if iw is not None else None
        g = values[ig] if ig is not None else None
        if w is None and g is None:
            continue
        ts.append(t)
        ws.append(MISSING if w is None else round(w * 10))
        wg.append(MISSING if g is None else round(g * 10))
    return ts, ws, wg


def build_stations(weather: tuple, wave: tuple | None = None, sea: tuple | None = None) -> dict[int, dict[str, Any]]:
    """Stations for the map from parsed answers (see parse_multipoint): the weather stations
    near the sea, with sea temperature and waves from a buoy or mareograph next to one, or
    as their own station when none is."""
    sites, series, fields = weather
    stations: dict[int, dict[str, Any]] = {}
    for fmisid, rows in series.items():
        if fmisid not in sites:
            continue
        name, lat, lon = sites[fmisid]
        if not near_sea(lat, lon):
            continue
        v = latest_values(fields, rows)
        if not v:
            continue
        st: dict[str, Any] = {"id": fmisid, "name": name, "lat": round(lat, 5), "lon": round(lon, 5),
                              "ts": max(t for _, t in v.values())}
        for key, field in (("ws", "windspeedms"), ("wg", "windgust"), ("wd", "winddirection"), ("t", "temperature")):
            if field in v:
                st[key] = round(v[field][0], 1)
        if "ws" in st:
            st["wind_ts"] = v["windspeedms"][1]
        stations[fmisid] = st

    extras: dict[int, dict[str, Any]] = {}
    for parsed, keys in ((wave, (("wave", "wavehs"), ("sea", "twater"))), (sea, (("sea", "tw_pt1h_avg"),))):
        if not parsed:
            continue
        s_sites, s_series, s_fields = parsed
        for fmisid, rows in s_series.items():
            if fmisid not in s_sites:
                continue
            name, lat, lon = s_sites[fmisid]
            if not near_sea(lat, lon):
                continue
            v = latest_values(s_fields, rows)
            entry = extras.setdefault(fmisid, {"id": fmisid, "name": name, "lat": round(lat, 5), "lon": round(lon, 5)})
            if parsed is wave and any(field in v for _, field in keys):
                entry["buoy"] = True  # its history is asked from the wave query
            for key, field in keys:
                if field in v and key not in entry:
                    entry[key], entry[f"{key}_ts"] = round(v[field][0], 1), v[field][1]
    windy = [s for s in stations.values() if "ws" in s]
    for fmisid, entry in extras.items():
        if "sea" not in entry and "wave" not in entry:
            continue
        near = min(windy, default=None, key=lambda s: distance_m(s["lat"], s["lon"], entry["lat"], entry["lon"]))
        if near and distance_m(near["lat"], near["lon"], entry["lat"], entry["lon"]) <= MERGE_M:
            for key in ("sea", "wave"):
                if key in entry and key not in near:
                    near[key], near[f"{key}_ts"] = entry[key], entry[f"{key}_ts"]
            near["sea_from"] = entry["name"]
            near.setdefault("sea_id", fmisid)
            if entry.get("buoy"):
                near.setdefault("sea_buoy", True)
        elif fmisid not in stations:
            entry["ts"] = max(entry.get("sea_ts", 0), entry.get("wave_ts", 0))
            stations[fmisid] = entry
    return stations


class Stations:
    def __init__(self, session: aiohttp.ClientSession | None, fetch: Fetch | None = None):
        self.session = session
        self.fetch = fetch or self._get
        self.stations: dict[int, dict[str, Any]] = {}
        self.fetched = 0.0
        self.error: str | None = None
        self._recent: dict[int, tuple[array, array, array]] = {}  # the latest hour, 10-minute steps
        self._history: dict[int, tuple[array, array, array]] = {}  # 24 h, hourly
        self.history_fetched = 0.0
        self._sea: list[tuple | None] = [None, None]  # the latest answers of the buoys and of the mareographs
        self._sea_failed = False
        # The buoys' and sea stations' past day, by query: {fmisid: {time: [time, wave, sea]}}
        self._sea_history: dict[str, dict[int, dict[int, list[Any]]]] = {}
        self.sea_history_fetched = 0.0
        self._temps: dict[tuple[int, int], tuple[float, list[float | None]]] = {}  # (fmisid, since) -> (at, hourly °C)
        self._series: dict[tuple[str, int, int], tuple[float, dict[int, dict[str, float]]]] = {}
        self._lock = asyncio.Lock()
        self._history_lock = asyncio.Lock()

    async def _get(self, params: dict[str, Any]) -> str:
        async with self.session.get(WFS, params=params, headers={"User-Agent": USER_AGENT},
                                    timeout=aiohttp.ClientTimeout(total=TIMEOUT)) as resp:
            resp.raise_for_status()
            chunks, size = [], 0
            async for chunk in resp.content.iter_chunked(65536):
                size += len(chunk)
                if size > MAX_BYTES:
                    raise ValueError("answer too big")
                chunks.append(chunk)
        return b"".join(chunks).decode("utf-8", "replace")

    @staticmethod
    def _params(query: str, parameters: str, since: float, timestep: int) -> dict[str, Any]:
        return {"service": "WFS", "version": "2.0.0", "request": "getFeature", "storedquery_id": query,
                "bbox": BBOX, "parameters": parameters, "timestep": timestep,
                "starttime": time.strftime("%Y-%m-%dT%H:%M:00Z", time.gmtime(since))}

    async def latest(self) -> list[dict[str, Any]]:
        """All stations' latest values, refreshed first when older than 10 minutes."""
        async with self._lock:
            if time.time() - self.fetched >= MAX_AGE:
                await self._refresh()
        return list(self.stations.values())

    async def _refresh(self) -> None:
        now = time.time()
        results = await asyncio.gather(
            self.fetch(self._params(WEATHER_QUERY, WEATHER_PARAMS, now - LATEST_WINDOW, 10)),
            self.fetch(self._params(WAVE_QUERY, WAVE_PARAMS, now - SEA_WINDOW, 60)),
            self.fetch(self._params(SEA_QUERY, SEA_PARAMS, now - SEA_WINDOW, 60)),
            return_exceptions=True)
        parsed = []
        for result, expected in zip(results, (WEATHER_PARAMS, WAVE_PARAMS, SEA_PARAMS)):
            if isinstance(result, BaseException):
                if not isinstance(result, (aiohttp.ClientError, asyncio.TimeoutError, ValueError)):
                    raise result
                parsed.append(result)
                continue
            try:
                parsed.append(parse_multipoint(result, expected))
            except (ET.ParseError, ValueError) as err:
                parsed.append(err)
        del results
        weather = parsed[0]
        if not isinstance(weather, BaseException) and not weather[1]:
            weather = ValueError("no readings in the answer")
        if isinstance(weather, BaseException):
            if self.error is None:
                _LOGGER.warning("Could not read the weather stations from FMI: %s", weather)
            self.error = str(weather) or type(weather).__name__
            self.fetched = now - MAX_AGE + RETRY
            return
        if self.error:
            _LOGGER.info("Weather stations from FMI are back")
        self.error = None
        failed = next((p for p in parsed[1:] if isinstance(p, BaseException)), None)
        if failed is not None and not self._sea_failed:
            _LOGGER.warning("Could not read the waves or sea temperatures from FMI: %s", reason(failed))
        self._sea_failed = failed is not None
        for i, answer in enumerate(parsed[1:]):
            if not isinstance(answer, BaseException):
                self._sea[i] = answer
            elif self._sea[i]:  # the last answer stands, for as long as its readings would have
                s_sites, s_series, s_fields = self._sea[i]
                self._sea[i] = s_sites, {k: [r for r in rows if r[0] >= now - SEA_WINDOW] for k, rows in s_series.items()}, s_fields
        self.stations = build_stations(weather, *self._sea)
        sites, series, fields = weather
        self._recent = {k: _wind_arrays(fields, rows) for k, rows in series.items() if k in self.stations}
        self.fetched = now if failed is None else now - MAX_AGE + RETRY

    async def history(self, fmisid: int) -> list[list[Any]] | None:
        """[[time, wind, gust], ...] over the past 24 hours (hourly, then the latest
        10-minute values), or None for an unknown station. A wave buoy or sea station
        without wind has [[time, wave height, sea temperature], ...] instead (hourly)."""
        if fmisid not in self.stations:
            return None
        st = self.stations[fmisid]
        if "ws" not in st and ("wave" in st or "sea" in st):
            return await self._sea_points(fmisid)
        async with self._history_lock:
            now = time.time()
            if now - self.history_fetched >= HISTORY_MAX_AGE:
                try:
                    text = await self.fetch(self._params(WEATHER_QUERY, HISTORY_PARAMS, now - HISTORY_WINDOW, 60))
                    sites, series, fields = await asyncio.to_thread(parse_multipoint, text, HISTORY_PARAMS)
                    del text
                    self._history = {k: _wind_arrays(fields, rows) for k, rows in series.items()
                                     if k in self.stations}
                    self.history_fetched = now
                except (aiohttp.ClientError, asyncio.TimeoutError, ValueError, ET.ParseError) as err:
                    _LOGGER.debug("Could not read the station history from FMI: %s", err)
                    self.history_fetched = now - HISTORY_MAX_AGE + RETRY
        hourly = self._history.get(fmisid, (array("i"), array("h"), array("h")))
        recent = self._recent.get(fmisid, (array("i"), array("h"), array("h")))
        start = recent[0][0] if len(recent[0]) else math.inf  # the 10-minute values cover from here
        cutoff = time.time() - HISTORY_WINDOW - 3600
        rows = [r for r in zip(*hourly) if cutoff <= r[0] < start] + list(zip(*recent))
        return [[ts, None if ws == MISSING else ws / 10, None if wg == MISSING else wg / 10] for ts, ws, wg in rows]

    async def _sea_points(self, fmisid: int) -> list[list[Any]]:
        """A buoy's or sea station's past 24 hours, hourly: [[time, wave m, sea °C], ...].
        The buoys and mareographs are asked for together, once an hour."""
        async with self._history_lock:
            now = time.time()
            if now - self.sea_history_fetched >= HISTORY_MAX_AGE:
                since = now - HISTORY_WINDOW
                wanted = {k for k, st in self.stations.items() if "ws" not in st}
                failed = False
                for query, params, keys in ((WAVE_QUERY, WAVE_PARAMS, (("wavehs", 1), ("twater", 2))),
                                            (SEA_QUERY, SEA_PARAMS, (("tw_pt1h_avg", 2),))):
                    try:
                        text = await self.fetch(self._params(query, params, since, 60))
                        _, series, fields = await asyncio.to_thread(parse_multipoint, text, params)
                        del text
                    except (aiohttp.ClientError, asyncio.TimeoutError, ValueError, ET.ParseError) as err:
                        _LOGGER.debug("Could not read the sea station history from FMI: %s", err)
                        failed = True  # what it had before stays
                        continue
                    got = self._sea_history[query] = {}
                    for k, rows in series.items():
                        if k not in wanted:
                            continue
                        by_time = got.setdefault(k, {})
                        for ts, values in rows:
                            for field, at in keys:
                                if field in fields and (v := values[fields.index(field)]) is not None:
                                    by_time.setdefault(ts, [ts, None, None])[at] = round(v, 1)
                self.sea_history_fetched = now - HISTORY_MAX_AGE + RETRY if failed else now
        cutoff = time.time() - HISTORY_WINDOW - 3600
        out: dict[int, list[Any]] = {}
        for query in (WAVE_QUERY, SEA_QUERY):
            for ts, wave, sea in self._sea_history.get(query, {}).get(fmisid, {}).values():
                if ts >= cutoff:
                    row = out.setdefault(ts, [ts, None, None])
                    row[1:] = [wave if row[1] is None else row[1], sea if row[2] is None else row[2]]
        return [out[ts] for ts in sorted(out)]

    async def temp_hours(self, fmisid: int, since: float) -> list[float | None] | None:
        """One station's hourly temperature from `since` (a whole UTC hour) to now: a value
        per hour (None where missing), or None when FMI can't be read. For the snow and
        climate stations' card, which draws the week as an hourly line (ben, Dec 2026).
        Kept TEMP_MAX_AGE per station (a few dozen stations at most, 8 days each)."""
        key = (fmisid, int(since))
        got = self._temps.get(key)
        now = time.time()
        if got and now - got[0] < TEMP_MAX_AGE:
            return got[1]
        hours = int((now - since) // 3600) + 1
        out: list[float | None] = [None] * hours
        # FMI answers at most TEMP_SPAN (a week) per request: the 8 days in two asks.
        start = since
        while start < now:
            end = min(now, start + TEMP_SPAN)
            params = {"service": "WFS", "version": "2.0.0", "request": "getFeature", "storedquery_id": WEATHER_QUERY,
                      "fmisid": fmisid, "parameters": "temperature", "timestep": 60,
                      "starttime": time.strftime("%Y-%m-%dT%H:%M:00Z", time.gmtime(start)),
                      "endtime": time.strftime("%Y-%m-%dT%H:%M:00Z", time.gmtime(end))}
            try:
                text = await self.fetch(params)
                _, series, fields = await asyncio.to_thread(parse_multipoint, text, "temperature")
            except (aiohttp.ClientError, asyncio.TimeoutError, ValueError, ET.ParseError) as err:
                _LOGGER.info("Could not read station %s's hourly temperature from FMI: %s", fmisid, err)
                return got[1] if got else None
            rows = series.get(fmisid) or next(iter(series.values()), [])
            i = fields.index("temperature") if "temperature" in fields else 0
            for ts, values in rows:
                k = int((ts - since) // 3600)
                if 0 <= k < hours and values[i] is not None and ts % 3600 == 0:
                    out[k] = round(values[i], 1)
            start = end + 3600
        while out and out[-1] is None:
            out.pop()
        if len(self._temps) >= TEMP_KEEP:
            self._temps.pop(min(self._temps, key=lambda k: self._temps[k][0]))
        self._temps[key] = (now, out)
        return out

    async def _hours(self, query: str, params: str, fmisid: int, since: int, now: float) -> dict[int, dict[str, float]] | None:
        """One station's hourly values from FMI, from `since` to now: {hour: {field: value}},
        asked in weeks (FMI's longest request); None when FMI can't be read. Kept a while."""
        key = (query, fmisid, since)
        got = self._series.get(key)
        if got and now - got[0] < SERIES_MAX_AGE:
            return got[1]
        out: dict[int, dict[str, float]] = {}
        start = since
        while start < now:
            end = min(now, start + TEMP_SPAN)
            ask = {"service": "WFS", "version": "2.0.0", "request": "getFeature", "storedquery_id": query,
                   "fmisid": fmisid, "parameters": params, "timestep": 60,
                   "starttime": time.strftime("%Y-%m-%dT%H:%M:00Z", time.gmtime(start)),
                   "endtime": time.strftime("%Y-%m-%dT%H:%M:00Z", time.gmtime(end))}
            try:
                text = await self.fetch(ask)
                _, series, fields = await asyncio.to_thread(parse_multipoint, text, params)
                del text
            except (aiohttp.ClientError, asyncio.TimeoutError, ValueError, ET.ParseError) as err:
                _LOGGER.info("Could not read station %s's hours from FMI: %s", fmisid, err)
                return got[1] if got else None
            rows = series.get(fmisid) or (next(iter(series.values()), []) if len(series) == 1 else [])
            for ts, values in rows:
                if ts % 3600 or not since <= ts <= now:
                    continue
                for field, v in zip(fields, values):
                    if v is not None:
                        out.setdefault(int(ts), {})[field] = round(v, 1)
            start = end + 3600
        if len(self._series) >= SERIES_KEEP:
            self._series.pop(min(self._series, key=lambda k: self._series[k][0]))
        self._series[key] = (now, out)
        return out

    def _nearest(self, st: dict[str, Any], want: str, count: int = 3) -> list[dict[str, Any]]:
        """The stations nearest to st that measure `want` ("ws" or "wave"), within NEAR_KM."""
        rows = []
        for other in self.stations.values():
            if other is st or want not in other:
                continue
            km = distance_m(st["lat"], st["lon"], other["lat"], other["lon"]) / 1000
            if km <= NEAR_KM:
                rows.append({"id": other["id"], "name": other["name"], "km": round(km, 1)})
        return sorted(rows, key=lambda r: r["km"])[:count]

    async def observed(self, lat: float, lon: float, hours: int = OBS_HOURS) -> dict[str, Any] | None:
        """The forecast view's past: the nearest station's wind and air temperature over the
        last `hours`, hour by hour (None where missing), when one is within OBS_NEAR_KM."""
        await self.latest()
        best = None
        for st in self.stations.values():
            if "ws" not in st and "t" not in st:
                continue
            km = distance_m(lat, lon, st["lat"], st["lon"]) / 1000
            if km <= OBS_NEAR_KM and (best is None or km < best[0]):
                best = (km, st)
        if best is None:
            return None
        km, st = best
        now = time.time()
        t0 = int(now // 3600 * 3600) - (hours - 1) * 3600
        got = await self._hours(WEATHER_QUERY, WEATHER_PARAMS, st["id"], t0, now)
        if not got:
            return None
        names = (("ws", "windspeedms"), ("wg", "windgust"), ("wd", "winddirection"), ("t", "temperature"))
        arrays: dict[str, list[float | None]] = {k: [None] * hours for k, _ in names}
        for ts, vals in got.items():
            k = (ts - t0) // 3600
            if 0 <= k < hours:
                for key, field in names:
                    if field in vals:
                        arrays[key][k] = vals[field]
        return {"id": st["id"], "name": st["name"], "km": round(km, 1), "lat": st["lat"], "lon": st["lon"],
                "t0": t0, "n": hours, **arrays}

    async def series(self, fmisid: int, hours: int = 168, wind_id: int | None = None) -> dict[str, Any] | None:
        """The sea and wind view: a station's waves, sea temperature and wind, hour by hour
        over the past `hours` (a day, a week or 30 days), from FMI's open data, which keeps
        them for years (nothing is stored here). A buoy or sea station without wind gets the
        wind of the nearest wind station (or wind_id, one of the three nearest) beside its
        waves, and a wind station without waves the nearest buoy's (ben, Dec 2026). Arrays
        are one value per hour from t0 (None where missing)."""
        st = self.stations.get(fmisid)
        if st is None:
            return None
        hours = min(SERIES_HOURS, key=lambda h: abs(h - hours))
        now = time.time()
        end = int(now // 3600 * 3600)
        t0 = end - (hours - 1) * 3600
        out: dict[str, Any] = {"id": fmisid, "name": st["name"], "lat": st["lat"], "lon": st["lon"],
                               "t0": t0, "n": hours, "spans": list(SERIES_HOURS)}
        arrays = {k: [None] * hours for k in ("wave", "sea", "ws", "wg", "wd")}

        def put(got: dict[int, dict[str, float]] | None, pairs: tuple[tuple[str, str], ...]) -> bool:
            if not got:
                return False
            any_value = False
            for ts, vals in got.items():
                k = (ts - t0) // 3600
                if 0 <= k < hours:
                    for name, field in pairs:
                        if field in vals and arrays[name][k] is None:
                            arrays[name][k] = vals[field]
                            any_value = True
            return any_value

        def sea_source(s: dict[str, Any]) -> tuple[int, bool] | None:
            if "ws" in s:  # a weather station: a buoy or mareograph merged into it, if any
                return (s["sea_id"], bool(s.get("sea_buoy"))) if s.get("sea_id") else None
            return (s["id"], bool(s.get("buoy"))) if ("wave" in s or "sea" in s) else None

        async def sea_of(s: dict[str, Any], waves_only: bool = False) -> bool:
            src = sea_source(s)
            if not src:
                return False
            sid, buoy = src
            if buoy:
                got = await self._hours(WAVE_QUERY, WAVE_PARAMS, sid, t0, now)
                return put(got, (("wave", "wavehs"),) if waves_only else (("wave", "wavehs"), ("sea", "twater")))
            if waves_only:
                return False
            got = await self._hours(SEA_QUERY, SEA_PARAMS, sid, t0, now)
            return put(got, (("sea", "tw_pt1h_avg"),))

        wind_pairs = (("ws", "windspeedms"), ("wg", "windgust"), ("wd", "winddirection"))
        ok = True
        if "ws" in st:
            ok = put(await self._hours(WEATHER_QUERY, HISTORY_PARAMS + ",winddirection", fmisid, t0, now), wind_pairs)
            await sea_of(st)
            if "wave" not in st:  # waves from the nearest buoy
                near = self._nearest(st, "wave", 1)
                if near and await sea_of(self.stations[near[0]["id"]], waves_only=True):
                    out["waves"] = near[0]
        else:
            ok = await sea_of(st)
            winds = self._nearest(st, "ws")
            out["winds"] = winds
            pick = next((w for w in winds if w["id"] == wind_id), winds[0] if winds else None)
            if pick and put(await self._hours(WEATHER_QUERY, HISTORY_PARAMS + ",winddirection", pick["id"], t0, now), wind_pairs):
                out["wind"] = pick
        out.update(arrays)
        out["ok"] = ok
        return out

    def memory_bytes(self) -> int:
        """Roughly what the history arrays take, for the tests."""
        return sum(sum(a.itemsize * len(a) for a in arrs) for arrs in (*self._history.values(), *self._recent.values()))
