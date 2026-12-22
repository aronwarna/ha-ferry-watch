from ferrywatch.ais import rest_feature_to_location


def test_rest_feature_conversion():
    feature = {
        "mmsi": 230184000,
        "geometry": {"type": "Point", "coordinates": [24.95, 60.16]},
        "properties": {"sog": 0.1, "cog": 12.3, "heading": 200, "timestampExternal": 1_700_000_000_123},
    }
    assert rest_feature_to_location(feature) == {
        "lat": 60.16, "lon": 24.95, "time": 1_700_000_000, "sog": 0.1, "cog": 12.3, "heading": 200,
    }


def test_rest_feature_without_geometry():
    assert rest_feature_to_location({"properties": {}}) is None


def test_mqtt_message_reaches_tracker(tmp_path):
    import asyncio
    import json

    import paho.mqtt.client as mqtt

    from ferrywatch.ais import DigitrafficFeed
    from ferrywatch.store import Store
    from ferrywatch.tracker import Tracker

    async def run():
        store = Store(tmp_path / "t.db")
        store.add_ship(230184000, "Silja Serenade", "#000")
        tracker = Tracker(store)
        tracker.load()
        feed = DigitrafficFeed(asyncio.get_running_loop(), None, store, tracker)
        for topic, payload in [
            ("vessels-v2/230184000/location", {"time": 1000, "lat": 60.1, "lon": 24.9, "sog": 15.0, "cog": 250.0}),
            ("vessels-v2/230184000/metadata", {"destination": "STOCKHOLM", "timestamp": 1_000_000}),
            ("vessels-v2/230184000/locations", {"time": 1060, "lat": 60.09, "lon": 24.8, "sog": 15.0}),
            ("vessels-v2/status", {"updated": 1}),
        ]:
            msg = mqtt.MQTTMessage(topic=topic.encode())
            msg.payload = json.dumps(payload).encode()
            feed._on_message(None, None, msg)
        await asyncio.sleep(0)
        return tracker, feed

    tracker, feed = asyncio.run(run())
    summary = tracker.ship_summary(230184000)
    assert summary["position"]["ts"] == 1060
    assert summary["destination"] == "STOCKHOLM"
    assert feed.message_count == 3


VESSEL_LIST = """[
  {"mmsi": 230184000, "name": "SILJA SERENADE", "shipType": 60, "referencePointA": 160, "referencePointB": 43,
   "destination": "SESTO>FIHEL", "timestamp": 1700000000000},
  {"mmsi": 265004000, "name": "SILJA SYMPHONY", "shipType": 60, "destination": "", "timestamp": 1700000000000},
  {"mmsi": 230000001, "name": "SILJA@@@@", "shipType": 37, "timestamp": 1700000000000},
  {"mmsi": 276000101, "name": "MEGASTAR", "shipType": 69, "timestamp": 1700000000000},
  {"mmsi": 230000002, "name": "UTÖ", "shipType": 60, "timestamp": 1700000000000},
  {"name": "NO MMSI"}
]"""


def make_feed(store, text, tracker=None):
    from ferrywatch.ais import DigitrafficFeed
    from ferrywatch.tracker import Tracker

    feed = DigitrafficFeed(None, None, store, tracker or Tracker(store))
    feed.vessel_list_source = lambda: text
    return feed


def test_iter_json_array():
    from ferrywatch.ais import iter_json_array
    assert list(iter_json_array(' [ {"a": 1} , {"b": [2, 3]},{"c":"]"} ] ')) == [{"a": 1}, {"b": [2, 3]}, {"c": "]"}]
    assert list(iter_json_array("[]")) == []


def test_vessel_directory_and_search(tmp_path):
    import asyncio

    from ferrywatch.fleets import FleetMatcher
    from ferrywatch.store import Store

    store = Store(tmp_path / "t.db")
    feed = make_feed(store, VESSEL_LIST)
    matcher = FleetMatcher(now_ms=1700000000000)
    count = asyncio.run(feed.refresh_directory(matcher))
    assert count == 5 and store.vessel_count() == 5
    assert matcher.result()[276000101] == {"fleet": "tallink", "name": "Megastar"}
    assert [r["mmsi"] for r in feed.search("silja")] == [230000001, 230184000, 265004000]
    assert feed.search("silja serenade")[0] == {
        "mmsi": 230184000, "name": "Silja Serenade", "destination": "SESTO>FIHEL", "ship_type": 60, "length": 203}
    assert [r["mmsi"] for r in feed.search("2650")] == [265004000]
    assert [r["mmsi"] for r in feed.search("utö")] == [230000002]  # accents fold like AIS names
    assert feed.search("100%") == [] and feed.search("") == []
    assert store.vessels_named("SILJA SYMPHONY") == [265004000]
    assert store.vessel_info([230184000, 1])[230184000]["length"] == 203


def test_bad_vessel_list_keeps_directory(tmp_path):
    import asyncio

    import pytest

    from ferrywatch.store import Store

    store = Store(tmp_path / "t.db")
    asyncio.run(make_feed(store, VESSEL_LIST).refresh_directory())
    with pytest.raises(ValueError):  # cut off half way
        asyncio.run(make_feed(store, '[{"mmsi": 1, "name": "A"}, {"mmsi": 2, ').refresh_directory())
    assert store.vessel_count() == 5


def test_reflagged_ship_found_in_directory(tmp_path):
    import asyncio

    from ferrywatch.store import Store
    from ferrywatch.tracker import Tracker

    store = Store(tmp_path / "t.db")
    store.add_ship(265999999, "Silja Symphony", "#000", auto_resolve=True)
    tracker = Tracker(store)
    tracker.load()
    feed = make_feed(store, VESSEL_LIST, tracker)

    async def no_positions(url, params=None):
        return {"features": []}
    feed._get_json = no_positions
    asyncio.run(feed.resolve_reflagged())
    assert store.ship(265004000) and not store.ship(265999999)
    assert set(tracker.ships) == {265004000}


def starting_feed(tmp_path, answer, ships=(230184000, 265004000)):
    """A feed about to start, with its live connection and Digitraffic's answers made up."""
    from ferrywatch.ais import DigitrafficFeed
    from ferrywatch.store import Store
    from ferrywatch.tracker import Tracker

    store = Store(tmp_path / "t.db")
    for mmsi in ships:
        store.add_ship(mmsi, f"Ship {mmsi}", "#000")
    tracker = Tracker(store)
    tracker.load()
    feed = DigitrafficFeed(None, None, store, tracker)
    feed.order = []
    feed._start_mqtt = lambda: feed.order.append("live")

    async def get(url, params=None):
        mmsi = params["mmsi"] if params else int(url.rsplit("/", 1)[1])
        feed.order.append(mmsi)
        return answer(mmsi, url)
    feed._get_json = get
    return feed, tracker


def _latest(mmsi, url):
    if url.endswith("/locations"):
        return {"features": [{"geometry": {"coordinates": [24.9, 60.1]}, "properties": {
            "sog": 12, "cog": 90, "heading": 90, "timestampExternal": 1_700_000_000_000}}]}
    return {"destination": "HELSINKI", "timestamp": 1_700_000_000_000}


def test_live_positions_start_before_the_look_ups(tmp_path):
    import asyncio

    feed, tracker = starting_feed(tmp_path, _latest)
    asyncio.run(feed.start())
    assert feed.order[0] == "live" and len(feed.order) == 5
    assert tracker.ship_summary(265004000)["destination"] == "HELSINKI"


def test_an_odd_answer_stops_neither_the_live_feed_nor_the_other_ships(tmp_path, caplog):
    import asyncio

    for i, odd in enumerate((None, [], "maintenance", ValueError("not JSON"))):
        (tmp_path / str(i)).mkdir()

        def answer(mmsi, url):
            if mmsi != 230184000:
                return _latest(mmsi, url)
            if isinstance(odd, Exception):
                raise odd
            return odd
        caplog.clear()
        feed, tracker = starting_feed(tmp_path / str(i), answer)
        asyncio.run(feed.start())
        assert feed.order[0] == "live"
        assert tracker.ship_summary(265004000)["position"], odd
        assert "Could not look up the latest position of 1 of 2 ships" in caplog.text, odd


def test_look_ups_stop_early_when_the_service_is_down(tmp_path, caplog):
    import asyncio

    import aiohttp

    def down(mmsi, url):
        raise aiohttp.ClientConnectionError("no route to host")
    feed, _ = starting_feed(tmp_path, down, ships=range(230000001, 230000041))
    asyncio.run(feed.start())
    assert len(feed.order) == 1 + 5
    assert caplog.text.count("Could not look up") == 1 and "no route to host" in caplog.text


def test_a_ship_found_under_a_new_number_is_followed_live(tmp_path):
    import asyncio

    from ferrywatch.store import Store
    from ferrywatch.tracker import Tracker

    store = Store(tmp_path / "t.db")
    store.add_ship(265999999, "Silja Symphony", "#000", auto_resolve=True)
    tracker = Tracker(store)
    tracker.load()
    feed = make_feed(store, VESSEL_LIST, tracker)

    class Live:
        topics = []

        def subscribe(self, topic, qos=0):
            self.topics.append(topic)

        def unsubscribe(self, topic):
            self.topics.remove(topic)
    feed.client, feed.connected = Live(), True
    feed.sync_subscriptions()
    assert Live.topics == ["vessels-v2/265999999/+"]

    async def no_positions(url, params=None):
        return {"features": []}
    feed._get_json = no_positions
    asyncio.run(feed.start())
    assert Live.topics == ["vessels-v2/265004000/+"]
