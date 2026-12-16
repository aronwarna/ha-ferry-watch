"""Simulator stand-ins (FW_SIMULATE=1) for the weather stations and harbours: FMI
multipointcoverage answers and an Overpass answer in their documented formats, with
made-up values. Kept apart from simulate.py, whose chart part is edited elsewhere.
"""

from __future__ import annotations

import math
import time
from datetime import datetime
from typing import Any

# (fmisid, name, lat, lon, typical wind m/s); one inland station to show it's left out.
SIM_STATIONS = [
    (100997, "Kirkkonummi Mäkiluoto", 59.9198, 24.3502, 8.0), (100996, "Helsinki Harmaja", 60.1051, 24.9754, 7.0),
    (100971, "Helsinki Kaivopuisto", 60.1533, 24.9570, 5.0), (101022, "Porvoo Kalbådagrund", 59.9861, 25.5989, 9.5),
    (101039, "Loviisa Orrengrund", 60.2744, 26.4448, 7.5), (101042, "Kotka Haapasaari", 60.2878, 27.1849, 8.5),
    (100932, "Hanko Russarö", 59.7737, 22.9480, 9.0), (100965, "Raasepori Jussarö", 59.8209, 23.5718, 8.0),
    (100969, "Inkoo Bågaskär", 59.9311, 24.0140, 8.5), (100908, "Parainen Utö", 59.7791, 21.3745, 11.0),
    (100921, "Kökar Bogskär", 59.5032, 20.3500, 12.0), (100928, "Kumlinge kirkonkylä", 60.2614, 20.7506, 6.0),
    (100909, "Lemland Nyhamn", 59.9589, 19.9536, 10.0), (101059, "Kustavi Isokari", 60.7195, 21.0262, 9.0),
    (101061, "Rauma Kylmäpihlaja", 61.1450, 21.3036, 9.5), (101267, "Pori Tahkoluoto", 61.6276, 21.3833, 8.5),
    (101268, "Kristiinankaupunki Majakka", 62.2027, 21.1730, 8.0), (101481, "Mustasaari Valassaaret", 63.4342, 21.0681, 10.0),
    (101661, "Kokkola Tankar", 63.9519, 22.8492, 9.0), (101673, "Kalajoki Ulkokalla", 64.3290, 23.4483, 10.5),
    (101784, "Hailuoto Marjaniemi", 65.0401, 24.5590, 9.0), (101846, "Kemi Ajos", 65.6720, 24.5160, 7.0),
    (101339, "Jyväskylä lentoasema", 62.3997, 25.6783, 3.0),
]
SIM_WAVE = [(134221, "Suomenlahti aaltopoiju", 59.9650, 25.2350)]
SIM_SEA = [(132310, "Helsinki Kaivopuisto", 60.1533, 24.9564), (134253, "Hanko Pikku Kolalahti", 59.8225, 22.9765)]


def _params(params: dict[str, Any]) -> tuple[list[str], float, int]:
    names = [p for p in str(params.get("parameters", "")).split(",") if p]
    start = datetime.fromisoformat(str(params.get("starttime")).replace("Z", "+00:00")).timestamp()
    return names, start, int(params.get("timestep", 10)) * 60


def _value(name: str, fmisid: int, base: float, lat: float, ts: float) -> float:
    phase = fmisid % 17
    drift = math.sin(ts / 9000 + phase)
    gusty = 1.0 + 0.15 * math.sin(ts / 1300 + phase)
    if name == "windspeedms":
        return max(0.0, base * gusty + 2.5 * drift)
    if name == "windgust":
        return max(0.0, base * gusty + 2.5 * drift) * 1.4 + 1
    if name == "winddirection":
        return (210 + 40 * drift + phase * 3) % 360
    if name == "temperature":
        return 9.5 - (lat - 60) * 1.5 + 1.2 * math.sin(ts / 14000)
    if name == "WaveHs":  # built by Kalbådagrund's wind, two hours later
        ws = _value("windspeedms", 101022, 9.5, lat, ts - 7200)
        return 0.15 + 0.011 * ws ** 2
    if name in ("TWATER", "TW_PT1H_AVG"):
        return 11.8 - (lat - 60) * 1.2
    return math.nan


def fake_multipoint(params: dict[str, Any], now: float | None = None) -> str:
    """An FMI multipointcoverage answer for the asked stored query, parameters and times."""
    query = str(params.get("storedquery_id", ""))
    if "wave" in query:
        sites = [(f, n, la, lo, 0.0) for f, n, la, lo in SIM_WAVE]
    elif "mareograph" in query:
        sites = [(f, n, la, lo, 0.0) for f, n, la, lo in SIM_SEA]
    else:
        sites = SIM_STATIONS
    names, start, step = _params(params)
    now = now or time.time()
    if params.get("fmisid"):  # one station asked by its id
        sites = [s for s in sites if s[0] == int(params["fmisid"])]
    if params.get("endtime"):
        now = min(now, datetime.fromisoformat(str(params["endtime"]).replace("Z", "+00:00")).timestamp() + 1)
    first = start - start % step + step
    times = [t for t in range(int(first), int(now), step)]
    locations, points, rows, values = [], [], [], []
    for fmisid, name, lat, lon, base in sites:
        locations.append(
            f'<target:member><target:Location gml:id="obsloc-fmisid-{fmisid}-pos">'
            f'<gml:identifier codeSpace="http://xml.fmi.fi/namespace/stationcode/fmisid">{fmisid}</gml:identifier>'
            f'<gml:name codeSpace="http://xml.fmi.fi/namespace/locationcode/name">{name}</gml:name>'
            f'<gml:name codeSpace="http://xml.fmi.fi/namespace/locationcode/geoid">-{fmisid}</gml:name>'
            f'<target:representativePoint xlink:href="#point-{fmisid}"/>'
            f'<target:region codeSpace="http://xml.fmi.fi/namespace/location/region">Sim</target:region>'
            "</target:Location></target:member>")
        points.append(f'<gml:pointMember><gml:Point gml:id="point-{fmisid}" srsDimension="2" '
                      'srsName="http://www.opengis.net/def/crs/EPSG/0/4258">'
                      f"<gml:name>{name}</gml:name><gml:pos>{lat:.5f} {lon:.5f} </gml:pos></gml:Point></gml:pointMember>")
        for ts in times:
            rows.append(f"{lat:.5f} {lon:.5f}  {ts} ")
            vals = []
            for p in names:
                v = _value(p, fmisid, base, lat, ts)
                # Some stations have no gust sensor, and the odd value goes missing.
                if (p == "windgust" and fmisid == 100928) or (ts // step + fmisid) % 23 == 0:
                    v = math.nan
                vals.append("NaN" if math.isnan(v) else f"{v:.1f}")
            values.append(" ".join(vals) + " ")
    fields = "".join(f'<swe:field name="{p}" xlink:href="https://opendata.fmi.fi/meta?param={p}"/>' for p in names)
    return (
        '<?xml version="1.0" encoding="UTF-8"?>'
        '<wfs:FeatureCollection timeStamp="2026-10-19T08:41:12Z" numberMatched="1" numberReturned="1" '
        'xmlns:wfs="http://www.opengis.net/wfs/2.0" xmlns:gml="http://www.opengis.net/gml/3.2" '
        'xmlns:xlink="http://www.w3.org/1999/xlink" xmlns:om="http://www.opengis.net/om/2.0" '
        'xmlns:omso="http://inspire.ec.europa.eu/schemas/omso/3.0" xmlns:sam="http://www.opengis.net/sampling/2.0" '
        'xmlns:sams="http://www.opengis.net/samplingSpatial/2.0" xmlns:gmlcov="http://www.opengis.net/gmlcov/1.0" '
        'xmlns:swe="http://www.opengis.net/swe/2.0" xmlns:target="http://xml.fmi.fi/namespace/om/atmosphericfeatures/1.1">'
        '<wfs:member><omso:GridSeriesObservation gml:id="obs-obs-1-1">'
        '<om:featureOfInterest><sams:SF_SpatialSamplingFeature gml:id="sampling-feature-1-1-fmisid">'
        '<sam:sampledFeature><target:LocationCollection gml:id="sampled-target-1-1">'
        + "".join(locations) +
        '</target:LocationCollection></sam:sampledFeature>'
        '<sams:shape><gml:MultiPoint gml:id="mp-1-1-fmisid">' + "".join(points) + '</gml:MultiPoint></sams:shape>'
        '</sams:SF_SpatialSamplingFeature></om:featureOfInterest>'
        '<om:result><gmlcov:MultiPointCoverage gml:id="mpcv-1-1-fmisid"><gml:domainSet>'
        '<gmlcov:SimpleMultiPoint gml:id="mp-1-1-fmisid" srsDimension="3" '
        'srsName="http://xml.fmi.fi/gml/crs/compoundCRS.php?crs=4258&amp;time=unixtime">'
        '<gmlcov:positions>' + "\n".join(rows) + '</gmlcov:positions></gmlcov:SimpleMultiPoint></gml:domainSet>'
        '<gml:rangeSet><gml:DataBlock><gml:rangeParameters/><gml:doubleOrNilReasonTupleList>'
        + "\n".join(values) +
        '</gml:doubleOrNilReasonTupleList></gml:DataBlock></gml:rangeSet>'
        '<gml:coverageFunction><gml:CoverageMappingRule><gml:ruleDefinition>Linear</gml:ruleDefinition>'
        '</gml:CoverageMappingRule></gml:coverageFunction>'
        '<gmlcov:rangeType><swe:DataRecord>' + fields + '</swe:DataRecord></gmlcov:rangeType>'
        '</gmlcov:MultiPointCoverage></om:result></omso:GridSeriesObservation></wfs:member></wfs:FeatureCollection>')


async def fake_stations_fetch(params: dict[str, Any]) -> str:
    return fake_multipoint(params)


def fake_overpass() -> dict[str, Any]:
    """An Overpass `out center tags` answer: harbours around Porkkala, the same marina mapped
    twice, and a lake marina inland (left out)."""
    return {"version": 0.6, "generator": "Overpass API (simulated)", "elements": [
        {"type": "way", "id": 1001, "center": {"lat": 59.9833, "lon": 24.425},
         "tags": {"leisure": "marina", "name": "Porkkalan Marina Dragesviken", "seamark:type": "harbour",
                  "seamark:harbour:category": "marina", "website": "https://www.example.fi/dragesviken",
                  "phone": "+358 9 123 4567", "fuel": "yes", "toilets": "yes", "shower": "yes", "sauna": "yes",
                  "electricity": "yes", "drinking_water": "yes", "waste_disposal": "yes", "restaurant": "yes",
                  "depth": "2.5"}},
        {"type": "node", "id": 2001, "lat": 59.9836, "lon": 24.4262,
         "tags": {"seamark:type": "harbour", "seamark:name": "Porkkalan Marina Dragesviken",
                  "seamark:small_craft_facility:category": "slipway;visitor_berth"}},
        {"type": "node", "id": 2002, "lat": 59.9330, "lon": 24.3800,
         "tags": {"seamark:type": "harbour", "name": "Rönnskär", "seamark:harbour:category": "marina_no_facilities",
                  "toilets": "yes", "sauna": "yes", "guest_berths": "6"}},
        {"type": "way", "id": 1002, "center": {"lat": 60.0480, "lon": 24.3810},
         "tags": {"leisure": "marina", "name": "Kantvikin venesatama", "fuel": "yes", "toilets": "yes",
                  "electricity": "yes", "slipway": "yes", "maxdraught": "1.8", "contact:website": "kantvik.example.fi"}},
        {"type": "way", "id": 1003, "center": {"lat": 60.0390, "lon": 24.5290},
         "tags": {"harbour": "yes", "name": "Upinniemen satama", "seamark:harbour:category": "naval"}},
        {"type": "way", "id": 1004, "center": {"lat": 60.2500, "lon": 24.0700},
         "tags": {"leisure": "marina", "name": "Lohjan satama"}},
    ]}


async def fake_overpass_fetch(query: str) -> dict[str, Any]:
    out = fake_overpass()
    # FW_FAKE_HARBOURS_N=120: a crowded coast like Helsinki's, for decluttering.
    import os, random
    rnd = random.Random(11)
    for i in range(int(os.environ.get("FW_FAKE_HARBOURS_N", "0") or 0)):
        tags = {"leisure": "marina", "name": f"Venesatama {i + 1}"}
        if rnd.random() < 0.5:
            tags.update(toilets="yes", fuel=rnd.choice(["yes", "no"]))
        out["elements"].append({"type": "node", "id": 50000 + i, "lat": rnd.uniform(59.95, 60.19),
                                "lon": rnd.uniform(24.30, 25.05), "tags": tags})
    return out


def fake_forecast(params: list[tuple[str, str]]) -> str:
    """An FMI point forecast answer (multipointcoverage, asked by latlon) for the wind
    layer: wind at each asked point for each hour, blended from the simulated stations
    nearby (as their readings will be), with a slow wave on top so the forecast and the
    stations differ by a little, as real ones do."""
    q = {}
    latlons = []
    for key, value in params:
        if key == "latlon":
            lat, lon = (float(v) for v in value.split(","))
            latlons.append((lat, lon))
        else:
            q[key] = value
    names = q["parameters"].split(",")
    start = int(datetime.fromisoformat(q["starttime"].replace("Z", "+00:00")).timestamp())
    end = int(datetime.fromisoformat(q["endtime"].replace("Z", "+00:00")).timestamp())
    step = int(q.get("timestep", 60)) * 60
    near = [s for s in SIM_STATIONS if s[2] < 61 and s[3] > 19.5]
    locations, points, rows, values = [], [], [], []
    for n, (lat, lon) in enumerate(latlons):
        geoid = 9000000 + n
        locations.append(
            f'<target:member><target:Location gml:id="forloc-geoid-{geoid}-pos">'
            f'<gml:identifier codeSpace="http://xml.fmi.fi/namespace/stationcode/geoid">{geoid}</gml:identifier>'
            f'<gml:name codeSpace="http://xml.fmi.fi/namespace/locationcode/name">{lat},{lon}</gml:name>'
            f'<target:representativePoint xlink:href="#point-{geoid}"/>'
            "</target:Location></target:member>")
        points.append(f'<gml:pointMember><gml:Point gml:id="point-{geoid}" srsDimension="2" '
                      'srsName="http://www.opengis.net/def/crs/EPSG/0/4258">'
                      f"<gml:pos>{lat:.5f} {lon:.5f} </gml:pos></gml:Point></gml:pointMember>")
        k = math.cos(math.radians(lat))
        weights = [(1 / (0.05 + (s[2] - lat) ** 2 + ((s[3] - lon) * k) ** 2), s) for s in near]
        total = sum(w for w, _ in weights)
        for ts in range(start, end + 1, step):
            u = v = ms = gust = 0.0
            for w, (fmisid, _, slat, _, base) in weights:
                s_ms = _value("windspeedms", fmisid, base, slat, ts)
                d = math.radians(_value("winddirection", fmisid, base, slat, ts))
                ms += w * s_ms
                gust += w * _value("windgust", fmisid, base, slat, ts)
                u += w * math.sin(d)
                v += w * math.cos(d)
            wave = 1.2 * math.sin(lon * 1.3 + (ts - start) / 20000)
            ms = max(0.0, ms / total + wave)
            out = {"WindSpeedMS": ms, "WindGust": gust / total + wave * 1.3,
                   "WindDirection": math.degrees(math.atan2(u, v)) % 360}
            rows.append(f"{lat:.5f} {lon:.5f}  {ts} ")
            values.append(" ".join(f"{out.get(p, math.nan):.1f}" if p in out else "NaN" for p in names) + " ")
    fields = "".join(f'<swe:field name="{p}" xlink:href="https://opendata.fmi.fi/meta?param={p}"/>' for p in names)
    return (
        '<?xml version="1.0" encoding="UTF-8"?>'
        '<wfs:FeatureCollection timeStamp="2026-10-25T12:41:12Z" numberMatched="1" numberReturned="1" '
        'xmlns:wfs="http://www.opengis.net/wfs/2.0" xmlns:gml="http://www.opengis.net/gml/3.2" '
        'xmlns:xlink="http://www.w3.org/1999/xlink" xmlns:om="http://www.opengis.net/om/2.0" '
        'xmlns:omso="http://inspire.ec.europa.eu/schemas/omso/3.0" xmlns:sam="http://www.opengis.net/sampling/2.0" '
        'xmlns:sams="http://www.opengis.net/samplingSpatial/2.0" xmlns:gmlcov="http://www.opengis.net/gmlcov/1.0" '
        'xmlns:swe="http://www.opengis.net/swe/2.0" xmlns:target="http://xml.fmi.fi/namespace/om/atmosphericfeatures/1.1">'
        '<wfs:member><omso:GridSeriesObservation gml:id="obs-obs-1-1">'
        '<om:featureOfInterest><sams:SF_SpatialSamplingFeature gml:id="sampling-feature-1-1-latlon">'
        '<sam:sampledFeature><target:LocationCollection gml:id="sampled-target-1-1">'
        + "".join(locations) +
        '</target:LocationCollection></sam:sampledFeature>'
        '<sams:shape><gml:MultiPoint gml:id="mp-1-1-latlon">' + "".join(points) + '</gml:MultiPoint></sams:shape>'
        '</sams:SF_SpatialSamplingFeature></om:featureOfInterest>'
        '<om:result><gmlcov:MultiPointCoverage gml:id="mpcv-1-1-latlon"><gml:domainSet>'
        '<gmlcov:SimpleMultiPoint gml:id="mp-1-1-latlon" srsDimension="3" '
        'srsName="http://xml.fmi.fi/gml/crs/compoundCRS.php?crs=4258&amp;time=unixtime">'
        '<gmlcov:positions>' + "\n".join(rows) + '</gmlcov:positions></gmlcov:SimpleMultiPoint></gml:domainSet>'
        '<gml:rangeSet><gml:DataBlock><gml:rangeParameters/><gml:doubleOrNilReasonTupleList>'
        + "\n".join(values) +
        '</gml:doubleOrNilReasonTupleList></gml:DataBlock></gml:rangeSet>'
        '<gmlcov:rangeType><swe:DataRecord>' + fields + '</swe:DataRecord></gmlcov:rangeType>'
        '</gmlcov:MultiPointCoverage></om:result></omso:GridSeriesObservation></wfs:member></wfs:FeatureCollection>')


async def fake_forecast_fetch(params: list[tuple[str, str]]) -> str:
    return fake_forecast(params)


def fake_reserves() -> list[dict[str, Any]]:
    """Overpass `out tags geom` elements for nature reserves in the simulator's made-up coast
    (simscene): the reserve south of Rönnbåda whose border the chart draws, a national park
    round it with a hole, and a reserve mapped as a relation of two ways."""
    from .simscene import _lonlat

    def pts(kms):
        return [{"lat": lat, "lon": lon} for lon, lat in (_lonlat(x, y) for x, y in kms)]

    islets = pts([(8.2, 1.2), (9.6, 1.0), (9.9, 2.0), (8.6, 2.3), (8.2, 1.2)])
    park_out = pts([(5.0, 0.2), (11.8, 0.2), (11.8, 6.0), (7.5, 7.0), (5.0, 4.5), (5.0, 0.2)])
    park_hole = pts([(6.0, 3.0), (7.2, 3.0), (7.2, 4.2), (6.0, 4.2), (6.0, 3.0)])
    a = pts([(2.0, 8.0), (3.4, 8.0), (3.4, 9.2)])
    b = pts([(3.4, 9.2), (2.0, 9.2), (2.0, 8.0)])
    return [
        {"type": "way", "id": 990001, "geometry": islets,
         "tags": {"leisure": "nature_reserve", "boundary": "protected_area", "protect_class": "4",
                  "name": "Rönnbådan luodot", "name:sv": "Rönnbåda skär",
                  "protection_title": "Yksityinen luonnonsuojelualue", "ref": "YSA201234", "start_date": "1994-05-12",
                  "access:conditional": "no @ (Apr 01-Aug 15)", "description": "Seabird nesting islets."}},
        {"type": "relation", "id": 990002, "members": [
            {"type": "way", "ref": 1, "role": "outer", "geometry": park_out},
            {"type": "way", "ref": 2, "role": "inner", "geometry": park_hole}],
         "tags": {"boundary": "national_park", "leisure": "nature_reserve", "protect_class": "2",
                  "name": "Simuloitu saariston kansallispuisto", "name:sv": "Simulerade skärgårdens nationalpark",
                  "protection_title": "Kansallispuisto", "operator": "Metsähallitus", "start_date": "1989",
                  "website": "https://www.luontoon.fi/", "wikipedia": "fi:Tammisaaren saariston kansallispuisto",
                  "wikidata": "Q1468155"}},
        # A seal sanctuary closed late in the year, so the simulator has one closed now in
        # autumn (the real ones are mostly closed in spring and summer).
        {"type": "way", "id": 990004, "geometry": pts([(10.4, 3.0), (11.4, 3.0), (11.4, 3.8), (10.4, 3.8), (10.4, 3.0)]),
         "tags": {"seamark:type": "restricted_area", "seamark:restricted_area:category": "seal_sanctuary",
                  "seamark:restricted_area:restriction": "entry_prohibited", "seamark:name": "Kalvbådan hylkeidensuojelualue",
                  "seamark:restricted_area:period_start": "--10-15", "seamark:restricted_area:period_end": "--12-31"}},
        {"type": "relation", "id": 990003, "members": [
            {"type": "way", "ref": 3, "role": "outer", "geometry": a},
            {"type": "way", "ref": 4, "role": "outer", "geometry": b}],
         "tags": {"leisure": "nature_reserve", "name": "Lövön lehto", "protection_title": "Luonnonsuojelualue"}},
    ]


async def fake_reserves_fetch(query: str) -> dict[str, Any]:
    import re

    m = re.search(r"\(([-\d.]+),([-\d.]+),([-\d.]+),([-\d.]+)\)", query)
    s, w, n, e = (float(v) for v in m.groups()) if m else (-90, -180, 90, 180)
    els = [el for el in fake_reserves()
           if any(s <= p["lat"] <= n and w <= p["lon"] <= e
                  for g in [el.get("geometry") or [q for mm in el.get("members", []) for q in mm["geometry"]]] for p in g)]
    return {"version": 0.6, "generator": "Overpass API (simulated)", "elements": els}


def fake_syke_features() -> dict[str, Any]:
    """SYKE's movement restriction areas as its WFS gives GeoJSON (field names made up)."""
    from .simscene import _lonlat

    ring = [list(_lonlat(x, y)) for x, y in [(6.2, 5.2), (7.0, 5.2), (7.0, 5.9), (6.2, 5.9), (6.2, 5.2)]]
    ring2 = [list(_lonlat(x, y)) for x, y in [(3.0, 1.0), (3.8, 1.0), (3.8, 1.6), (3.0, 1.6), (3.0, 1.0)]]
    return {"type": "FeatureCollection", "features": [
        {"type": "Feature", "id": "liikkumisrajoitusalueet.11", "geometry": {"type": "Polygon", "coordinates": [ring]},
         "properties": {"nimi": "Långörin lintuluoto", "rajoitus": "Maihinnousukielto", "alkupvm": "1.4.", "loppupvm": "31.7."}},
        {"type": "Feature", "id": "liikkumisrajoitusalueet.12", "geometry": {"type": "Polygon", "coordinates": [ring2]},
         "properties": {"nimi": "Stora Fågelskär", "kuvaus": "Liikkumiskielto 1.9.–30.11. (hylkeet)"}},
    ]}


async def fake_syke_wfs(params: dict[str, str]) -> bytes:
    import json as _json

    if params.get("request") == "GetCapabilities":
        return (b'<wfs:WFS_Capabilities><FeatureTypeList><FeatureType><Name>syke:luonnonsuojelualueet</Name>'
                b'<Title>Luonnonsuojelualueet</Title></FeatureType><FeatureType>'
                b'<Name>metsahallitus:liikkumisrajoitusalueet</Name><Title>Liikkumisrajoitusalueet</Title>'
                b'</FeatureType></FeatureTypeList></wfs:WFS_Capabilities>')
    return _json.dumps(fake_syke_features()).encode()
