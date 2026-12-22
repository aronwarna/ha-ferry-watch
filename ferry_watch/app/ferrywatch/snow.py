"""Snow history: the daily snow depth at the weather stations of Finland and Sweden since
1959, the winters' numbers worked out from it, and today's snow on the map.

Sources (open data):
- FMI (Finnish Meteorological Institute, CC BY 4.0): the daily snow depth of every station
  in Finland, Lapland included, from one WFS request per half year for all of them at once
  in each of two bands (south and north of 66° N, so each answer stays a few MB)
  (fmi::observations::weather::daily::multipointcoverage over a box). FMI writes -1 for
  "no snow on the ground" and NaN when nothing was measured.
- SMHI (Swedish Meteorological and Hydrological Institute, CC BY 4.0): parameter 8, snow
  depth once a day at 06 UTC, in metres. One CSV per station for the checked history
  (corrected-archive) and one for the last months. Sweden has many short-lived stations, so
  one active station is picked per patch of the map, and the closed stations within 5 km
  of it fill the days it hadn't measured yet (Stockholm's old and new stations make one
  long series).
- MET Norway's Frost service (CC BY 4.0, needs a free client ID, pasted in the snow
  view): element surface_snow_thickness (cm) for one station per patch of Norway, the
  station's whole record in a few requests.

Nothing big is kept in memory: each station's whole record is one small file of 16-bit
numbers, a day each since 1 July 1950 (about 56 kB), read when someone opens that
station. The history comes in slowly in the background (one request every 20 s, newest
first, so this winter is there within a minute), then only the last weeks are fetched,
every 6 hours.
"""

from __future__ import annotations

import asyncio
import base64
import binascii
import json
import logging
import math
import os
import time
import zlib
from array import array
from collections import OrderedDict
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Awaitable, Callable

import aiohttp

from . import diskfiles
from .config import USER_AGENT
from .stations import parse_multipoint

_LOGGER = logging.getLogger(__name__)

EPOCH = date(1950, 7, 1)  # day 0 of every station file
MISSING = -1  # no measurement, in the files (depths are never negative there)
FMI_WFS = "https://opendata.fmi.fi/wfs"
FMI_QUERY = "fmi::observations::weather::daily::multipointcoverage"
# lon/lat boxes, asked for one at a time: the south with Åland, and Lapland
FMI_BANDS = {"south": "19.0,59.3,31.6,66.0", "north": "19.0,66.0,31.6,70.1"}
FMI_FROM = date(1959, 7, 1)  # FMI's daily open data goes back to about here
FMI_WINDOW = 183  # days per backfill request, halved when FMI says no
FMI_MIN_WINDOW = 15
SMHI = "https://opendata-download-metobs.smhi.se/api/version/1.0/parameter/8"
SMHI_BOX = (55.0, 10.5, 69.1, 24.5)  # south, west, north, east: all of Sweden
SMHI_CELL = (0.2, 0.4)  # degrees (~22 km): one station per patch this size; 0.77 had 0.45 x 0.9
SMHI_DONOR_KM = 5.0
# FMI: a station's record carried further back by closed FMI stations this close that
# measured before it began (ben, Dec 2026: Tapiola only from 2013), nearest first
FMI_JOIN_KM = 10.0
FMI_JOIN_MIN_DAYS = 365  # a closed station must add at least this much older history
MEDIANS_FILE = "medians.json"  # each station's usual depth by day, kept between restarts
SMHI_MIN_YEARS = 10  # a patch's station must have this much history, with its donors
FROST = "https://frost.met.no"
FROST_ELEMENT = "surface_snow_thickness"
NO_BOX = (57.9, 4.5, 71.3, 31.2)  # mainland Norway (Svalbard left out)
FROST_YEARS = 20  # years of one station per observations request
FROST_BATCH = 40  # stations per request for the last weeks
BACKFILL_EVERY = 20  # s between history requests
RECENT_EVERY = 6 * 3600
RECENT_DAYS = 40
CATALOGUE_EVERY = 30 * 86400
RETRY = 600
RETRY_MAX = 6 * 3600
TIMEOUT = 90
MAX_BYTES = 16 * 1024 * 1024
KEPT = 10  # station records kept in memory
NORMAL = (1991, 2020)  # the climate normal period, as WMO uses now
NORMAL_MIN = 15  # complete winters needed in it; else all winters are used
HOLD_DAYS = 2  # days a station's last reading stands in on the map while today's isn't in
WEEK_DAYS = 8  # days on a station's card (a week and today)
MAP_DAYS = 21  # days on the map's time bar
CHANGE_THEN = (1961, 1990)  # "then" on the Over the decades map (winters starting these years)
CHANGE_NOW = 15  # "now": the last this many full winters
SNOW_CM = 1  # a "snow day" has at least this much
BRIDGE_DAYS = 31  # days between two readings that are filled in (some stations only measured
#                   every week or two, or once a month): a straight line from one to the next
ATTRIBUTION = "Snow depth: Finnish Meteorological Institute, SMHI and MET Norway (CC BY 4.0)"

Fetch = Callable[[str, Any], Awaitable[str]]


# --- days and seasons -------------------------------------------------------------------

def day_index(d: date) -> int:
    return (d - EPOCH).days


def day_of(i: int) -> date:
    return EPOCH + timedelta(days=i)


def season_of(d: date) -> int:
    """A winter by the year it starts in: 1 Jul 2025 - 30 Jun 2026 is season 2025."""
    return d.year if d.month >= 7 else d.year - 1


def season_days(y: int) -> list[int]:
    """The day indexes of season y, 365 of them: 29 February is left out, so a day of the
    season is the same date in every year (day 0 = 1 July, 184 = 1 January)."""
    start = date(y, 7, 1)
    out = []
    d = start
    while len(out) < 365:
        if not (d.month == 2 and d.day == 29):
            out.append(day_index(d))
        d += timedelta(days=1)
    return out


def dos_of(d: date) -> int:
    """The day of the season of a date (29 Feb counts as 28 Feb)."""
    if d.month == 2 and d.day == 29:
        d = d - timedelta(days=1)
    ref = date(2001 if d.month >= 7 else 2002, d.month, d.day)
    return (ref - date(2001, 7, 1)).days


def dos_label(dos: int) -> str:
    return (date(2001, 7, 1) + timedelta(days=dos)).strftime("%d %b").lstrip("0")


# --- one station's numbers ------------------------------------------------------------

def season_values(arr: array, y: int, bridge: bool = False) -> list[int]:
    """One winter's depths, day by day. With bridge, the days between two readings at most
    BRIDGE_DAYS apart get a straight line from one reading to the next, so a station that
    measured once a week or twice a month still has a whole winter. Only the station view
    fills in (and marks what it filled); the maps and Decades use readings alone."""
    n = len(arr)
    vals = [arr[i] if 0 <= i < n else MISSING for i in season_days(y)]
    return bridged(vals)[0] if bridge else vals


MELT_CM_DAY = 10  # snow doesn't melt away faster than this a day
DEEP_CM = 30  # this much can't be gone by the next day at all
ZERO_PATTERN = 3  # this many such dips in one winter: the station wrote 0 for "not measured"


def unmeasured_zeros(vals: list[int], gap: int = BRIDGE_DAYS) -> list[int]:
    """vals with the 0 cm days that most likely mean "not measured" made missing. Some
    records (MET Norway's older years, for one) have 0 on the days between readings, so a
    winter of white readings a week apart reads as bare ground in between (ben, Dec 2026).
    A run of 0s between two snowy readings at most `gap` days apart counts as unmeasured
    when the snow before it couldn't have melted by its first day (over MELT_CM_DAY a day),
    and either the snow was deep (DEEP_CM: gone overnight is impossible) or the winter has
    ZERO_PATTERN such dips (a station that measured now and then, not a real thaw)."""
    runs: list[tuple[int, int, int]] = []  # (first 0, last 0, depth before)
    last = None
    i, n = 0, len(vals)
    while i < n:
        v = vals[i]
        if v == MISSING:
            i += 1
            continue
        if v == 0 and last is not None and vals[last] >= SNOW_CM:
            j = i
            while j + 1 < n and vals[j + 1] in (0, MISSING):
                j += 1
            nxt = j + 1 if j + 1 < n else None
            while j > i and vals[j] == MISSING:
                j -= 1
            a = vals[last]
            if nxt is not None and vals[nxt] >= SNOW_CM and nxt - last <= gap \
                    and a > MELT_CM_DAY * (i - last):
                runs.append((i, j, a))
            last = j
            i = j + 1
            continue
        last = i
        i += 1
    keep = [r for r in runs if r[2] >= DEEP_CM or len(runs) >= ZERO_PATTERN]
    if not keep:
        return vals
    out = list(vals)
    for a, b, _ in keep:
        for k in range(a, b + 1):
            out[k] = MISSING
    return out


def bridged(vals: list[int], gap: int = BRIDGE_DAYS,
            zeros: bool = False) -> tuple[list[int], list[list[int]]]:
    """vals with the gaps of at most `gap` days between two readings filled in a straight
    line (when both readings had snow, or both none), and the filled stretches as
    [first day, last day]. With zeros (MET Norway's stations), 0s that most likely mean
    "not measured" are filled in too (unmeasured_zeros). FMI and SMHI tell bare ground
    and no reading apart, so theirs are left as they are (ben, Dec 2026)."""
    if zeros:
        vals = unmeasured_zeros(vals, gap)
    out = list(vals)
    filled: list[list[int]] = []
    last = None
    for i, v in enumerate(vals):
        if v == MISSING:
            continue
        a = vals[last] if last is not None else MISSING
        # Only when both readings agree on whether there was snow: between bare and snowy
        # we can't tell on which day it came or went, so those days stay unmeasured.
        if last is not None and 1 < i - last <= gap and (a >= SNOW_CM) == (v >= SNOW_CM):
            b = v
            for j in range(last + 1, i):
                out[j] = round(a + (b - a) * (j - last) / (i - last))
            filled.append([last + 1, i - 1])
        last = i
    return out, filled


def _longest_run(vals: list[int], bridge: int = 5) -> tuple[int, int] | None:
    """The longest stretch with snow on the ground, across gaps of up to `bridge` days
    without a measurement (snow lying before and after the gap)."""
    best = None
    start = None
    last_snow = None
    for i, v in enumerate(vals):
        if v >= SNOW_CM:
            if start is None or last_snow is None or i - last_snow > bridge + 1:
                start = i
            last_snow = i
            if best is None or i - start > best[1] - best[0]:
                best = (start, i)
        elif v != MISSING:
            start = None
            last_snow = None
    return best


def season_stats(vals: list[int], y: int, today_dos: int | None = None) -> dict[str, Any]:
    """One winter's numbers. today_dos: the day reached when the winter isn't over yet."""
    upto = vals if today_dos is None else vals[: today_dos + 1]
    have = [v for v in upto if v != MISSING]
    end = 304 if today_dos is None else max(123, min(304, today_dos + 1))
    seen = sum(1 for v in vals[123:end] if v != MISSING)  # 1 Nov - 30 Apr
    ok = seen >= 0.85 * (end - 123)
    out: dict[str, Any] = {"y": y, "ok": bool(ok and have), "n": len(have)}
    if not have:
        return out
    snowy = [i for i, v in enumerate(upto) if v >= SNOW_CM]
    peak = max(have)
    out.update({
        "days": len(snowy),
        "d10": sum(1 for v in have if v >= 10),
        "d25": sum(1 for v in have if v >= 25),
        "d50": sum(1 for v in have if v >= 50),
        "max": peak,
        "max_d": next(i for i, v in enumerate(upto) if v == peak) if peak > 0 else None,
        "first": snowy[0] if snowy else None,
        "last": snowy[-1] if snowy and today_dos is None else None,
    })
    run = _longest_run(upto)
    if run and run[1] - run[0] >= 13:
        out["cover"] = [run[0], run[1]]
    djf = [v for v in vals[153:243] if v != MISSING]  # Dec - Feb
    if djf and (today_dos is None or today_dos >= 242):
        out["djf"] = round(sum(djf) / len(djf), 1)
    return out


def _pct(sorted_vals: list[float], q: float) -> float:
    if not sorted_vals:
        return math.nan
    k = (len(sorted_vals) - 1) * q
    lo = math.floor(k)
    hi = min(lo + 1, len(sorted_vals) - 1)
    return sorted_vals[lo] + (sorted_vals[hi] - sorted_vals[lo]) * (k - lo)


def _smooth(vals: list[float | None], half: int = 3) -> list[float | None]:
    out: list[float | None] = []
    for i in range(len(vals)):
        win = [v for v in vals[max(0, i - half): i + half + 1] if v is not None]
        out.append(round(sum(win) / len(win), 1) if win and vals[i] is not None else None)
    return out


def normals(by_season: dict[int, list[int]], stats: dict[int, dict[str, Any]],
            measured: dict[int, list[int]] | None = None) -> dict[str, Any]:
    """The usual depth for each day of the winter: median, the middle half and 8 winters
    in 10, from the complete winters of 1991-2020 (all complete winters when that period
    has too few), plus the deepest on record for each day and the winter it was in."""
    full = [y for y, s in stats.items() if s.get("ok") and y in by_season]
    ref = [y for y in full if NORMAL[0] <= y <= NORMAL[1] - 1]
    period = [NORMAL[0], NORMAL[1]]
    if len(ref) < NORMAL_MIN:
        ref = full
        period = [min(full), max(full) + 1] if full else None
    bands: dict[str, list[float | None]] = {k: [] for k in ("p10", "p25", "p50", "p75", "p90")}
    rec: list[int | None] = []
    rec_y: list[int | None] = []
    for d in range(365):
        vals = sorted(by_season[y][d] for y in ref if by_season[y][d] != MISSING)
        for key, q in (("p10", 0.1), ("p25", 0.25), ("p50", 0.5), ("p75", 0.75), ("p90", 0.9)):
            bands[key].append(round(_pct(vals, q), 1) if len(vals) >= 5 else None)
        best, best_y = None, None
        for y, v in (measured or by_season).items():  # the record is always a real reading
            if v[d] != MISSING and (best is None or v[d] > best):
                best, best_y = v[d], y
        rec.append(best)
        rec_y.append(best_y)
    out: dict[str, Any] = {k: _smooth(v) for k, v in bands.items()}
    out.update({"rec": rec, "rec_y": rec_y, "period": period, "winters": len(ref), "ref": sorted(ref),
                "filled": sum(1 for y in ref if stats.get(y, {}).get("sparse"))})
    return out


def _trend(points: list[tuple[int, float]]) -> float | None:
    """Least-squares slope per decade."""
    if len(points) < 15:
        return None
    n = len(points)
    mx = sum(p[0] for p in points) / n
    my = sum(p[1] for p in points) / n
    sxx = sum((p[0] - mx) ** 2 for p in points)
    if not sxx:
        return None
    return round(10 * sum((p[0] - mx) * (p[1] - my) for p in points) / sxx, 1)


def report(meta: dict[str, Any], arr: array, today: date) -> dict[str, Any]:
    """Everything the snow view shows for one station."""
    now_season = season_of(today)
    today_dos = dos_of(today)
    first_i = next((i for i, v in enumerate(arr) if v != MISSING), None)
    if first_i is None:
        return {"station": meta, "seasons": [], "depth": []}
    y0 = season_of(day_of(first_i))
    by_season: dict[int, list[int]] = {}
    stats: dict[int, dict[str, Any]] = {}
    est: dict[int, list[list[int]]] = {}
    raw_by: dict[int, list[int]] = {}
    for y in range(y0, now_season + 1):
        raw = season_values(arr, y)
        if all(v == MISSING for v in raw):
            continue
        raw_by[y] = raw
        vals, filled = bridged(raw, zeros=meta.get("src") == "met")
        by_season[y] = vals
        stats[y] = season_stats(vals, y, today_dos if y == now_season else None)
        if filled:
            est[y] = filled
            # Mostly filled in between readings: say how often it was measured.
            measured = sum(1 for v in raw[123:304] if v != MISSING)
            if measured < 0.85 * 181 and stats[y].get("ok"):
                stats[y]["sparse"] = round(181 / max(1, measured), 1)  # about every this many days
    norm = normals({y: v for y, v in by_season.items() if y != now_season}, stats,
                   {y: v for y, v in raw_by.items() if y != now_season})
    done = [s for y, s in stats.items() if s.get("ok") and y != now_season]
    records: dict[str, Any] = {}
    if done:
        deep = max(done, key=lambda s: s.get("max", -1))
        records["deepest"] = {"cm": deep.get("max"), "y": deep["y"], "d": deep.get("max_d")}
        most = max(done, key=lambda s: s.get("days", -1))
        least = min(done, key=lambda s: s.get("days", 10 ** 6))
        records["most_days"] = {"days": most.get("days"), "y": most["y"]}
        records["fewest_days"] = {"days": least.get("days"), "y": least["y"]}
        firsts = [s for s in done if s.get("first") is not None]
        lasts = [s for s in done if s.get("last") is not None]
        if firsts:
            e = min(firsts, key=lambda s: s["first"])
            records["earliest"] = {"d": e["first"], "y": e["y"]}
        if lasts:
            e = max(lasts, key=lambda s: s["last"])
            records["latest"] = {"d": e["last"], "y": e["y"]}
        covers = [s for s in done if s.get("cover")]
        if covers:
            e = max(covers, key=lambda s: s["cover"][1] - s["cover"][0])
            records["longest"] = {"days": e["cover"][1] - e["cover"][0] + 1, "y": e["y"]}
        records["snowless"] = [s["y"] for s in done if s.get("days", 0) < 7]
    trend = {"days": _trend([(s["y"], s["days"]) for s in done if "days" in s]),
             "max": _trend([(s["y"], s["max"]) for s in done if "max" in s])}
    old = [s["days"] for s in done if 1961 <= s["y"] <= 1989 and "days" in s]
    new = [s["days"] for s in done if s["y"] >= now_season - 10 and "days" in s]
    if len(old) >= 15 and len(new) >= 5:
        trend["then"] = round(sum(old) / len(old))
        trend["recent"] = round(sum(new) / len(new))
    out: dict[str, Any] = {"station": meta, "today": None, "season": now_season, "dos": today_dos,
                           "seasons": [stats[y] for y in sorted(stats)],
                           "depth": [[y, by_season[y]] for y in sorted(by_season)],
                           "est": [[y, est[y]] for y in sorted(est)],
                           "normal": norm, "records": records, "trend": trend}
    cur = by_season.get(now_season)
    if cur:
        latest = next(((d, cur[d]) for d in range(today_dos, max(-1, today_dos - 8), -1) if cur[d] != MISSING), None)
        if latest:
            d, cm = latest
            ref = norm["ref"]
            same = [by_season[y][d] for y in ref if y in by_season and by_season[y][d] != MISSING]
            t: dict[str, Any] = {"cm": cm, "d": d, "normal": norm["p50"][d]}
            if len(same) >= 10:
                t["below"] = round(100 * (sum(1 for v in same if v < cm) + 0.5 * sum(1 for v in same if v == cm)) / len(same))
            so_far = sum(1 for v in cur[: today_dos + 1] if v >= SNOW_CM)
            usual = [sum(1 for v in by_season[y][: today_dos + 1] if v >= SNOW_CM) for y in ref if y in by_season]
            t["days"] = so_far
            if usual:
                t["days_normal"] = round(sum(usual) / len(usual))
            out["today"] = t
    return out


# --- parsing the sources -------------------------------------------------------------

def parse_fmi(text: str) -> tuple[dict[int, tuple[str, float, float]], dict[int, dict[int, int]]]:
    """An FMI daily snow answer: ({fmisid: (name, lat, lon)}, {fmisid: {day index: cm}}).
    Stations without one measured day in it are left out."""
    sites, series, fields = parse_multipoint(text, "snow")
    col = fields.index("snow") if "snow" in fields else 0
    out: dict[int, dict[int, int]] = {}
    for fmisid, rows in series.items():
        days: dict[int, int] = {}
        for ts, values in rows:
            v = values[col] if col < len(values) else None
            if v is None:
                continue
            d = datetime.fromtimestamp(ts, timezone.utc).date()
            days[day_index(d)] = max(0, round(v))  # -1 = no snow
        if days:
            out[fmisid] = days
    return {k: v for k, v in sites.items() if k in out}, out


def parse_smhi_csv(text: str) -> dict[int, int]:
    """An SMHI snow depth CSV (metres, one row a day): {day index: cm}."""
    out: dict[int, int] = {}
    started = False
    for line in text.splitlines():
        if not started:
            if line.startswith("Datum;"):
                started = True
            continue
        parts = line.split(";")
        if len(parts) < 3 or not parts[2].strip():
            continue
        try:
            d = date.fromisoformat(parts[0].strip())
            m = float(parts[2])
        except ValueError:
            continue
        if math.isnan(m) or m < 0 or d < EPOCH:
            continue
        out[day_index(d)] = round(m * 100)
    return out


def _km(a: tuple[float, float], b: tuple[float, float]) -> float:
    k = math.cos(math.radians((a[0] + b[0]) / 2))
    return 111.2 * math.hypot(a[0] - b[0], (a[1] - b[1]) * k)


def _iso_ts(text: Any) -> float:
    try:
        return datetime.fromisoformat(str(text).replace("Z", "+00:00")).timestamp()
    except ValueError:
        return 0.0


def pick_frost(listing: dict[str, Any], now: float) -> list[dict[str, Any]]:
    """The Norwegian stations to follow: of the stations measuring snow depth now, the
    one with the longest record in each patch of the map."""
    s, w, n, e = NO_BOX
    cells: dict[tuple[int, int], dict[str, Any]] = {}
    for st in listing.get("data", []):
        try:
            lon, lat = (float(v) for v in st["geometry"]["coordinates"][:2])
            sid = int(str(st["id"]).upper().lstrip("SN").split(":")[0])
        except (KeyError, TypeError, ValueError):
            continue
        if not (s <= lat <= n and w <= lon <= e):
            continue
        if st.get("validTo") and _iso_ts(st["validTo"]) < now - 30 * 86400:
            continue
        start = _iso_ts(st.get("validFrom")) or now
        if now - start < SMHI_MIN_YEARS * 365.25 * 86400:
            continue
        name = str(st.get("name", sid)).title()
        cell = (int((lat - s) // SMHI_CELL[0]), int((lon - w) // SMHI_CELL[1]))
        best = cells.get(cell)
        if best is None or start < best["start"]:
            cells[cell] = {"id": sid, "name": name, "lat": lat, "lon": lon, "start": start}
    return sorted(cells.values(), key=lambda c: (-c["lat"], c["lon"]))


def parse_frost(listing: dict[str, Any]) -> dict[int, dict[int, int]]:
    """Frost observations: {station number: {day index: cm}} (below zero = bare ground)."""
    out: dict[int, dict[int, int]] = {}
    for row in listing.get("data", []):
        try:
            sid = int(str(row["sourceId"]).upper().lstrip("SN").split(":")[0])
            d = date.fromisoformat(str(row["referenceTime"])[:10])
        except (KeyError, ValueError):
            continue
        if d < EPOCH:
            continue
        for ob in row.get("observations", []):
            if ob.get("elementId") != FROST_ELEMENT:
                continue
            try:
                v = float(ob["value"])
            except (KeyError, TypeError, ValueError):
                continue
            if not math.isnan(v):
                out.setdefault(sid, {})[day_index(d)] = max(0, round(v))
    return out


def pick_smhi(listing: dict[str, Any], now: float) -> list[dict[str, Any]]:
    """The Swedish stations to follow: one active station per patch of the map (the one
    with the longest history, counting the closed stations within 5 km that fill in for
    it), each with those donors."""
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
    for st in all_st:
        if not st["active"] or st["to"] < now - 30 * 86400:
            continue
        donors = sorted((o for o in all_st if o["id"] != st["id"] and not o["active"]
                         and _km((st["lat"], st["lon"]), (o["lat"], o["lon"])) <= SMHI_DONOR_KM),
                        key=lambda o: o["from"])
        start = min([st["from"]] + [o["from"] for o in donors])
        if now - start < SMHI_MIN_YEARS * 365.25 * 86400:
            continue
        cell = (int((st["lat"] - s) // SMHI_CELL[0]), int((st["lon"] - w) // SMHI_CELL[1]))
        best = cells.get(cell)
        if best is None or start < best["start"]:
            cells[cell] = {**st, "start": start, "donors": [o["id"] for o in donors][:4]}
    return sorted(cells.values(), key=lambda c: (-c["lat"], c["lon"]))


# --- the collector ----------------------------------------------------------------------

def _http(session: aiohttp.ClientSession | None) -> Fetch:
    async def get(url: str, params: Any = None, auth: str | None = None) -> str:
        if session is None:
            raise ValueError("no connection")
        async with session.get(url, params=params, headers={"User-Agent": USER_AGENT},
                               auth=aiohttp.BasicAuth(auth, "") if auth else None,
                               timeout=aiohttp.ClientTimeout(total=TIMEOUT)) as resp:
            if resp.status >= 400:
                raise aiohttp.ClientResponseError(resp.request_info, (), status=resp.status,
                                                  message=(await resp.text())[:200])
            chunks, size = [], 0
            async for chunk in resp.content.iter_chunked(65536):
                size += len(chunk)
                if size > MAX_BYTES:
                    raise ValueError("answer too big")
                chunks.append(chunk)
        return b"".join(chunks).decode("utf-8", "replace")
    return get


async def each_station(stations: list[dict[str, Any]], refresh: Callable[[dict[str, Any]], Awaitable[None]]) -> list[str]:
    """refresh(station) for every station. One that fails is passed over, so that it never
    keeps the others from their latest days. Three in a row mean that the service itself is
    down, and the error goes up. Returns the names of those passed over."""
    passed: list[str] = []
    in_a_row = 0
    for meta in stations:
        try:
            await refresh(meta)
            in_a_row = 0
        except Exception:  # noqa: BLE001 - whatever is wrong with this one
            in_a_row += 1
            if in_a_row == 3:
                raise
            passed.append(meta["n"])
    return passed


class SnowHistory:
    def __init__(self, folder: Path, session: aiohttp.ClientSession | None, fetch: Fetch | None = None,
                 today: Callable[[], date] | None = None, pace: float = 1.0,
                 frost_key: Callable[[], str] | None = None):
        self.dir = Path(folder)
        self.pace = pace  # the simulator collects its made-up history much faster
        self.frost_key = frost_key or (lambda: "")  # MET Norway client ID ("" = no Norway)
        self._wake = asyncio.Event()
        (self.dir / "st").mkdir(parents=True, exist_ok=True)
        self.get = fetch or _http(session)
        self.today = today or (lambda: datetime.now(timezone.utc).date())
        self.cat: dict[str, dict[str, Any]] = self._load("stations.json", {})
        self.state: dict[str, Any] = self._load("state.json", {})
        self._kept: OrderedDict[str, tuple[float, array]] = OrderedDict()
        self._reports: OrderedDict[str, tuple[float, str, dict]] = OrderedDict()
        self._medians: dict[str, tuple[str, array]] | None = None  # loaded when first needed
        self._medians_dirty = False
        self._change: tuple[str, dict] | None = None
        self.error: str | None = None
        self._fail = 0
        self._lock = asyncio.Lock()
        # Set when another collector (climate) already asks FMI's daily query and hands the
        # snow values over with feed_fmi(): then this one asks FMI for nothing itself.
        self.fmi_fed_by: Any = None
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

    def _path(self, key: str) -> Path:
        return self.dir / "st" / f"{key}.bin"

    def series(self, key: str) -> array:
        path = self._path(key)
        try:
            mtime = path.stat().st_mtime
        except OSError:
            return array("h")
        got = self._kept.get(key)
        if got and got[0] == mtime:
            self._kept.move_to_end(key)
            return got[1]
        arr = array("h")
        arr.frombytes(path.read_bytes())
        self._kept[key] = (mtime, arr)
        while len(self._kept) > KEPT:
            self._kept.popitem(last=False)
        return arr

    def put(self, key: str, days: dict[int, int], fill_only: bool = False) -> int:
        """Writes days into a station's file; fill_only keeps days it already has."""
        if not days:
            return 0
        arr = array("h")
        arr.frombytes(self.series(key).tobytes())
        need = max(days) + 1
        if len(arr) < need:
            arr.extend([MISSING] * (need - len(arr)))
        changed = 0
        for i, cm in days.items():
            if i < 0:
                continue
            if fill_only and arr[i] != MISSING:
                continue
            cm = min(cm, 32000)
            if arr[i] != cm:
                arr[i] = cm
                changed += 1
        if changed:
            diskfiles.write(self._path(key), arr.tobytes())
            self._kept.pop(key, None)
        return changed

    def _lost(self, deep: bool) -> set[str]:
        """Stations with values noted but an empty file; with ``deep`` also those whose file
        lacks the first day noted for them."""
        lost = set()
        for key, meta in list(self.cat.items()):
            first = meta.get("first")
            if first is None:
                continue
            if not diskfiles.filled(self._path(key)):
                lost.add(key)
            elif deep:
                arr = self.series(key)
                if first >= len(arr) or arr[first] == MISSING:
                    lost.add(key)
        return lost

    async def mend(self) -> None:
        """At a start: a machine killed while a station was being collected leaves its file
        empty (see diskfiles.py), though the station counts as done. Such stations are collected
        again. Before 0.85.12 they only filled up from that day on, so the files are looked
        into once."""
        lost = await asyncio.to_thread(self._lost, not self.state.get("mended"))
        if not lost and self.state.get("mended"):
            return
        if lost:
            _LOGGER.warning("Snow: %s stations had lost their history, collecting it again", len(lost))
        for done in ("se_done", "no_done"):
            self.state[done] = [k for k in self.state.get(done, []) if k not in lost]
        if any(self.cat[k]["src"] == "fmi" for k in lost):
            if self.fmi_fed_by is not None:
                self.fmi_fed_by.fmi_again()
            else:
                self.state["fi_backs"], self.state["recent"] = {}, 0
        self.state["mended"] = 1
        self._save("state.json", self.state)

    def _note(self, key: str, days: dict[int, int]) -> None:
        meta = self.cat[key]
        lo, hi = min(days), max(days)
        meta["first"] = min(meta.get("first", lo), lo)
        meta["last"] = max(meta.get("last", hi), hi)
        recent = [(i, v) for i, v in days.items() if i >= meta["last"] - 7]
        if recent and max(recent)[0] >= meta.get("cm_d", -1):
            meta["cm_d"], meta["cm"] = max(recent)

    # FMI

    def _fmi_params(self, start: date, end: date, band: str = "south") -> list[tuple[str, str]]:
        return [("service", "WFS"), ("version", "2.0.0"), ("request", "getFeature"),
                ("storedquery_id", FMI_QUERY), ("parameters", "snow"), ("bbox", FMI_BANDS[band]),
                ("starttime", f"{start.isoformat()}T00:00:00Z"), ("endtime", f"{end.isoformat()}T00:00:00Z")]

    async def _fmi(self, start: date, end: date, fill_only: bool = False, band: str = "south") -> int:
        text = await self.get(FMI_WFS, self._fmi_params(start, end, band))
        sites, series = await asyncio.to_thread(parse_fmi, text)
        del text
        return await asyncio.to_thread(self._store_fmi, sites, series, fill_only)

    def _store_fmi(self, sites: dict, series: dict, fill_only: bool) -> int:
        changed = 0
        for fmisid, days in series.items():
            name, lat, lon = sites[fmisid]
            key = f"fi{fmisid}"
            meta = self.cat.setdefault(key, {"k": key, "src": "fmi", "id": fmisid})
            meta.update({"n": name, "lat": round(lat, 4), "lon": round(lon, 4)})
            changed += self.put(key, days, fill_only)
            self._note(key, days)
        self._save("stations.json", self.cat)
        return changed

    def feed_fmi(self, sites: dict, series: dict, fill_only: bool = False, band: str | None = None,
                 back: date | None = None) -> int:
        """Snow values fetched by another collector: sites {fmisid: (name, lat, lon)}, series
        {fmisid: {day index: cm}} with "no snow" (-1) already 0. With band and back, that
        band's history is recorded as reaching back to that day (for the progress note).
        Blocking file work: call it in a thread."""
        changed = self._store_fmi(sites, series, fill_only)
        if band and back:
            backs = self._backs()
            if not backs.get(band) or back.isoformat() < backs[band]:
                backs[band] = back.isoformat()
            self._save("state.json", self.state)
        return changed

    def _backs(self) -> dict[str, str]:
        """How far back each band's history has come ({band: ISO date}). 0.76.0 had only
        the southern band, as "fi_back"."""
        backs = self.state.setdefault("fi_backs", {})
        if "fi_back" in self.state:
            backs.setdefault("south", self.state.pop("fi_back"))
            self.state.setdefault("fi_windows", {})["south"] = self.state.pop("fi_window", FMI_WINDOW)
        return backs

    async def fmi_backfill_step(self) -> bool:
        """One more half year of FMI's history in a band, going back in time; False once
        every band is done (or another collector feeds FMI's snow)."""
        if self.fmi_fed_by is not None:
            return False
        backs = self._backs()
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
            await self._fmi(start, end, band=band)
        except aiohttp.ClientResponseError as err:
            if err.status == 400 and window > FMI_MIN_WINDOW:
                windows[band] = max(FMI_MIN_WINDOW, window // 2)
                _LOGGER.info("Snow: FMI refused %s days at once (%s), asking for %s", window,
                             err.message[:120], windows[band])
                self._save("state.json", self.state)
                return True
            raise
        except ValueError as err:
            if "too big" in str(err) and window > FMI_MIN_WINDOW:
                windows[band] = max(FMI_MIN_WINDOW, window // 2)
                self._save("state.json", self.state)
                return True
            raise
        backs[band] = start.isoformat()
        if start <= FMI_FROM:
            _LOGGER.info("Snow: FMI history (%s) complete back to %s (%s stations)", band, FMI_FROM,
                         sum(1 for m in self.cat.values() if m["src"] == "fmi"))
        self._save("state.json", self.state)
        return True

    # SMHI

    async def smhi_catalogue(self) -> None:
        listing = json.loads(await self.get(f"{SMHI}.json"))
        picked = await asyncio.to_thread(pick_smhi, listing, time.time())
        keep = set()
        for st in picked:
            key = f"se{st['id']}"
            keep.add(key)
            meta = self.cat.setdefault(key, {"k": key, "src": "smhi", "id": st["id"]})
            meta.update({"n": st["name"], "lat": round(st["lat"], 4), "lon": round(st["lon"], 4),
                         "donors": st["donors"]})
        for key in [k for k, m in self.cat.items() if m["src"] == "smhi" and k not in keep]:
            self.cat.pop(key)
            self._path(key).unlink(missing_ok=True)
        self.state["se_list"] = time.time()
        self.state["se_box"] = list(SMHI_BOX)
        self.state["se_cell"] = list(SMHI_CELL)
        self.state.setdefault("se_done", [])
        self.state["se_done"] = [k for k in self.state["se_done"] if k in keep]
        self._save("stations.json", self.cat)
        self._save("state.json", self.state)
        _LOGGER.info("Snow: following %s SMHI stations", len(picked))

    async def _smhi_csv(self, sid: int, period: str) -> dict[int, int]:
        text = await self.get(f"{SMHI}/station/{sid}/period/{period}/data.csv")
        return await asyncio.to_thread(parse_smhi_csv, text)

    async def smhi_backfill_step(self) -> bool:
        done, now = set(self.state.get("se_done", [])), time.time()
        todo = [m for m in self.cat.values() if m["src"] == "smhi" and m["k"] not in done and now >= self._aside.get(m["k"], 0)]
        if not todo:
            return False
        meta = min(todo, key=lambda m: _km((m["lat"], m["lon"]), (60.1, 24.4)))
        key = meta["k"]
        self._aside[key] = now + RETRY_MAX  # should it fail, the others come first
        try:
            days = await self._smhi_csv(meta["id"], "corrected-archive")
        except aiohttp.ClientResponseError as err:
            if err.status != 404:
                raise
            days = {}
        try:
            days.update(await self._smhi_csv(meta["id"], "latest-months"))
        except aiohttp.ClientResponseError as err:
            if err.status != 404:
                raise
        await asyncio.to_thread(self.put, key, days)
        for donor in meta.get("donors", []):
            try:
                more = await self._smhi_csv(donor, "corrected-archive")
            except aiohttp.ClientResponseError as err:
                if err.status != 404:
                    raise
                continue
            await asyncio.to_thread(self.put, key, more, True)
            days = {**more, **days}
            await asyncio.sleep(2)
        if days:
            self._note(key, days)
        self.state.setdefault("se_done", []).append(key)
        self._save("stations.json", self.cat)
        self._save("state.json", self.state)
        return True

    # Norway (Frost)

    async def _frost(self, path: str, params: list[tuple[str, str]]) -> dict[str, Any]:
        try:
            text = await self.get(f"{FROST}{path}", params, auth=self.frost_key())
        except aiohttp.ClientResponseError as err:
            if err.status in (404, 412):  # Frost's "no data for this" (412: none expected for that station, element and time)
                return {"data": []}
            if err.status in (401, 403):
                self.state["no_refused"] = self.frost_key()
                self._save("state.json", self.state)
                raise ValueError("MET Norway didn't accept the client ID") from err
            raise
        return json.loads(text)

    def frost_ready(self) -> bool:
        key = self.frost_key()
        return bool(key) and self.state.get("no_refused") != key

    async def frost_catalogue(self) -> None:
        listing = await self._frost("/sources/v0.jsonld", [
            ("types", "SensorSystem"), ("country", "NO"), ("elements", FROST_ELEMENT),
            ("fields", "id,name,geometry,validFrom,validTo")])
        picked = await asyncio.to_thread(pick_frost, listing, time.time())
        keep = set()
        for st in picked:
            key = f"no{st['id']}"
            keep.add(key)
            meta = self.cat.setdefault(key, {"k": key, "src": "met", "id": st["id"]})
            meta.update({"n": st["name"], "lat": round(st["lat"], 4), "lon": round(st["lon"], 4),
                         "since": time.gmtime(st["start"]).tm_year})
        for key in [k for k, m in self.cat.items() if m["src"] == "met" and k not in keep]:
            self.cat.pop(key)
            self._path(key).unlink(missing_ok=True)
        self.state["no_list"] = time.time()
        self.state["no_key"] = self.frost_key()
        self.state["no_done"] = [k for k in self.state.get("no_done", []) if k in keep]
        self._save("stations.json", self.cat)
        self._save("state.json", self.state)
        _LOGGER.info("Snow: following %s MET Norway stations", len(picked))

    async def frost_backfill_step(self) -> bool:
        if not self.frost_ready():
            return False
        done = set(self.state.get("no_done", []))
        todo = [m for m in self.cat.values() if m["src"] == "met" and m["k"] not in done]
        if not todo:
            return False
        meta = min(todo, key=lambda m: _km((m["lat"], m["lon"]), (60.1, 24.4)))
        end = self.today() + timedelta(days=1)
        start = date(max(EPOCH.year + 1, meta.get("since", 1950)), 1, 1)
        got: dict[int, int] = {}
        a = start
        while a < end:
            b = min(end, date(a.year + FROST_YEARS, 1, 1))
            listing = await self._frost("/observations/v0.jsonld", [
                ("sources", f"SN{meta['id']}"), ("elements", FROST_ELEMENT),
                ("referencetime", f"{a.isoformat()}/{b.isoformat()}"), ("timeresolutions", "P1D")])
            got.update(parse_frost(listing).get(meta["id"], {}))
            a = b
            await asyncio.sleep(2 * self.pace)
        if got:
            await asyncio.to_thread(self.put, meta["k"], got)
            self._note(meta["k"], got)
        self.state.setdefault("no_done", []).append(meta["k"])
        self._save("stations.json", self.cat)
        self._save("state.json", self.state)
        return True

    async def _frost_recent(self) -> None:
        if not self.frost_ready():
            return
        done = [self.cat[k] for k in self.state.get("no_done", []) if k in self.cat]
        today = self.today()
        span = f"{(today - timedelta(days=RECENT_DAYS)).isoformat()}/{(today + timedelta(days=1)).isoformat()}"
        for i in range(0, len(done), FROST_BATCH):
            batch = done[i: i + FROST_BATCH]
            listing = await self._frost("/observations/v0.jsonld", [
                ("sources", ",".join(f"SN{m['id']}" for m in batch)), ("elements", FROST_ELEMENT),
                ("referencetime", span), ("timeresolutions", "P1D")])
            for sid, days in parse_frost(listing).items():
                key = f"no{sid}"
                if key in self.cat and days:
                    await asyncio.to_thread(self.put, key, days)
                    self._note(key, days)
            await asyncio.sleep(1)

    def set_frost_key(self) -> None:
        """A new client ID was pasted: Norway's stations are listed again right away."""
        self.state.pop("no_refused", None)
        self.state["no_list"] = 0
        self.error = None
        self._wake.set()

    # the last weeks

    async def _fmi_recent(self) -> None:
        today = self.today()
        for band in FMI_BANDS if self.fmi_fed_by is None else ():
            await self._fmi(today - timedelta(days=RECENT_DAYS), today + timedelta(days=1), band=band)

    async def _smhi_recent(self) -> None:
        async def refresh(meta: dict[str, Any]) -> None:
            try:
                days = await self._smhi_csv(meta["id"], "latest-months")
            except aiohttp.ClientResponseError as err:
                if err.status == 404:
                    return
                raise
            if days:
                await asyncio.to_thread(self.put, meta["k"], days)
                self._note(meta["k"], days)
            await asyncio.sleep(1)
        done = self.state.get("se_done", [])
        passed = await each_station([m for m in self.cat.values() if m["src"] == "smhi" and m["k"] in done], refresh)
        if passed and passed != self._passed:
            _LOGGER.warning("Snow history: no answer for %s; the other stations go on", ", ".join(passed))
        self._passed = passed

    async def refresh_recent(self) -> None:
        """The last weeks, from each source. One that fails doesn't keep the others from theirs,
        and then only that one is asked again."""
        error = None
        for source, step in (("fmi", self._fmi_recent), ("smhi", self._smhi_recent), ("met", self._frost_recent)):
            if time.time() - self._fresh.get(source, 0) < RECENT_EVERY:
                continue
            try:
                await step()
                self._fresh[source] = time.time()
            except Exception as err:  # noqa: BLE001 - said below, once the others have had their turn
                error = error or err
        self._save("stations.json", self.cat)
        if error:
            raise error
        self.state["recent"] = time.time()
        self._save("state.json", self.state)

    async def run(self) -> None:
        """Collects forever: the history once, slowly, then the latest days every 6 hours."""
        await asyncio.sleep(30 * self.pace)  # let the app settle after a start
        await self.mend()
        wait = RETRY
        while True:
            try:
                now = time.time()
                if now - self.state.get("recent", 0) >= RECENT_EVERY:
                    await self.refresh_recent()
                elif (now - self.state.get("se_list", 0) >= CATALOGUE_EVERY
                      or self.state.get("se_box") != list(SMHI_BOX)  # a wider area than before
                      or self.state.get("se_cell") != list(SMHI_CELL)):  # or denser
                    await self.smhi_catalogue()
                elif self.frost_ready() and (now - self.state.get("no_list", 0) >= CATALOGUE_EVERY
                                             or self.state.get("no_key") != self.frost_key()):
                    await self.frost_catalogue()
                else:
                    # The countries take turns, so all fill in from this winter back.
                    steps = (self.fmi_backfill_step, self.smhi_backfill_step, self.frost_backfill_step)
                    turn = self.state.get("turn", 0) % len(steps)
                    self.state["turn"] = turn + 1
                    order = steps[turn:] + steps[:turn]
                    worked = False
                    for step in order:
                        if await step():
                            worked = True
                            break
                    if not worked:
                        self._wake.clear()
                        try:
                            await asyncio.wait_for(self._wake.wait(), 600)
                        except asyncio.TimeoutError:
                            pass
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
                    _LOGGER.warning("Snow history: %s (trying again in %s min)", self.error, wait // 60)
                await asyncio.sleep(wait)
                wait = min(RETRY_MAX, wait * 2)

    # answers

    def progress(self) -> dict[str, Any]:
        backs = self._backs()
        fi_total = (self.today() - FMI_FROM).days or 1
        parts = [backs.get(b) for b in FMI_BANDS]
        fi = sum(0.0 if not b else min(1.0, (self.today() - date.fromisoformat(b)).days / fi_total) for b in parts) / len(parts)
        back = max(parts) if all(parts) else None  # the band that has come least far
        se = [m for m in self.cat.values() if m["src"] == "smhi"]
        done = len([k for k in self.state.get("se_done", []) if k in self.cat])
        no = [m for m in self.cat.values() if m["src"] == "met"]
        no_done = len([k for k in self.state.get("no_done", []) if k in self.cat])
        key = self.frost_key()
        return {"fmi": round(fi, 3), "fmi_from": back, "smhi": round(done / len(se), 3) if se else 0.0,
                "smhi_stations": len(se), "error": self.error,
                "met": round(no_done / len(no), 3) if no else (0.0 if key else None), "met_stations": len(no),
                "met_key": "refused" if key and self.state.get("no_refused") == key else bool(key)}

    def stations(self) -> dict[str, Any]:
        today_i = day_index(self.today())
        rows = []
        for m in self.cat.values():
            if "first" not in m:
                continue
            row = {"k": m["k"], "n": m["n"], "lat": m["lat"], "lon": m["lon"], "src": m["src"],
                   "y0": season_of(day_of(m["first"])), "y1": season_of(day_of(m["last"]))}
            if m.get("cm") is not None and today_i - m.get("cm_d", -99) <= 7:
                row["cm"], row["cm_d"] = m["cm"], day_of(m["cm_d"]).isoformat()
                med = self._median(m["k"])
                if med is not None and med[dos_of(day_of(m["cm_d"]))] != MISSING:
                    row["u"] = med[dos_of(day_of(m["cm_d"]))]
            rows.append(row)
        rows.sort(key=lambda r: r["n"])
        self._save_medians()
        return {"stations": rows, "progress": self.progress(), "attribution": ATTRIBUTION}

    def joined(self, key: str) -> tuple[array, list[dict[str, Any]]]:
        """An FMI station's days, carried back before its first reading by closed FMI
        stations within FMI_JOIN_KM that measured earlier (nearest first, each only before
        the days already had): (the days, [{k, n, km, y0, y1}] of the stations used)."""
        own = self.series(key)
        meta = self.cat.get(key) or {}
        if meta.get("src") != "fmi" or "first" not in meta:
            return own, []
        here = (meta["lat"], meta["lon"])
        near = []
        for m in self.cat.values():
            if m is meta or m.get("src") != "fmi" or "first" not in m:
                continue
            if m["first"] > meta["first"] - FMI_JOIN_MIN_DAYS:
                continue  # nothing much older
            km = _km(here, (m["lat"], m["lon"]))
            if km <= FMI_JOIN_KM:
                near.append((km, m))
        if not near:
            return own, []
        arr = array("h", own)
        earliest = meta["first"]
        used = []
        for km, m in sorted(near, key=lambda p: p[0]):
            if m["first"] > earliest - FMI_JOIN_MIN_DAYS:
                continue
            other = self.series(m["k"])
            got = 0
            for i in range(m["first"], min(earliest, len(other))):
                if other[i] != MISSING and arr[i] == MISSING:
                    arr[i] = other[i]
                    got += 1
            if got:
                used.append({"k": m["k"], "n": m["n"], "km": round(km, 1),
                             "y0": season_of(day_of(m["first"])), "y1": season_of(day_of(min(m["last"], earliest - 1)))})
                earliest = m["first"]
        return arr, used

    def station(self, key: str) -> dict[str, Any] | None:
        meta = self.cat.get(key)
        if not meta or "first" not in meta:
            return None
        try:
            mtime = self._path(key).stat().st_mtime
        except OSError:
            return None
        today = self.today()
        got = self._reports.get(key)
        if got and got[0] == mtime and got[1] == today.isoformat():
            self._reports.move_to_end(key)
            return got[2]
        info = {"k": key, "n": meta["n"], "lat": meta["lat"], "lon": meta["lon"], "src": meta["src"]}
        arr, used = self.joined(key)
        if used:
            info["joined"] = used
            info["own0"] = season_of(day_of(meta["first"]))
        out = report(info, arr, today)
        self._reports[key] = (mtime, today.isoformat(), out)
        while len(self._reports) > 3:
            self._reports.popitem(last=False)
        return out

    def _median(self, key: str) -> array | None:
        """A station's usual depth by day of the winter (for the map's "against normal").
        Only the finished winters count, so it is worked out again only when they change
        (a new winter begins, or older history came in), not with each day's reading: on
        the NAS remaking several hundred of them took the map 5-10 s (ben, Dec 2026). Kept
        on disk too, so a restart doesn't make them all again."""
        cur = season_of(self.today())
        cut = 2 * max(0, day_index(date(cur, 7, 1)))
        try:
            with open(self._path(key), "rb") as f:
                past = f.read(cut)
        except OSError:
            past = b""
        # (a short file is the same as one filled out with days not measured: writing today's
        # reading fills the summer and autumn in between with those)
        past += array("h", [MISSING]).tobytes() * ((cut - len(past)) // 2)
        stamp = f"{cur}|{zlib.crc32(past):08x}"
        if self._medians is None:
            self._medians = self._load_medians()
        got = self._medians.get(key)
        if got and got[0] == stamp:
            return got[1]
        arr = array("h")
        arr.frombytes(past[: len(past) // 2 * 2])
        seasons = {}
        for y in range(season_of(day_of(self.cat.get(key, {}).get("first", 0))), cur):
            vals = season_values(arr, y, bridge=False)
            if sum(1 for v in vals[123:304] if v != MISSING) >= 0.85 * 181:
                seasons[y] = vals
        ref = [y for y in seasons if NORMAL[0] <= y < NORMAL[1]]
        if len(ref) < NORMAL_MIN:
            ref = list(seasons)
        med = array("h", [MISSING] * 365)
        for d in range(365):
            vals = sorted(seasons[y][d] for y in ref if seasons[y][d] != MISSING)
            if len(vals) >= 5:
                med[d] = round(_pct(vals, 0.5))
        self._medians[key] = (stamp, med)
        self._medians_dirty = True
        return med

    def _load_medians(self) -> dict[str, tuple[str, array]]:
        out: dict[str, tuple[str, array]] = {}
        for key, (stamp, packed) in self._load(MEDIANS_FILE, {}).items():
            try:
                arr = array("h")
                arr.frombytes(base64.b64decode(packed, validate=True))
            except (TypeError, ValueError, binascii.Error):
                continue
            if len(arr) == 365:
                out[key] = (stamp, arr)
        return out

    def _save_medians(self) -> None:
        """The medians to disk, when some were made again (after a map run)."""
        if not self._medians_dirty or self._medians is None:
            return
        self._medians_dirty = False
        try:
            self._save(MEDIANS_FILE, {k: [s, base64.b64encode(a.tobytes()).decode()] for k, (s, a) in self._medians.items() if k in self.cat})
        except OSError as err:
            _LOGGER.debug("Could not keep the snow medians: %s", err)

    def change(self) -> dict[str, Any]:
        """Snow over the decades, for the "Over the decades" maps: per station, for each
        decade it measured well (at least 4 full winters of it), the average winter's snow
        days (1 cm or more), midwinter depth (Dec-Feb mean, cm) and deepest (cm); and the
        same averaged over 1961-1990 against the last 15 winters. Measured readings only.
        Worked out once a day, and again when more history has come in (a few seconds)."""
        stamp = f"{self.today()}|{sorted(self._backs().items())}|{len(self.state.get('se_done', []))}|{len(self.state.get('no_done', []))}"
        if self._change and self._change[0] == stamp:
            return self._change[1]
        cur = season_of(self.today())
        decades = list(range(1960, (cur - 1) // 10 * 10 + 1, 10))
        now_from = cur - CHANGE_NOW
        metrics = ("days", "djf", "max")
        rows = []
        for key, meta in list(self.cat.items()):
            if "first" not in meta:
                continue
            arr = self.series(key)
            by_dec: dict[str, dict[int, list[float]]] = {m: {} for m in metrics}
            then: dict[str, list[float]] = {m: [] for m in metrics}
            now: dict[str, list[float]] = {m: [] for m in metrics}
            for y in range(max(1959, season_of(day_of(meta["first"]))), cur):
                vals = season_values(arr, y, bridge=False)
                if sum(1 for v in vals[123:304] if v != MISSING) < 0.85 * 181:
                    continue  # not measured through the winter
                have = [v for v in vals if v != MISSING]
                djf = [v for v in vals[153:243] if v != MISSING]  # Dec - Feb
                got = {"days": sum(1 for v in have if v >= SNOW_CM),
                       "djf": sum(djf) / len(djf) if djf else None,
                       "max": max(have) if have else None}
                for m in metrics:
                    if got[m] is None:
                        continue
                    by_dec[m].setdefault(y // 10 * 10, []).append(got[m])
                    if CHANGE_THEN[0] <= y <= CHANGE_THEN[1]:
                        then[m].append(got[m])
                    if y >= now_from:
                        now[m].append(got[m])
            row: list[Any] = [meta["lat"], meta["lon"], key, meta["n"]]
            useful = False
            for m in metrics:
                dec = [round(sum(v) / len(v), 1) if len(v := by_dec[m].get(d, [])) >= 4 else None for d in decades]
                t = round(sum(then[m]) / len(then[m]), 1) if len(then[m]) >= 15 else None
                n = round(sum(now[m]) / len(now[m]), 1) if len(now[m]) >= 10 else None
                row += [dec, t, n]
                useful = useful or any(v is not None for v in dec) or (t is not None and n is not None)
            if useful:
                rows.append(row)
        fields = ["lat", "lon", "k", "n"]
        for m in metrics:
            sfx = "" if m == "days" else f"_{m}"
            fields += [f"decades{sfx}", f"then{sfx}", f"now{sfx}"]
        summary = {}
        for m in metrics:
            sfx = "" if m == "days" else f"_{m}"
            ti, ni = fields.index(f"then{sfx}"), fields.index(f"now{sfx}")
            both = sorted(r[ni] - r[ti] for r in rows if r[ti] is not None and r[ni] is not None)
            summary[m] = {"compared": len(both), "median_change": round(_pct(both, 0.5), 1) if both else None,
                          "fewer": sum(1 for v in both if v <= -5), "more": sum(1 for v in both if v >= 5)}
        out = {"decades": decades, "then": list(CHANGE_THEN), "now": [now_from, cur - 1],
               "fields": fields, "stations": rows, "summary": summary, **summary["days"]}
        self._change = (stamp, out)
        return out

    def _slice(self, key: str, i0: int, i1: int) -> list[int]:
        """Days i0..i1-1 of a station's file, read without the rest of it."""
        try:
            with open(self._path(key), "rb") as f:
                f.seek(2 * i0)
                raw = f.read(2 * (i1 - i0))
        except OSError:
            return []
        arr = array("h")
        arr.frombytes(raw[: len(raw) // 2 * 2])
        return list(arr) + [MISSING] * (i1 - i0 - len(arr))

    def map_run(self, end: date | None = None, count: int = MAP_DAYS) -> dict[str, Any]:
        """The map layer: each station's depth on each of the `count` days up to `end`
        (today), with the usual depth on that day."""
        end = end or self.today()
        days = [end - timedelta(days=k) for k in range(count - 1, -1, -1)]
        idx = [day_index(d) for d in days]
        times = [int(datetime(d.year, d.month, d.day, tzinfo=timezone.utc).timestamp()) for d in days]
        points, keys, names, rows = [], [], [], []
        latest: dict[str, int] = {}  # source -> its newest day with readings
        newest = end >= self.today()
        for m in self.cat.values():
            if m.get("last", -1) < idx[0] or m.get("first", 10 ** 9) > idx[-1]:
                continue
            vals = [None if v == MISSING else v for v in self._slice(m["k"], idx[0], idx[-1] + 1)]
            if all(v is None for v in vals):
                continue
            last = max(j for j, v in enumerate(vals) if v is not None)
            latest[m["src"]] = max(latest.get(m["src"], -1), last)
            # FMI's daily readings come in the next day: on the newest days a station shows
            # its last reading (up to HOLD_DAYS old), marked with its age, rather than nothing.
            ages = [0] * count
            if newest:
                for j in range(max(1, count - HOLD_DAYS), count):
                    if vals[j] is None and j - last <= HOLD_DAYS and last < j:
                        vals[j], ages[j] = vals[last], j - last
            med = self._median(m["k"])
            meds = [None if med is None or med[dos_of(d)] == MISSING else med[dos_of(d)] for d in days]
            points.append([m["lat"], m["lon"]])
            keys.append(m["k"])
            names.append(m["n"])
            rows.append(list(zip(vals, meds, ages)))
        values = {str(t): [[r[j][0], r[j][1], r[j][2]] for r in rows] for j, t in enumerate(times)}
        self._save_medians()
        return {"times": times, "fields": ["cm", "normal", "age"], "points": points, "values": values,
                "info": {"keys": keys, "names": names,
                         "latest": {src: days[j].isoformat() for src, j in latest.items()}}}

    def week(self, key: str, end: date | None = None, count: int = WEEK_DAYS) -> dict[str, Any] | None:
        """A station's `count` days up to `end` (today) with the usual depth on each, for the
        small card a tap on the map opens."""
        meta = self.cat.get(key)
        if not meta or "first" not in meta:
            return None
        end = min(end or self.today(), self.today())
        days = [end - timedelta(days=k) for k in range(count - 1, -1, -1)]
        i0 = day_index(days[0])
        vals = self._slice(key, i0, i0 + count)
        med = self._median(key)
        return {"k": key, "n": meta["n"], "lat": meta["lat"], "lon": meta["lon"], "src": meta["src"],
                "days": [d.isoformat() for d in days],
                "cm": [None if v == MISSING else v for v in vals],
                "usual": [None if med is None or med[dos_of(d)] == MISSING else med[dos_of(d)] for d in days]}

    def _pick(self, key: str, idx: list[int]) -> list[int]:
        """Days idx of a station's file, each read alone (days years apart)."""
        out = []
        try:
            with open(self._path(key), "rb") as f:
                for i in idx:
                    if i < 0:
                        out.append(MISSING)
                        continue
                    f.seek(2 * i)
                    raw = f.read(2)
                    out.append(array("h", raw)[0] if len(raw) == 2 else MISSING)
        except OSError:
            return [MISSING] * len(idx)
        return out

    def history(self, days: list[int], step: str = "day") -> dict[str, Any]:
        """The map layer on any days (UTC day numbers since 1970), for the shared playback
        through a past winter or the years: each station's depth on the day (a snapshot,
        whatever the step: snow on the ground then) and the usual depth on that date.
        Only stations with a reading on one of the days; readings only, nothing filled in."""
        ds = [date(1970, 1, 1) + timedelta(days=d) for d in days]
        today = self.today()
        idx = [day_index(d) if d <= today else -1 for d in ds]
        good = [i for i in idx if i >= 0]
        points: list[list[float]] = []
        keys: list[str] = []
        names: list[str] = []
        cols: list[list[tuple[int | None, int | None]]] = []
        if good:
            lo, hi = min(good), max(good) + 1
            wide = hi - lo > 4 * len(good)  # days years apart: read one by one
            for m in list(self.cat.values()):
                if m.get("last", -1) < lo or m.get("first", 10 ** 9) >= hi:
                    continue
                if wide:
                    raw = self._pick(m["k"], idx)
                else:
                    part = self._slice(m["k"], lo, hi)
                    raw = [part[i - lo] if i >= 0 else MISSING for i in idx]
                vals = [None if v == MISSING else v for v in raw]
                if all(v is None for v in vals):
                    continue
                med = self._median(m["k"])
                meds = [None if med is None or med[dos_of(d)] == MISSING else med[dos_of(d)] for d in ds]
                points.append([m["lat"], m["lon"]])
                keys.append(m["k"])
                names.append(m["n"])
                cols.append(list(zip(vals, meds)))
        values = []
        for j in range(len(days)):
            row: list[int | None] = []
            for c in cols:
                row.extend(c[j])
            values.append(row)
        self._save_medians()
        return {"fields": ["cm", "normal"], "points": points, "values": values, "info": {"keys": keys, "names": names}}

    def history_info(self, now: float) -> dict[str, Any]:
        """What the playback can ask history() for: every day since the first reading."""
        firsts = [m["first"] for m in self.cat.values() if m.get("first") is not None]
        start = day_of(min(firsts)) if firsts else date(1959, 7, 1)
        ts = int(datetime(start.year, start.month, start.day, tzinfo=timezone.utc).timestamp())
        t = self.today()
        return {"from": {s: ts for s in ("day", "week", "month", "year")}, "prefer": "day", "what": "snapshot",
                "to": int(datetime(t.year, t.month, t.day, tzinfo=timezone.utc).timestamp())}

    def map_day(self, d: date) -> dict[str, Any]:
        """One day of the map layer, any day since the records began (the panel's day picker)."""
        run = self.map_run(d, 1)
        t = run["times"][0]
        return {"time": t, "date": d.isoformat(), "fields": run["fields"],
                "points": [[*p, *v] for p, v in zip(run["points"], run["values"][str(t)])], "info": run["info"]}

    def memory_bytes(self) -> int:
        return sum(len(a) * 2 for _, a in self._kept.values()) + sum(len(a) * 2 for _, a in (self._medians or {}).values())


def _abroad(ring: list[float]) -> bool:
    """Land across the sea with no stations of ours: Estonia and Latvia, Denmark and Germany
    (the snow field would otherwise reach over from Helsinki or Skåne)."""
    lon = (min(ring[0::2]) + max(ring[0::2])) / 2
    lat = (min(ring[1::2]) + max(ring[1::2])) / 2
    return (lat < 59.75 and 21.3 < lon < 28.5) or (lat < 57.75 and lon < 12.35) or lat < 55.3


def land_outline(step: float = 0.002, everywhere: bool = False) -> str:
    """Natural Earth's land (vchart's ne_base.json, 5-40°E 53-75°N) for the map layer to cut
    the snow field to: [[ring, ...], ...] with rings flat [lon, lat, ...] snapped to `step`
    degrees (Natural Earth's own 0.002°; ~0.3 MB of JSON, ~90 kB gzipped). Lakes stay in: snow lies on their
    ice. everywhere: the far shores too (Estonia, Russia), for a weather layer sharing the
    map with the snow or the ice."""
    from .vchart import NE_BASE_FILE
    data = json.loads(NE_BASE_FILE.read_text())
    out = []
    for poly in data.get("land", ()):
        rings = []
        for flat in poly:
            pts: list[float] = []
            last = None
            for i in range(0, len(flat) - 1, 2):
                pt = (round(round(flat[i] / step) * step, 3), round(round(flat[i + 1] / step) * step, 3))
                if pt != last:
                    pts.extend(pt)
                    last = pt
            if len(pts) >= 6:
                rings.append(pts)
        if rings and (everywhere or not _abroad(rings[0])):
            out.append(rings)
    del data
    return json.dumps(out, separators=(",", ":"))


def in_season(ts: float) -> bool:
    """The map layer is listed from October to May."""
    return datetime.fromtimestamp(ts, timezone.utc).month not in (6, 7, 8, 9)


def register(registry, snow: SnowHistory) -> None:
    from .overlays import Overlay

    async def points(session, now: float) -> dict[str, Any]:
        return await asyncio.to_thread(snow.map_run)

    registry.register(Overlay(
        id="snow", title="Snow depth", kind="points", points=points, max_age=3 * 3600, refresh=3 * 3600,
        history=snow.history, history_info=snow.history_info, surface="land", lines=True,
        color="#93c5fd", icon="snow", group="top", opacity=1.0, min_zoom=3, valid_for=86400, frame_ms=700,
        bounds=(55.0, 4.5, 71.3, 31.6), attribution=ATTRIBUTION, season=in_season,
        note="Snow on the ground at FMI, SMHI and MET Norway stations, once a day, against the usual for the date. Tap one for its history.",
    ))
