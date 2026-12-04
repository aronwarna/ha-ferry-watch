"""Made-up FMI, SMHI and ERA5 answers for the simulator, so the climate history can be
tried offline. Each station gets a simple weather model: a yearly cycle from its latitude
and distance from the sea, a mood shared by all stations each month (some months are hot
or cold everywhere), slow warming (a little until 1980, faster since), day-to-day weather
that lingers for a few days, rain on about every other day, and wind and sunshine.
FMI's snow depth comes from the snow simulator, so both views tell the same winters.
"""

from __future__ import annotations

import asyncio

import json
import math
import random
from datetime import date, datetime, timedelta, timezone
from functools import lru_cache
from typing import Any

from . import simsnow
from .climate import ERA5, FMI_WFS, FMI_DAILY, FMI_MONTHLY, SMHI

FI = simsnow.FI
# Old Finnish records (monthly, from FMI): fmisid -> first year
FI_OLD = {100971: 1844, 101065: 1880, 101339: 1883, 101786: 1890}
# (id, name, lat, lon, inland, active, daily from, monthly from)
SE = [
    (98210, "Stockholm-Observatoriekullen", 59.3417, 18.0549, 0.15, False, 1756, 1756),
    (98230, "Stockholm-Observatoriekullen A", 59.3417, 18.0549, 0.15, True, 2024, 2024),
    (97510, "Uppsala", 59.8586, 17.6253, 0.4, True, 1860, 1722),
    (53430, "Lund", 55.7047, 13.1910, 0.2, True, 1860, 1753),
    (71420, "Göteborg A", 57.7156, 11.9925, 0.1, True, 1900, 1860),
    (99280, "Svenska Högarna A", 59.4428, 19.5052, 0.0, True, 1951, 1951),
    (78400, "Visby", 57.6727, 18.3446, 0.05, True, 1900, 1900),
    (127380, "Sundsvall", 62.4000, 17.3500, 0.3, True, 1950, 1890),
    (140480, "Umeå flygplats", 63.7910, 20.2860, 0.3, True, 1950, 1890),
    (134110, "Östersund", 63.1970, 14.4800, 1.0, True, 1950, 1890),
    (180940, "Kiruna flygplats", 67.8222, 20.3364, 1.0, True, 1957, 1957),
]


def _warming(y: float) -> float:
    if y < 1900:
        return -0.9 + 0.001 * (y - 1750)
    if y < 1980:
        return -0.75 + 0.008 * (y - 1900)
    return -0.11 + 0.045 * (y - 1980)


@lru_cache(maxsize=512)
def _mood(y: int, m: int) -> float:
    r = random.Random(y * 131 + m)
    return r.gauss(0, 2.4 if m in (12, 1, 2, 3) else 1.2)


@lru_cache(maxsize=96)
def _year(sid: int, lat: float, inland: float, y: int) -> tuple[tuple[float, ...], ...]:
    """(mean, low, high, rain mm, max wind, max gust, sunshine h) for each day of year y."""
    r = random.Random(sid * 7907 + y)
    n = 366 if y % 4 == 0 and (y % 100 or y % 400 == 0) else 365
    base = 8.0 - 0.7 * (lat - 59.5) - 1.6 * inland + _warming(y)
    amp = 10.0 + 4.0 * inland + 0.25 * (lat - 59.5)
    out = []
    wx = 0.0
    d0 = date(y, 1, 1)
    for k in range(n):
        d = d0 + timedelta(days=k)
        wx = 0.7 * wx + r.gauss(0, 2.0 + inland)
        t = base - amp * math.cos(2 * math.pi * (k - 22) / 365) + _mood(y, d.month) + wx
        spread = 3.0 + 3.5 * inland + (2.0 if 120 < k < 240 else 0.0)
        lo = t - spread * (0.5 + 0.3 * r.random())
        hi = t + spread * (0.5 + 0.35 * r.random())
        rain = r.expovariate(1 / 3.6) if r.random() < 0.45 else 0.0
        wind = max(2.0, r.gauss(7.0 + 3.5 * (1 - inland) + (1.5 if k < 80 or k > 300 else 0), 2.6))
        gust = wind * (1.45 + 0.25 * r.random())
        day_len = 12 + (6 + 0.6 * (lat - 59.5)) * math.cos(2 * math.pi * (k - 172) / 365)
        sun = max(0.0, day_len * (0.2 + 0.6 * r.random()) * (0.4 if rain > 1 else 1.0))
        out.append((round(t, 1), round(lo, 1), round(hi, 1), round(rain, 1), round(wind, 1), round(gust, 1), round(sun * 3600)))
    return tuple(out)


def _day(sid: int, lat: float, inland: float, d: date) -> tuple[float, ...]:
    return _year(sid, lat, inland, d.year)[(d - date(d.year, 1, 1)).days]


def _today() -> date:
    return simsnow.sim_today()


# --- FMI ------------------------------------------------------------------------------

def _fmi_daily(p: dict[str, str]) -> str:
    start = date.fromisoformat(p["starttime"][:10])
    end = min(date.fromisoformat(p["endtime"][:10]), _today() - timedelta(days=1))  # FMI's daily values come in the next day
    if (end - start).days > 100:
        raise ValueError("simulated: too long")
    names = p["parameters"].split(",")
    days = [start + timedelta(days=k) for k in range((end - start).days + 1)]
    times = [int(datetime(d.year, d.month, d.day, tzinfo=timezone.utc).timestamp()) for d in days]
    locs, pts, rows, vals = [], [], [], []
    w, so, e, n = (float(v) for v in p.get("bbox", "0,0,99,99").split(","))
    for fmisid, name, lat, lon, inland in FI:
        if not (so <= lat < n and w <= lon <= e):
            continue
        locs.append(f'<target:member><target:Location gml:id="obsloc-fmisid-{fmisid}-pos">'
                    f'<gml:identifier codeSpace="http://xml.fmi.fi/namespace/stationcode/fmisid">{fmisid}</gml:identifier>'
                    f'<gml:name codeSpace="http://xml.fmi.fi/namespace/locationcode/name">{name}</gml:name>'
                    f'<target:representativePoint xlink:href="#point-{fmisid}"/></target:Location></target:member>')
        pts.append(f'<gml:pointMember><gml:Point gml:id="point-{fmisid}" srsDimension="2">'
                   f"<gml:pos>{lat:.5f} {lon:.5f} </gml:pos></gml:Point></gml:pointMember>")
        for d, ts in zip(days, times):
            rows.append(f"{lat:.5f} {lon:.5f}  {ts} ")
            late = fmisid in (101533, 101004) and d.year < 1971
            gone = (d.toordinal() * 31 + fmisid) % 97 == 0
            t, lo, hi, rain = _day(fmisid, lat, inland, d)[:4]
            row = []
            for nm in names:
                if late or gone:
                    row.append("NaN")
                elif nm == "tday":
                    row.append(f"{t:.1f}")
                elif nm == "tmin":
                    row.append(f"{lo:.1f}")
                elif nm == "tmax":
                    row.append(f"{hi:.1f}")
                elif nm == "rrday":
                    row.append(f"{rain:.1f}" if rain >= 0.05 else "-1.0")
                elif nm == "snow":
                    row.append(f"{simsnow._depth(fmisid, lat, inland, d):.1f}")
                else:
                    row.append("NaN")
            vals.append(" ".join(row) + " ")
    fields = "".join(f'<swe:field name="{nm}"/>' for nm in names)
    return ('<?xml version="1.0" encoding="UTF-8"?><wfs:FeatureCollection xmlns:wfs="http://www.opengis.net/wfs/2.0" '
            'xmlns:gml="http://www.opengis.net/gml/3.2" xmlns:xlink="http://www.w3.org/1999/xlink" '
            'xmlns:gmlcov="http://www.opengis.net/gmlcov/1.0" xmlns:swe="http://www.opengis.net/swe/2.0" '
            'xmlns:target="http://xml.fmi.fi/namespace/om/atmosphericfeatures/1.1"><wfs:member>'
            + "".join(locs) + "".join(pts) +
            '<gmlcov:MultiPointCoverage><gmlcov:positions>' + "\n".join(rows) + '</gmlcov:positions>'
            '<gml:doubleOrNilReasonTupleList>' + "\n".join(vals) + '</gml:doubleOrNilReasonTupleList>'
            + fields + '</gmlcov:MultiPointCoverage></wfs:member></wfs:FeatureCollection>')


def _month_values(sid: int, lat: float, inland: float, y: int) -> list[tuple[float, float]]:
    days = _year(sid, lat, inland, y)
    out = []
    k = 0
    for m in range(1, 13):
        n = (date(y + (m == 12), m % 12 + 1, 1) - date(y, m, 1)).days
        chunk = days[k:k + n]
        k += n
        out.append((round(sum(c[0] for c in chunk) / n, 1), round(sum(c[3] for c in chunk), 1)))
    return out


def _fmi_monthly(p: dict[str, str]) -> str:
    fmisid = int(p["fmisid"])
    y0, y1 = int(p["starttime"][:4]), int(p["endtime"][:4])
    if y1 - y0 > 7:  # FMI answered 7 years at once and refused 10
        raise _bad()
    st = next((s for s in FI if s[0] == fmisid), None)
    first = FI_OLD.get(fmisid)
    els = []
    if st and first:
        for y in range(max(y0, first), y1 + 1):
            for m, (t, r) in enumerate(_month_values(fmisid, st[2], st[4], y), start=1):
                for nm, v in (("rrmon", r), ("tmon", t)):
                    els.append(f"<wfs:member><BsWfs:BsWfsElement><BsWfs:Location><gml:Point><gml:pos>{st[2]} {st[3]}</gml:pos></gml:Point></BsWfs:Location>"
                               f"<BsWfs:Time>{y}-{m:02d}-01T00:00:00Z</BsWfs:Time><BsWfs:ParameterName>{nm}</BsWfs:ParameterName>"
                               f"<BsWfs:ParameterValue>{v}</BsWfs:ParameterValue></BsWfs:BsWfsElement></wfs:member>")
    return ('<?xml version="1.0" encoding="UTF-8"?><wfs:FeatureCollection xmlns:wfs="http://www.opengis.net/wfs/2.0" '
            'xmlns:gml="http://www.opengis.net/gml/3.2" xmlns:BsWfs="http://xml.fmi.fi/schema/wfs/2.0">' + "".join(els) + "</wfs:FeatureCollection>")


def _bad():
    import aiohttp
    from yarl import URL

    info = aiohttp.RequestInfo(URL("https://opendata.fmi.fi/wfs"), "GET", {}, URL("https://opendata.fmi.fi/wfs"))  # type: ignore[arg-type]
    return aiohttp.ClientResponseError(info, (), status=400, message="simulated: too long a time span")


# --- SMHI -----------------------------------------------------------------------------

def _smhi_list() -> dict[str, Any]:
    ms = lambda y: int(datetime(y, 1, 1, tzinfo=timezone.utc).timestamp() * 1000)  # noqa: E731
    now = int(datetime.now(timezone.utc).timestamp() * 1000)
    return {"key": "2", "title": "Lufttemperatur", "station": [
        {"id": sid, "name": name, "latitude": lat, "longitude": lon, "active": active,
         "from": ms(d0), "to": now if active else ms(2024)} for sid, name, lat, lon, _, active, d0, _m in SE]}


def _not_found():
    import aiohttp
    from yarl import URL

    info = aiohttp.RequestInfo(URL(SMHI), "GET", {}, URL(SMHI))  # type: ignore[arg-type]
    return aiohttp.ClientResponseError(info, (), status=404, message="simulated: no such data")


def _smhi_csv(param: int, sid: int, period: str) -> str:
    st = next(s for s in SE if s[0] == sid)
    _, name, lat, lon, inland, active, d0, m0 = st
    key = 98230 if sid in (98210, 98230) else sid
    today = _today()
    end = today - timedelta(days=90) if active else date(2024, 3, 31)
    if period == "latest-months":
        if not active or param in (22, 23):
            raise _not_found()
        start, end = today - timedelta(days=120), today - timedelta(days=1)
    else:
        start = date(m0 if param in (22, 23) else d0, 1, 1)
    if start > end:
        raise _not_found()
    lines = ["Stationsnamn;Stationsnummer;Stationsnät;Mäthöjd (meter över marken)", f"{name};{sid};SMHIs stationsnät;2.0", "",
             "Parameternamn;Beskrivning;Enhet", "x;y;z", "",
             "Från Datum Tid (UTC);Till Datum Tid (UTC);Representativ månad;Värde;Kvalitet;;Tidsutsnitt:"]
    if param in (22, 23):
        for y in range(start.year, end.year + 1):
            for m, (t, r) in enumerate(_month_values(key, lat, inland, y), start=1):
                if date(y, m, 28) > end:
                    break
                lines.append(f"{y}-{m:02d}-01 00:00:01;{y}-{m:02d}-28 00:00:00;{y}-{m:02d};{t if param == 22 else r};G;;")
    else:
        col = {2: 0, 19: 1, 20: 2, 5: 3}[param]
        d = start
        while d <= end:
            if (d.toordinal() + sid) % 61:
                v = _day(key, lat, inland, d)[col]
                lines.append(f"{d.isoformat()} 00:00:01;{d.isoformat()} 23:59:59;{d.isoformat()};{v};G;;")
            d += timedelta(days=1)
    return "\n".join(lines) + "\n"


# --- ERA5 -----------------------------------------------------------------------------

def _era(p: dict[str, str]) -> str:
    lat, lon = float(p["latitude"]), float(p["longitude"])
    start, end = date.fromisoformat(p["start_date"]), date.fromisoformat(p["end_date"])
    sid = int(abs(lat * 1000 + lon * 7)) % 100000
    times, w, g, s = [], [], [], []
    d = start
    while d <= end:
        row = _day(sid, lat, 0.3, d)
        times.append(d.isoformat())
        w.append(row[4])
        g.append(row[5])
        s.append(row[6])
        d += timedelta(days=1)
    return json.dumps({"latitude": lat, "longitude": lon, "daily": {"time": times, "wind_speed_10m_max": w,
                                                                    "wind_gusts_10m_max": g, "sunshine_duration": s}})


async def fake_get(url: str, params: Any = None, auth: str | None = None) -> str:
    # Made up in a thread, as a real answer comes over the network: years of synthetic days
    # take a while, and on the main loop they showed up as the sim's own stalls.
    return await asyncio.to_thread(_fake_answer, url, params)


def _fake_answer(url: str, params: Any = None) -> str:
    p = dict(params or [])
    if url == FMI_WFS:
        if p.get("storedquery_id") == FMI_DAILY:
            return _fmi_daily(p)
        if p.get("storedquery_id") == FMI_MONTHLY:
            return _fmi_monthly(p)
    if url == f"{SMHI}/2.json":
        return json.dumps(_smhi_list())
    if url.startswith(f"{SMHI}/"):
        parts = url[len(SMHI) + 1:].split("/")  # <param>/station/<id>/period/<period>/data.csv
        return _smhi_csv(int(parts[0]), int(parts[2]), parts[4])
    if url == ERA5:
        return _era(p)
    raise ValueError(f"simulated: no {url}")
