from ferrywatch.config import DEFAULT_ZONES
from ferrywatch.geo import line_crossed, point_in_polygon, segments_cross
from ferrywatch.passages import COOLDOWN, INNER_TIMING_GATE, Detector
from ferrywatch.store import Position, Store

MMSI = 230184000
# A north-south gate line across the fairway at lon 24.40.
GATE = [[60.05, 24.40], [59.95, 24.40]]


def pos(ts, lat, lon, sog=17.0, cog=270.0):
    return Position(mmsi=MMSI, ts=ts, lat=lat, lon=lon, sog=sog, cog=cog, heading=int(cog))


def make(tmp_path, zones):
    store = Store(tmp_path / "t.db")
    for name, role, shape, points in zones:
        store.add_zone(name, role, shape, points)
    got = []
    return store, Detector(store, got.append), got


def test_segments_cross_basic():
    assert segments_cross((60.0, 24.5), (60.0, 24.3), (60.05, 24.4), (59.95, 24.4))
    assert not segments_cross((60.0, 24.5), (60.0, 24.45), (60.05, 24.4), (59.95, 24.4))
    assert not segments_cross((60.1, 24.5), (60.1, 24.3), (60.05, 24.4), (59.95, 24.4))  # passes north of it


def test_point_on_gate_counts_once():
    a, b, c = (60.0, 24.45), (60.0, 24.40), (60.0, 24.35)
    assert line_crossed(a, b, GATE)  # ends on the line
    assert not line_crossed(b, c, GATE)  # starts on it: already counted


def test_gate_crossing_westbound(tmp_path):
    store, det, got = make(tmp_path, [("Inner", "inner", "line", GATE)])
    det.on_position(pos(1000, 60.0, 24.45))
    det.on_position(pos(1060, 60.0, 24.42))
    assert got == []
    det.on_position(pos(1120, 60.0, 24.36))  # crosses lon 24.40
    assert len(got) == 1
    assert got[0]["route"] == "inner" and got[0]["direction"] == "west" and got[0]["ts"] == 1120
    assert store.passages()[0]["id"] == got[0]["id"]


def test_gate_crossing_eastbound_with_sparse_reports(tmp_path):
    store, det, got = make(tmp_path, [("Inner", "inner", "line", GATE)])
    det.on_position(pos(1000, 60.0, 24.10, cog=80))
    det.on_position(pos(1600, 60.0, 24.70, cog=80))  # 10 min later, far past the gate
    assert got[0]["direction"] == "east"


def test_no_crossing_when_slow_or_gap_too_long(tmp_path):
    store, det, got = make(tmp_path, [("Inner", "inner", "line", GATE)])
    det.on_position(pos(1000, 60.0, 24.45, sog=3))
    det.on_position(pos(1060, 60.0, 24.35, sog=3))  # drifting
    det.on_position(pos(1100, 60.0, 24.33))
    det.on_position(pos(1100 + 3600, 60.0, 24.45))  # back across, but after an hour without data
    assert got == []


def test_cooldown_prevents_double_alerts(tmp_path):
    store, det, got = make(tmp_path, [("Inner", "inner", "line", GATE),
                                      ("Inner 2", "inner", "line", [[60.05, 24.30], [59.95, 24.30]])])
    det.on_position(pos(1000, 60.0, 24.45))
    det.on_position(pos(1060, 60.0, 24.35))
    det.on_position(pos(1120, 60.0, 24.25))  # second inner line within the cooldown
    assert len(got) == 1
    det.on_position(pos(1000 + COOLDOWN + 60, 60.0, 24.45, cog=90))
    det.on_position(pos(1000 + COOLDOWN + 120, 60.0, 24.35, cog=90))
    assert len(got) == 2


def test_outer_gate_is_recorded_too(tmp_path):
    store, det, got = make(tmp_path, [("Outer", "outer", "line", [[59.90, 24.40], [59.80, 24.40]])])
    det.on_position(pos(1000, 59.85, 24.45))
    det.on_position(pos(1060, 59.85, 24.35))
    assert got[0]["route"] == "outer"


def test_area_needs_two_points_inside(tmp_path):
    area = [[60.1, 24.3], [60.1, 24.5], [59.9, 24.5], [59.9, 24.3]]
    store, det, got = make(tmp_path, [("Inner area", "inner", "polygon", area)])
    det.on_position(pos(1000, 60.0, 24.55))
    det.on_position(pos(1060, 60.0, 24.45))  # first point inside
    assert got == []
    det.on_position(pos(1120, 60.0, 24.40))
    assert len(got) == 1 and got[0]["direction"] == "west"


def test_area_corner_clip_does_not_count(tmp_path):
    area = [[60.1, 24.3], [60.1, 24.5], [59.9, 24.5], [59.9, 24.3]]
    store, det, got = make(tmp_path, [("Inner area", "inner", "polygon", area)])
    det.on_position(pos(1000, 60.0, 24.45))
    det.on_position(pos(1060, 60.2, 24.45))  # out again
    det.on_position(pos(1120, 60.0, 24.45))
    assert got == []


def test_phone_zones_are_not_routes(tmp_path):
    store, det, got = make(tmp_path, [("Me", "phone", "polygon", [[60.1, 24.3], [60.1, 24.5], [59.9, 24.4]])])
    det.on_position(pos(1000, 60.0, 24.45))
    det.on_position(pos(1060, 60.0, 24.40))
    assert got == []


def test_default_zones_from_old_setup():
    inner = DEFAULT_ZONES[0]["points"]
    phone = DEFAULT_ZONES[1]["points"]
    assert point_in_polygon(60.09, 24.68, inner)  # inner fairway west of Helsinki
    assert not point_in_polygon(59.95, 24.70, inner)  # outer route
    assert point_in_polygon(60.115, 24.45, phone)  # coast near Porkkala


EAST_END = [[60.05, 24.55], [59.95, 24.55]]
WEST_END = [[60.05, 24.25], [59.95, 24.25]]


def sub(tmp_path, name):
    path = tmp_path / name
    path.mkdir()
    return path


def test_outer_route_at_the_porkkala_meridian(tmp_path):
    store, det, got = make(tmp_path, [("East", "inner", "line", EAST_END), ("West", "inner", "line", WEST_END)])
    det.on_position(pos(1000, 59.86, 24.45))  # westbound on the outer route
    det.on_position(pos(1060, 59.86, 24.35))
    assert [(p["route"], p["zone_id"], p["direction"]) for p in got] == [("outer", 0, "west")]
    # On the inner route the line comes first, and the meridian adds nothing.
    t = 1000 + COOLDOWN + 60
    for i, lon in enumerate((24.60, 24.50, 24.42, 24.38, 24.30)):
        det.on_position(pos(t + i * 60, 60.0, lon))
    assert [p["route"] for p in got] == ["outer", "inner"]
    # Predictions only learn from the route lines.
    assert [p["route"] for p in store.recent_passages_for(MMSI)] == ["inner"]


def test_inner_passage_replaces_a_meridian_outer_one(tmp_path):
    # Only the west end has a line: a westbound ship reaches the meridian first.
    store, det, got = make(tmp_path, [("West", "inner", "line", WEST_END)])
    det.on_position(pos(1000, 60.0, 24.45))
    det.on_position(pos(1060, 60.0, 24.35))
    det.on_position(pos(1120, 60.0, 24.22))
    assert [p["route"] for p in got] == ["outer", "inner"]
    assert [p["route"] for p in store.passages()] == ["inner"]
    # Eastbound it crosses the line first.
    store, det, got = make(sub(tmp_path, "east"), [("West", "inner", "line", WEST_END)])
    for i, lon in enumerate((24.20, 24.30, 24.45)):
        det.on_position(pos(1000 + i * 60, 60.0, lon, cog=90))
    assert [p["route"] for p in got] == ["inner"]


def test_no_meridian_passages_with_outer_lines_or_far_away(tmp_path):
    store, det, got = make(tmp_path, [("Inner", "inner", "line", EAST_END),
                                      ("Outer", "outer", "line", [[59.90, 24.10], [59.80, 24.10]])])
    det.on_position(pos(1000, 59.86, 24.45))
    det.on_position(pos(1060, 59.86, 24.35))
    assert got == []
    store, det, got = make(sub(tmp_path, "south"), [("Inner", "inner", "line", EAST_END)])
    det.on_position(pos(1000, 59.30, 24.45))  # far south of the Porkkala sailings
    det.on_position(pos(1060, 59.30, 24.35))
    assert got == []


def gate_at(t0, lon0, lon1, lat=59.96):
    """When a steady move along lat from lon0 (at t0) to lon1 (a minute later) goes
    between Utterböte and Östra Styrskär."""
    (la, lo_a), (lb, lo_b) = INNER_TIMING_GATE
    gate_lon = lo_a + (lo_b - lo_a) * (lat - la) / (lb - la)
    return round(t0 + 60 * (gate_lon - lon0) / (lon1 - lon0))


def test_outer_passages_are_timed_at_the_meridian(tmp_path):
    store, det, got = make(tmp_path, [("East", "inner", "line", EAST_END), ("West", "inner", "line", WEST_END)])
    det.on_position(pos(1000, 59.86, 24.45))  # 24.40 a half of the way to the next report
    det.on_position(pos(1060, 59.86, 24.35))
    assert got[0]["porkkala_ts"] == 1030
    assert [r[9] for r in store.passage_rows()] == [1030]


def test_inner_passages_are_timed_between_utterbote_and_ostra_styrskar(tmp_path):
    # Westbound: recorded at the east line, timed where it then goes through the gate
    # (the meridian after that changes nothing).
    store, det, got = make(tmp_path, [("East", "inner", "line", EAST_END), ("West", "inner", "line", WEST_END)])
    for i, lon in enumerate((24.60, 24.50, 24.46, 24.44, 24.38, 24.30)):
        det.on_position(pos(1000 + i * 60, 59.96, lon))
    inner = store.passages(route="inner")[0]
    assert inner["ts"] == 1060 and inner["porkkala_ts"] == gate_at(1120, 24.46, 24.44)
    # Eastbound: the meridian comes first and stands in until the gate is reached.
    store, det, got = make(sub(tmp_path, "east"), [("East", "inner", "line", EAST_END), ("West", "inner", "line", WEST_END)])
    for i, lon in enumerate((24.20, 24.30, 24.38, 24.42)):
        det.on_position(pos(1000 + i * 60, 59.96, lon, cog=90))
    assert store.passages()[0]["porkkala_ts"] == 1150
    det.on_position(pos(1240, 59.96, 24.44, cog=90))
    det.on_position(pos(1300, 59.96, 24.47, cog=90))
    assert [(p["route"], p["porkkala_ts"]) for p in store.passages()] == [("inner", gate_at(1240, 24.44, 24.47))]
    # One line only: the meridian made an outer passage, the inner one replaces it and
    # takes the gate's time.
    store, det, got = make(sub(tmp_path, "one"), [("East", "inner", "line", EAST_END)])
    for i, lon in enumerate((24.36, 24.42, 24.44, 24.47, 24.53, 24.57)):
        det.on_position(pos(1000 + i * 60, 59.96, lon, cog=90))
    assert [p["route"] for p in got] == ["outer", "inner"]
    assert [(p["route"], p["porkkala_ts"]) for p in store.passages()] == [("inner", gate_at(1120, 24.44, 24.47))]
    assert got[1]["porkkala_ts"] == gate_at(1120, 24.44, 24.47)


def test_inner_passage_missing_the_gate_is_timed_at_the_meridian(tmp_path):
    store, det, got = make(tmp_path, [("East", "inner", "line", EAST_END), ("West", "inner", "line", WEST_END)])
    t = 1000
    for i, lon in enumerate((24.60, 24.50, 24.42, 24.38, 24.30)):
        det.on_position(pos(t + i * 60, 60.0, lon))  # north of Utterböte
    inner = store.passages(route="inner")[0]
    assert inner["ts"] < inner["porkkala_ts"] == t + 2 * 60 + 30
    # One line only: the inner passage takes over the dropped outer one's time.
    store, det, got = make(sub(tmp_path, "one"), [("West", "inner", "line", WEST_END)])
    det.on_position(pos(1000, 60.0, 24.45))
    det.on_position(pos(1060, 60.0, 24.35))
    det.on_position(pos(1120, 60.0, 24.22))
    assert [(p["route"], p["porkkala_ts"]) for p in store.passages()] == [("inner", 1030)]


def test_earlier_passages_are_timed_from_the_tracks(tmp_path):
    from ferrywatch.passages import backfill_timing
    store = Store(tmp_path / "t.db")
    inner = store.add_passage({"mmsi": MMSI, "ts": 2000, "route": "inner", "direction": "west", "zone_id": 1,
                               "lat": 59.96, "lon": 24.5, "sog": 17.0})
    store.set_porkkala_ts(inner, 2350)  # timed at the meridian by 0.36.1-era code
    outer = store.add_passage({"mmsi": MMSI, "ts": 90000, "route": "outer", "direction": "west", "zone_id": 0,
                               "lat": 59.86, "lon": 24.4, "sog": 17.0})  # no track kept for it
    for ts, lon in ((2000, 24.50), (2240, 24.46), (2300, 24.44), (2400, 24.36), (2500, 24.30)):
        store.insert_position(pos(ts, 59.96, lon))
    assert backfill_timing(store, 0) == 1
    by_id = {p["id"]: p for p in store.passages()}
    assert by_id[inner]["porkkala_ts"] == gate_at(2240, 24.46, 24.44)
    assert by_id[outer]["porkkala_ts"] is None
    # An outer passage with its track is timed at the meridian.
    store.insert_position(pos(89970, 59.86, 24.45))
    store.insert_position(pos(90030, 59.86, 24.35))
    assert backfill_timing(store, 0) == 2
    assert {p["id"]: p for p in store.passages()}[outer]["porkkala_ts"] == 90000


def test_a_line_crossed_while_the_app_restarts_still_counts(tmp_path, monkeypatch):
    import time

    import ferrywatch.__main__ as main
    from ferrywatch.config import Options

    monkeypatch.setattr(main, "DATA_DIR", tmp_path)
    now = int(time.time())

    def loc(ts, lon):
        return {"time": ts, "lat": 60.0, "lon": lon, "sog": 17.0, "cog": 270.0, "heading": 270}

    def app():
        fw = main.FerryWatch(Options())
        got = []
        fw.detector.on_passage = got.append
        fw.tracker.subscribe(fw.detector.on_event)
        return fw, got
    fw, got = app()
    for z in fw.store.zones():
        fw.store.delete_zone(z["id"])
    fw.store.add_zone("Inner", "inner", "line", GATE)
    fw.detector.reload_zones()
    fw.tracker.on_location(MMSI, loc(now - 300, 24.48))
    fw.tracker.on_location(MMSI, loc(now - 240, 24.45))
    assert got == []
    fw.store.close()

    fw, got = app()  # two minutes later, past the line
    fw.tracker.on_location(MMSI, loc(now - 120, 24.38))
    assert [(p["route"], p["direction"], p["ts"]) for p in got] == [("inner", "west", now - 120)]
    fw.store.close()

    fw, got = app()  # restarted again: the same crossing isn't counted twice
    fw.tracker.on_location(MMSI, loc(now - 60, 24.36))
    assert got == [] and len(fw.store.passages()) == 1
