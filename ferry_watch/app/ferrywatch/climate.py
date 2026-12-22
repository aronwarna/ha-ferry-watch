"""Climate history: temperature, rain, frost, heat, the growing season, wind and sunshine
at the weather stations of Finland and Sweden, as far back as each station's open records
go, and a map of how warm or wet any month or year was against the usual.

Sources (all open, no key):
- FMI (Finnish Meteorological Institute, CC BY 4.0): the daily mean, lowest and highest
  temperature and the day's rain of every station, from one WFS request per few months
  for all of Finland at once (fmi::observations::weather::daily::multipointcoverage over
  two boxes, as the snow history does), back to 1959. Then the monthly means and sums of
  the stations that reach further back (fmi::observations::weather::monthly::simple, one
  station at a time, back to the 1800s where FMI has them).
- SMHI (CC BY 4.0): daily mean (parameter 2), lowest (19) and highest (20) temperature
  and the day's rain (5), and the monthly mean temperature (22) and rain (23), which for
  a few stations (Stockholm, Uppsala, Lund) reach back to the 1700s. One station per
  patch of the map, joined with closed stations within 5 km, as in the snow history.
- ERA5 (Copernicus / ECMWF reanalysis, through Open-Meteo's archive, CC BY 4.0): the day's
  strongest wind, strongest gust and sunshine hours since 1940 at a station's place, as
  the stations' own wind records in open data are short. Fetched when someone opens that
  station (it's one larger request), then refreshed monthly.

Every record is small numbers in small files (16-bit tenths of a degree or millimetre, a
value a day), kept in /data/climate and in the Home Assistant backups: about 3 kB per
station-year for the daily values, 50-80 MB for every station of both countries. Only the
station on screen is read into memory.
"""

from __future__ import annotations

import asyncio
import calendar
import json
import logging
import math
import os
import struct
import time
from array import array
from collections import OrderedDict
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Awaitable, Callable, Iterable

import aiohttp

from . import diskfiles
from .snow import _http, _km, each_station
from .stations import parse_multipoint

_LOGGER = logging.getLogger(__name__)

EPOCH = date(1700, 1, 1)  # day 0 / month 0 of the files
MISSING = -32768
DAILY = ("t", "tn", "tx", "r")  # mean, lowest, highest temperature (0.1 °C), rain (0.1 mm)
MONTHLY = ("mt", "mr")  # monthly mean temperature (0.1 °C) and rain (0.1 mm) from the sources
ERA = ("w", "g", "s")  # ERA5: strongest wind, gust (0.1 m/s), sunshine (0.1 h)
FMI_WFS = "https://opendata.fmi.fi/wfs"
FMI_DAILY = "fmi::observations::weather::daily::multipointcoverage"
FMI_MONTHLY = "fmi::observations::weather::monthly::simple"
FMI_PARAMS = {"tday": "t", "tmin": "tn", "tmax": "tx", "rrday": "r"}
# Asked in the same request and handed to the snow history (snow.py), so FMI's daily
# numbers are fetched once for both.
FMI_SNOW = "snow"
FMI_MPARAMS = {"tmon": "mt", "rrmon": "mr"}
FMI_BANDS = {"south": "19.0,59.3,31.6,66.0", "north": "19.0,66.0,31.6,70.1"}
FMI_FROM = date(1959, 1, 1)
FMI_WINDOW = 46  # days per request: five values a day for ~400 stations, parsed in ~10 MB
FMI_MIN_WINDOW = 10
FMI_OLD_FROM = date(1829, 1, 1)  # the earliest month asked of FMI's monthly records
FMI_OLD_YEARS = 5  # years per monthly request (FMI answered 7 years, refused 10)
SMHI = "https://opendata-download-metobs.smhi.se/api/version/1.0/parameter"
SMHI_DAILY = {2: "t", 19: "tn", 20: "tx", 5: "r"}
SMHI_MONTHLY = {22: "mt", 23: "mr"}
SMHI_BOX = (55.0, 10.5, 69.1, 24.5)
SMHI_CELL = (0.6, 1.2)
SMHI_DONOR_KM = 5.0
SMHI_MIN_YEARS = 20
SMHI_ALWAYS_YEARS = 120  # stations whose records are older than this are always followed
ERA5 = "https://archive-api.open-meteo.com/v1/archive"
ERA_FROM = date(1940, 1, 1)
ERA_LAG = 6  # days ERA5 runs behind
ERA_EVERY = 30 * 86400
BACKFILL_EVERY = 20
RECENT_EVERY = 6 * 3600
RECENT_DAYS = 40
CATALOGUE_EVERY = 30 * 86400
RETRY = 600
RETRY_MAX = 6 * 3600
KEPT = 24  # series kept in memory (a station is up to 9)
NORMAL = (1991, 2020)  # today's climate normal (WMO)
OLD_NORMAL = (1961, 1990)  # the one before, for "then and now"
NORMAL_MIN = 20  # years in a normal period needed to use it
NEAR_KM = 15  # how far a card looks for a thermometer when the snow post has none
MAP_MONTHS = 13  # months on the map's time bar
MONTHS_TTL = 6 * 3600  # s a station's month table is reused while its files keep changing
HOT = 250  # 0.1 °C: a "hot day" (hellepäivä) reaches 25 °C
TROPICAL = 200  # a "tropical night" stays at or above 20 °C
WET = 10  # 0.1 mm: a wet day has at least 1 mm
HEAVY = 100  # heavy rain: 10 mm or more
GUST_GALE = 200  # 0.1 m/s: gale-force gusts, 20 m/s
WINDY = 108  # a strong breeze (Beaufort 6) at least
ATTRIBUTION = ("Climate: Finnish Meteorological Institute, SMHI (CC BY 4.0); wind and sunshine "
               "ERA5 (Copernicus/ECMWF) via Open-Meteo (CC BY 4.0)")

Fetch = Callable[..., Awaitable[str]]


# --- days and months --------------------------------------------------------------------

def day_index(d: date) -> int:
    return (d - EPOCH).days


def day_of(i: int) -> date:
    return EPOCH + timedelta(days=i)


def month_index(y: int, m: int) -> int:
    return (y - EPOCH.year) * 12 + m - 1


def month_of(i: int) -> tuple[int, int]:
    return EPOCH.year + i // 12, i % 12 + 1


def doy_of(d: date) -> int:
    """Day of the year 0..364, 29 February counted as 28 February (so a day is the same
    date in every year)."""
    if d.month == 2 and d.day == 29:
        d = d - timedelta(days=1)
    return (date(2001, d.month, d.day) - date(2001, 1, 1)).days


def year_days(y: int) -> list[int]:
    """The day indexes of year y by day of the year (365, 29 Feb left out)."""
    start = day_index(date(y, 1, 1))
    out = list(range(start, start + 59))  # Jan, Feb 1-28
    leap = calendar.isleap(y)
    out += list(range(start + 59 + leap, start + 365 + leap))
    return out


# --- one series -------------------------------------------------------------------------

class Series:
    """Values from index `base` on, MISSING where nothing was measured."""

    __slots__ = ("base", "arr")

    def __init__(self, base: int = 0, arr: array | None = None):
        self.base = base
        self.arr = arr if arr is not None else array("h")

    def __len__(self) -> int:
        return len(self.arr)

    @property
    def end(self) -> int:
        return self.base + len(self.arr)

    def get(self, i: int) -> int:
        j = i - self.base
        return self.arr[j] if 0 <= j < len(self.arr) else MISSING

    def take(self, idx: Iterable[int]) -> list[int]:
        b, a, n = self.base, self.arr, len(self.arr)
        return [a[i - b] if 0 <= i - b < n else MISSING for i in idx]

    def span(self, i0: int, i1: int) -> list[int]:
        return self.take(range(i0, i1))

    def first(self) -> int | None:
        for j, v in enumerate(self.arr):
            if v != MISSING:
                return self.base + j
        return None

    def last(self) -> int | None:
        for j in range(len(self.arr) - 1, -1, -1):
            if self.arr[j] != MISSING:
                return self.base + j
        return None

    def merge(self, values: dict[int, int], fill_only: bool = False) -> int:
        """Writes values in, growing either end as needed; returns how many changed."""
        values = {i: v for i, v in values.items() if i >= 0 and v != MISSING}
        if not values:
            return 0
        lo, hi = min(values), max(values) + 1
        if not self.arr:
            self.base = lo
            self.arr = array("h", [MISSING] * (hi - lo))
        if lo < self.base:
            self.arr = array("h", [MISSING] * (self.base - lo)) + self.arr
            self.base = lo
        if hi > self.end:
            self.arr.extend([MISSING] * (hi - self.end))
        changed = 0
        for i, v in values.items():
            v = max(-32000, min(32000, v))
            j = i - self.base
            if fill_only and self.arr[j] != MISSING:
                continue
            if self.arr[j] != v:
                self.arr[j] = v
                changed += 1
        return changed

    def to_bytes(self) -> bytes:
        return struct.pack("<i", self.base) + self.arr.tobytes()

    @classmethod
    def from_bytes(cls, raw: bytes) -> "Series":
        if len(raw) < 4:
            return cls()
        base = struct.unpack("<i", raw[:4])[0]
        arr = array("h")
        body = raw[4:]
        arr.frombytes(body[: len(body) // 2 * 2])
        return cls(base, arr)


# --- numbers worked out of one station's series ------------------------------------------

def _mean(vals: list[float]) -> float | None:
    return sum(vals) / len(vals) if vals else None


def _pct(sorted_vals: list[float], q: float) -> float | None:
    if not sorted_vals:
        return None
    k = (len(sorted_vals) - 1) * q
    lo = math.floor(k)
    hi = min(lo + 1, len(sorted_vals) - 1)
    return sorted_vals[lo] + (sorted_vals[hi] - sorted_vals[lo]) * (k - lo)


def trend(points: list[tuple[int, float]], digits: int = 2, need: int = 15) -> float | None:
    """Least-squares slope per decade."""
    if len(points) < need:
        return None
    n = len(points)
    mx = sum(p[0] for p in points) / n
    my = sum(p[1] for p in points) / n
    sxx = sum((p[0] - mx) ** 2 for p in points)
    if not sxx:
        return None
    return round(10 * sum((p[0] - mx) * (p[1] - my) for p in points) / sxx, digits)


def monthly(day: dict[str, Series], mon: dict[str, Series], last_day: int | None = None) -> dict[str, dict[int, float]]:
    """Each month's mean temperature and rain (°C, mm): from the daily values where nearly
    every day was measured, else from the source's own monthly numbers. The month in
    progress (holding last_day) is left out."""
    out: dict[str, dict[int, float]] = {"t": {}, "r": {}}
    for var, mvar, need_gap in (("t", "mt", 3), ("r", "mr", 1)):
        s = day.get(var)
        if s is not None and len(s):
            first, last = s.first(), s.last()
            if first is not None:
                y0 = day_of(first).year
                y1 = day_of(last).year
                arr, base = s.arr, s.base
                for y in range(y0, y1 + 1):
                    for m in range(1, 13):
                        i0 = day_index(date(y, m, 1))
                        n = calendar.monthrange(y, m)[1]
                        if last_day is not None and i0 + n > last_day + 1:
                            continue
                        j0 = max(0, i0 - base)
                        vals = [v for v in arr[j0: max(0, i0 + n - base)] if v != MISSING]
                        if len(vals) >= n - need_gap:
                            k = month_index(y, m)
                            if var == "t":
                                out["t"][k] = sum(vals) / len(vals) / 10
                            else:
                                out["r"][k] = sum(vals) / 10 * n / len(vals)
        ms = mon.get(mvar)
        if ms is not None and len(ms):
            for j, v in enumerate(ms.arr):
                k = ms.base + j
                if v != MISSING and k not in out[var]:
                    if last_day is not None and k >= month_index(day_of(last_day).year, day_of(last_day).month):
                        continue
                    out[var][k] = v / 10
    return out


def day_normal(norm: list[float | None], d: date, per_day: bool = False) -> float | None:
    """The usual on a day from the 12 monthly normals, eased from the middle of one month to
    the middle of the next (per_day: a month's total spread over its days, for rain)."""
    def at(y: int, m: int) -> float | None:
        v = norm[m - 1]
        return None if v is None else v / calendar.monthrange(y, m)[1] if per_day else v
    n = calendar.monthrange(d.year, d.month)[1]
    pos = (d.day - 0.5) / n - 0.5  # -0.5 .. 0.5 around the middle of the month
    if pos >= 0:
        y2, m2 = (d.year, d.month + 1) if d.month < 12 else (d.year + 1, 1)
    else:
        y2, m2 = (d.year, d.month - 1) if d.month > 1 else (d.year - 1, 12)
    a, b = at(d.year, d.month), at(y2, m2)
    if a is None or b is None:
        return a if b is None else None
    return a + (b - a) * abs(pos)


def growing_season(t: list[int]) -> int | None:
    """Days of the thermal growing season (ETCCDI GSL with 5 °C): from the first six days
    in a row above 5 °C to the first six days in a row below it after 1 July."""
    run, start = 0, None
    for d in range(0, 181):
        v = t[d]
        run = run + 1 if v != MISSING and v > 50 else 0
        if run == 6:
            start = d - 5
            break
    if start is None:
        return 0
    run, end = 0, None
    for d in range(181, 365):
        v = t[d]
        run = run + 1 if v != MISSING and v < 50 else 0
        if run == 6:
            end = d - 5
            break
    return (end if end is not None else 365) - start


def year_stats(y: int, day: dict[str, Series], era: dict[str, Series] | None, months: dict[str, dict[int, float]],
               upto: int | None = None) -> dict[str, Any]:
    """One calendar year's numbers. upto: the day of the year reached when the year isn't
    over; counts are then "so far", and only complete years are compared."""
    idx = year_days(y)
    if upto is not None:
        idx = idx[: upto + 1]
    out: dict[str, Any] = {"y": y}
    full = upto is None
    mt = [months["t"].get(month_index(y, m)) for m in range(1, 13)]
    mr = [months["r"].get(month_index(y, m)) for m in range(1, 13)]
    if full and all(v is not None for v in mt):
        w = [calendar.monthrange(y, m)[1] for m in range(1, 13)]
        out["t"] = round(sum(a * b for a, b in zip(mt, w)) / sum(w), 2)
    if full and all(v is not None for v in mr):
        out["r"] = round(sum(mr))
    for name, m0, m1, yy in (("djf", 12, 2, y - 1), ("jja", 6, 8, y)):
        # Winter = December of the year before to February.
        ks = [month_index(yy, 12)] + [month_index(y, m) for m in (1, 2)] if name == "djf" else [month_index(y, m) for m in (6, 7, 8)]
        vals = [months["t"].get(k) for k in ks]
        if all(v is not None for v in vals) and (full or upto >= (58 if name == "djf" else 242)):
            out[name] = round(sum(vals) / 3, 2)
    tt, tn, tx, rr = (day[v].take(idx) if v in day else [MISSING] * len(idx) for v in DAILY)
    need = 0.92 * len(idx)
    have_n = [v for v in tn if v != MISSING]
    have_x = [v for v in tx if v != MISSING]
    have_t = [v for v in tt if v != MISSING]
    have_r = [v for v in rr if v != MISSING]
    if len(have_n) >= need:
        out["frost"] = sum(1 for v in have_n if v < 0)
        out["trop"] = sum(1 for v in have_n if v >= TROPICAL)
        if full:
            out["tn"] = min(have_n) / 10
            out["tn_d"] = tn.index(min(have_n))
            spring = [d for d in range(0, 181) if tn[d] != MISSING and tn[d] < 0]
            autumn = [d for d in range(181, 365) if tn[d] != MISSING and tn[d] < 0]
            out["frostfree"] = (autumn[0] if autumn else 365) - (spring[-1] if spring else -1) - 1
            if spring:
                out["last_frost"] = spring[-1]
            if autumn:
                out["first_frost"] = autumn[0]
    if len(have_x) >= need:
        out["hot"] = sum(1 for v in have_x if v >= HOT)
        out["icy"] = sum(1 for v in have_x if v < 0)
        if full:
            out["tx"] = max(have_x) / 10
            out["tx_d"] = tx.index(max(have_x))
    if len(have_t) >= need:
        out["cold"] = sum(1 for v in have_t if v < 0)
        if full:
            out["grow"] = growing_season(tt)
    if len(have_r) >= need:
        out["wet"] = sum(1 for v in have_r if v >= WET)
        out["heavy"] = sum(1 for v in have_r if v >= HEAVY)
        if full:
            out["rx"] = max(have_r) / 10
            out["rx_d"] = rr.index(max(have_r))
            if "r" not in out:
                out["r"] = round(sum(have_r) / 10 * len(idx) / len(have_r))
    if era:
        w = [v for v in era["w"].take(idx) if v != MISSING] if "w" in era else []
        g = [v for v in era["g"].take(idx) if v != MISSING] if "g" in era else []
        s = [v for v in era["s"].take(idx) if v != MISSING] if "s" in era else []
        if len(g) >= need:
            out["gale"] = sum(1 for v in g if v >= GUST_GALE)
            if full:
                out["gx"] = max(g) / 10
                out["gx_d"] = era["g"].take(idx).index(max(g))
        if len(w) >= need:
            out["windy"] = sum(1 for v in w if v >= WINDY)
            out["wmean"] = round(sum(w) / len(w) / 10, 1)
        if len(s) >= need:
            out["sun"] = round(sum(s) / 10)
    return out


def _normal_of(rows: list[dict[str, Any]], key: str, period: tuple[int, int]) -> float | None:
    vals = [r[key] for r in rows if period[0] <= r["y"] <= period[1] and r.get(key) is not None]
    return round(sum(vals) / len(vals), 2) if len(vals) >= NORMAL_MIN else None


def day_normals(day: dict[str, Series], years: list[int]) -> dict[str, Any]:
    """The usual weather on each day of the year over the given years: mean of the day's
    mean, lowest and highest (smoothed over ±7 days), the 10th and 90th percentile of the
    day's mean, and the mean rain so far in the year."""
    out: dict[str, Any] = {}
    cols = {v: [day[v].take(year_days(y)) for y in years] if v in day else [] for v in DAILY}
    for v in ("t", "tn", "tx"):
        if not cols[v]:
            continue
        mean, p10, p90 = [], [], []
        for d in range(365):
            vals = sorted(c[(d + k) % 365] for c in cols[v] for k in range(-7, 8) if c[(d + k) % 365] != MISSING)
            if len(vals) < 15 * 10:
                mean.append(None)
                p10.append(None)
                p90.append(None)
                continue
            mean.append(round(sum(vals) / len(vals) / 10, 1))
            p10.append(round(_pct(vals, 0.1) / 10, 1))
            p90.append(round(_pct(vals, 0.9) / 10, 1))
        out[v] = mean
        if v == "t":
            out["t10"], out["t90"] = p10, p90
    if cols["r"]:
        sums = []
        for c in cols["r"]:
            if sum(1 for v in c if v != MISSING) < 0.95 * 365:
                continue
            acc, run = 0.0, []
            for v in c:
                acc += 0 if v == MISSING else v / 10
                run.append(acc)
            sums.append(run)
        if len(sums) >= 10:
            out["rcum"] = [round(sum(s[d] for s in sums) / len(sums)) for d in range(365)]
    return out


def day_records(day: dict[str, Series], y0: int, y1: int) -> dict[str, list]:
    """For each day of the year, the highest ever highest and the lowest ever lowest with
    their years (only complete years before y1)."""
    hi = [None] * 365
    hi_y = [None] * 365
    lo = [None] * 365
    lo_y = [None] * 365
    for y in range(y0, y1):
        idx = year_days(y)
        if "tx" in day:
            for d, v in enumerate(day["tx"].take(idx)):
                if v != MISSING and (hi[d] is None or v > hi[d]):
                    hi[d], hi_y[d] = v, y
        if "tn" in day:
            for d, v in enumerate(day["tn"].take(idx)):
                if v != MISSING and (lo[d] is None or v < lo[d]):
                    lo[d], lo_y[d] = v, y
    return {"hi": [None if v is None else v / 10 for v in hi], "hi_y": hi_y,
            "lo": [None if v is None else v / 10 for v in lo], "lo_y": lo_y}


def report(meta: dict[str, Any], day: dict[str, Series], mon: dict[str, Series], era: dict[str, Series] | None,
           today: date) -> dict[str, Any]:
    """Everything the climate view shows for one station."""
    last_t = max([s.last() for s in day.values() if len(s) and s.last() is not None] or [-1])
    last = last_t if last_t >= 0 else None
    months = monthly(day, mon, last)
    all_months = sorted(set(months["t"]) | set(months["r"]))
    firsts = [s.first() for s in day.values() if len(s) and s.first() is not None]
    y_first = min([day_of(i).year for i in firsts] + [month_of(all_months[0])[0]] if all_months else
                  [day_of(i).year for i in firsts] or [today.year])
    y_now = today.year
    rows: list[dict[str, Any]] = []
    for y in range(y_first, y_now):
        r = year_stats(y, day, era, months)
        if len(r) > 1:
            rows.append(r)
    upto = doy_of(today)
    cur = year_stats(y_now, day, era, months, upto)
    ny = [y for y in range(NORMAL[0], NORMAL[1] + 1)]
    normal = {k: _normal_of(rows, k, NORMAL) for k in ("t", "r", "frost", "hot", "trop", "cold", "icy", "grow",
                                                        "wet", "heavy", "gale", "windy", "sun", "tx", "tn", "rx",
                                                        "djf", "jja", "frostfree", "gx", "wmean")}
    old = {k: _normal_of(rows, k, OLD_NORMAL) for k in ("t", "r", "frost", "hot", "grow", "djf", "jja")}
    # Month normals (1991-2020; else every year there is) and the month grid.
    mnorm: dict[str, list[float | None]] = {"t": [], "r": []}
    for var in ("t", "r"):
        for m in range(1, 13):
            vals = [months[var][month_index(y, m)] for y in ny if month_index(y, m) in months[var]]
            if len(vals) < NORMAL_MIN:
                vals = [v for k, v in months[var].items() if k % 12 == m - 1]
            mnorm[var].append(round(sum(vals) / len(vals), 2) if len(vals) >= 5 else None)
    grid = []
    if all_months:
        y_m0 = month_of(all_months[0])[0]
        for y in range(y_m0, y_now + 1):
            tr = [months["t"].get(month_index(y, m)) for m in range(1, 13)]
            rr = [months["r"].get(month_index(y, m)) for m in range(1, 13)]
            if all(v is None for v in tr + rr):
                continue
            grid.append([y, [None if v is None else round(v, 1) for v in tr],
                         [None if v is None else round(v) for v in rr]])
    # This year day by day, against the usual and the records of each date.
    ref = [y for y in ny if y < y_now]
    dn = day_normals(day, ref) if sum(1 for r in rows if NORMAL[0] <= r["y"] <= NORMAL[1] and "frost" in r) >= NORMAL_MIN else {}
    if not dn:
        dn = day_normals(day, [r["y"] for r in rows if "frost" in r][-30:])
    recs = day_records(day, y_first, y_now)
    this = {v: [None if x == MISSING else x / 10 for x in day[v].take(year_days(y_now)[: upto + 1])] if v in day else []
            for v in DAILY}
    # Records.
    records: dict[str, Any] = {}

    def best(key: str, hi: bool, extra: str | None = None) -> None:
        got = [r for r in rows if r.get(key) is not None]
        if got:
            r = max(got, key=lambda x: x[key]) if hi else min(got, key=lambda x: x[key])
            records[f"{key}_{'hi' if hi else 'lo'}"] = {"v": r[key], "y": r["y"], **({"d": r[extra]} if extra and extra in r else {})}

    best("tx", True, "tx_d")
    best("tn", False, "tn_d")
    best("rx", True, "rx_d")
    best("gx", True, "gx_d")
    for k in ("t", "r", "hot", "frost", "grow", "sun", "djf", "jja"):
        best(k, True)
        best(k, False)
    mt = [(k, v) for k, v in months["t"].items()]
    if mt:
        k, v = max(mt, key=lambda kv: kv[1])
        records["month_hi"] = {"v": round(v, 1), "y": month_of(k)[0], "m": month_of(k)[1]}
        k, v = min(mt, key=lambda kv: kv[1])
        records["month_lo"] = {"v": round(v, 1), "y": month_of(k)[0], "m": month_of(k)[1]}
    trends = {}
    for k, digits in (("t", 2), ("r", 0), ("frost", 1), ("hot", 1), ("grow", 1), ("cold", 1), ("wet", 1),
                      ("heavy", 1), ("trop", 1), ("sun", 0), ("gale", 1), ("windy", 1), ("djf", 2), ("jja", 2),
                      ("frostfree", 1), ("tx", 2), ("tn", 2), ("icy", 1), ("rx", 1), ("wmean", 2), ("gx", 2)):
        pts = [(r["y"], r[k]) for r in rows if r.get(k) is not None and r["y"] >= 1961]
        trends[k] = trend(pts, digits)
    pts = [(r["y"], r["t"]) for r in rows if r.get("t") is not None]
    trends["t_all"] = trend(pts, 2, 30)
    recent = [r["t"] for r in rows if r.get("t") is not None and r["y"] >= y_now - 10]
    headline = None
    if old.get("t") is not None and len(recent) >= 7:
        headline = {"recent": round(sum(recent) / len(recent), 2), "then": old["t"],
                    "diff": round(sum(recent) / len(recent) - old["t"], 2), "years": len(recent)}
    # This year so far against the usual.
    so_far: dict[str, Any] = {}
    done_m = [m for m in range(1, 13) if month_index(y_now, m) in months["t"]]
    if done_m and all(mnorm["t"][m - 1] is not None for m in done_m):
        so_far["t_diff"] = round(sum(months["t"][month_index(y_now, m)] - mnorm["t"][m - 1] for m in done_m) / len(done_m), 2)
        so_far["t_months"] = len(done_m)
    if this["t"]:
        vals = [v for v in this["t"] if v is not None]
        if dn.get("t") and len(vals) >= 0.9 * len(this["t"]):
            usual = [dn["t"][d] for d in range(len(this["t"])) if this["t"][d] is not None and dn["t"][d] is not None]
            if usual:
                so_far["t"] = round(sum(vals) / len(vals), 2)
                so_far["t_usual"] = round(sum(usual) / len(usual), 2)
    if this["r"] and dn.get("rcum"):
        have = [v for v in this["r"] if v is not None]
        if len(have) >= 0.9 * len(this["r"]):
            so_far["r"] = round(sum(have))
            so_far["r_usual"] = dn["rcum"][len(this["r"]) - 1]
    latest = None
    if last is not None:
        d = day_of(last)
        latest = {"date": d.isoformat(), "doy": doy_of(d)}
        for v in DAILY:
            x = day[v].get(last) if v in day else MISSING
            latest[v] = None if x == MISSING else x / 10
    return {
        "station": meta, "today": today.isoformat(), "doy": upto, "year": y_now,
        "years": rows, "current": cur, "normal": normal, "old": old, "trend": trends, "headline": headline,
        "mnormal": mnorm, "grid": grid, "days": dn, "drec": recs, "this": this, "records": records,
        "so_far": so_far, "latest": latest, "periods": {"normal": NORMAL, "old": OLD_NORMAL},
        "has": {"daily": bool(firsts), "era": bool(era and any(len(s) for s in era.values()))},
    }


# --- parsing the sources ----------------------------------------------------------------

def parse_fmi_daily(text: str) -> tuple[dict[int, tuple[str, float, float]], dict[int, dict[str, dict[int, int]]]]:
    """An FMI daily answer: ({fmisid: (name, lat, lon)}, {fmisid: {var: {day: tenths}}}).
    Snow depth, when asked for, comes as var "snow": {date ordinal: cm}."""
    sites, series, fields = parse_multipoint(text, "tday")
    cols = {FMI_PARAMS[f]: i for i, f in enumerate(fields) if f in FMI_PARAMS}
    if FMI_SNOW in fields:
        cols["snow"] = fields.index(FMI_SNOW)
    out: dict[int, dict[str, dict[int, int]]] = {}
    for fmisid, rows in series.items():
        per: dict[str, dict[int, int]] = {}
        for ts, values in rows:
            d = datetime.fromtimestamp(ts, timezone.utc).date()
            i = day_index(d)
            for var, c in cols.items():
                v = values[c] if c < len(values) else None
                if v is None or not math.isfinite(v):
                    continue
                if var == "snow":
                    per.setdefault(var, {})[d.toordinal()] = max(0, round(v))  # -1 = no snow
                    continue
                if var == "r" and v < 0:
                    v = 0.0  # FMI writes -1 for "no rain"
                per.setdefault(var, {})[i] = round(v * 10)
        if per:
            out[fmisid] = per
    return {k: v for k, v in sites.items() if k in out}, out


def parse_fmi_simple(text: str) -> dict[str, dict[int, int]]:
    """An FMI ...::simple answer of monthly values: {var: {month index: tenths}}."""
    import xml.etree.ElementTree as ET

    out: dict[str, dict[int, int]] = {}
    root = ET.fromstring(text)
    for el in root.iter():
        if not el.tag.endswith("BsWfsElement"):
            continue
        when = name = val = None
        for c in el:
            tag = c.tag.rsplit("}", 1)[-1]
            if tag == "Time":
                when = (c.text or "").strip()
            elif tag == "ParameterName":
                name = (c.text or "").strip().lower()
            elif tag == "ParameterValue":
                val = (c.text or "").strip()
        var = FMI_MPARAMS.get(name or "")
        if not var or not when or not val:
            continue
        try:
            v = float(val)
            d = datetime.fromisoformat(when.replace("Z", "+00:00"))
        except ValueError:
            continue
        if not math.isfinite(v):
            continue
        if var == "mr" and v < 0:
            v = 0.0
        out.setdefault(var, {})[month_index(d.year, d.month)] = round(v * 10)
    return out


def parse_smhi_csv(text: str, monthly_values: bool = False) -> dict[int, int]:
    """An SMHI CSV of daily or monthly values: {day or month index: tenths}.

    The data rows follow a header row that starts with "Från Datum Tid (UTC)" (values over
    a span, with the representative day or month in the 3rd column and the value in the
    4th) or "Datum" (instant values: date, time, value)."""
    out: dict[int, int] = {}
    layout = None
    for line in text.splitlines():
        if layout is None:
            if line.startswith("Från Datum"):
                layout = (2, 3)
            elif line.startswith("Datum;"):
                layout = (0, 2)
            continue
        parts = line.split(";")
        di, vi = layout
        if len(parts) <= vi or not parts[vi].strip() or not parts[di].strip():
            continue
        try:
            v = float(parts[vi].replace(",", "."))
            raw = parts[di].strip()
            if monthly_values:
                y, m = int(raw[:4]), int(raw[5:7])
                i = month_index(y, m)
            else:
                i = day_index(date.fromisoformat(raw[:10]))
        except ValueError:
            continue
        if not math.isfinite(v) or i < 0:
            continue
        out[i] = round(v * 10)
    return out


def parse_era5(text: str) -> dict[str, dict[int, int]]:
    """Open-Meteo archive daily JSON: {var: {day: tenths}}."""
    got = json.loads(text).get("daily") or {}
    times = got.get("time") or []
    out: dict[str, dict[int, int]] = {"w": {}, "g": {}, "s": {}}
    for name, var, scale in (("wind_speed_10m_max", "w", 10), ("wind_gusts_10m_max", "g", 10),
                             ("sunshine_duration", "s", 10 / 3600)):
        vals = got.get(name) or []
        for t, v in zip(times, vals):
            if v is None:
                continue
            try:
                out[var][day_index(date.fromisoformat(t[:10]))] = round(float(v) * scale)
            except ValueError:
                continue
    return out


def pick_smhi(listing: dict[str, Any], now: float) -> list[dict[str, Any]]:
    """The Swedish stations to follow: one active station per patch (the longest record
    with the closed stations within 5 km that fill in for it), plus every station whose
    record is more than 120 years old."""
    s, w, n, e = SMHI_BOX
    all_st = []
    for st in listing.get("station", []):
        try:
            lat, lon = float(st["latitude"]), float(st["longitude"])
            sid = int(st["id"])
        except (KeyError, TypeError, ValueError):
            continue
        if not (s <= lat <= n and w <= lon <= e):
            continue
        all_st.append({"id": sid, "name": str(st.get("name", sid)), "lat": lat, "lon": lon,
                       "active": bool(st.get("active")), "from": (st.get("from") or 0) / 1000,
                       "to": (st.get("to") or 0) / 1000})
    cells: dict[tuple[int, int], dict[str, Any]] = {}
    old: list[dict[str, Any]] = []
    for st in all_st:
        if not st["active"] or st["to"] < now - 30 * 86400:
            continue
        donors = sorted((o for o in all_st if o["id"] != st["id"] and not o["active"]
                         and _km((st["lat"], st["lon"]), (o["lat"], o["lon"])) <= SMHI_DONOR_KM),
                        key=lambda o: o["from"])
        start = min([st["from"]] + [o["from"] for o in donors])
        if now - start < SMHI_MIN_YEARS * 365.25 * 86400:
            continue
        row = {**st, "start": start, "donors": [o["id"] for o in donors][:4]}
        if now - start >= SMHI_ALWAYS_YEARS * 365.25 * 86400:
            old.append(row)
            continue
        cell = (int((st["lat"] - s) // SMHI_CELL[0]), int((st["lon"] - w) // SMHI_CELL[1]))
        best = cells.get(cell)
        if best is None or start < best["start"]:
            cells[cell] = row
    picked = old + [c for c in cells.values()
                    if all(_km((c["lat"], c["lon"]), (o["lat"], o["lon"])) > 15 for o in old)]
    return sorted(picked, key=lambda c: (-c["lat"], c["lon"]))


class MonthTable:
    """A station's monthly mean temperature and rain (tenths) from month `base` on, and the
    1991-2020 normal of each calendar month (None when too few years)."""

    __slots__ = ("base", "t", "r", "norm")

    def __init__(self, months: dict[str, dict[int, float]]):
        keys = set(months["t"]) | set(months["r"])
        self.base = min(keys) if keys else 0
        n = (max(keys) + 1 - self.base) if keys else 0
        self.t = array("h", [MISSING] * n)
        self.r = array("i", [MISSING] * n)
        for k, v in months["t"].items():
            self.t[k - self.base] = round(v * 10)
        for k, v in months["r"].items():
            self.r[k - self.base] = round(v * 10)
        self.norm: dict[str, list[float | None]] = {}
        for var in ("t", "r"):
            self.norm[var] = []
            for m in range(1, 13):
                vals = [months[var][month_index(y, m)] for y in range(NORMAL[0], NORMAL[1] + 1)
                        if month_index(y, m) in months[var]]
                self.norm[var].append(sum(vals) / len(vals) if len(vals) >= NORMAL_MIN else None)

    def get(self, var: str, k: int) -> float | None:
        arr = self.t if var == "t" else self.r
        j = k - self.base
        if not 0 <= j < len(arr) or arr[j] == MISSING:
            return None
        return arr[j] / 10

    def nbytes(self) -> int:
        return len(self.t) * 2 + len(self.r) * 4 + 200


# --- the collector ----------------------------------------------------------------------

class ClimateHistory:
    def __init__(self, folder: Path, session: aiohttp.ClientSession | None, fetch: Fetch | None = None,
                 today: Callable[[], date] | None = None, pace: float = 1.0, snow: Any = None):
        self.dir = Path(folder)
        self.pace = pace
        # The snow history, when it lets this collector fetch FMI's daily numbers for it
        # (its fmi_fed_by is set): FMI's snow depth then comes in the same requests.
        self.snow = snow
        (self.dir / "st").mkdir(parents=True, exist_ok=True)
        self.get = fetch or _http(session)
        self.today = today or (lambda: datetime.now(timezone.utc).date())
        self.cat: dict[str, dict[str, Any]] = self._load("stations.json", {})
        self.state: dict[str, Any] = self._load("state.json", {})
        self._kept: OrderedDict[str, tuple[float, Series]] = OrderedDict()
        self._reports: OrderedDict[str, tuple[str, dict]] = OrderedDict()
        self._months: dict[str, tuple[str, float, MonthTable]] = {}  # key -> (stamp, when, months) for the map
        self._era_wanted: list[str] = []
        self.error: str | None = None
        self._fail = 0
        self._fresh: dict[str, float] = {}  # source -> when its latest days last came
        self._passed: list[str] = []  # the stations passed over last time (each_station)
        self._aside: dict[str, float] = {}  # a station whose history didn't come -> not before this

    # files

    def _load(self, name: str, default: Any) -> Any:
        try:
            return json.loads((self.dir / name).read_text())
        except (OSError, ValueError):
            return default

    def _save(self, name: str, data: Any) -> None:
        tmp = self.dir / f"{name}.tmp"
        tmp.write_text(json.dumps(data, separators=(",", ":")))
        os.replace(tmp, self.dir / name)

    def _path(self, key: str, var: str) -> Path:
        return self.dir / "st" / f"{key}.{var}.bin"

    def series(self, key: str, var: str) -> Series:
        path = self._path(key, var)
        try:
            mtime = path.stat().st_mtime
        except OSError:
            return Series()
        name = f"{key}.{var}"
        got = self._kept.get(name)
        if got and got[0] == mtime:
            self._kept.move_to_end(name)
            return got[1]
        s = Series.from_bytes(path.read_bytes())
        self._kept[name] = (mtime, s)
        while len(self._kept) > KEPT:
            self._kept.popitem(last=False)
        return s

    def put(self, key: str, var: str, values: dict[int, int], fill_only: bool = False) -> int:
        if not values:
            return 0
        cur = self.series(key, var)
        s = Series(cur.base, array("h", cur.arr))
        changed = s.merge(values, fill_only)
        if changed:
            diskfiles.write(self._path(key, var), s.to_bytes())
            self._kept.pop(f"{key}.{var}", None)
            meta = self.cat.get(key)
            if meta is not None:
                vars_ = set(meta.get("v", []))
                vars_.add(var)
                meta["v"] = sorted(vars_)
                f = s.first()
                l = s.last()
                if var in DAILY and f is not None:
                    meta["d0"] = min(meta.get("d0", f), f)
                    meta["d1"] = max(meta.get("d1", l), l)
                if var in MONTHLY and f is not None:
                    meta["m0"] = min(meta.get("m0", f), f)
                    meta["m1"] = max(meta.get("m1", l), l)
        return changed

    def _lost(self, deep: bool) -> set[str]:
        """Stations with values noted but an empty file; with ``deep`` also those without the
        first day or month noted for them."""
        lost = set()
        for key, meta in list(self.cat.items()):
            vars_ = meta.get("v", [])
            if not all(diskfiles.filled(self._path(key, v)) for v in vars_):
                lost.add(key)
            elif deep:
                for names, first in ((DAILY, meta.get("d0")), (MONTHLY, meta.get("m0"))):
                    have = [self.series(key, v) for v in names if v in vars_]
                    if have and first is not None and all(s.get(first) == MISSING for s in have):
                        lost.add(key)
        return lost

    async def mend(self) -> None:
        """At a start: a machine killed while a station was being collected leaves its files
        empty (see diskfiles.py), though the station counts as done. Such stations are collected
        again. Before 0.85.12 they only filled up from that day on, so the files are looked
        into once."""
        lost = await asyncio.to_thread(self._lost, not self.state.get("mended"))
        if not lost and self.state.get("mended"):
            return
        if lost:
            _LOGGER.warning("Climate: %s stations had lost some history, collecting it again", len(lost))
        self.state["se_done"] = [k for k in self.state.get("se_done", []) if k not in lost]
        for key in lost:
            self.state.get("fi_old", {}).pop(key, None)
            self.cat[key].pop("era_t", None)
        if any(self.cat[k]["src"] == "fmi" for k in lost):
            self.fmi_again()
        self.state["mended"] = 1
        self._save("stations.json", self.cat)
        self._save("state.json", self.state)

    def fmi_again(self) -> None:
        """Go through FMI's daily history once more, the latest days first: only what is missing
        gets written."""
        self.state["fi_backs"], self.state["recent"] = {}, 0
        self._save("state.json", self.state)

    def _station(self, key: str, src: str, sid: int, name: str, lat: float, lon: float, **extra: Any) -> dict[str, Any]:
        meta = self.cat.setdefault(key, {"k": key, "src": src, "id": sid})
        meta.update({"n": name, "lat": round(lat, 4), "lon": round(lon, 4), **extra})
        return meta

    # FMI daily

    def _fmi_params(self, start: date, end: date, band: str) -> list[tuple[str, str]]:
        return [("service", "WFS"), ("version", "2.0.0"), ("request", "getFeature"),
                ("storedquery_id", FMI_DAILY), ("parameters", ",".join(list(FMI_PARAMS) + ([FMI_SNOW] if self._feeds_snow() else []))),
                ("bbox", FMI_BANDS[band]),
                ("starttime", f"{start.isoformat()}T00:00:00Z"), ("endtime", f"{end.isoformat()}T00:00:00Z")]

    def _feeds_snow(self) -> bool:
        return self.snow is not None and getattr(self.snow, "fmi_fed_by", None) is self

    def _give_snow(self, sites: dict, series: dict, start: date | None, band: str) -> None:
        """FMI's snow depth into the snow history's own store (its day numbering)."""
        from . import snow as snowmod

        got = {}
        for fmisid, per in series.items():
            days = per.pop("snow", None)
            if days and self._feeds_snow():
                got[fmisid] = {snowmod.day_index(date.fromordinal(o)): cm for o, cm in days.items()
                               if date.fromordinal(o) >= snowmod.EPOCH}
        if not got and start is None or not self._feeds_snow():
            return
        back = max(start, snowmod.FMI_FROM) if start is not None else None
        self.snow.feed_fmi({k: sites[k] for k in got}, got, False, band if back else None, back)

    async def _fmi(self, start: date, end: date, band: str, backfill: bool = False) -> int:
        text = await self.get(FMI_WFS, self._fmi_params(start, end, band))
        sites, series = await asyncio.to_thread(parse_fmi_daily, text)
        del text
        await asyncio.to_thread(self._give_snow, sites, series, start if backfill else None, band)
        return await asyncio.to_thread(self._store_fmi, sites, series)

    def _store_fmi(self, sites: dict, series: dict) -> int:
        changed = 0
        for fmisid, per in series.items():
            name, lat, lon = sites[fmisid]
            key = f"fi{fmisid}"
            self._station(key, "fmi", fmisid, name, lat, lon)
            for var, vals in per.items():
                if var in DAILY:
                    changed += self.put(key, var, vals)
        self._save("stations.json", self.cat)
        return changed

    async def fmi_backfill_step(self) -> bool:
        backs = self.state.setdefault("fi_backs", {})
        windows = self.state.setdefault("fi_windows", {})
        for band in FMI_BANDS:
            back = backs.get(band)
            end = date.fromisoformat(back) if back else self.today() + timedelta(days=1)
            if end > FMI_FROM:
                break
        else:
            return False
        window = windows.get(band, FMI_WINDOW)
        start = max(FMI_FROM, end - timedelta(days=window))
        try:
            await self._fmi(start, end, band, backfill=True)
        except (aiohttp.ClientResponseError, ValueError) as err:
            refused = (isinstance(err, aiohttp.ClientResponseError) and err.status == 400) or "too big" in str(err)
            if refused and window > FMI_MIN_WINDOW:
                windows[band] = max(FMI_MIN_WINDOW, window // 2)
                _LOGGER.info("Climate: FMI refused %s days at once, asking for %s", window, windows[band])
                self._save("state.json", self.state)
                return True
            raise
        backs[band] = start.isoformat()
        if start <= FMI_FROM:
            _LOGGER.info("Climate: FMI daily history (%s) complete back to %s", band, FMI_FROM)
        self._save("state.json", self.state)
        return True

    # FMI monthly, for the stations that reach back past 1959

    async def fmi_old_step(self) -> bool:
        """One more stretch of one old station's monthly records, going back in time."""
        if any(date.fromisoformat(self.state.get("fi_backs", {}).get(b, "9999-01-01")) > FMI_FROM for b in FMI_BANDS):
            return False  # the daily history first
        old = self.state.setdefault("fi_old", {})  # key -> [year reached, empty answers in a row, years per ask]
        todo = [m for m in self.cat.values() if m["src"] == "fmi" and m.get("d0") is not None
                and day_of(m["d0"]).year <= 1961 and old.get(m["k"], [0, 0, 0])[1] < 2
                and old.get(m["k"], [9999])[0] > FMI_OLD_FROM.year]
        if not todo:
            return False
        meta = min(todo, key=lambda m: _km((m["lat"], m["lon"]), (60.1, 24.4)))
        key = meta["k"]
        reached, empty, years = old.get(key, [day_of(meta["d0"]).year, 0, FMI_OLD_YEARS])
        y1 = reached - 1
        y0 = max(FMI_OLD_FROM.year, y1 - years + 1)
        params = [("service", "WFS"), ("version", "2.0.0"), ("request", "getFeature"),
                  ("storedquery_id", FMI_MONTHLY), ("fmisid", str(meta["id"])), ("parameters", ",".join(FMI_MPARAMS)),
                  ("starttime", f"{y0}-01-01T00:00:00Z"), ("endtime", f"{y1}-12-31T00:00:00Z")]
        try:
            text = await self.get(FMI_WFS, params)
        except aiohttp.ClientResponseError as err:
            if err.status != 400:
                raise
            if years > 1:
                old[key] = [reached, empty, max(1, years // 2)]
            else:
                old[key] = [reached, 2, years]  # FMI has nothing that old here
            self._save("state.json", self.state)
            return True
        got = await asyncio.to_thread(parse_fmi_simple, text)
        n = 0
        for var, vals in got.items():
            n += len(vals)
            await asyncio.to_thread(self.put, key, var, vals)
        old[key] = [y0, 0 if n else empty + 1, years]
        self._save("stations.json", self.cat)
        self._save("state.json", self.state)
        return True

    # SMHI

    async def smhi_catalogue(self) -> None:
        listing = json.loads(await self.get(f"{SMHI}/2.json"))
        picked = await asyncio.to_thread(pick_smhi, listing, time.time())
        keep = set()
        for st in picked:
            key = f"se{st['id']}"
            keep.add(key)
            self._station(key, "smhi", st["id"], st["name"], st["lat"], st["lon"], donors=st["donors"])
        for key in [k for k, m in self.cat.items() if m["src"] == "smhi" and k not in keep]:
            self.cat.pop(key)
            for var in DAILY + MONTHLY + ERA:
                self._path(key, var).unlink(missing_ok=True)
        self.state["se_list"] = time.time()
        self.state["se_done"] = [k for k in self.state.get("se_done", []) if k in keep]
        self._save("stations.json", self.cat)
        self._save("state.json", self.state)
        _LOGGER.info("Climate: following %s SMHI stations", len(picked))

    async def _smhi_csv(self, param: int, sid: int, period: str) -> dict[int, int]:
        try:
            text = await self.get(f"{SMHI}/{param}/station/{sid}/period/{period}/data.csv")
        except aiohttp.ClientResponseError as err:
            if err.status == 404:
                return {}
            raise
        return await asyncio.to_thread(parse_smhi_csv, text, param in SMHI_MONTHLY)

    async def smhi_backfill_step(self) -> bool:
        """One Swedish station's whole record (and its donors'), nearest to Porkkala first."""
        done, now = set(self.state.get("se_done", [])), time.time()
        todo = [m for m in self.cat.values() if m["src"] == "smhi" and m["k"] not in done and now >= self._aside.get(m["k"], 0)]
        if not todo:
            return False
        meta = min(todo, key=lambda m: _km((m["lat"], m["lon"]), (60.1, 24.4)))
        key = meta["k"]
        self._aside[key] = now + RETRY_MAX  # should it fail, the others come first
        for param, var in {**SMHI_DAILY, **SMHI_MONTHLY}.items():
            vals = await self._smhi_csv(param, meta["id"], "corrected-archive")
            if param in SMHI_DAILY:
                vals.update(await self._smhi_csv(param, meta["id"], "latest-months"))
            await asyncio.to_thread(self.put, key, var, vals)
            del vals
            for donor in meta.get("donors", []):
                more = await self._smhi_csv(param, donor, "corrected-archive")
                await asyncio.to_thread(self.put, key, var, more, True)
                await asyncio.sleep(1 * self.pace)
            await asyncio.sleep(2 * self.pace)
        self.state.setdefault("se_done", []).append(key)
        self._save("stations.json", self.cat)
        self._save("state.json", self.state)
        return True

    # ERA5 wind and sunshine, for the stations people look at

    def want_era(self, key: str) -> None:
        if key in self.cat and key not in self._era_wanted:
            meta = self.cat[key]
            if time.time() - meta.get("era_t", 0) >= ERA_EVERY:
                self._era_wanted.append(key)

    async def era_step(self) -> bool:
        if not self._era_wanted:
            return False
        key = self._era_wanted.pop(0)
        meta = self.cat.get(key)
        if not meta:
            return True
        end = self.today() - timedelta(days=ERA_LAG)
        have = self.series(key, "g")
        start = ERA_FROM if not len(have) else max(ERA_FROM, day_of(have.last() or 0) - timedelta(days=10))
        params = [("latitude", f"{meta['lat']:.4f}"), ("longitude", f"{meta['lon']:.4f}"),
                  ("start_date", start.isoformat()), ("end_date", end.isoformat()),
                  ("daily", "wind_speed_10m_max,wind_gusts_10m_max,sunshine_duration"),
                  ("wind_speed_unit", "ms"), ("timezone", "UTC")]
        text = await self.get(ERA5, params)
        got = await asyncio.to_thread(parse_era5, text)
        del text
        for var, vals in got.items():
            await asyncio.to_thread(self.put, key, var, vals)
        meta["era_t"] = time.time()
        self._save("stations.json", self.cat)
        self._reports.pop(key, None)
        return True

    # the last weeks

    async def _fmi_recent(self) -> None:
        today = self.today()
        for band in FMI_BANDS:
            await self._fmi(today - timedelta(days=RECENT_DAYS), today + timedelta(days=1), band)
            await asyncio.sleep(2 * self.pace)

    async def _smhi_recent(self) -> None:
        async def refresh(meta: dict[str, Any]) -> None:
            error = None
            for param, var in SMHI_DAILY.items():
                try:
                    vals = await self._smhi_csv(param, meta["id"], "latest-months")
                    await asyncio.to_thread(self.put, meta["k"], var, vals)
                except Exception as err:  # noqa: BLE001 - its other values may come all the same
                    error = err
                await asyncio.sleep(0.5 * self.pace)
            if error:
                raise error
        done = self.state.get("se_done", [])
        passed = await each_station([m for m in self.cat.values() if m["src"] == "smhi" and m["k"] in done], refresh)
        if passed and passed != self._passed:
            _LOGGER.warning("Climate history: no answer for %s; the other stations go on", ", ".join(passed))
        self._passed = passed

    async def refresh_recent(self) -> None:
        """The last weeks, from each source. One that fails doesn't keep the other from its
        own, and then only that one is asked again."""
        error = None
        for source, step in (("fmi", self._fmi_recent), ("smhi", self._smhi_recent)):
            if time.time() - self._fresh.get(source, 0) < RECENT_EVERY:
                continue
            try:
                await step()
                self._fresh[source] = time.time()
            except Exception as err:  # noqa: BLE001 - said below, once the other has had its turn
                error = error or err
        self._save("stations.json", self.cat)
        if error:
            raise error
        self.state["recent"] = time.time()
        self._save("state.json", self.state)

    async def run(self) -> None:
        await asyncio.sleep(45 * self.pace)
        await self.mend()
        wait = RETRY
        while True:
            try:
                now = time.time()
                if await self.era_step():
                    pass
                elif now - self.state.get("recent", 0) >= RECENT_EVERY:
                    await self.refresh_recent()
                    # The map's and the station list's month tables, ready before anyone asks.
                    await asyncio.to_thread(self.warm_months)
                elif now - self.state.get("se_list", 0) >= CATALOGUE_EVERY:
                    await self.smhi_catalogue()
                else:
                    # The sources take turns, so every country fills in from now backwards.
                    turn = self.state.get("turn", 0)
                    self.state["turn"] = (turn + 1) % 3
                    steps = (self.fmi_backfill_step, self.smhi_backfill_step, self.fmi_old_step)
                    worked = False
                    for k in range(3):
                        if await steps[(turn + k) % 3]():
                            worked = True
                            break
                    if not worked:
                        for _ in range(60):  # idle: still answer ERA5 wishes quickly
                            await asyncio.sleep(10 * self.pace)
                            if self._era_wanted:
                                break
                        continue
                self.error = None
                self._fail = 0
                wait = RETRY
                await asyncio.sleep(BACKFILL_EVERY * self.pace)
            except asyncio.CancelledError:
                raise
            except Exception as err:  # noqa: BLE001 - a source being down never stops the app
                self._fail += 1
                self.error = f"{type(err).__name__}: {err}"[:200]
                if self._fail == 1:
                    _LOGGER.warning("Climate history: %s (trying again in %s min)", self.error, wait // 60)
                await asyncio.sleep(wait * self.pace)
                wait = min(RETRY_MAX, wait * 2)

    # answers

    def progress(self) -> dict[str, Any]:
        backs = self.state.get("fi_backs", {})
        total = (self.today() - FMI_FROM).days or 1
        fi = []
        for band in FMI_BANDS:
            b = backs.get(band)
            fi.append(0.0 if not b else min(1.0, (self.today() - date.fromisoformat(b)).days / total))
        se = [m for m in self.cat.values() if m["src"] == "smhi"]
        done = len([k for k in self.state.get("se_done", []) if k in self.cat])
        back = min((backs.get(b) for b in FMI_BANDS if backs.get(b)), default=None)
        return {"fmi": round(sum(fi) / len(fi), 3), "fmi_from": back, "smhi": round(done / len(se), 3) if se else 0.0,
                "smhi_stations": len(se), "stations": sum(1 for m in self.cat.values() if m.get("v")),
                "error": self.error}

    def _span(self, m: dict[str, Any]) -> tuple[int, int] | None:
        ys = []
        if m.get("d0") is not None:
            ys += [day_of(m["d0"]).year, day_of(m["d1"]).year]
        if m.get("m0") is not None:
            ys += [month_of(m["m0"])[0], month_of(m["m1"])[0]]
        return (min(ys), max(ys)) if ys else None

    def stations(self) -> dict[str, Any]:
        rows = []
        for m in self.cat.values():
            span = self._span(m)
            if not span or not self._has_temp(m):
                continue
            row = {"k": m["k"], "n": m["n"], "lat": m["lat"], "lon": m["lon"], "src": m["src"],
                   "y0": span[0], "y1": span[1]}
            an = self._anomaly_now(m["k"])
            if an is not None:
                row["a"] = an
            rows.append(row)
        rows.sort(key=lambda r: r["n"])
        return {"stations": rows, "progress": self.progress(), "attribution": ATTRIBUTION}

    def _parts(self, key: str) -> tuple[dict[str, Series], dict[str, Series], dict[str, Series]]:
        vars_ = set(self.cat.get(key, {}).get("v", []))
        day = {v: self.series(key, v) for v in DAILY if v in vars_}
        mon = {v: self.series(key, v) for v in MONTHLY if v in vars_}
        era = {v: self.series(key, v) for v in ERA if v in vars_}
        return day, mon, era

    def _stamp(self, key: str) -> str:
        mt = []
        for var in DAILY + MONTHLY + ERA:
            try:
                mt.append(str(int(self._path(key, var).stat().st_mtime)))
            except OSError:
                mt.append("-")
        return f"{self.today()}|{'.'.join(mt)}"

    def station(self, key: str) -> dict[str, Any] | None:
        meta = self.cat.get(key)
        if not meta or not self._span(meta):
            return None
        self.want_era(key)
        stamp = self._stamp(key)
        got = self._reports.get(key)
        if got and got[0] == stamp:
            self._reports.move_to_end(key)
            return got[1]
        info = {"k": key, "n": meta["n"], "lat": meta["lat"], "lon": meta["lon"], "src": meta["src"]}
        day, mon, era = self._parts(key)
        out = report(info, day, mon, era or None, self.today())
        out["era_pending"] = key in self._era_wanted
        self._reports[key] = (stamp, out)
        while len(self._reports) > 2:
            self._reports.popitem(last=False)
        return out

    # the map

    def _station_months(self, key: str) -> "MonthTable":
        """A station's monthly means and sums with the normal of each month: worked out
        again when its files change, at most every 6 hours (kept small: 16/32-bit numbers,
        a few kB a station, for the map and the station list)."""
        got = self._months.get(key)
        now = time.time()
        if got and (now - got[1] < MONTHS_TTL or got[0] == self._stamp(key)):
            return got[2]
        stamp = self._stamp(key)
        day, mon, _ = self._parts(key)
        last = max([s.last() for s in day.values() if len(s) and s.last() is not None] or [-1])
        table = MonthTable(monthly(day, mon, last if last >= 0 else None))
        self._months[key] = (stamp, now, table)
        return table

    def _anomaly_now(self, key: str) -> float | None:
        """The last complete month's temperature against its usual (for the station list)."""
        today = self.today()
        y, m = (today.year, today.month - 1) if today.month > 1 else (today.year - 1, 12)
        tab = self._station_months(key)
        v = tab.get("t", month_index(y, m))
        n = tab.norm["t"][m - 1]
        return None if v is None or n is None else round(v - n, 1)

    def warm_months(self) -> None:
        for meta in list(self.cat.values()):
            if self._has_temp(meta):
                self._station_months(meta["k"])

    def _has_temp(self, meta: dict[str, Any]) -> bool:
        v = meta.get("v", [])
        return "t" in v or "mt" in v

    def map_period(self, y: int, m: int | None) -> dict[str, Any]:
        """Every station's temperature and rain in a month (m) or year (m None), with the
        usual for it: points [lat, lon, t, t usual, rain, rain usual]."""
        points, keys, names = [], [], []
        for meta in self.cat.values():
            if not self._span(meta) or not self._has_temp(meta):
                continue
            tab = self._station_months(meta["k"])
            mm = [m] if m else list(range(1, 13))
            t = [tab.get("t", month_index(y, k)) for k in mm]
            r = [tab.get("r", month_index(y, k)) for k in mm]
            tn = [tab.norm["t"][k - 1] for k in mm]
            rn = [tab.norm["r"][k - 1] for k in mm]
            tv = round(sum(t) / len(t), 1) if all(v is not None for v in t) else None
            tnv = round(sum(tn) / len(tn), 1) if all(v is not None for v in tn) else None
            rv = round(sum(r)) if all(v is not None for v in r) else None
            rnv = round(sum(rn)) if all(v is not None for v in rn) else None
            if tv is None and rv is None:
                continue
            points.append([meta["lat"], meta["lon"], tv, tnv, rv, rnv])
            keys.append(meta["k"])
            names.append(meta["n"])
        return {"period": f"{y}-{m:02d}" if m else str(y), "fields": ["t", "t_normal", "r", "r_normal"],
                "points": points, "info": {"keys": keys, "names": names}}

    def _slice(self, key: str, var: str, i0: int, i1: int) -> list[int]:
        """Days (or months) i0..i1-1 of a station's file, read without the rest of it."""
        out = [MISSING] * (i1 - i0)
        try:
            with open(self._path(key, var), "rb") as f:
                head = f.read(4)
                if len(head) < 4:
                    return out
                base = struct.unpack("<i", head)[0]
                a = max(i0, base)
                if i1 > a:
                    f.seek(4 + 2 * (a - base))
                    arr = array("h")
                    raw = f.read(2 * (i1 - a))
                    arr.frombytes(raw[: len(raw) // 2 * 2])
                    out[a - i0: a - i0 + len(arr)] = arr
        except OSError:
            pass
        return out

    def _with_temp(self, key: str, lat: float, lon: float, max_km: float, end: date | None = None) -> tuple[dict[str, Any] | None, float]:
        """The station itself when it measures temperature and still reports, else the
        nearest one that does within max_km (snow posts often have no thermometer)."""
        recent = day_index(end or self.today()) - 30

        def ok(m: dict[str, Any]) -> bool:
            return (bool({"t", "tn", "tx"} & set(m.get("v", []))) and m.get("d1", -1) >= recent
                    and m.get("d0", 10 ** 9) <= recent + 30)

        meta = self.cat.get(key)
        if meta and ok(meta):
            return meta, 0.0
        best, best_km = None, max_km
        for m in self.cat.values():
            if not ok(m) or m.get("lat") is None:
                continue
            km = _km((lat, lon), (m["lat"], m["lon"]))
            if km <= best_km:
                best, best_km = m, km
        return best, (best_km if best else 0.0)

    def week(self, key: str, lat: float, lon: float, end: date | None = None, count: int = 8,
             max_km: float = NEAR_KM) -> dict[str, Any] | None:
        """`count` days up to `end` (today) of temperature (mean, low, high) and rain at a station, or
        at the nearest one with a thermometer, with the usual mean temperature on each day."""
        end = min(end or self.today(), self.today())
        meta, km = self._with_temp(key, lat, lon, max_km, end)
        if not meta:
            return None
        days = [end - timedelta(days=k) for k in range(count - 1, -1, -1)]
        i0 = day_index(days[0])
        out: dict[str, Any] = {"k": meta["k"], "n": meta["n"], "src": meta["src"], "km": round(km, 1),
                               "days": [d.isoformat() for d in days]}
        have = set(meta.get("v", []))
        for var in DAILY:
            if var in have:
                vals = self._slice(meta["k"], var, i0, i0 + count)
                out[var] = [None if v == MISSING else v / 10 for v in vals]
        norm = self._station_months(meta["k"]).norm
        out["tu"] = [None if (u := day_normal(norm["t"], d)) is None else round(u, 1) for d in days]
        out["ru"] = (None if any(day_normal(norm["r"], d, per_day=True) is None for d in days[1:])
                     else round(sum(day_normal(norm["r"], d, per_day=True) for d in days[1:]), 1))
        return out

    def history(self, days: list[int], step: str = "month") -> dict[str, Any]:
        """The map layer on any days (UTC day numbers since 1970), for the shared playback:
        each station's temperature and rain with the usual for it, as means over the step
        that starts on each day: that day, the 7 days from it, its month or its year.
        Points [lat, lon], values per day flat [t, t usual, rain, rain usual] per point.
        A day's usual comes from the station's 1991-2020 monthly means, eased from month to
        month (no 30 years of daily numbers are kept for every station)."""
        ds = [date(1970, 1, 1) + timedelta(days=d) for d in days]
        today = self.today()
        span = 7 if step == "week" else 1
        idx = [day_index(d) for d in ds]
        lo, hi = min(idx), max(idx) + span
        points: list[list[float]] = []
        keys: list[str] = []
        names: list[str] = []
        cols: list[list[list[float | None]]] = []
        for meta in list(self.cat.values()):
            if not self._span(meta) or not self._has_temp(meta):
                continue
            if step in ("day", "week"):
                if meta.get("d0") is None or meta["d1"] < lo or meta["d0"] >= hi:
                    continue
                have = set(meta.get("v", []))
                tt = self._slice(meta["k"], "t", lo, hi) if "t" in have else None
                rr = self._slice(meta["k"], "r", lo, hi) if "r" in have else None
                rows = []
                tab = None
                for d, i in zip(ds, idx):
                    if d + timedelta(days=span - 1) >= today:
                        rows.append([None, None, None, None])
                        continue
                    tv = rv = None
                    if tt is not None:
                        got = [v for v in tt[i - lo: i - lo + span] if v != MISSING]
                        tv = round(sum(got) / len(got) / 10, 1) if len(got) >= max(1, span - 2) else None
                    if rr is not None:  # a total: only with every day's (none made up)
                        got = [v for v in rr[i - lo: i - lo + span] if v != MISSING]
                        rv = round(sum(got) / 10, 1) if len(got) == span else None
                    tn = rn = None
                    if tv is not None or rv is not None:
                        tab = tab or self._station_months(meta["k"])
                        win = [d + timedelta(days=k) for k in range(span)]
                        tns = [day_normal(tab.norm["t"], x) for x in win]
                        rns = [day_normal(tab.norm["r"], x, per_day=True) for x in win]
                        tn = round(sum(tns) / span, 1) if all(v is not None for v in tns) else None
                        rn = round(sum(rns), 1) if all(v is not None for v in rns) else None
                    rows.append([tv, tn, rv, rn])
            else:
                tab = self._station_months(meta["k"])
                rows = []
                for d in ds:
                    mm = [d.month] if step == "month" else list(range(1, 13))
                    t = [tab.get("t", month_index(d.year, k)) for k in mm]
                    r = [tab.get("r", month_index(d.year, k)) for k in mm]
                    tn = [tab.norm["t"][k - 1] for k in mm]
                    rn = [tab.norm["r"][k - 1] for k in mm]
                    rows.append([round(sum(t) / len(t), 1) if all(v is not None for v in t) else None,
                                 round(sum(tn) / len(tn), 1) if all(v is not None for v in tn) else None,
                                 round(sum(r)) if all(v is not None for v in r) else None,
                                 round(sum(rn)) if all(v is not None for v in rn) else None])
            if all(row[0] is None and row[2] is None for row in rows):
                continue
            points.append([meta["lat"], meta["lon"]])
            keys.append(meta["k"])
            names.append(meta["n"])
            cols.append(rows)
        values = []
        for j in range(len(days)):
            row: list[float | None] = []
            for c in cols:
                row.extend(c[j])
            values.append(row)
        return {"fields": ["t", "t_normal", "r", "r_normal"], "points": points, "values": values,
                "info": {"keys": keys, "names": names}}

    def history_info(self, now: float) -> dict[str, Any]:
        """What the playback can ask history() for: days since the first daily reading,
        months and years since the first monthly one."""
        d0 = [m["d0"] for m in self.cat.values() if m.get("d0") is not None and self._has_temp(m)]
        m0 = [m["m0"] for m in self.cat.values() if m.get("m0") is not None and self._has_temp(m)]
        first_day = day_of(min(d0)) if d0 else FMI_FROM
        months = m0 + ([month_index(first_day.year, first_day.month)] if d0 else [])
        y, mo = month_of(min(months)) if months else (first_day.year, first_day.month)

        def ts(d: date) -> int:
            return int(datetime(d.year, d.month, d.day, tzinfo=timezone.utc).timestamp())
        t = self.today()
        return {"from": {"day": ts(first_day), "week": ts(first_day), "month": ts(date(y, mo, 1)), "year": ts(date(y, 1, 1))},
                "to": ts(t - timedelta(days=1)), "prefer": "month", "what": "mean"}

    def map_run(self) -> dict[str, Any]:
        """The time bar: the last 13 complete months."""
        today = self.today()
        y, m = today.year, today.month
        months = []
        for _ in range(MAP_MONTHS):
            m -= 1
            if m == 0:
                y, m = y - 1, 12
            months.append((y, m))
        months.reverse()
        times, values, points, keys, names = [], {}, None, None, None
        index: dict[str, int] = {}
        per: list[dict[str, Any]] = [self.map_period(yy, mm) for yy, mm in months]
        # One list of points across all months.
        allk: list[str] = []
        for p in per:
            for k in p["info"]["keys"]:
                if k not in index:
                    index[k] = len(allk)
                    allk.append(k)
        pts = [None] * len(allk)
        names = [""] * len(allk)
        for p in per:
            for k, n, row in zip(p["info"]["keys"], p["info"]["names"], p["points"]):
                pts[index[k]] = row[:2]
                names[index[k]] = n
        for (yy, mm), p in zip(months, per):
            ts = int(datetime(yy, mm, 1, tzinfo=timezone.utc).timestamp())
            times.append(ts)
            vals = [[None, None, None, None] for _ in allk]
            for k, row in zip(p["info"]["keys"], p["points"]):
                vals[index[k]] = row[2:]
            values[str(ts)] = vals
        return {"times": times, "fields": ["t", "t_normal", "r", "r_normal"], "points": pts, "values": values,
                "info": {"keys": allk, "names": names}}

    def memory_bytes(self) -> int:
        return (sum(len(s.arr) * 2 for _, s in self._kept.values())
                + sum(t.nbytes() for _, _, t in self._months.values()))


def register(registry, climate: ClimateHistory) -> None:
    from .overlays import Overlay

    async def points(session, now: float) -> dict[str, Any]:
        return await asyncio.to_thread(climate.map_run)

    registry.register(Overlay(
        id="climate", title="Climate history", kind="points", points=points, max_age=12 * 3600, refresh=12 * 3600,
        history=climate.history, history_info=climate.history_info, surface="land", lines=True,
        color="#f97316", icon="climate", group="top", opacity=0.85, min_zoom=3, valid_for=62 * 86400, frame_ms=900,
        bounds=(55.0, 10.5, 70.1, 31.6), attribution=ATTRIBUTION,
        note="How warm or wet each month was against the usual (1991-2020) at FMI and SMHI stations. Pick any month or year back to the start of the records.",
    ))
