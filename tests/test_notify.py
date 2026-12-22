import asyncio
import io
import time
from types import SimpleNamespace

from PIL import Image

import ferrywatch.config as config
import ferrywatch.notify as notify
from ferrywatch.config import Options
from ferrywatch.mapimage import choose_zoom, render
from ferrywatch.simulate import FakeHA
from ferrywatch.store import Store
from ferrywatch.tracker import Tracker

MMSI = 230184000
AREA = [[60.2, 24.3], [60.2, 24.6], [60.0, 24.6], [60.0, 24.3]]


def blank_tile_fetcher(session=None):
    buf = io.BytesIO()
    Image.new("RGB", (256, 256), (200, 220, 230)).save(buf, "PNG")
    data = buf.getvalue()

    async def fetch(z, x, y):
        return data
    return fetch


def make_fw(tmp_path, monkeypatch, phone=(60.115, 24.45), zones=True):
    monkeypatch.setattr(config, "MEDIA_DIR", tmp_path / "media" / "ferry_watch")
    monkeypatch.setattr(notify, "http_tile_fetcher", blank_tile_fetcher)
    store = Store(tmp_path / "t.db")
    store.add_ship(MMSI, "Silja Serenade", "#2563eb")
    if zones:
        store.add_zone("Me", "phone", "polygon", AREA)
    tracker = Tracker(store)
    tracker.load()
    now = int(time.time())
    for i in range(10):
        tracker.on_location(MMSI, {"time": now - 600 + i * 60, "lat": 60.1, "lon": 24.6 - i * 0.02,
                                   "sog": 17.0, "cog": 260.0, "heading": 260})
    fw = SimpleNamespace(store=store, tracker=tracker, ha=FakeHA(phone), options=Options(),
                         photos=SimpleNamespace(remote_url=lambda m: "https://img.example/s.jpg"),
                         session=None)
    return fw, notify.Notifier(fw)


def passage(store, **kw):
    p = {"mmsi": MMSI, "ts": int(time.time()), "route": "inner", "direction": "west",
         "zone_id": 1, "lat": 60.1, "lon": 24.42, "sog": 17.0, **kw}
    p["id"] = store.add_passage(p)
    return p


def test_inner_passage_with_phone_in_area_is_sent(tmp_path, monkeypatch):
    fw, n = make_fw(tmp_path, monkeypatch)
    p = passage(fw.store)
    asyncio.run(n.handle(p))
    service, data = fw.ha.calls[-1]
    assert service == "notify.mobile_app_samsung_galaxy_s22"
    assert data["title"] == "Silja Serenade: inner route"
    assert data["message"].startswith("Towards Stockholm, 17 kn.")
    assert data["data"]["image"] == f"/media/local/ferry_watch/passage-{p['id']}.png"
    assert data["data"]["icon_url"] == "https://img.example/s.jpg"
    assert (config.MEDIA_DIR / f"passage-{p['id']}.png").exists()
    assert fw.store.passages()[0]["notified"] == 1
    assert fw.store.kv_get("last_notification")["mmsi"] == MMSI


def test_phone_outside_area_is_not_sent(tmp_path, monkeypatch):
    fw, n = make_fw(tmp_path, monkeypatch, phone=(60.4, 25.5))
    p = passage(fw.store)
    asyncio.run(n.handle(p))
    assert fw.ha.calls == []
    row = fw.store.passages()[0]
    assert row["notified"] == 0 and row["note"] == "phone outside your area"


def test_outer_and_late_passages_are_not_sent(tmp_path, monkeypatch):
    fw, n = make_fw(tmp_path, monkeypatch)
    asyncio.run(n.handle(passage(fw.store, route="outer")))
    asyncio.run(n.handle(passage(fw.store, ts=int(time.time()) - 3600)))
    assert fw.ha.calls == []
    notes = {r["note"] for r in fw.store.passages()}
    assert notes == {"outer route", "detected late (old data)"}


def test_no_area_drawn_means_always_notify(tmp_path, monkeypatch):
    fw, n = make_fw(tmp_path, monkeypatch, phone=(60.4, 25.5), zones=False)
    asyncio.run(n.handle(passage(fw.store)))
    assert len(fw.ha.calls) == 1


def test_eta_from_earlier_passage(tmp_path, monkeypatch):
    fw, n = make_fw(tmp_path, monkeypatch)
    # An earlier westbound passage whose track passes the phone 12 minutes after the gate.
    t0 = 1_000_000
    other = 230361000
    fw.store.add_ship(other, "Viking Gabriella", "#ea580c")
    fw.tracker.load()
    for i in range(30):
        fw.tracker.on_location(other, {"time": t0 + i * 60, "lat": 60.1, "lon": 24.42 - i * 0.01,
                                       "sog": 17.0, "cog": 270.0})
    fw.store.add_passage({"mmsi": other, "ts": t0, "route": "inner", "direction": "west", "zone_id": 1,
                          "lat": 60.1, "lon": 24.42, "sog": 17.0})
    title, message = n.build_message(passage(fw.store), (60.105, 24.30))
    assert "Passes nearest you in about 12 min" in message


def test_render_map_picture():
    pts = [(60.1, 24.6 - i * 0.02) for i in range(10)]
    png = asyncio.run(render(pts, (60.1, 24.4, 260), "#2563eb", blank_tile_fetcher(), extra=[(60.115, 24.45)]))
    img = Image.open(io.BytesIO(png))
    assert img.size == (800, 400)
    assert 9 <= choose_zoom(pts + [(60.1, 24.4)], 800, 400, 50) <= 13


def test_passage_event_and_last_inner_sensor(tmp_path, monkeypatch):
    fw, n = make_fw(tmp_path, monkeypatch, phone=(60.4, 25.5))  # outside the area: no alert
    p = passage(fw.store)
    asyncio.run(n.handle(p))
    event, data = fw.ha.events[-1]
    assert event == "ferry_watch_passage"
    assert data["ship"] == "Silja Serenade" and data["route"] == "inner"
    assert data["direction"] == "towards Stockholm"
    assert data["alert_sent"] is False and data["alert_note"] == "phone outside your area"
    state, attrs = fw.ha.states[notify.LAST_INNER_ENTITY]
    assert state == data["time"] and attrs["device_class"] == "timestamp"

    outer = passage(fw.store, route="outer", direction="east")
    asyncio.run(n.handle(outer))
    assert fw.ha.events[-1][1]["route"] == "outer"
    assert fw.ha.states[notify.LAST_INNER_ENTITY][0] == state  # unchanged by outer passages

    # After a Home Assistant restart the sensor is rebuilt from the database.
    fw.ha.states.clear()
    asyncio.run(n.publish_last_inner())
    assert fw.ha.states[notify.LAST_INNER_ENTITY][1]["ship"] == "Silja Serenade"


def test_feed_warnings_only_by_day():
    import datetime as dt
    day = dt.datetime(2026, 10, 18, 9, 0).timestamp()
    night = dt.datetime(2026, 10, 18, 3, 0).timestamp()
    assert notify.feed_warning_hours(day)
    assert not notify.feed_warning_hours(night)


def test_two_inner_lines_alert_once_per_trip_with_direction(tmp_path, monkeypatch):
    """Wiring as in the app: only the main tracker (my ships) feeds the detector."""
    from ferrywatch import tracker as tracker_module
    from ferrywatch.passages import Detector
    monkeypatch.setattr(tracker_module, "FUTURE_SLACK", 3600)  # the trip below runs ahead of the clock
    fw, n = make_fw(tmp_path, monkeypatch)
    store = fw.store
    store.add_zone("Inner west end", "inner", "line", [[60.05, 24.30], [59.95, 24.30]])
    store.add_zone("Inner east end", "inner", "line", [[60.05, 24.50], [59.95, 24.50]])
    store.add_ship(230000999, "Some tanker", "#000000")
    store.set_alerts(230000999, False)
    tracker = Tracker(store)
    tracker.load()
    fleet = Tracker(store, members=lambda: {276000101})
    fleet.load()
    passages = []
    detector = Detector(store, passages.append)
    tracker.subscribe(detector.on_event)

    async def run():
        now = int(time.time())  # after make_fw's earlier reports
        for i in range(20):  # westbound through both lines, a report a minute
            lon = 24.60 - i * 0.02
            for mmsi in (MMSI, 230000999):
                tracker.on_location(mmsi, {"time": now + i * 60, "lat": 60.0, "lon": lon, "sog": 17.0,
                                           "cog": 270.0, "heading": 270})
            fleet.on_location(276000101, {"time": now + i * 60, "lat": 60.0, "lon": lon, "sog": 25.0,
                                          "cog": 270.0, "heading": 270})
        for p in passages:
            await n.handle(p)

    asyncio.run(run())
    by_ship = {}
    for p in passages:
        by_ship.setdefault(p["mmsi"], []).append(p)
    assert set(by_ship) == {MMSI, 230000999}  # the fleet ship never counts
    assert len(by_ship[MMSI]) == 1 and by_ship[MMSI][0]["direction"] == "west"  # second line: same trip
    assert len(fw.ha.calls) == 1 and fw.ha.calls[0][1]["message"].startswith("Towards Stockholm")
    notes = {r["mmsi"]: r["note"] for r in store.passages()}
    assert notes[230000999] == "alerts off for this ship"


class StubWeather:
    def __init__(self, conditions):
        self.cond = conditions
        self.refreshes = 0

    def start_refresh(self, max_age):
        self.refreshes += 1

    async def latest(self, max_age, wait=None):
        return self.cond

    def conditions(self):
        return self.cond


def test_alert_has_sea_conditions_and_passage_keeps_wind(tmp_path, monkeypatch):
    fw, n = make_fw(tmp_path, monkeypatch)
    now = time.time()
    fw.weather = StubWeather({"wind": {"ms": 9.0, "gust": 13.0, "dir": 225.0, "ts": now - 300},
                              "visibility": {"km": 20.0, "weather": None, "ts": now - 300}})
    p = passage(fw.store)
    asyncio.run(n.handle(p))
    first, second = fw.ha.calls[-1][1]["message"].split("\n")
    assert first.startswith("Towards Stockholm, 17 kn.")
    assert second.startswith("Wind SW 9 m/s (gusts 13), visibility 20 km, sun") and second.endswith(".")
    assert fw.weather.refreshes == 1  # started while the phone's location was looked up
    row = fw.store.passages()[0]
    assert (row["wind_ms"], row["gust_ms"], row["wind_dir"]) == (9.0, 13.0, 225.0)


def test_stale_wind_is_left_out(tmp_path, monkeypatch):
    fw, n = make_fw(tmp_path, monkeypatch)
    fw.weather = StubWeather({"wind": {"ms": 9.0, "gust": None, "dir": 225.0, "ts": time.time() - 3 * 3600}})
    p = passage(fw.store)
    asyncio.run(n.handle(p))
    second = fw.ha.calls[-1][1]["message"].split("\n")[1]
    assert second.startswith("Sun")  # only the sun time
    assert fw.store.passages()[0]["wind_ms"] is None


class StubIce:
    async def current(self, ts):
        return {"state": "ice", "thick_cm": 31.0, "conc": 90.0}


def test_passage_keeps_water_visibility_and_ice(tmp_path, monkeypatch):
    fw, n = make_fw(tmp_path, monkeypatch)
    now = time.time()
    fw.weather = StubWeather({"wind": {"ms": 4.0, "gust": 6.0, "dir": 200.0, "ts": now - 300},
                              "visibility": {"km": 8.5, "weather": None, "ts": now - 300},
                              "water": {"c": 1.4, "ts": now - 2 * 3600}})
    fw.ice = StubIce()
    asyncio.run(n.handle(passage(fw.store, route="outer")))  # outer passages too, with no panel open
    row = fw.store.passages()[0]
    assert (row["wind_ms"], row["water_c"], row["vis_km"]) == (4.0, 1.4, 8.5)
    assert (row["ice"], row["ice_cm"], row["ice_conc"]) == ("ice", 31.0, 90.0)


def test_failed_alert_is_tried_again(tmp_path, monkeypatch):
    import aiohttp

    monkeypatch.setattr(notify, "SEND_RETRIES", (0.01, 0.01))
    fw, n = make_fw(tmp_path, monkeypatch)
    real = fw.ha.call_service
    failures = {"left": 1}

    async def flaky(service, data):
        if service.startswith("notify.") and failures["left"]:
            failures["left"] -= 1
            raise aiohttp.ClientConnectionError("Home Assistant restarting")
        await real(service, data)

    fw.ha.call_service = flaky
    p = passage(fw.store)
    asyncio.run(n.handle(p))
    assert [c for c in fw.ha.calls if c[0].startswith("notify.")]  # sent on the second try
    row = fw.store.passages()[0]
    assert row["notified"] == 1 and "try 2" in row["note"]


def test_alert_that_keeps_failing_gives_up(tmp_path, monkeypatch):
    import aiohttp

    monkeypatch.setattr(notify, "SEND_RETRIES", (0.01, 0.01))
    fw, n = make_fw(tmp_path, monkeypatch)
    tries = []

    async def broken(service, data):
        if service.startswith("notify."):
            tries.append(service)
            raise aiohttp.ClientConnectionError("down")

    fw.ha.call_service = broken
    p = passage(fw.store)
    asyncio.run(n.handle(p))
    assert len(tries) == 3
    assert fw.store.passages()[0]["notified"] == 0


def _clocked(monkeypatch):
    """A clock that only moves when the notifier sleeps."""
    clock = [time.time()]

    async def sleep(seconds):
        clock[0] += seconds
    monkeypatch.setattr(notify, "time", SimpleNamespace(time=lambda: clock[0], localtime=time.localtime,
                                                        strftime=time.strftime))
    monkeypatch.setattr(notify, "asyncio", SimpleNamespace(sleep=sleep, TimeoutError=asyncio.TimeoutError))
    return clock


def test_alert_waits_out_a_home_assistant_restart(tmp_path, monkeypatch):
    fw, n = make_fw(tmp_path, monkeypatch)
    clock = _clocked(monkeypatch)
    began = clock[0]
    for away in (90, 300, 540):
        clock[0] = began

        async def reachable():
            return clock[0] - began >= away
        fw.ha.reachable = reachable
        fw.ha.calls.clear()
        sent, note = asyncio.run(n._alert(passage(fw.store, ts=int(began))))
        assert sent and len(fw.ha.calls) == 1, (away, note)
        assert away <= clock[0] - began <= away + 30

    async def never():
        return False
    fw.ha.reachable, clock[0] = never, began
    fw.ha.calls.clear()
    sent, note = asyncio.run(n._alert(passage(fw.store, ts=int(began))))
    assert not sent and "not answering" in note and not fw.ha.calls
    assert 540 <= clock[0] - began <= notify.MAX_PASSAGE_AGE


def test_alert_waits_while_home_assistant_is_starting(tmp_path, monkeypatch):
    fw, n = make_fw(tmp_path, monkeypatch)
    clock = _clocked(monkeypatch)
    began = clock[0]
    real = fw.ha.phone_location

    async def starting():
        return clock[0] - began < 120

    async def phone_location(*a):  # the phone isn't known until everything has started
        return None if await starting() else await real(*a)
    fw.ha.starting, fw.ha.phone_location = starting, phone_location
    sent, note = asyncio.run(n._alert(passage(fw.store, ts=int(began))))
    assert sent and len(fw.ha.calls) == 1, note

    async def nowhere(*a):
        return None
    fw.ha.phone_location = nowhere  # started, and the phone can't be found: as before
    assert asyncio.run(n._alert(passage(fw.store, ts=int(clock[0])))) == (False, "phone location unknown")


def test_a_refused_alert_is_tried_longer_than_one_that_may_have_arrived(tmp_path, monkeypatch):
    import aiohttp

    fw, n = make_fw(tmp_path, monkeypatch)
    clock = _clocked(monkeypatch)
    began = clock[0]

    def refused(status):
        return aiohttp.ClientResponseError(SimpleNamespace(real_url="http://ha/x"), (), status=status, message="no")
    for err, tries in ((asyncio.TimeoutError(), 3), (refused(504), 3), (refused(400), 21)):  # 10 minutes, half a minute apart
        clock[0] = began
        tried = []

        async def broken(service, data):
            tried.append(service)
            raise err
        fw.ha.call_service = broken
        sent, note = asyncio.run(n._alert(passage(fw.store, ts=int(began))))
        assert not sent and len(tried) == tries, (err, len(tried))
        assert note.startswith("sending failed: ") and note.endswith(f"(tried {tries} times)")


def test_a_late_alert_counts_the_minutes_from_the_passage(tmp_path, monkeypatch):
    fw, n = make_fw(tmp_path, monkeypatch)
    monkeypatch.setattr(notify, "estimate", lambda *a: {"seconds": 720, "method": "history"})
    now = 1_790_000_000
    p = passage(fw.store, ts=now)
    assert "Passes nearest you in about 12 min" in n.build_message(p, (60.1, 24.3), now=now + 5)[1]
    late = n.build_message(p, (60.1, 24.3), now=now + 420)[1]
    assert f"Passes nearest you in about 5 min ({notify.clock(now + 720)})." in late
    assert f"Passed nearest you at about {notify.clock(now + 720)}." in n.build_message(p, (60.1, 24.3), now=now + 780)[1]


def test_an_alert_on_its_way_goes_out_after_an_app_restart(tmp_path, monkeypatch):
    fw, n = make_fw(tmp_path, monkeypatch)
    passage(fw.store, ts=int(time.time()) - 3600)  # too old by now
    done = passage(fw.store, ts=int(time.time()) - 200)
    fw.store.set_passage_result(done["id"], True, "sent")
    waiting = passage(fw.store, ts=int(time.time()) - 100)

    async def run():
        n.resume()
        await asyncio.gather(*n._tasks)
    asyncio.run(run())
    assert [c[0] for c in fw.ha.calls] == ["notify.mobile_app_samsung_galaxy_s22"]
    row = next(r for r in fw.store.passages() if r["id"] == waiting["id"])
    assert row["notified"] == 1 and row["note"] == "sent"
