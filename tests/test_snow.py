"""Snow history: parsing FMI and SMHI, a winter's numbers, the usual, and the collector on
made-up answers."""

import asyncio
from array import array
from datetime import date

from ferrywatch import simsnow, snow

# SMHI's CSV as it comes (station 98230, checked 2026-11-29), shortened.
SMHI_CSV = """Stationsnamn;Stationsnummer;Stationsnät;Mäthöjd (meter över marken)
Stockholm-Observatoriekullen A;98230;SMHIs stationsnät;0.0

Parameternamn;Beskrivning;Enhet
Snödjup;momentanvärde, 1 gång/dygn, kl 06;meter

Tidsperiod (fr.o.m);Tidsperiod (t.o.m);Höjd (meter över havet);Latitud (decimalgrader);Longitud (decimalgrader)
2025-02-01 00:00:00;2026-11-28 14:20:37;43.133;59.3417;18.0549

Datum;Tid (UTC);Snödjup;Kvalitet;;Tidsutsnitt:
2025-02-07;06:00:00;0.00;G;;Kvalitetskontrollerade historiska data (utom de senaste 3 mån)
2025-02-08;06:00:00;0.12;G;;Tidsperiod (fr.o.m.) = 2025-02-01 00:00:00 (UTC)
2025-02-09;06:00:00;;G;;
2025-02-10;06:00:00;0.155;Y;;
"""


def test_days_and_seasons():
    assert snow.day_index(date(1950, 7, 1)) == 0
    assert snow.season_of(date(2026, 2, 1)) == 2025
    assert snow.season_of(date(2025, 7, 1)) == 2025
    assert snow.dos_of(date(2026, 1, 1)) == 184
    assert snow.dos_of(date(2024, 2, 29)) == snow.dos_of(date(2024, 2, 28))
    days = snow.season_days(2023)  # 2024 is a leap year: 29 Feb left out
    assert len(days) == 365 and snow.day_of(days[-1]) == date(2024, 6, 30)
    assert snow.dos_label(184) == "1 Jan"


def test_smhi_csv():
    got = snow.parse_smhi_csv(SMHI_CSV)
    assert got == {snow.day_index(date(2025, 2, 7)): 0, snow.day_index(date(2025, 2, 8)): 12,
                   snow.day_index(date(2025, 2, 10)): 16}


def test_fmi_parse_no_snow_is_zero():
    text = simsnow._fmi([("starttime", "2025-12-30T00:00:00Z"), ("endtime", "2026-01-02T00:00:00Z")])
    sites, series = snow.parse_fmi(text)
    assert 100971 in sites and sites[100971][0] == "Helsinki Kaisaniemi"
    vals = list(series[100971].values())
    assert len(vals) >= 3 and min(vals) >= 0  # -1 (no snow) became 0


def test_season_stats():
    vals = [snow.MISSING] * 365
    for d in range(92, 304):
        vals[d] = 0
    for d in range(150, 200):
        vals[d] = 10 + (d - 150)  # 10..59 cm
    vals[260] = 3  # a late dusting
    s = snow.season_stats(vals, 2000)
    assert s["days"] == 51 and s["max"] == 59 and s["max_d"] == 199
    assert s["first"] == 150 and s["last"] == 260 and s["cover"] == [150, 199]
    assert s["ok"] and s["d25"] == 35
    # Not over yet: no last day.
    assert snow.season_stats(vals, 2000, today_dos=170)["last"] is None


def test_longest_run_bridges_short_gaps():
    vals = [0] * 10 + [5] * 10 + [snow.MISSING] * 3 + [5] * 10 + [0] * 5
    assert snow._longest_run(vals) == (10, 32)


def test_pick_smhi_joins_closed_neighbours():
    listing = simsnow._smhi_list()
    picked = snow.pick_smhi(listing, 1.79e9)
    sthlm = next(p for p in picked if p["id"] == 98230)
    assert 98210 in sthlm["donors"]
    assert all(p["id"] != 98210 for p in picked)  # closed stations never stand alone


def test_collector_end_to_end(tmp_path, monkeypatch):
    monkeypatch.setenv("FW_FAKE_SNOW_TODAY", "2026-02-12")
    monkeypatch.setattr(snow, "FMI_FROM", date(1985, 7, 1))
    monkeypatch.setattr(simsnow, "FI", simsnow.FI[:6] + simsnow.FI[-2:])
    s = snow.SnowHistory(tmp_path, None, simsnow.fake_get, today=simsnow.sim_today)

    async def go():
        await s.refresh_recent()
        await s.smhi_catalogue()
        while await s.fmi_backfill_step() or await s.smhi_backfill_step():
            pass

    asyncio.run(go())
    assert s.progress()["fmi"] == 1.0 and s.progress()["smhi"] == 1.0
    listed = s.stations()["stations"]
    assert any(r["k"] == "fi100971" and "cm" in r and "u" in r for r in listed)
    assert any(r["k"] == "fi102035" for r in listed)  # Utsjoki, far north
    assert any(r["k"] == "se180940" for r in listed)  # Kiruna
    rep = s.station("fi100971")
    assert rep["season"] == 2025 and rep["today"] is not None
    assert rep["normal"]["period"] == [1991, 2020] and len(rep["normal"]["p50"]) == 365
    assert rep["records"]["deepest"]["cm"] > 0
    assert rep["depth"][-1][0] == 2025
    # Stockholm's new station reaches back through the old one.
    se = s.station("se98230")
    assert se["seasons"][0]["y"] <= 1960
    run = s.map_run()
    assert len(run["points"]) == len(run["info"]["keys"]) == len(run["values"][str(run["times"][-1])])
    assert len(run["times"]) == snow.MAP_DAYS


def test_fmi_window_halves_when_refused(tmp_path):
    import aiohttp

    async def refuse(url, params=None):
        p = dict(params)
        if (date.fromisoformat(p["endtime"][:10]) - date.fromisoformat(p["starttime"][:10])).days > 50:
            raise aiohttp.ClientResponseError(None, (), status=400, message="Too long time interval")
        return simsnow._fmi(params)

    s = snow.SnowHistory(tmp_path, None, refuse, today=lambda: date(2026, 2, 12))
    for _ in range(4):
        asyncio.run(s.fmi_backfill_step())
    assert s.state["fi_windows"]["south"] <= 50 and s.state["fi_backs"].get("south")


def test_old_state_keeps_the_south_and_adds_lapland(tmp_path):
    """0.76.0 had fetched only the south: that stays done, Lapland is fetched next."""
    import json
    (tmp_path / "state.json").write_text(json.dumps({"fi_back": "1959-07-01", "fi_window": 91}))
    s = snow.SnowHistory(tmp_path, None, simsnow.fake_get, today=lambda: date(2026, 2, 12))
    asked = []

    async def spy(url, params=None):
        asked.append(dict(params)["bbox"])
        return simsnow._fmi(params)

    s.get = spy
    assert asyncio.run(s.fmi_backfill_step())
    assert asked == [snow.FMI_BANDS["north"]]
    assert s.state["fi_backs"]["south"] == "1959-07-01" and "fi_back" not in s.state
    assert any(m["n"] == "Sodankylä Tähtelä" for m in s.cat.values())
    assert s.progress()["fmi"] < 1


def test_put_keeps_and_fills(tmp_path):
    s = snow.SnowHistory(tmp_path, None, simsnow.fake_get)
    s.cat["fi1"] = {"k": "fi1", "src": "fmi", "id": 1, "n": "x", "lat": 60, "lon": 24}
    s.put("fi1", {10: 5, 12: 7})
    s.put("fi1", {10: 9, 11: 3}, fill_only=True)
    arr = s.series("fi1")
    assert list(arr[10:13]) == [5, 3, 7] and arr[0] == snow.MISSING
    assert isinstance(arr, array)


def test_norway_with_a_client_id(tmp_path, monkeypatch):
    monkeypatch.setattr(simsnow, "NO", simsnow.NO[:2])
    key = {"v": ""}
    s = snow.SnowHistory(tmp_path, None, simsnow.fake_get, today=lambda: date(2026, 2, 12), frost_key=lambda: key["v"], pace=0)
    assert s.progress()["met_key"] is False and not asyncio.run(s.frost_backfill_step())
    key["v"] = "abc"
    s.set_frost_key()

    async def go():
        await s.frost_catalogue()
        while await s.frost_backfill_step():
            pass
        await s._frost_recent()

    asyncio.run(go())
    p = s.progress()
    assert p["met_key"] is True and p["met"] == 1.0 and p["met_stations"] == len(simsnow.NO)
    rep = s.station("no18700")
    assert rep["station"]["src"] == "met" and rep["seasons"][0]["y"] <= 1951 and rep["today"] is not None


def test_parse_frost_and_pick():
    listing = {"data": [{"sourceId": "SN18700:0", "referenceTime": "2020-01-02T06:00:00.000Z",
                         "observations": [{"elementId": "surface_snow_thickness", "value": -1}, {"elementId": "x", "value": 9}]},
                        {"sourceId": "SN18700:0", "referenceTime": "2020-01-03T06:00:00.000Z",
                         "observations": [{"elementId": "surface_snow_thickness", "value": 14.0}]}]}
    got = snow.parse_frost(listing)
    assert got == {18700: {snow.day_index(date(2020, 1, 2)): 0, snow.day_index(date(2020, 1, 3)): 14}}
    sources = {"data": [
        {"id": "SN1", "name": "OLD", "geometry": {"coordinates": [10.7, 59.95]}, "validFrom": "1950-01-01T00:00:00.000Z"},
        {"id": "SN2", "name": "NEW", "geometry": {"coordinates": [10.705, 59.952]}, "validFrom": "2000-01-01T00:00:00.000Z"},
        {"id": "SN3", "name": "GONE", "geometry": {"coordinates": [20.0, 69.0]}, "validFrom": "1950-01-01T00:00:00.000Z",
         "validTo": "1990-01-01T00:00:00.000Z"},
        {"id": "SN4", "name": "SVALBARD", "geometry": {"coordinates": [15.5, 78.2]}, "validFrom": "1950-01-01T00:00:00.000Z"}]}
    picked = snow.pick_frost(sources, 1.79e9)
    assert [p["id"] for p in picked] == [1] and picked[0]["name"] == "Old"


def test_fmi_fed_by_another_collector(tmp_path):
    """Climate asks FMI's daily query once and hands the snow over: snow asks FMI for nothing."""
    asked = []

    async def spy(url, params=None, auth=None):
        asked.append(url)
        return ""

    s = snow.SnowHistory(tmp_path, None, spy, today=lambda: date(2026, 2, 12))
    s.fmi_fed_by = object()
    assert asyncio.run(s.fmi_backfill_step()) is False
    i = snow.day_index(date(2026, 2, 10))
    n = s.feed_fmi({100971: ("Helsinki Kaisaniemi", 60.17, 24.94)}, {100971: {i: 12}},
                   band="south", back=date(2025, 7, 1))
    assert n and s.series("fi100971")[i] == 12 and s.cat["fi100971"]["n"] == "Helsinki Kaisaniemi"
    assert s.state["fi_backs"]["south"] == "2025-07-01"
    assert not [u for u in asked if u == snow.FMI_WFS]


def test_land_outline_leaves_out_the_far_shores():
    import json
    polys = json.loads(snow.land_outline())
    centres = [((min(r[0][0::2]) + max(r[0][0::2])) / 2, (min(r[0][1::2]) + max(r[0][1::2])) / 2) for r in polys]
    assert any(23 < lon < 26 and 60 < lat < 61 for lon, lat in centres)  # Uusimaa
    assert not any(23 < lon < 26 and 58.5 < lat < 59.5 for lon, lat in centres)  # Estonia


def test_change_over_the_decades(tmp_path):
    s = snow.SnowHistory(tmp_path, None, simsnow.fake_get, today=lambda: date(2026, 2, 12))
    s.cat["fi1"] = {"k": "fi1", "src": "fmi", "id": 1, "n": "Test", "lat": 60.2, "lon": 24.9}
    days = {}
    for y in range(1960, 2025):
        snowy = 120 if y < 1991 else 90  # 30 fewer snow days a winter lately
        for i, d in enumerate(snow.season_days(y)):
            if 92 <= i < 304:
                days[d] = 10 if 150 <= i < 150 + snowy else 0
    s.put("fi1", days)
    s._note("fi1", days)
    c = s.change()
    row = c["stations"][0]
    dec = dict(zip(c["decades"], row[4]))
    assert dec[1960] == 120 and dec[2010] == 90 and c["decades"][-1] == 2020
    assert row[5] == 120 and row[6] == 90 and c["median_change"] == -30 and c["fewer"] == 1
    F = c["fields"]
    assert row[F.index("then_max")] == 10 and row[F.index("now_max")] == 10
    # Midwinter is days 153-242 (Dec-Feb): all 10 cm then; lately the snow ends on day 239.
    assert row[F.index("then_djf")] == 10.0 and row[F.index("now_djf")] == 9.7
    assert c["summary"]["max"]["median_change"] == 0 and c["summary"]["days"]["compared"] == 1


def test_sparse_readings_are_bridged():
    M = snow.MISSING
    vals = [M] * 40
    vals[2], vals[16], vals[39] = 10, 24, 30  # 14 days apart, then 23
    out, filled = snow.bridged(vals, gap=20)
    assert out[9] == 17 and out[16] == 24 and out[2] == 10
    assert filled == [[3, 15]]
    assert out[20] == M  # 23 days is too far apart
    assert out[0] == M and out[1] == M  # nothing made up before the first reading
    # Bare, then snow two weeks later: the day it came isn't known, so nothing is filled.
    vals = [M] * 20
    vals[0], vals[14] = 0, 12
    assert snow.bridged(vals)[0][7] == M
    vals[0] = 3
    assert snow.bridged(vals)[0][7] == 8


def test_zeros_between_deep_readings_mean_not_measured():
    # Readings a week apart, 0 written on every day between (MET Norway's older years).
    vals = [0] * 60
    for d in (0, 7, 14, 21, 28, 35):
        vals[d] = 80 + d
    out, filled = snow.bridged(vals, zeros=True)
    assert out[3] > 80 and out[30] > 100 and out[40] == 0  # after the last reading: unknown, kept
    assert [1, 6] in filled
    # Shallow snow, one dip to 0 and back: could be a real thaw, kept as bare.
    vals = [5, 0, 0, 0, 6] + [0] * 5
    assert snow.bridged(vals, zeros=True)[0][2] == 0
    # Slowly melting to 0 at 2 cm a day: real, kept.
    vals = [8, 6, 4, 2, 0, 0, 0, 5]
    assert snow.bridged(vals, zeros=True)[0][5] == 0
    # Deep snow gone the next day and back a week later: a missing reading.
    vals = [60] + [0] * 6 + [62]
    assert snow.bridged(vals, zeros=True)[0][3] == 61
    # Three shallow dips in one winter: the station's way of writing "not measured".
    vals = [12, 0, 0, 14, 0, 0, 15, 0, 0, 16]
    assert 0 not in snow.bridged(vals, zeros=True)[0]
    # Only for MET Norway: FMI and SMHI mark "not measured" apart from bare, so 0 is bare.
    assert snow.bridged(vals)[0] == vals


def test_report_of_a_station_measured_twice_a_month():
    arr = array("h", [snow.MISSING] * snow.day_index(date(1987, 7, 1)))
    for d in range(snow.day_index(date(1985, 7, 1)), snow.day_index(date(1986, 7, 1))):
        if snow.day_of(d).day in (1, 15):
            m = snow.day_of(d).month
            arr[d] = 50 if m in (11, 12, 1, 2, 3, 4) else 0
    rep = snow.report({"k": "se1"}, arr, date(1987, 2, 1))
    s = next(x for x in rep["seasons"] if x["y"] == 1985)
    assert s["ok"] and s["sparse"] >= 10  # read about every two weeks
    assert s["days"] > 100  # December to March counted, not just the reading days
    assert any(e[0] == 1985 for e in rep["est"])
    # The record is a real reading, never a filled-in day.
    raw = snow.season_values(arr, 1985)
    for d, v in enumerate(rep["normal"]["rec"]):
        assert v is None or raw[d] == v


def test_frost_412_is_no_data_not_a_failure(tmp_path, monkeypatch):
    """Frost answers 412 for a station and time with no snow depth expected (before its
    sensor came, say): that window is skipped, the station still finishes."""
    import aiohttp
    from yarl import URL
    monkeypatch.setattr(simsnow, "NO", simsnow.NO[:1])

    async def get(url, params=None, auth=None):
        span = dict(params or []).get("referencetime", "")
        if "observations" in url and span < "1990":
            raise aiohttp.ClientResponseError(aiohttp.RequestInfo(URL(url), "GET", {}, URL(url)), (), status=412)
        return await simsnow.fake_get(url, params, auth)

    s = snow.SnowHistory(tmp_path, None, get, today=lambda: date(2026, 2, 12), frost_key=lambda: "abc", pace=0)

    async def go():
        await s.frost_catalogue()
        while await s.frost_backfill_step():
            pass

    asyncio.run(go())
    assert s.progress()["met"] == 1.0
    rep = s.station(f"no{simsnow.NO[0][0]}")
    assert rep["seasons"] and rep["seasons"][0]["y"] >= 1989


def test_history_on_any_days(tmp_path):
    """The shared playback's frames: each station's depth on the day and the usual for the
    date, readings only; days years apart are read one by one."""
    s = snow.SnowHistory(tmp_path, None, simsnow.fake_get, today=lambda: date(2026, 2, 12))
    s.cat["fi1"] = {"k": "fi1", "src": "fmi", "id": 1, "n": "Test", "lat": 60.2, "lon": 24.9}
    days = {snow.day_index(date(2026, 1, d)): d for d in range(1, 32)}
    days[snow.day_index(date(1990, 2, 12))] = 44
    s.put("fi1", days)
    s._note("fi1", days)
    dn = lambda d: (d - date(1970, 1, 1)).days  # noqa: E731
    h = s.history([dn(date(2026, 1, 5)), dn(date(2026, 1, 6)), dn(date(2026, 1, 7)), dn(date(2026, 3, 1))], "day")
    assert h["fields"] == ["cm", "normal"] and h["info"]["keys"] == ["fi1"] and h["points"] == [[60.2, 24.9]]
    assert [row[0] for row in h["values"]] == [5, 6, 7, None]  # nothing for a day still to come
    far = s.history([dn(date(1990, 2, 12)), dn(date(1991, 2, 12)), dn(date(2026, 1, 12))], "year")
    assert [row[0] for row in far["values"]] == [44, None, 12]  # a missing day stays missing
    assert s.history([dn(date(1980, 1, 1))], "day")["points"] == []  # before its first reading
    info = s.history_info(0)
    assert info["prefer"] == "day" and info["what"] == "snapshot"
    assert info["from"]["day"] == dn(date(1990, 2, 12)) * 86400 and info["to"] == dn(date(2026, 2, 12)) * 86400


def test_map_holds_the_last_reading_while_today_is_not_in(tmp_path):
    """FMI's daily snow comes in a day later: on the newest days the map shows a station's
    last reading (at most HOLD_DAYS old) with its age, and says how fresh each source is."""
    s = snow.SnowHistory(tmp_path, None, simsnow.fake_get, today=lambda: date(2026, 12, 1))
    s.cat["fi1"] = {"k": "fi1", "src": "fmi", "id": 1, "n": "Late", "lat": 60.2, "lon": 24.9}
    s.cat["se2"] = {"k": "se2", "src": "smhi", "id": 2, "n": "On time", "lat": 59.3, "lon": 18.0}
    s.cat["fi3"] = {"k": "fi3", "src": "fmi", "id": 3, "n": "Stopped", "lat": 61.0, "lon": 25.0}
    late = {snow.day_index(date(2026, 11, d)): d for d in range(1, 31)}
    on_time = {snow.day_index(date(2026, 11, d)): 1 for d in range(1, 31)} | {snow.day_index(date(2026, 12, 1)): 4}
    stopped = {snow.day_index(date(2026, 11, d)): 7 for d in range(1, 26)}
    for key, days in (("fi1", late), ("se2", on_time), ("fi3", stopped)):
        s.put(key, days)
        s._note(key, days)
    run = s.map_run()
    assert run["fields"] == ["cm", "normal", "age"]
    keys = run["info"]["keys"]
    today, yesterday = run["values"][str(run["times"][-1])], run["values"][str(run["times"][-2])]
    fi1, se2, fi3 = keys.index("fi1"), keys.index("se2"), keys.index("fi3")
    assert today[fi1][0] == 30 and today[fi1][2] == 1  # yesterday's reading, a day old
    assert yesterday[fi1][0] == 30 and yesterday[fi1][2] == 0  # its own
    assert today[se2][0] == 4 and today[se2][2] == 0
    assert today[fi3][0] is None  # stopped six days ago: nothing made up
    assert run["info"]["latest"] == {"fmi": "2026-11-30", "smhi": "2026-12-01"}
    past = s.map_run(end=date(2026, 11, 20))
    assert all(row[2] == 0 for frame in past["values"].values() for row in frame)  # only the newest days


def test_closed_station_nearby_carries_a_short_record_back(tmp_path):
    """Tapiola measured only from 2013: a closed FMI station a few km away that measured
    before fills its earlier winters (only before its own first reading), and says so."""
    s = snow.SnowHistory(tmp_path, None, simsnow.fake_get, today=lambda: date(2026, 2, 12))
    d = snow.day_index
    new = {d(date(2014, 1, 1)) + k: 20 for k in range(60)} | {d(date(2026, 2, 1)) + k: 30 for k in range(10)}
    old = {d(date(1990, 1, 1)) + k: 40 for k in range(60)} | {d(date(2014, 1, 1)): 99}
    far = {d(date(1970, 1, 1)) + k: 50 for k in range(60)}
    s.feed_fmi({874863: ("Espoo Tapiola", 60.18, 24.79), 1: ("Espoo Old", 60.19, 24.83), 2: ("Far away", 61.0, 25.5)},
               {874863: new, 1: old, 2: far})
    arr, used = s.joined("fi874863")
    assert arr[d(date(1990, 1, 10))] == 40 and arr[d(date(1970, 1, 10))] == snow.MISSING  # the far one isn't used
    assert arr[d(date(2014, 1, 1))] == 20  # its own readings win
    assert [u["n"] for u in used] == ["Espoo Old"] and used[0]["y0"] == 1989 and used[0]["km"] < 5
    rep = s.station("fi874863")
    assert rep["station"]["joined"][0]["k"] == "fi1" and rep["station"]["own0"] == 2013
    assert rep["seasons"][0]["y"] == 1989
    assert "joined" not in s.station("fi1")["station"]  # the closed one is shown as it was


def test_usual_depth_is_made_once_per_winter_and_kept(tmp_path):
    """The map's "against the usual" comes from finished winters only: today's reading
    doesn't make it again (that made the map take 5-10 s on the NAS), older history coming
    in does, and it is kept on disk for a restart."""
    today = date(2026, 12, 10)
    s = snow.SnowHistory(tmp_path, None, simsnow.fake_get, today=lambda: today)
    s.cat["fi1"] = {"k": "fi1", "src": "fmi", "id": 1, "n": "Here", "lat": 60.2, "lon": 24.9}
    days = {snow.day_index(date(y, 1, 1)) + k: 20 for y in range(2015, 2026) for k in range(-40, 120)}
    days |= {snow.day_index(date(y, 7, 1)) + k: 0 for y in range(2014, 2026) for k in range(0, 123)}
    days |= {snow.day_index(date(y, 5, 1)) + k: 0 for y in range(2015, 2026) for k in range(0, 61)}
    s.put("fi1", days)
    s._note("fi1", days)
    first = s._median("fi1")
    assert first[snow.dos_of(date(2026, 1, 15))] == 20
    s.put("fi1", {snow.day_index(today): 7})  # today's reading
    assert s._median("fi1") is first
    s.map_run()
    again = snow.SnowHistory(tmp_path, None, simsnow.fake_get, today=lambda: today)
    assert (tmp_path / snow.MEDIANS_FILE).exists()
    assert list(again._median("fi1")) == list(first)
    assert again._medians_dirty is False  # read back, not made again
    s.put("fi1", {snow.day_index(date(2016, 1, 15)) + k: 60 for k in range(-3, 4)} | {snow.day_index(date(y, 1, 15)): 60 for y in range(2016, 2026)})
    assert s._median("fi1")[snow.dos_of(date(2026, 1, 15))] == 60  # older history changed it
