"""The routes, auto-route, weather station and harbour endpoints, through the real web app."""

import asyncio
from types import SimpleNamespace

from aiohttp.test_utils import TestClient, TestServer

import ferrywatch.web as webmod
from ferrywatch.autoroute import AutoRouter
from ferrywatch.smartroute import SmartRouter
from ferrywatch.harbours import Harbours
from ferrywatch.simsea import fake_overpass_fetch, fake_stations_fetch
from ferrywatch.simulate import fake_chart_layer
from ferrywatch.stations import Stations
from ferrywatch.store import Store
from ferrywatch.vchart import VectorChart


def run_with_client(tmp_path, body):
    async def main():
        store = Store(tmp_path / "t.db")
        chart = VectorChart(tmp_path / "vchart", None, fake_chart_layer)
        fw = SimpleNamespace(store=store, stations=Stations(None, fake_stations_fetch),
                             harbours=Harbours(tmp_path / "harbours.json.gz", None, fake_overpass_fetch),
                             autoroute=AutoRouter(chart), smartroute=SmartRouter(chart))
        client = TestClient(TestServer(webmod.Web(fw).app))
        await client.start_server()
        try:
            await body(client, fw)
        finally:
            await client.close()
            store.close()

    asyncio.run(main())


def test_routes_saved_changed_and_deleted(tmp_path):
    async def body(client, fw):
        assert await (await client.get("/api/routes")).json() == []
        pts = [[59.98, 24.42], [59.95, 24.38], [59.93, 24.30]]
        r = await client.post("/api/routes", json={"name": "  To Rönnskär ", "points": pts, "speed": 6})
        route = await r.json()
        assert route["id"] == 1 and route["name"] == "To Rönnskär" and route["speed"] == 6 and route["shown"]
        assert route["points"] == pts
        second = await (await client.post("/api/routes", json={"points": pts[:2]})).json()
        assert second["id"] == 2 and second["name"] == "Route 2" and second["speed"] == 25
        hidden = await (await client.post("/api/routes", json={"id": 1, "shown": False})).json()
        assert hidden["shown"] is False and hidden["points"] == pts and hidden["name"] == "To Rönnskär"
        assert [r["id"] for r in await (await client.get("/api/routes")).json()] == [1, 2]
        for bad in ({"points": [[59.9, 24.4]]}, {"points": [[95, 24], [59, 24]]}, {"points": pts, "speed": 0},
                    {"points": [[60, 24]] * 501}, {"name": "x"}, [1, 2]):
            assert (await client.post("/api/routes", json=bad)).status == 400, bad
        assert (await client.post("/api/routes", json={"id": 9, "shown": True})).status == 404
        assert (await client.delete("/api/routes/1")).status == 200
        assert (await client.delete("/api/routes/1")).status == 404
        assert [r["id"] for r in fw.store.kv_get("routes")] == [2]

    run_with_client(tmp_path, body)


def test_stations_and_history(tmp_path):
    async def body(client, fw):
        data = await (await client.get("/api/stations")).json()
        assert data["error"] is None and len(data["stations"]) > 15
        mak = next(s for s in data["stations"] if s["id"] == 100997)
        assert {"ws", "wg", "wd", "t", "ts", "lat", "lon", "name"} <= set(mak)
        hist = await (await client.get("/api/stations/100997/history")).json()
        assert len(hist["points"]) >= 24 and len(hist["points"][0]) == 3
        assert (await client.get("/api/stations/1/history")).status == 404
        assert (await client.get("/api/stations/x/history")).status == 404
        sea = await (await client.get("/api/stations/134221/series?hours=24")).json()
        assert sea["n"] == 24 and len(sea["wave"]) == 24 and sea["wind"]["km"] > 0
        assert (await client.get("/api/stations/134221/series?hours=x")).status == 400
        assert (await client.get("/api/stations/1/series")).status == 404

    run_with_client(tmp_path, body)


def test_harbours_in_view(tmp_path):
    async def body(client, fw):
        first = await (await client.get("/api/harbours?bbox=24.3,59.9,24.6,60.1")).json()
        assert first["pending"]
        await fw.harbours._task
        data = await (await client.get("/api/harbours?bbox=24.3,59.9,24.6,60.1")).json()
        assert not data["pending"] and len(data["harbours"]) == 4
        assert (await client.get("/api/harbours")).status == 400
        assert (await client.get("/api/harbours?bbox=19,59,30,66")).status == 400  # too big

    run_with_client(tmp_path, body)


def test_autoroute_endpoint(tmp_path):
    async def body(client, fw):
        url = "/api/autoroute?from=59.972,24.60&to=59.946,24.40&draught=1.5"
        first = await (await client.get(url)).json()
        assert first["downloading"] > 0
        await fw.autoroute._downloading
        data = await (await client.get(url)).json()
        assert "error" not in data and data["points"][0] == [59.972, 24.6] and data["points"][-1] == [59.946, 24.4]
        for bad in ("from=1&to=2,3", "from=59,24&to=60,25&draught=x", "from=59,24&to=60,25&draught=20", "to=60,25"):
            assert (await client.get(f"/api/autoroute?{bad}")).status == 400, bad
        on = await (await client.get(url + "&on=to")).json()
        assert "error" not in on and on["points"][-1] == [59.946, 24.4]
        lines = await (await client.get("/api/fairways?bbox=59.94,24.38,59.98,24.62&draught=1.5")).json()
        assert lines["lines"] and lines["missing"] == 0
        for bad in ("bbox=1,2,3", "bbox=60,24,59,25", "bbox=59,24,60,25&draught=99", ""):
            assert (await client.get(f"/api/fairways?{bad}")).status == 400, bad

    run_with_client(tmp_path, body)


def test_passages_filtered_paged_and_as_csv(tmp_path):
    async def body(client, fw):
        for i, (mmsi, direction) in enumerate([(1, "east"), (2, "west"), (1, "west"), (2, "east"), (1, "east")]):
            fw.store.add_passage({"mmsi": mmsi, "ts": 1000 + i * 100, "route": "inner", "direction": direction,
                                  "zone_id": None, "lat": 60.0, "lon": 24.4, "sog": 18.0})

        async def ids(query):
            return [(p["mmsi"], p["ts"]) for p in await (await client.get(f"/api/passages?{query}")).json()]

        assert await ids("mmsi=1") == [(1, 1400), (1, 1200), (1, 1000)]
        assert await ids("mmsi=1,2&direction=east") == [(1, 1400), (2, 1300), (1, 1000)]
        assert await ids("since=1100&until=1400") == [(2, 1300), (1, 1200), (2, 1100)]
        assert await ids("limit=2&offset=2") == [(1, 1200), (2, 1100)]
        assert (await client.get("/api/passages?mmsi=x")).status == 400
        csv = await (await client.get("/api/passages.csv?mmsi=2")).text()
        assert len(csv.strip().splitlines()) == 3  # the header and ship 2's two

    run_with_client(tmp_path, body)


def test_route_plan_saved_with_the_points(tmp_path):
    async def body(client, fw):
        pts = [[59.98, 24.42], [59.97, 24.40], [59.95, 24.38], [59.93, 24.30]]
        plan = {"wp": [0, 2, 3], "fw": [1, 0]}
        route = await (await client.post("/api/routes", json={"points": pts, "plan": plan})).json()
        assert route["plan"] == plan
        # Only the shown switch changes: the plan stays.
        shown = await (await client.post("/api/routes", json={"id": route["id"], "shown": False})).json()
        assert shown["plan"] == plan
        # New points without a plan, or with one that doesn't fit them: no plan kept.
        for bad in (None, {"wp": [0, 5], "fw": [1]}, {"wp": [0, 2, 3], "fw": [1]}, {"wp": [0, 0, 3], "fw": [1, 1]},
                    {"wp": [0, 2, 3], "fw": [0, 0]}, {"wp": [0, 2, 3], "fw": [True, 0]}, "x"):
            r = await (await client.post("/api/routes", json={"id": route["id"], "points": pts, "plan": bad})).json()
            assert "plan" not in r, bad
        # A route with bends the user pulled the line to, and no fairway legs.
        bent = {"wp": [0, 1, 2, 3], "fw": [0, 0, 0], "bend": [1, 2]}
        r = await (await client.post("/api/routes", json={"id": route["id"], "points": pts, "plan": bent})).json()
        assert r["plan"] == bent
        for bad_bend in ([0], [3], [2, 1], ["1"], 1):
            r = await (await client.post("/api/routes", json={"id": route["id"], "points": pts,
                                                              "plan": {**bent, "bend": bad_bend}})).json()
            assert "plan" not in r, bad_bend
        # Via points on a fairway the user dragged the route onto.
        via = {"wp": [0, 1, 2, 3], "fw": [1, 1, 0], "via": [1], "bend": [2]}
        r = await (await client.post("/api/routes", json={"id": route["id"], "points": pts, "plan": via})).json()
        assert r["plan"] == via
        for bad_via in ([0], [2, 1], ["1"]):
            r = await (await client.post("/api/routes", json={"id": route["id"], "points": pts,
                                                              "plan": {**via, "via": bad_via}})).json()
            assert "plan" not in r, bad_via
        r = await (await client.post("/api/routes", json={"id": route["id"], "points": pts,
                                                          "plan": {**via, "via": [2]}})).json()
        assert "plan" not in r  # a bend and a via point at once
        assert (await client.post("/api/routes", json={"points": [[60, 24]] * 500})).status == 200

    run_with_client(tmp_path, body)


def test_harbours_by_name(tmp_path):
    async def body(client, fw):
        await client.get("/api/harbours?bbox=24.3,59.9,24.6,60.1")
        await fw.harbours._task
        data = await (await client.get("/api/harbours?q=satama&near=60.1,24.0")).json()
        names = [r[3] for r in data["harbours"]]
        assert set(names) >= {"Kantvikin venesatama", "Upinniemen satama"}
        dist = [(r[1] - 60.1) ** 2 + ((r[2] - 24.0) * 0.5) ** 2 for r in data["harbours"]]
        assert dist == sorted(dist)  # nearest first
        assert [r[3] for r in (await (await client.get("/api/harbours?q=rönn")).json())["harbours"]] == ["Rönnskär"]
        # Names starting with the words come first, whatever the distance.
        first = (await (await client.get("/api/harbours?q=kantvik&near=59.9,24.5")).json())["harbours"]
        assert first[0][3] == "Kantvikin venesatama"
        assert not (await (await client.get("/api/harbours?q=%20")).json())["harbours"]
        assert (await client.get("/api/harbours?q=x&near=bad")).status == 400

    run_with_client(tmp_path, body)


def test_water_tiles_endpoint(tmp_path):
    async def body(client, fw):
        fw.vchart = VectorChart(tmp_path / "vchart2", None, fake_chart_layer)
        n = 2 ** 12
        url = f"/api/vchart-water/12/{int((24.4 + 180) / 360 * n)}/1186"
        r = await client.get(url)
        while r.status == 202:  # the blocks are still being made
            await asyncio.sleep(0.2)
            r = await client.get(url)
        data = await r.json()
        assert r.status == 200 and data["e"] == 512 and "water" in data and "lake" in data
        assert r.headers["X-Chart-Complete"] == "1"
        assert (await client.get("/api/vchart-water/13/0/0")).status == 404  # finer than the weather needs
        assert (await client.get("/api/vchart-water/4/0/0")).status == 404

    run_with_client(tmp_path, body)


def test_smartroute_and_boats_endpoints(tmp_path):
    async def body(client, fw):
        boats = await (await client.get("/api/boats")).json()
        assert set(boats["boats"]) == {"buster_m", "buster_xl", "cabin8", "sail35"}
        assert boats["planner"]["marginal_cost"] > 1 and boats["sail"]["motor_kn"] > 0
        ask = {"from": [59.972, 24.60], "to": [59.946, 24.40], "boat": "buster_m"}
        first = await (await client.post("/api/smartroute", json=ask)).json()
        assert first["downloading"] > 0
        await fw.smartroute._downloading
        out = await (await client.post("/api/smartroute", json=ask)).json()
        assert "error" not in out and out["boat"] == "buster_m" and len(out["points"]) >= 2
        for bad in ({"from": [59.9, 24.6]}, {**ask, "draught": 40}, {**ask, "speed": "fast"}, {**ask, "to": [99, 0]}):
            assert (await client.post("/api/smartroute", json=bad)).status == 400, bad

    run_with_client(tmp_path, body)


def test_station_card(tmp_path):
    """A tap on a snow station: its week of snow with the usual, temperature and rain from
    the nearest thermometer when the post has none, and the weather station on the spot."""
    from datetime import date

    from ferrywatch import climate, simclimate, simsnow, snow

    async def body(client, fw):
        today = date(2026, 2, 12)
        st = next(r for r in await fw.stations.latest() if "t" in r)
        fw.snow = snow.SnowHistory(tmp_path / "snow", None, simsnow.fake_get, today=lambda: today)
        fw.snow.cat["fi1"] = {"k": "fi1", "src": "fmi", "id": 1, "n": "Post", "lat": st["lat"], "lon": st["lon"]}
        days = {snow.day_index(date(2026, 2, d)): d for d in range(1, 13)}
        fw.snow.put("fi1", days)
        fw.snow._note("fi1", days)
        fw.climate = climate.ClimateHistory(tmp_path / "climate", None, simclimate.fake_get, today=lambda: today, pace=0)
        fw.climate._station("fi2", "fmi", 2, "Thermometer", st["lat"] + 0.045, st["lon"])
        fw.climate.put("fi2", "tn", {climate.day_index(date(2026, 2, d)): -50 - d for d in range(1, 12)})
        fw.climate.put("fi2", "tx", {climate.day_index(date(2026, 2, d)): 10 + d for d in range(1, 12)})

        card = await (await client.get("/api/card/fi1")).json()
        assert card["n"] == "Post" and card["live"] is True
        assert card["snow"]["days"][0] == "2026-02-05" and card["snow"]["cm"] == list(range(5, 13))
        temp = card["temp"]
        assert temp["k"] == "fi2" and 4.5 < temp["km"] < 5.5  # the post has no thermometer
        assert temp["tn"][0] == -5.5 and temp["tx"][0] == 1.5 and temp["tn"][-1] is None  # today not in yet
        assert card["now"]["id"] == st["id"] and card["now"]["m"] == 0

        past = await (await client.get("/api/card/fi1?date=2026-02-08")).json()
        assert past["snow"]["days"][-1] == "2026-02-08" and past["live"] is False and "now" not in past
        assert (await client.get("/api/card/fi1?date=08.02.2026")).status == 400
        assert (await client.get("/api/card/nothing")).status == 404

        only = await (await client.get("/api/card/fi2")).json()  # a climate station without snow
        assert "snow" not in only and only["temp"]["k"] == "fi2" and only["temp"]["km"] == 0

        # A weather station on the map that is neither: the same card, with what it measures
        # now and the week from the nearest thermometer.
        wx = await (await client.get(f"/api/card/fi{st['id']}")).json()
        assert wx["n"] == st["name"] and wx["now"]["id"] == st["id"] and wx["now"]["m"] == 0
        assert wx["temp"]["k"] == "fi2"

    run_with_client(tmp_path, body)
