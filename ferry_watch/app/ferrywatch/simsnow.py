"""Made-up FMI and SMHI snow depth answers for the simulator, so the snow history can be
tried offline. Each station gets a simple snow model: a daily temperature from its
latitude, distance from the sea and a winter mood shared by all stations that season
(some winters are hard, some are mild), slowly warming over the decades, with snowfall on
random wet days below freezing and melt above it.
"""

from __future__ import annotations

import json
import os
import math
import random
from datetime import date, datetime, timedelta, timezone
from functools import lru_cache
from typing import Any

from .snow import FMI_WFS, FROST, SMHI, season_of

# (fmisid, name, lat, lon, inland 0..1)
FI = [
    (100971, "Helsinki Kaisaniemi", 60.1753, 24.9447, 0.1), (100968, "Vantaa Helsinki-Vantaa airport", 60.3267, 24.9566, 0.35),
    (100996, "Helsinki Harmaja", 60.1052, 24.9759, 0.0), (101004, "Kirkkonummi Mäkiluoto", 59.9203, 24.3504, 0.0),
    (100976, "Espoo Tapiola", 60.1781, 24.7876, 0.15), (101533, "Lohja Porla", 60.2443, 24.0491, 0.45),
    (100946, "Hanko Russarö", 59.7728, 22.9483, 0.0), (100951, "Hanko Tvärminne", 59.8443, 23.2489, 0.05),
    (100974, "Raasepori Jussarö", 59.8205, 23.5722, 0.0), (101065, "Turku Artukainen", 60.5143, 22.2626, 0.25),
    (100949, "Parainen Utö", 59.7795, 21.3744, 0.0), (100907, "Mariehamn airport", 60.1222, 19.9033, 0.05),
    (101039, "Porvoo Kilpilahti", 60.3037, 25.5491, 0.2), (101030, "Kotka Rankki", 60.3754, 26.9614, 0.0),
    (101191, "Hamina Haapasaari", 60.2878, 27.1844, 0.0), (101256, "Lappeenranta airport", 61.0446, 28.1442, 0.7),
    (101118, "Jokioinen observatory", 60.8139, 23.4986, 0.65), (101124, "Tampere Härmälä", 61.4197, 23.7477, 0.75),
    (101339, "Jyväskylä airport", 62.3995, 25.6781, 0.9), (101267, "Pori airport", 61.4617, 21.7999, 0.3),
    (101481, "Vaasa airport", 63.0506, 21.7584, 0.3), (101570, "Kuopio Savilahti", 62.8920, 27.6340, 0.9),
    (101632, "Joensuu airport", 62.6629, 29.6075, 0.95), (101786, "Oulu airport", 64.9315, 25.3546, 0.4),
    (101608, "Kajaani airport", 64.2853, 27.6924, 0.95), (101920, "Rovaniemi airport", 66.5640, 25.8303, 0.8),
    (101932, "Sodankylä Tähtelä", 67.3668, 26.6290, 1.0), (102016, "Enontekiö Kilpisjärvi", 69.0435, 20.7836, 1.0),
    (102035, "Utsjoki Kevo", 69.7568, 27.0118, 1.0),
]
# (id, name, lat, lon, inland, active, from year)
SE = [
    (98230, "Stockholm-Observatoriekullen A", 59.3417, 18.0549, 0.15, True, 2025),
    (98210, "Stockholm", 59.3420, 18.0575, 0.15, False, 1950),
    (97400, "Arlanda", 59.6269, 17.9545, 0.4, True, 1960),
    (97510, "Uppsala", 59.8586, 17.6253, 0.4, True, 1950), (99280, "Svenska Högarna", 59.4428, 19.5052, 0.0, True, 1960),
    (107420, "Gävle", 60.6680, 17.1680, 0.25, True, 1955), (127380, "Sundsvall", 62.4000, 17.3500, 0.3, True, 1955),
    (140480, "Umeå flygplats", 63.7910, 20.2860, 0.3, True, 1958), (86340, "Norrköping", 58.5833, 16.1500, 0.3, True, 1955),
    (78400, "Visby", 57.6727, 18.3446, 0.05, True, 1950), (71420, "Göteborg", 57.7156, 11.9925, 0.1, True, 1950),
    (53430, "Lund", 55.7047, 13.1910, 0.2, True, 1950), (95130, "Karlstad", 59.3600, 13.4700, 0.6, True, 1960),
    (105370, "Falun", 60.6200, 15.6100, 0.8, True, 1955), (65090, "Växjö", 56.8700, 14.8000, 0.7, True, 1960),
    (134110, "Östersund", 63.1970, 14.4800, 1.0, True, 1955), (162860, "Luleå", 65.5436, 22.1113, 0.3, True, 1958),
    (180940, "Kiruna", 67.8215, 20.3368, 1.0, True, 1955),
]


def _mood(y: int) -> tuple[float, float]:
    """A winter's (temperature offset, snowfall factor), the same for every station."""
    r = random.Random(y * 7919)
    return r.gauss(0, 2.2), max(0.3, r.gauss(1.0, 0.35))


@lru_cache(maxsize=64)
def _season(key: int, lat: float, inland: float, y: int) -> tuple[int, ...]:
    """Snow depth (cm, -1 = none on the ground) for each day of season y from 1 July."""
    r = random.Random(key * 1009 + y)
    off, wet = _mood(y)
    warm = 0.025 * (y - 1990)
    mean = 9.5 - 0.65 * (lat - 59.5) - 2.2 * inland + warm + off
    amp = 10.5 + 4 * inland
    depth = 0.0
    out = []
    for d in range(366):
        t = mean + amp * math.cos(2 * math.pi * (d - 20) / 365) + r.gauss(0, 3.2)
        if r.random() < 0.38:
            p = r.expovariate(1 / 1.9) * wet * (1.2 if inland > 0.5 else 1.0)
            if t < 0.5:
                depth += p * 1.1
        if t > 0:
            depth = max(0.0, depth - 0.45 * t - (0.6 if d > 250 else 0.0))
        else:
            depth *= 0.997  # settling
        out.append(round(depth) if depth >= 0.5 else -1)
    return tuple(out)


def _depth(key: int, lat: float, inland: float, d: date) -> int:
    y = season_of(d)
    return _season(key, lat, inland, y)[(d - date(y, 7, 1)).days]


def sim_today() -> date:
    """The simulator's today: FW_FAKE_SNOW_TODAY (YYYY-MM-DD) to try a snowy day."""
    fixed = os.environ.get("FW_FAKE_SNOW_TODAY")
    return date.fromisoformat(fixed) if fixed else datetime.now(timezone.utc).date()


_today = sim_today


def _fmi(params: list[tuple[str, str]]) -> str:
    p = dict(params)
    start = date.fromisoformat(p["starttime"][:10])
    end = min(date.fromisoformat(p["endtime"][:10]), _today() - timedelta(days=1))  # FMI's daily values come in the next day
    if (end - start).days > 200:
        raise ValueError("simulated: too long")
    days = [start + timedelta(days=k) for k in range((end - start).days + 1)]
    times = [int(datetime(d.year, d.month, d.day, tzinfo=timezone.utc).timestamp()) for d in days]
    locs, pts, rows, vals = [], [], [], []
    w, so, e, n = (float(v) for v in p.get("bbox", "0,0,99,99").split(","))
    for fmisid, name, lat, lon, inland in FI:
        if not (so <= lat < n and w <= lon <= e):
            continue
        # Some stations start later (Lohja in 1971), and the odd day goes unmeasured.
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
            vals.append("NaN " if late or gone else f"{_depth(fmisid, lat, inland, d):.1f} ")
    return ('<?xml version="1.0" encoding="UTF-8"?><wfs:FeatureCollection xmlns:wfs="http://www.opengis.net/wfs/2.0" '
            'xmlns:gml="http://www.opengis.net/gml/3.2" xmlns:xlink="http://www.w3.org/1999/xlink" '
            'xmlns:gmlcov="http://www.opengis.net/gmlcov/1.0" xmlns:swe="http://www.opengis.net/swe/2.0" '
            'xmlns:target="http://xml.fmi.fi/namespace/om/atmosphericfeatures/1.1"><wfs:member>'
            + "".join(locs) + "".join(pts) +
            '<gmlcov:MultiPointCoverage><gmlcov:positions>' + "\n".join(rows) + '</gmlcov:positions>'
            '<gml:doubleOrNilReasonTupleList>' + "\n".join(vals) + '</gml:doubleOrNilReasonTupleList>'
            '<swe:field name="snow"/></gmlcov:MultiPointCoverage></wfs:member></wfs:FeatureCollection>')


# (id, name, lat, lon, inland, from year)
NO = [
    (18700, "OSLO - BLINDERN", 59.9423, 10.72, 0.5, 1937), (50540, "BERGEN - FLORIDA", 60.383, 5.3327, 0.0, 1949),
    (69100, "VÆRNES", 63.4597, 10.9298, 0.3, 1950), (90450, "TROMSØ", 69.6537, 18.9373, 0.1, 1950),
    (98550, "VARDØ RADIO", 70.3707, 31.0963, 0.0, 1955), (25830, "FINSEVATN", 60.5937, 7.5277, 1.0, 1955),
    (39040, "KJEVIK", 58.1999, 8.0767, 0.1, 1950), (93700, "KAUTOKEINO", 69.0105, 23.0367, 1.0, 1955),
    (10380, "RØROS LUFTHAVN", 62.5779, 11.3456, 1.0, 1950),
]


def _frost(url: str, params: Any, auth: str | None) -> str:
    if not auth:
        raise ValueError("simulated: Frost needs a client ID")
    p = dict(params)
    if url.endswith("/sources/v0.jsonld"):
        return json.dumps({"data": [{"id": f"SN{sid}", "name": name, "geometry": {"@type": "Point", "coordinates": [lon, lat]},
                                     "validFrom": f"{y0}-01-01T00:00:00.000Z"} for sid, name, lat, lon, _, y0 in NO]})
    a, b = (date.fromisoformat(x[:10]) for x in p["referencetime"].split("/"))
    b = min(b, _today() + timedelta(days=1))
    rows = []
    for ref in p["sources"].split(","):
        sid = int(ref[2:])
        st = next((n for n in NO if n[0] == sid), None)
        if not st:
            continue
        d = max(a, date(1950, 7, 1))
        while d < b:
            v = _depth(sid, st[2] + (3 if st[4] > 0.8 else 0), st[4], d)
            rows.append({"sourceId": f"SN{sid}:0", "referenceTime": f"{d.isoformat()}T06:00:00.000Z",
                         "observations": [{"elementId": "surface_snow_thickness", "value": v, "unit": "cm", "timeResolution": "P1D"}]})
            d += timedelta(days=1)
    return json.dumps({"data": rows})


def _smhi_list() -> dict[str, Any]:
    ms = lambda y: int(datetime(y, 1, 1, tzinfo=timezone.utc).timestamp() * 1000)  # noqa: E731
    now = int(datetime.now(timezone.utc).timestamp() * 1000)
    return {"key": "8", "title": "Snödjup", "station": [
        {"id": sid, "name": name, "latitude": lat, "longitude": lon, "active": active,
         "from": ms(y0), "to": now if active else ms(2025)} for sid, name, lat, lon, _, active, y0 in SE]}


def _smhi_csv(sid: int, period: str) -> str:
    st = next(s for s in SE if s[0] == sid)
    _, name, lat, lon, inland, active, y0 = st
    today = _today()
    if period == "latest-months":
        start, end = today - timedelta(days=120), today
    else:
        start, end = date(max(y0, 1950), 7, 1), (today - timedelta(days=90)) if active else date(2025, 1, 31)
    lines = ["Stationsnamn;Stationsnummer;Stationsnät;Mäthöjd (meter över marken)", f"{name};{sid};SMHIs stationsnät;0.0", "",
             "Parameternamn;Beskrivning;Enhet", "Snödjup;momentanvärde, 1 gång/dygn, kl 06;meter", "",
             "Datum;Tid (UTC);Snödjup;Kvalitet;;Tidsutsnitt:"]
    d = start
    key = 98230 if sid in (98210, 98230) else sid  # the old and new Stockholm see the same snow
    while d <= end:
        # Östersund reads like a hill station: twice a month before 1990 and now and then
        # in 2018-2024, as some real SMHI stations do.
        sparse = sid == 134110 and ((d.year < 1990 and d.day not in (1, 15))
                                    or (2018 <= d.year <= 2024 and (d.toordinal() * 7) % 11 > 2))
        if (d.toordinal() + sid) % 53 and not sparse:
            v = max(0, _depth(key, lat, inland, d))
            lines.append(f"{d.isoformat()};06:00:00;{v / 100:.2f};G;;")
        d += timedelta(days=1)
    return "\n".join(lines) + "\n"


async def fake_get(url: str, params: Any = None, auth: str | None = None) -> str:
    if url.startswith(FROST):
        return _frost(url, params, auth)
    if url == FMI_WFS:
        return _fmi(params)
    if url == f"{SMHI}.json":
        return json.dumps(_smhi_list())
    if url.startswith(f"{SMHI}/station/"):
        parts = url[len(SMHI):].split("/")  # /station/<id>/period/<period>/data.csv
        return _smhi_csv(int(parts[2]), parts[4])
    raise ValueError(f"simulated: no {url}")
