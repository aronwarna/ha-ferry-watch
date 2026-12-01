"""Climate history: series files, parsing FMI/SMHI/ERA5, a year's numbers, the report,
the collector on made-up answers, and FMI's snow handed to the snow history."""

import asyncio
from datetime import date

from ferrywatch import climate, simclimate, snow
from ferrywatch.climate import MISSING, Series

# SMHI's monthly CSV as it comes (parameter 22, station 98210, read 2026-11-30), shortened.
SMHI_MONTHLY_CSV = """Stationsnamn;Stationsnummer;Stationsnät;Mäthöjd (meter över marken)
Stockholm-Observatoriekullen;98210;SMHIs stationsnät;2.0

Parameternamn;Beskrivning;Enhet
Lufttemperatur;medel, 1 gång per månad;celsius

Tidsperiod (fr.o.m);Tidsperiod (t.o.m);Höjd (meter över havet);Latitud (decimalgrader);Longitud (decimalgrader)
1756-02-01 00:00:00;2024-04-01 23:59:59;43.133;59.3417;18.0549

Från Datum Tid (UTC);Till Datum Tid (UTC);Representativ månad;Lufttemperatur;Kvalitet;;Tidsutsnitt:
1756-01-01 00:00:01;1756-02-01 00:00:00;1756-01;-2.6;G;;Kvalitetskontrollerade historiska data (utom de senaste 3 mån)
1756-02-01 00:00:01;1756-03-01 00:00:00;1756-02;-0.5;G;;Tidsperiod (fr.o.m.) = 1756-02-01 00:00:00 (UTC)
1756-03-01 00:00:01;1756-04-01 00:00:00;1756-03;;G;;
1756-05-01 00:00:01;1756-06-01 00:00:00;1756-05;5.3;Y;;
"""

# FMI's monthly ::simple answer (Helsinki Kaisaniemi, read 2026-11-30), shortened.
FMI_SIMPLE = """<?xml version="1.0" encoding="UTF-8"?>
<wfs:FeatureCollection xmlns:wfs="http://www.opengis.net/wfs/2.0" xmlns:gml="http://www.opengis.net/gml/3.2" xmlns:BsWfs="http://xml.fmi.fi/schema/wfs/2.0">
<wfs:member><BsWfs:BsWfsElement gml:id="BsWfsElement.1.1.1"><BsWfs:Location><gml:Point><gml:pos>60.17325 24.94703 </gml:pos></gml:Point></BsWfs:Location>
<BsWfs:Time>1900-01-01T00:00:00Z</BsWfs:Time><BsWfs:ParameterName>rrmon</BsWfs:ParameterName><BsWfs:ParameterValue>56.0</BsWfs:ParameterValue></BsWfs:BsWfsElement></wfs:member>
<wfs:member><BsWfs:BsWfsElement gml:id="BsWfsElement.1.1.2"><BsWfs:Location><gml:Point><gml:pos>60.17325 24.94703 </gml:pos></gml:Point></BsWfs:Location>
<BsWfs:Time>1900-01-01T00:00:00Z</BsWfs:Time><BsWfs:ParameterName>tmon</BsWfs:ParameterName><BsWfs:ParameterValue>-6.5</BsWfs:ParameterValue></BsWfs:BsWfsElement></wfs:member>
<wfs:member><BsWfs:BsWfsElement gml:id="BsWfsElement.1.1.3"><BsWfs:Location><gml:Point><gml:pos>60.17325 24.94703 </gml:pos></gml:Point></BsWfs:Location>
<BsWfs:Time>1901-07-01T00:00:00Z</BsWfs:Time><BsWfs:ParameterName>tmon</BsWfs:ParameterName><BsWfs:ParameterValue>NaN</BsWfs:ParameterValue></BsWfs:BsWfsElement></wfs:member>
</wfs:FeatureCollection>"""


def test_days_and_months():
    assert climate.day_index(date(1700, 1, 1)) == 0
    assert climate.month_of(climate.month_index(1756, 5)) == (1756, 5)
    assert climate.doy_of(date(2024, 2, 29)) == climate.doy_of(date(2024, 2, 28)) == 58
    assert climate.doy_of(date(2023, 12, 31)) == 364
    days = climate.year_days(2024)
    assert len(days) == 365 and climate.day_of(days[59]) == date(2024, 3, 1)


def test_series_grows_both_ways_and_round_trips():
    s = Series()
    assert s.merge({100: 5, 102: 7}) == 2
    assert s.merge({98: 1}) == 1 and s.base == 98
    assert s.merge({105: 3}) == 1 and s.end == 106
    assert s.span(98, 106) == [1, MISSING, 5, MISSING, 7, MISSING, MISSING, 3]
    assert s.merge({100: 9}, fill_only=True) == 0 and s.get(100) == 5
    back = Series.from_bytes(s.to_bytes())
    assert back.base == 98 and list(back.arr) == list(s.arr) and back.first() == 98 and back.last() == 105


def test_parse_smhi_and_fmi_monthly():
    got = climate.parse_smhi_csv(SMHI_MONTHLY_CSV, monthly_values=True)
    assert got == {climate.month_index(1756, 1): -26, climate.month_index(1756, 2): -5, climate.month_index(1756, 5): 53}
    fmi = climate.parse_fmi_simple(FMI_SIMPLE)
    assert fmi == {"mr": {climate.month_index(1900, 1): 560}, "mt": {climate.month_index(1900, 1): -65}}


def test_parse_daily_smhi_and_era5():
    text = simclimate._smhi_csv(2, 99280, "corrected-archive")
    got = climate.parse_smhi_csv(text)
    assert min(got) == climate.day_index(date(1951, 1, 1)) and all(-500 < v < 400 for v in got.values())
    era = climate.parse_era5('{"daily":{"time":["2025-01-01","2025-01-02"],"wind_speed_10m_max":[12.3,null],'
                             '"wind_gusts_10m_max":[20.1,15],"sunshine_duration":[3600,0]}}')
    i = climate.day_index(date(2025, 1, 1))
    assert era == {"w": {i: 123}, "g": {i: 201, i + 1: 150}, "s": {i: 10, i + 1: 0}}


def test_growing_season():
    t = [-50] * 100 + [80] * 200 + [-20] * 65
    assert climate.growing_season(t) == 200
    assert climate.growing_season([-10] * 365) == 0


def test_pick_smhi_keeps_old_records():
    import time
    listing = simclimate._smhi_list()
    picked = {s["id"]: s for s in climate.pick_smhi(listing, time.time())}
    # Stockholm's new station carries the old one's record back to 1756.
    assert 98230 in picked and 98210 in picked[98230]["donors"] and 98210 not in picked


def run(c, steps):
    async def go():
        for step in steps:
            await step()
    asyncio.run(go())


def test_collector_and_report(tmp_path):
    c = climate.ClimateHistory(tmp_path, None, simclimate.fake_get, today=lambda: date(2026, 11, 30), pace=0)
    run(c, [c.smhi_catalogue, c.smhi_backfill_step])  # the station nearest Porkkala first
    key = c.state["se_done"][0]
    c.want_era(key)
    run(c, [c.era_step])
    r = c.station(key)
    assert r["years"][0]["y"] <= 1960 and r["year"] == 2026
    assert r["headline"]["diff"] > 0.5  # the simulator warms
    assert r["trend"]["t"] > 0 and r["normal"]["t"] is not None
    assert r["has"]["era"] and any("sun" in y for y in r["years"])
    assert len(r["days"]["t"]) == 365 and len(r["drec"]["hi"]) == 365
    assert r["records"]["tx_hi"]["v"] > r["normal"]["tx"]
    full = [y for y in r["years"] if "t" in y]
    assert all(-5 < y["t"] < 15 for y in full)
    # The map: one point per station with temperature and rain and their usual.
    m = c.map_period(2025, None)
    assert m["points"] and len(m["points"][0]) == 6
    run_ = c.map_run()
    assert len(run_["times"]) == climate.MAP_MONTHS and len(run_["values"][str(run_["times"][-1])]) == len(run_["points"])


def test_stockholm_goes_back_to_1756(tmp_path):
    c = climate.ClimateHistory(tmp_path, None, simclimate.fake_get, today=lambda: date(2026, 11, 30), pace=0)
    run(c, [c.smhi_catalogue])
    c.state["se_done"] = [k for k in c.cat if k != "se98230"]
    run(c, [c.smhi_backfill_step])
    r = c.station("se98230")
    assert r["grid"][0][0] == 1722 or r["grid"][0][0] <= 1756
    assert r["years"][0]["y"] <= 1756 and r["trend"]["t_all"] is not None


def test_fmi_daily_feeds_the_snow_history(tmp_path):
    s = snow.SnowHistory(tmp_path / "snow", None, simclimate.simsnow.fake_get, today=lambda: date(2026, 2, 12))
    c = climate.ClimateHistory(tmp_path / "climate", None, simclimate.fake_get, today=lambda: date(2026, 2, 12),
                               pace=0, snow=s)
    s.fmi_fed_by = c
    run(c, [c.fmi_backfill_step])
    assert "snow" in c._fmi_params(date(2026, 1, 1), date(2026, 2, 1), "south")[4][1]
    i = snow.day_index(date(2026, 2, 10))
    assert s.series("fi100971")[i] != snow.MISSING
    assert s.state["fi_backs"]["south"] <= "2025-12-29"
    t = c.series("fi100971", "t")
    assert t.get(climate.day_index(date(2026, 2, 10))) != MISSING
    assert not any(k.startswith("snow") for k in c.cat["fi100971"]["v"])


def test_day_normal_eases_between_months():
    norm = [-4.0, -5.0, -1.0, 4.0, 10.0, 15.0, 18.0, 16.0, 11.0, 6.0, 1.0, -2.0]
    assert abs(climate.day_normal(norm, date(2026, 1, 16)) - -4.0) < 0.05  # mid-month: the month's own
    assert -5.0 < climate.day_normal(norm, date(2026, 2, 1)) < -4.0  # between January and February
    assert -4.0 < climate.day_normal(norm, date(2026, 1, 1)) < -2.0  # from December of the year before
    rain = [31.0] + [None] * 11
    assert climate.day_normal(rain, date(2026, 1, 16), per_day=True) == 1.0  # a total spread per day
    assert climate.day_normal(rain, date(2026, 1, 25), per_day=True) == 1.0  # no February: January's own
    assert climate.day_normal(rain, date(2026, 2, 10), per_day=True) is None  # nothing for February itself


def test_history_for_the_shared_playback(tmp_path):
    c = climate.ClimateHistory(tmp_path, None, simclimate.fake_get, today=lambda: date(2026, 11, 30), pace=0)
    run(c, [c.smhi_catalogue, c.smhi_backfill_step])
    key = c.state["se_done"][0]
    dn = lambda d: (d - date(1970, 1, 1)).days  # noqa: E731
    day = c.history([dn(date(2026, 1, 15)), dn(date(2026, 11, 30))], "day")
    assert day["fields"] == ["t", "t_normal", "r", "r_normal"] and key in day["info"]["keys"]
    i = day["info"]["keys"].index(key)
    t, tn, r, rn = day["values"][0][4 * i: 4 * i + 4]
    assert t is not None and tn is not None and r is not None and rn is not None
    assert day["values"][1][4 * i] is None  # today isn't over yet
    week = c.history([dn(date(2026, 1, 15))], "week")
    assert week["values"][0][4 * i + 2] >= r  # a week's rain is a total
    month = c.history([dn(date(2026, 1, 1))], "month")
    year = c.history([dn(date(2025, 1, 1))], "year")
    j = year["info"]["keys"].index(key)
    m = c.map_period(2025, None)
    k = m["info"]["keys"].index(key) if "info" in m else None
    assert month["values"][0][4 * month["info"]["keys"].index(key)] is not None
    assert year["values"][0][4 * j] is not None and (k is None or abs(year["values"][0][4 * j] - m["points"][k][2]) < 0.15)
    info = c.history_info(0)
    assert info["prefer"] == "month" and info["what"] == "mean" and info["to"] == dn(date(2026, 11, 29)) * 86400
