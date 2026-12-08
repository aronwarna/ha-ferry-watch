import asyncio
import gzip
import json
import math
import os
import time

import aiohttp

from ferrywatch import vchart
from ferrywatch.simulate import fake_chart_layer
from ferrywatch.vchart import (VectorChart, _depth_band, block_bounds, blocks_for, clip_line, clip_ring,
                               lonlat_to_mercator, near_finland, simplify)


def tile_at(lat, lon, z):
    n = 2**z
    return z, int((lon + 180) / 360 * n), int((1 - math.asinh(math.tan(math.radians(lat))) / math.pi) / 2 * n)


def test_clip_ring_and_line():
    square = [(-5, -5), (5, -5), (5, 5), (-5, 5)]
    clipped = clip_ring(square, 0, 0, 10, 10)
    assert sorted(set(clipped)) == [(0, 0), (0, 5), (5, 0), (5, 5)]
    assert clip_ring(square, 20, 20, 30, 30) == []
    parts = clip_line([(-5, 1), (5, 1), (5, 20), (8, 20), (8, 5)], 0, 0, 10, 10)
    assert parts == [[(0.0, 1.0), (5.0, 1.0), (5.0, 10.0)], [(8.0, 10.0), (8.0, 5.0)]]


def test_simplify_keeps_shape_drops_noise():
    line = [(x, 0.01 * (x % 2)) for x in range(100)] + [(100, 50)]
    out = simplify(line, 0.5)
    assert out[0] == (0, 0.0) and out[-1] == (100, 50) and len(out) <= 4


def test_depth_bands():
    assert _depth_band(0, 3) == 1 and _depth_band(3, 6) == 2 and _depth_band(6, 10) == 3
    assert _depth_band(10, 20) == 4 and _depth_band(-1, 0) == 0 and _depth_band(None, None) == 4


def test_blocks_for_zoom():
    assert blocks_for(12, 2330, 1180) == [(1165, 590)]
    assert len(blocks_for(10, 582, 295)) == 4


def test_tiles_from_simulated_data(tmp_path):
    chart = VectorChart(tmp_path, None, fake_chart_layer)

    async def run():
        t12, ok12 = await chart.tile(*tile_at(60.005, 24.4, 12))
        t14, _ = await chart.tile(*tile_at(59.99, 24.47, 13))
        t9, ok9 = await chart.tile(*tile_at(60.0, 24.4, 10))
        return t12, ok12, t14, t9, ok9

    t12, ok12, t14, t9, ok9 = asyncio.run(run())
    assert ok12 and ok9
    assert t12["land"] and t12["depth"] and t12["contour"]
    assert [row[0] for row in t12["depth"]] == sorted((row[0] for row in t12["depth"]), reverse=True)
    for band, *rings in t12["depth"]:
        assert all(len(r) >= 6 and len(r) % 2 == 0 for r in rings)
        assert all(-vchart.TILE_BUFFER - 1 <= v <= vchart.EXTENT + vchart.TILE_BUFFER + 1 for r in rings for v in r)
    lighthouse = [a for a in t12["aid"] if a[2] == "m"]
    assert lighthouse and lighthouse[0][4] == 1 and lighthouse[0][5] == "Porkkala majakka"
    # Soundings from zoom 12, sparser than at 13; at zoom 10 only the major lights and lit marks.
    assert "sounding" in t14 and 0 < len(t12["sounding"]) <= 36 and "sounding" not in t9  # one a 128-unit cell
    assert all(a[2] in vchart.MAJOR_AIDS or a[4] for a in t9["aid"])
    assert chart.status()["blocks"] == 4  # the zoom-10 tile's four blocks (the others share them)


def test_a_slow_service_never_holds_the_chart_up(tmp_path):
    # OpenStreetMap's server is often full: the chart is drawn without its layers meanwhile,
    # and the official layers after them in the queue still come through.
    release = None
    asked = []

    async def fetch(key, bbox):
        asked.append(key)
        if key.startswith("reserve"):  # only OpenStreetMap has these
            await release.wait()
        return await fake_chart_layer(key, bbox)

    async def run():
        nonlocal release
        release = asyncio.Event()
        chart = VectorChart(tmp_path, None, fetch)
        z, x, y = tile_at(60.005, 24.4, 12)
        started = time.monotonic()
        tile, ok = await chart.tile(z, x, y)
        assert time.monotonic() - started < 10
        assert tile["depth"] and tile["fline"] and not ok  # drawn, but asked for again later
        # The wait for OpenStreetMap doesn't hold the download slot the next block needs.
        first = sum(a.startswith("trock") for a in asked)
        z2, x2, y2 = tile_at(60.005, 24.5, 12)
        assert blocks_for(z2, x2, y2) != blocks_for(z, x, y)
        started = time.monotonic()
        other, _ = await chart.tile(z2, x2, y2)
        assert time.monotonic() - started < 10 and other["depth"]
        assert first and sum(a.startswith("trock") for a in asked) == 2 * first
        release.set()
        for _ in range(100):
            tile, ok = await chart.tile(z, x, y)
            if ok:
                break
            await asyncio.sleep(0.05)
        assert ok and any(a.startswith("reserve") for a in asked)

    asyncio.run(run())


def test_cut_tiles_are_kept_on_disk_until_their_blocks_change(tmp_path):
    import gzip
    chart = VectorChart(tmp_path, None, fake_chart_layer)
    coords = tile_at(60.005, 24.4, 12)

    async def run():
        first, ok = await chart.tile_gz(*coords)
        assert ok and chart.tiles_from_disk == 0
        chart._forget()  # nothing in RAM: the second answer comes from the disk alone
        again, ok2 = await chart.tile_gz(*coords)
        assert ok2 and again == first and chart.tiles_from_disk == 1 and not chart._memory
        assert json.loads(gzip.decompress(again))["depth"]
        # A block part fetched again (a newer file) makes the tile be cut again.
        part = chart._path(*blocks_for(*coords)[0], "")
        later = time.time() + 5
        os.utime(part, (later, later))
        await chart.tile_gz(*coords)
        assert chart.tiles_from_disk == 1

    asyncio.run(run())
    stale = tmp_path / "tiles" / "old-rev" / "12"
    stale.mkdir(parents=True)
    (stale / "1_2.json.gz").write_bytes(b"x")
    chart.prune()
    assert not stale.exists() and list((tmp_path / "tiles" / chart._rev()).glob("*/*.json.gz"))


def test_failed_fairway_data_still_draws_depths(tmp_path):
    async def flaky(key, bbox):
        if key == "aid":
            raise aiohttp.ClientError("HTTP 503")
        return await fake_chart_layer(key, bbox)

    chart = VectorChart(tmp_path, None, flaky)
    tile, ok = asyncio.run(chart.tile(*tile_at(60.005, 24.4, 12)))
    assert ok and tile["depth"] and "aid" not in tile
    assert chart.errors == {"aid": "HTTP 503"}


def test_failed_depths_give_no_land(tmp_path):
    async def down(key, bbox):
        raise aiohttp.ClientError("HTTP 403")

    chart = VectorChart(tmp_path, None, down)
    tile, ok = asyncio.run(chart.tile(*tile_at(60.005, 24.4, 12)))
    # Not the Finnish area as solid land: only the base map's coarse land and sea.
    assert not ok and all(row[0] == 4 for row in tile.get("depth", ()))
    z, x, y = tile_at(60.005, 24.4, 12)
    finnish = vchart.make_tile(z, x, y, {})
    assert "land" not in finnish and "depth" not in finnish


EKENAS_SOUTH = (1157, 597)  # open sea south of Ekenäs, well inside Finnish waters (ben's tan strips)


def _in_rects(rects, x, y):
    return any(x0 <= x < x1 and y0 <= y < y1 for x0, y0, x1, y1 in rects)


def _wavy(y, x0=-3072, x1=68608, step=500, amp=300):
    """A ragged shore running east-west at y (block units)."""
    return [(x, y + amp * math.sin(x / 700)) for x in range(x0, x1 + 1, step)]


def test_sea_where_traficoms_depths_stop_short():
    # Depths only over the north of the block, ending at a straight chart limit: the rest is
    # sea, not land. An island in the depths (with a depth area from 0 m round it, as on any
    # shore) stays land.
    island = [(20000, 10000), (24000, 10000), (24000, 14000), (20000, 14000)]
    shore = [(19000, 9000), (25000, 9000), (25000, 15000), (19000, 15000)]
    deep = [(-3072, -3072), (68608, -3072), (68608, 30000), (-3072, 30000)]
    rows = {"depth": [[[10, 20], None, [deep, shore]], [[0, 3], None, [shore, island]]]}
    layers = vchart.layers_from_rows(rows)
    gaps = vchart.sea_gaps(*EKENAS_SOUTH, layers["depth"])
    assert _in_rects(gaps, 30000, 50000) and _in_rects(gaps, 100, 65000) and _in_rects(gaps, 65000, 31000)
    assert not _in_rects(gaps, 22000, 12000)  # the island
    assert not _in_rects(gaps, 40000, 20000)  # up in the depths (just a little way past their edge)

    tile = vchart.make_tile(11, *EKENAS_SOUTH, {EKENAS_SOUTH: layers})
    assert tile["land"]  # the Finnish area is still painted under the depths...
    (sea,) = [rings for band, *rings in tile["depth"] if band == 4 and min(rings[0][1::2]) > 200]
    assert vchart._in_water({"depth": [[4, *sea]]}, 256, 500)  # ...and the sea over its south


def test_a_shore_without_depths_beyond_stays_land():
    # The same, but the edge is a ragged shore with a depth area from 0 m along it: the
    # mainland (also where the chart has no 3 m contour there).
    shore = _wavy(30000)
    shallow = [(-3072, 28000)] + [(x, y - 2000) for x, y in shore] + [(68608, 28000)] + shore[::-1]
    deep = [(-3072, -3072), (68608, -3072), (68608, 28000), (-3072, 28000)]
    for top in (3, 6):
        rows = {"depth": [[[10, 20], None, [deep]], [[0, top], None, [shallow]]]}
        assert vchart.sea_gaps(*EKENAS_SOUTH, vchart.layers_from_rows(rows)["depth"]) == []
    rows = {"depth": [[[10, 20], None, [deep]], [[3, 6], None, [shallow]]]}  # no shore: a chart limit
    assert vchart.sea_gaps(*EKENAS_SOUTH, vchart.layers_from_rows(rows)["depth"])


def test_a_shoal_without_its_own_depth_area_is_sea():
    # Off Bogskär (ben's sample, Oct 2026): a hole in a 30-50 m area with no shallower area in
    # it and no shore round it is open sea, not an island; a hole along a 0-3 m area is one.
    deep = [(-3072, -3072), (68608, -3072), (68608, 68608), (-3072, 68608)]
    shoal = _wavy(30000, 10000, 30000)[:-1] + [(x, y + 3000) for x, y in _wavy(30000, 10000, 30000)][::-1]
    island = [(45000, 30000), (50000, 30000), (50000, 34000), (45000, 34000)]
    shore = [(44000, 29000), (51000, 29000), (51000, 35000), (44000, 35000)]
    rows = {"depth": [[[30, 50], None, [deep, shoal, shore]], [[0, 3], None, [shore, island]]]}
    gaps = vchart.sea_gaps(*EKENAS_SOUTH, vchart.layers_from_rows(rows)["depth"])
    assert _in_rects(gaps, 20000, 31500)  # the shoal
    assert not _in_rects(gaps, 47500, 32000)  # the island
    # ...painted right up under the deep area round it, so no black edge shows.
    edge = vchart.make_tile(12, 2 * EKENAS_SOUTH[0], 2 * EKENAS_SOUTH[1],
                            {EKENAS_SOUTH: vchart.layers_from_rows(rows)})
    k = 2 * vchart.EXTENT / vchart.UNITS
    sea = [rings for band, *rings in edge["depth"] if band == 4]
    for x in range(10500, 29500, 1000):
        y = 30000 + 300 * math.sin(x / 700)
        assert vchart._in_water({"depth": [[4, *rings] for rings in sea]}, x * k, (y + 60) * k), x


def test_natural_earths_land_stays_land():
    # Hanko's block, its depths stopping in a straight line: Natural Earth has the peninsula.
    deep = [(-3072, -3072), (68608, -3072), (68608, 20000), (-3072, 20000)]
    rows = {"depth": [[[10, 20], None, [deep]]]}
    hanko = (1154, 596)
    gaps = vchart.sea_gaps(*hanko, vchart.layers_from_rows(rows)["depth"])
    minx, miny, maxx, maxy = block_bounds(*hanko)
    x, y = lonlat_to_mercator(22.96, 59.84)  # on the peninsula
    assert not _in_rects(gaps, (x - minx) / (maxx - minx) * 65536, (maxy - y) / (maxy - miny) * 65536)


def test_block_without_depths_is_sea_unless_on_land():
    assert vchart.sea_gaps(*EKENAS_SOUTH, None) == [(0, 0, 65536, 65536)]
    assert vchart.sea_gaps(*tile_at(61.0, 25.0, 11)[1:], None) == []  # inland
    empty = vchart.layers_from_rows({"depth": []})
    tile = vchart.make_tile(12, 2 * EKENAS_SOUTH[0], 2 * EKENAS_SOUTH[1], {EKENAS_SOUTH: empty})
    assert "land" not in tile and tile["depth"][0][0] == 4


def test_gaps_in_the_simulated_chart(tmp_path, monkeypatch):
    # The made-up depths stopping at 59.93°, away from the sea border: no land south of there.
    monkeypatch.setenv("FW_FAKE_DEPTH_SOUTH", "59.93")
    chart = VectorChart(tmp_path, None, fake_chart_layer)
    tile, ok = asyncio.run(chart.tile(*tile_at(59.92, 24.32, 12)))
    assert ok and tile["land"]
    sea = [rings for band, *rings in tile["depth"] if band == 4]
    assert sea and vchart._in_water({"depth": tile["depth"]}, 256, 500)  # the tile's bottom is sea


def test_land_only_where_finland_is(tmp_path):
    # A tile off Tallinn lies outside Finnish waters: no Finnish land there (without the
    # foreign stand-ins, so nothing from foreign.py either).
    async def finnish_only(key, bbox):
        return await fake_chart_layer(key, bbox)

    chart = VectorChart(tmp_path, None, finnish_only)
    tile, _ = asyncio.run(chart.tile(*tile_at(59.5, 24.75, 12)))
    # Only the base map's land (Natural Earth's), none of the Finnish area.
    assert tile.get("land", []) == vchart.make_tile(*tile_at(59.5, 24.75, 12), {}, chart._base()).get("land", [])
    x, y = lonlat_to_mercator(24.4, 60.0)
    assert abs(x - 2716195.6) < 1 and abs(y - 8399737.9) < 1


def test_only_fetches_near_finland(tmp_path):
    asked = []

    async def fetch(key, bbox):
        asked.append(key)
        return await fake_chart_layer(key, bbox)

    _, bx, by = tile_at(59.0, 15.0, 11)  # off the Swedish mainland
    assert not near_finland(block_bounds(bx, by))
    _, fx, fy = tile_at(60.0, 24.4, 11)
    assert near_finland(block_bounds(fx, fy))
    chart = VectorChart(tmp_path, None, fetch)
    tile, ok = asyncio.run(chart.tile(11, bx, by))
    assert ok and asked == [] and tile.get("land", []) == vchart.make_tile(11, bx, by, {}, chart._base()).get("land", [])


def test_oversized_response_is_refused(tmp_path, monkeypatch):
    monkeypatch.setattr(vchart, "LEAN_MAX", 16 * 1024 * 1024)  # read in parts up to this, then refused

    class Content:
        async def iter_chunked(self, n):
            for _ in range(400):
                yield b"x" * 65536

    class Resp:
        status = 200
        content = Content()

        async def __aenter__(self):
            return self

        async def __aexit__(self, *exc):
            return False

    class Session:
        def get(self, *a, **kw):
            return Resp()

    chart = VectorChart(tmp_path, Session())
    try:
        asyncio.run(chart._fetch_wfs("sounding", (0, 0, 1, 1)))
    except ValueError as err:
        assert "MB of sounding data" in str(err)
    else:
        raise AssertionError("expected the response to be refused")


def test_slow_tile_answers_pending_and_finishes_in_background(tmp_path):
    release = None

    async def fetch(key, bbox):
        await release.wait()
        return await fake_chart_layer(key, bbox)

    async def run():
        nonlocal release
        release = asyncio.Event()
        chart = VectorChart(tmp_path, None, fetch)
        coords = tile_at(60.005, 24.4, 12)
        assert await chart.tile(*coords, wait=0.05) is None  # still downloading
        release.set()
        for _ in range(100):
            await asyncio.sleep(0.02)
            if not chart._pending:
                break
        result = await chart.tile(*coords, wait=0.05)
        assert result is not None and result[1] and result[0]["depth"]

    asyncio.run(run())


def test_queued_block_nobody_wants_is_skipped(tmp_path, monkeypatch):
    asked = []

    async def fetch(key, bbox):
        asked.append(key)
        return await fake_chart_layer(key, bbox)

    async def run():
        chart = VectorChart(tmp_path, None, fetch)
        z, x, y = tile_at(60.005, 24.4, 12)
        key = blocks_for(z, x, y)[0]
        async with chart._limit:  # another block is downloading
            assert await chart.tile(z, x, y, wait=0.01) is None
            chart._wanted[key] -= vchart.FORGET_AFTER + 1  # the map has moved on
        await asyncio.sleep(0.05)
        # Only the region's heritage sites (shared by many blocks) were fetched.
        assert [k for k in asked if k != "heritage"] == [] and not chart._pending
        assert not any(k[:2] == key for k in chart._failed)

    asyncio.run(run())


def test_keep_downloads_every_block_once(tmp_path, monkeypatch):
    monkeypatch.setattr(vchart, "KEEP_PAUSE", 0)
    asked = []

    async def fetch(key, bbox):
        asked.append(key)
        return await fake_chart_layer(key, bbox)

    async def run():
        chart = VectorChart(tmp_path, None, fetch)
        _, bx, by = tile_at(60.0, 24.4, 11)
        blocks = [(bx, by), (bx + 1, by)]
        task = asyncio.create_task(chart.keep(blocks))
        for _ in range(200):
            await asyncio.sleep(0.01)
            if chart.keep_status and not chart.keep_status["running"]:
                break
        assert {k: chart.keep_status[k] for k in ("total", "done", "running", "failed")} == \
            {"total": 2, "done": 2, "running": False, "failed": 0}
        assert chart.keep_status["last_ok"]
        # No key: no Land Survey parts. Each source once a block; heritage sites once for the region.
        # OpenStreetMap stand-ins only where no official source has that kind.
        def asks(key):
            names = vchart.source_names(key)
            official = {tag for tag, name in names if not name.startswith("osm:")}
            return sum(1 for tag, name in names if not name.startswith("osm:") or tag not in official)
        per_block = sum(asks(key) for part in chart._parts() for key in vchart.PARTS[part])
        # A stand-in without foreign stand-ins (see foreign.py): no foreign part either.
        assert {p for p in vchart.PARTS if p not in vchart.MML_PARTS and p != vchart.FOREIGN_PART} == \
            set(chart._parts())
        assert len(asked) == 2 * per_block + 1
        assert asked.count("heritage") == 1
        task.cancel()
        await asyncio.gather(task, return_exceptions=True)
        assert chart.keep_status is None

    asyncio.run(run())


def test_keep_moves_past_a_failing_layer(tmp_path, monkeypatch):
    monkeypatch.setattr(vchart, "KEEP_PAUSE", 0)

    async def fetch(key, bbox):
        if key.split(".")[0] in vchart.PARTS["tss"]:  # the whole part fails
            raise aiohttp.ClientConnectionError("Connection reset by peer")
        return await fake_chart_layer(key, bbox)

    async def run():
        chart = VectorChart(tmp_path, None, fetch)
        _, bx, by = tile_at(60.0, 24.4, 11)
        task = asyncio.create_task(chart.keep([(bx, by), (bx + 1, by)]))
        for _ in range(300):
            await asyncio.sleep(0.01)
            if chart.keep_status and not chart.keep_status["running"]:
                break
        # Both areas were tried; the one part that failed waits for its retry instead of
        # holding the progress at nought.
        assert chart.keep_status["done"] == 2 and chart.keep_status["failed"] == 2
        assert not chart.keep_status["running"]
        task.cancel()
        await asyncio.gather(task, return_exceptions=True)

    asyncio.run(run())


def test_dropped_connection_is_asked_again(tmp_path, monkeypatch):
    monkeypatch.setattr(vchart, "GET_RETRIES", (0, 0))
    calls = []

    async def once(self, url, params, what):
        calls.append(url)
        if len(calls) < 3:
            raise aiohttp.ClientOSError(104, "Connection reset by peer")
        return bytearray(b"{}")

    monkeypatch.setattr(VectorChart, "_get_once", once)
    chart = VectorChart(tmp_path, None)
    assert asyncio.run(chart._get_bytes("https://example.org", None, "depth")) == bytearray(b"{}")
    assert len(calls) == 3


def test_keep_blocks_cover_finnish_waters():
    blocks = vchart.keep_blocks()
    assert 2000 < len(blocks) < 3500 and len(set(blocks)) == len(blocks)
    # The Gulf of Finland first (as kept before), then the rest of the coast and the lakes.
    gulf = set(vchart.area_blocks())
    first = blocks[:len(gulf)]
    assert len(set(first) & gulf) > 0.9 * len(gulf)
    for lat, lon in ((60.0, 24.4), (60.3, 21.5), (60.1, 19.9), (63.1, 21.4), (65.0, 25.2), (61.2, 28.6)):
        assert tile_at(lat, lon, 11)[1:] in blocks  # Porkkala, the Archipelago Sea, Åland, Vaasa, Oulu, Saimaa
    assert tile_at(64.0, 26.0, 11)[1:] not in blocks  # dry land


def test_rocks_wrecks_names_and_lights(tmp_path):
    async def run():
        chart = VectorChart(tmp_path, None, fake_chart_layer, mml_key="test")
        tile, ok = await chart.tile(*tile_at(60.005, 24.4, 13))
        assert ok
        assert tile["rock"] and {r[2] for r in tile["rock"]} <= {1, 2, 3}
        assert any(n[2] == "Rönnskari" and n[3] == "i" for n in tile["name"])
        # Finnish names come before Swedish ones, so the Finnish one wins a shared spot.
        names = [n[2] for n in tile["name"]]
        assert names.index("Rönnskari") < names.index("Rönnskär")
        assert ["LFl(2) 15s"] == [t for *_, t in tile["light"] if t.startswith("LFl")]
        zoomed_out, _ = await chart.tile(*tile_at(60.005, 24.4, 11))
        assert "rock" not in zoomed_out and all(n[2] in vchart.COASTAL_TOWNS | vchart.BIG_WATERS
                                                for n in zoomed_out.get("name", []))
        rev = chart.status()["rev"]
        chart.set_mml_key("")
        assert chart.status()["rev"] != rev  # tiles cached without the key's layers are dropped

    asyncio.run(run())


def test_adding_a_key_fetches_only_the_new_part(tmp_path):
    asked = []

    async def fetch(key, bbox):
        asked.append(key)
        return await fake_chart_layer(key, bbox)

    async def run():
        chart = VectorChart(tmp_path, None, fetch)
        coords = tile_at(60.005, 24.4, 12)
        tile, ok = await chart.tile(*coords)
        assert ok and "rock" not in tile
        asked.clear()
        chart.set_mml_key("abc")
        tile, ok = await chart.tile(*coords)
        assert ok and tile["rock"]
        # Only the Land Survey's parts, each source once.
        expected = [key if tag is None else f"{key}.{tag}" for part in vchart.MML_PARTS
                    for key in vchart.PARTS[part] for tag, _ in vchart.source_names(key)]
        assert sorted(asked) == sorted(expected)

    asyncio.run(run())


HANKO = (22.95, 59.83)


def _block_at(lon, lat):
    """The zoom-11 block over a place, and the place in that block's units."""
    mx, my = vchart.lonlat_to_mercator(lon, lat)
    n = 2 ** vchart.BLOCK_Z
    fx, fy = (mx + vchart.HALF) / (2 * vchart.HALF) * n, (vchart.HALF - my) / (2 * vchart.HALF) * n
    return (int(fx), int(fy)), ((fx % 1) * vchart.UNITS, (fy % 1) * vchart.UNITS)


def test_station_names_are_left_out():
    key, (ux, uy) = _block_at(*HANKO)
    rows = {"name": [[["HANKO, POHJOINEN", "fin", 48120], ux - 50, uy], [["Hanko", "fin", 48111], ux, uy]]}
    tile = vchart.make_tile(11, *key, {key: vchart.layers_from_rows(rows)})
    assert [n[2] for n in tile["name"]] == ["Hanko"]


def test_town_and_sea_names_only_where_the_town_or_sea_is():
    # Villages, houses and lake bays share the names of coastal towns and seas: zoomed out,
    # only the real ones are named.
    def names(lon, lat, text, code, z=8):
        key, (ux, uy) = _block_at(lon, lat)
        layers = vchart.layers_from_rows({"name": [[[text, "fin", code], ux, uy]]})
        s = vchart.BLOCK_Z - z
        return [r[2] for r in vchart.make_tile(z, key[0] >> s, key[1] >> s, {key: layers}).get("name", [])]

    assert names(26.94, 60.47, "Kotka", 48111) == ["Kotka"]
    assert names(25.5, 62.0, "Kotka", 48120) == []  # a village inland
    assert names(23.13, 60.38, "Salo", 48111) == ["Salo"]
    assert names(27.5, 62.3, "Salo", 48120) == []
    assert names(20.5, 62.5, "Pohjanlahti", 36000) == ["Pohjanlahti"]  # the Gulf of Bothnia
    assert names(26.0, 62.3, "Pohjanlahti", 36000) == []  # a bay of a lake
    assert names(24.6, 59.8, "Suomenlahti", 36000) == ["Suomenlahti"]


def test_names_appear_by_zoom():
    key, (ux, uy) = _block_at(*HANKO)
    rows = {"name": [
        [["Granskär", "swe", None], ux - 400, uy],          # island, by its ending
        [["Västerfjärden", "swe", 36490], ux - 200, uy],    # water
        [["Stormossen", "swe", 35010], ux + 200, uy],       # inland
        [["HANGON LENTOKENTTÄ", "fin", 35010], ux + 400, uy],
        [["Hanko", "fin", 48111], ux, uy],                  # town
    ]}

    layers = vchart.layers_from_rows(rows)

    def names(z):
        s = z - vchart.BLOCK_Z
        tiles = [(key[0] * 2 ** s + i, key[1] * 2 ** s + j) for i in range(2 ** s) for j in range(2 ** s)]
        return sorted({r[2] for t in tiles for r in vchart.make_tile(z, *t, {key: layers}).get("name", [])})

    assert names(11) == ["Hanko"]
    assert names(12) == ["Hanko", "Västerfjärden"]  # open waters before islands
    assert names(13) == ["Granskär", "Hanko", "Västerfjärden"]
    assert names(15) == ["Granskär", "Hanko", "Stormossen", "Västerfjärden"]
    assert "HANGON LENTOKENTTÄ" in names(16)


def test_unlit_marks_hidden_when_zoomed_out(tmp_path):
    async def run():
        chart = VectorChart(tmp_path, None, fake_chart_layer)
        z, x, y = tile_at(60.0, 24.4, 11)
        out, _ = await chart.tile(z, x, y)
        # Lighthouses and sector lights, and from zoom 10 every lit mark (a lone lit buoy).
        assert out["aid"] and all(a[2] in vchart.MAJOR_AIDS or a[4] == 1 for a in out["aid"])
        assert any(a[2] not in vchart.MAJOR_AIDS for a in out["aid"])
        z9, _ = await chart.tile(9, x >> 2, y >> 2)
        assert all(a[2] in vchart.MAJOR_AIDS for a in z9.get("aid", []))

        async def children(z, x, y):
            return [a for i in (0, 1) for j in (0, 1)
                    for a in (await chart.tile(z + 1, 2 * x + i, 2 * y + j))[0].get("aid", [])]

        near = await children(z, x, y)
        assert any(a[2] not in vchart.MAJOR_AIDS for a in near) and all(a[4] == 1 or a[2] in "ms" for a in near)
        nearer = [a for i in (0, 1) for j in (0, 1) for a in await children(12, 2 * x + i, 2 * y + j)]
        assert any(a[4] == 0 for a in nearer)  # unlit marks from zoom 13

    asyncio.run(run())


def test_older_block_files_get_their_lit_marks_zoomed_out(tmp_path):
    # Files written before the zoom-10/11 level kept the lit marks: read from the next level.
    aids = [[["poiju", 1, "K", "Lit"], 30000, 30000], [["poiju", 1, "E", "Unlit"], 31000, 30000],
            [["merimajakka", 99, "K", "Major"], 32000, 30000]]
    full = vchart.layers_from_rows({"aid": aids, "depth": []})
    old = [dict(full) for _ in vchart.LEVELS]
    old[0]["aid"] = vchart.layers_from_rows({"aid": [aids[2]]})["aid"]  # as level 0 kept them then
    chart = VectorChart(tmp_path, None, fake_chart_layer)
    path = chart._path(1, 1, "")
    vchart.write_block(path, {"v": 2, "missing": [], "absent": []}, old)
    got = chart._read_parts(1, 1, [""], 0)["aid"]
    assert sorted(got.props[got.pi[i]][3] for i in range(got.n)) == ["Lit", "Major"]
    vchart.write_block(path, {"v": 2, "missing": [], "absent": [], "lit": vchart.LIT_LEVEL}, old)
    got = chart._read_parts(1, 1, [""], 0)["aid"]
    assert [got.props[got.pi[i]][3] for i in range(got.n)] == ["Major"]  # a new file's own level


def test_mml_features_are_projected_from_lonlat():
    page = {"features": [
        {"geometry": {"type": "Point", "coordinates": [24.4, 60.0]}, "properties": {"teksti": "Rönnskär", "kieli": "swe"}},
        {"geometry": {"type": "Point", "coordinates": [24.5, 60.1]}, "properties": {"nimi": "Mäkiluoto"}},
        {"geometry": None, "properties": {}},
    ]}
    feats = vchart._mml_features(page)
    first = next(feats)
    assert first["properties"]["teksti"] == "Rönnskär"
    rest = list(feats)
    assert len(rest) == 1 and rest[0]["properties"]["teksti"] == "Mäkiluoto"
    assert page["features"] == []  # taken out of the page as they're used, so it's never held twice
    _, bx, by = tile_at(60.0, 24.4, 11)
    b = vchart.LayerBuilder("point")
    vchart.build_into(b, bx, by, "name", [first], lonlat=True)
    x, y = vchart.to_block(bx, by)(*lonlat_to_mercator(24.4, 60.0))
    assert (b.layer.co[0], b.layer.co[1]) == (round(x), round(y))
    lon, lat = vchart.mercator_to_lonlat(*lonlat_to_mercator(24.4, 60.0))
    assert abs(lon - 24.4) < 1e-9 and abs(lat - 60.0) < 1e-9


def _dense_rows(islands=40, per_ring=200, seed=1):
    """Old-style rows for one block: islands with depth bands and contours, and soundings."""
    import random
    rnd = random.Random(seed)
    depth, contour, sounding = [], [], []
    for _ in range(islands):
        cx, cy, r = rnd.uniform(5000, 60000), rnd.uniform(5000, 60000), rnd.uniform(300, 2000)
        rings = [[(cx + r * s * (1 + 0.2 * math.sin(7 * a)) * math.cos(a), cy + r * s * math.sin(a))
                  for a in (2 * math.pi * i / per_ring for i in range(per_ring))] for s in (1.0, 1.3, 1.6, 2.0)]
        for i, (d1, d2) in enumerate(((0, 3), (3, 6), (6, 10))):
            depth.append([[d1, d2], None, [rings[i + 1], rings[i]]])
            contour.append([[d2], None, rings[i + 1]])
    for _ in range(2000):
        sounding.append([[round(rnd.uniform(1, 60), 1)], rnd.uniform(0, 65536), rnd.uniform(0, 65536)])
    return {"depth": depth, "contour": contour, "sounding": sounding}


def test_block_file_levels_round_trip(tmp_path):
    full = vchart.layers_from_rows(_dense_rows())
    levels = vchart.make_levels(full)
    path = tmp_path / "1_2.fwc"
    vchart.write_block(path, {"v": 2, "missing": ["aid"]}, levels)
    assert vchart.read_meta(path)["missing"] == ["aid"]
    sizes = []
    for i, level in enumerate(levels):
        meta, got = vchart.read_block(path, i)
        assert set(got) == set(level)
        for key, layer in got.items():
            for name in vchart.Layer.ARRAYS[layer.kind]:
                assert getattr(layer, name) == getattr(level[key], name)
            assert layer.props == level[key].props
        sizes.append(len(got["depth"].co))
    # Zoomed-out levels are simplified copies: fewer vertices, never more.
    assert sizes[0] < sizes[1] <= sizes[2] == len(full["depth"].co)
    assert "sounding" in levels[0] and "sounding" in levels[1]  # soundings from zoom 11
    # About 8 bytes a vertex in memory.
    vertices = len(full["depth"].co) // 2 + len(full["contour"].co) // 2
    assert full["depth"].nbytes() + full["contour"].nbytes() < 12 * vertices


def test_old_block_files_are_converted_once(tmp_path):
    import gzip
    import json
    import os
    import time

    async def fetch(key, bbox):
        return await fake_chart_layer(key, bbox)

    z, x, y = tile_at(60.005, 24.4, 12)
    bx, by = blocks_for(z, x, y)[0]
    rows = _dense_rows(islands=5)
    rows["aid"] = [[["Viitta", 2, "K", "Testi"], 30000.0, 30000.0]]
    rows["farea"] = [[[1, 9.0], None, [[(1000, 1000), (9000, 1000), (9000, 3000), (1000, 3000)]]]]
    old = tmp_path / "blocks" / f"{bx}_{by}.json.gz"
    old.parent.mkdir(parents=True)
    with gzip.open(old, "wt") as f:
        json.dump({"v": 1, "missing": [], "layers": rows}, f, separators=(",", ":"))
    then = time.time() - 86400
    os.utime(old, (then, then))
    chart = VectorChart(tmp_path, None, fetch)
    tile, ok = asyncio.run(chart.tile(z, x, y))
    new = tmp_path / "blocks" / f"{bx}_{by}.fwc"
    assert ok and not old.exists() and new.exists()
    assert abs(new.stat().st_mtime - then) < 2  # keeps its age, so it's refreshed on schedule
    assert any(a[5] == "Testi" for a in tile["aid"])
    assert tile["depth"] and tile["contour"]
    # The old file's fairway areas (no fairway number) give way to the new "fw" part's.
    data = asyncio.run(chart.block(bx, by))
    assert (1, 9.0) not in data["farea"].props and all(len(p) == 3 for p in data["farea"].props)


def test_dense_blocks_stay_small_in_memory(tmp_path, monkeypatch):
    monkeypatch.setattr(vchart, "MEMORY_BYTES", 2_000_000)

    async def fetch(key, bbox):
        return await fake_chart_layer(key, bbox)

    async def run():
        chart = VectorChart(tmp_path, None, fetch)
        _, x, y = tile_at(60.0, 24.4, 13)
        for i in range(-6, 6):
            await chart.tile(13, x + 8 * i, y)
        assert chart._memory_bytes <= 2_000_000 or len(chart._memory) == 1

    asyncio.run(run())


def test_run_shortening_clips_the_same():
    import random
    rnd = random.Random(3)
    ring = [(rnd.uniform(-3000, 3000), rnd.uniform(-3000, 3000)) for _ in range(300)]
    layer = vchart.layers_from_rows({"depth": [[[0, 3], None, [ring]]]})["depth"]
    box = (-500, -400, 700, 600)
    full = clip_ring(layer.pts(0, layer.vo[1]), *box)
    short = clip_ring(vchart._run_pts(layer, 0, layer.vo[1], *box), *box)
    assert len(short) <= len(full)
    area = lambda pts: abs(sum(ax * by - bx * ay for (ax, ay), (bx, by) in zip(pts, pts[1:] + pts[:1]))) / 2
    assert abs(area(full) - area(short)) < 1e-6 * max(1, area(full))


def test_chart_style_fields(tmp_path):
    async def run():
        chart = VectorChart(tmp_path, None, fake_chart_layer, mml_key="test")
        t12, ok = await chart.tile(*tile_at(60.005, 24.4, 12))
        t13, _ = await chart.tile(*tile_at(59.975, 24.62, 13))
        t11, _ = await chart.tile(*tile_at(60.0, 24.45, 11))
        return t12, ok, t13, t11

    t12, ok, t13, t11 = asyncio.run(run())
    assert ok
    # Light colours from the sectors, including the all-round ones of plain lights.
    lighthouse = next(a for a in t12["aid"] if a[5] == "Porkkala majakka")
    assert lighthouse[6] == "W"
    sector_light = next(a for a in t13["aid"] if a[5] == "Kallbådan")
    assert sector_light[6] == "WRG"
    assert all((r[3] - r[2]) % 360 for r in t13["sector"])  # no all-round arcs
    # Fairway class from the route data; the small-craft trunk route gets the green band.
    assert any(row[2] == 1 for row in t11["farea"])
    assert {row[1] for row in t11["fline"]} >= {1, 4}
    assert t11["band"]
    assert t13["lead"] and t13["lead"][0][0] == 234.8
    assert {row[0] for row in t12["contour"]} <= set(vchart.CONTOURS)
    assert "restrict" in t12 and t12["restrict"][0][:2] == ["01", 10]
    assert "restrict" not in t11


def test_heritage_sites(tmp_path):
    async def run():
        chart = VectorChart(tmp_path, None, fake_chart_layer, mml_key="test")
        t13, ok = await chart.tile(*tile_at(60.0, 24.58, 13))
        t11, _ = await chart.tile(*tile_at(59.97, 24.5, 11))
        t10, _ = await chart.tile(*tile_at(59.97, 24.5, 10))
        return chart, t13, ok, t11, t10

    chart, t13, ok, t11, t10 = asyncio.run(run())
    assert ok
    falken = next(h for h in t13["heritage"] if h[3] == "Falken")
    assert falken[2] == 1203 and falken[4] == 0 and falken[5] == 1 and falken[8] == 1  # a chart wreck is there too
    assert {h[2] for h in t11["heritage"]} >= {1181}
    assert "heritage" not in t10
    assert (tmp_path / "heritage").exists()
    assert "Museovirasto" in chart.status()["attribution"]


def test_coastal_defences(tmp_path):
    async def run():
        chart = VectorChart(tmp_path, None, fake_chart_layer, mml_key="test")
        island13, _ = await chart.tile(*tile_at(60.011, 24.404, 13))
        island12, _ = await chart.tile(*tile_at(60.011, 24.404, 12))
        inland, _ = await chart.tile(*tile_at(60.30, 24.40, 13))
        return island13, island12, inland

    island13, island12, inland = asyncio.run(run())
    gun = next(h for h in island13["heritage"] if h[2] == 2101)
    assert gun[5] == 5 and gun[9] == "gun positions, trenches" and gun[8] == 0
    assert not any(h[5] == 5 for h in island12.get("heritage", ()))  # land sites only up close
    assert not any(h[2] == 2103 for h in inland.get("heritage", ()))  # far from the sea


def test_coastal_filter_keeps_sites_near_the_shore():
    sea = vchart.layers_from_rows({"depth": [[[5, 10], None, [[(0, 0), (30000, 0), (30000, 65536), (0, 65536)]]]]})["depth"]
    b = vchart.LayerBuilder("point")
    shore, inland, wreck = (1, None, 1, 5, None, None, "bunkers"), (2, None, 1, 5, None, None, None), \
        (3, None, 0, 1, None, None, None)
    b.point(shore, 31500, 20000)
    b.point(inland, 60000, 20000)
    b.point(wreck, 62000, 40000)  # wrecks are kept wherever they are
    kept = vchart.coastal_filter(b.layer, sea)
    assert [kept.props[kept.pi[i]][0] for i in range(kept.n)] == [1, 3]


def test_subtypes_in_english():
    assert vchart._subtype("tykkiasemat, taisteluhaudat, tykkiasemat") == "gun positions, trenches"
    assert vchart._subtype("hylyt (metalli)") == "metal wreck"
    assert vchart._subtype("kummalliset") == "kummalliset"
    assert vchart._subtype("") is None


def test_too_big_pages_are_asked_for_in_halves(tmp_path):
    counts = []

    class Content:
        def __init__(self, body):
            self.body = body

        async def iter_chunked(self, n):
            for i in range(0, len(self.body), n):
                yield self.body[i:i + n]

    class Resp:
        status = 200

        def __init__(self, body):
            self.content = Content(body)

        async def __aenter__(self):
            return self

        async def __aexit__(self, *exc):
            return False

    class Session:
        def get(self, url, params=None, **kw):
            count = int(params["count"])
            counts.append(count)
            if count > 500:
                return Resp(b"{" + b" " * (vchart.MAX_RESPONSE + 10) + b"}")
            start = int(params["startIndex"])
            feats = [{"geometry": {"type": "Point", "coordinates": [i, i]}, "properties": {}}
                     for i in range(start, min(start + count, 1200))]
            return Resp(json.dumps({"features": feats, "numberMatched": 1200}).encode())

    import json
    chart = VectorChart(tmp_path, Session())
    got = asyncio.run(chart._fetch_wfs("sounding", (0, 0, 1, 1)))
    assert len(got) == 1200 and counts[:3] == [2000, 1000, 500]


# --- routeing, land detail, layer discovery and overviews ---------------------------------

def _tiles(chart, *spots):
    async def run():
        return [await chart.tile(*tile_at(lat, lon, z)) for z, lat, lon in spots]
    return asyncio.run(run())


def test_traffic_separation_pilots_and_signs(tmp_path):
    chart = VectorChart(tmp_path, None, fake_chart_layer)
    (tss, ok), (z10, _), (speed, _), (nowake, _), (anchor, _), (call, _) = _tiles(
        chart, (12, 59.9, 24.4), (10, 59.95, 24.62), (13, 60.034, 24.395), (13, 60.002, 24.45),
        (13, 60.032, 24.475), (11, 59.947, 24.30))
    assert ok
    lanes = sorted((row[0], row[1] or 0) for row in tss["tss"])
    # Both spellings of the separation zone are fetched; the zone is kept once.
    assert lanes == [("lane", 90.0), ("lane", 270.0), ("zone", 0)]
    assert all(len(ring) >= 6 for row in tss["tss"] for ring in row[2:])
    assert {row[0] for row in tss["tssline"]} == {"bnd"}
    assert z10["pilot"] and len(z10["pilot"][0]) == 2 and "sign" not in z10
    assert any(row[0] == "lane" for row in z10["tss"])
    assert [s[2:] for s in speed["sign"] if s[2] == "speed"] == [["speed", 10, "Porkkalan salmi"]]
    assert any(s[2:4] == ["nowake", None] for s in nowake["sign"])
    assert any(s[2] == "noanchor" and s[4] == "Rönnskär" for s in anchor["sign"])
    assert any(c[2:] == ["Porkkala", "71", 180] for c in call["call"])
    assert any(row[0] == "call" for row in call["tssline"])
    assert chart.status()["layers"]["missing"] == []


def test_sign_types():
    assert vchart._sign((11, None, 8, "x")) == ("speed", 8)
    assert vchart._sign((99, "Aallokon aiheuttamisen kielto", 0, None)) == ("nowake", None)
    assert vchart._sign((None, None, None, "Alikulkukorkeus")) == ("height", None)
    assert vchart._sign((7, "Jotain muuta", 2.5, None)) == ("other", 2.5)


def test_land_detail(tmp_path):
    chart = VectorChart(tmp_path, None, fake_chart_layer, mml_key="test")
    (h12, ok), (h13, _), (h14, _), (roads12, _), (path13, _), (sea13, _), (lake11, _), (shed14, _), \
        (church13, _), (rail12, _), (h11, _), (houses13, _) = _tiles(
            chart, (12, 60.11, 24.43), (13, 60.11, 24.43), (14, 60.11, 24.43), (12, 60.12, 24.40),
            (13, 60.006, 24.40), (13, 60.05, 24.40), (11, 60.16, 24.30), (14, 60.0755, 24.395),
            (13, 60.122, 24.45), (12, 60.205, 24.30), (11, 60.11, 24.43), (13, 60.089, 24.42))
    assert ok
    # Land contours: every 20 m at zoom 12, 10 m at 13, all from 14.
    assert {m for m, _ in h12["height"]} <= {20, 40, 60} and h12["height"]
    assert {m for m, _ in h13["height"]} <= set(range(10, 70, 10)) and 30 in {m for m, _ in h13["height"]}
    assert {15, 25} <= {m for m, _ in h14["height"]}
    assert "height" not in h11 and "road" not in h11
    # Masts with their heights (131, 82 and 59 m, one from the separate height label), as
    # their tops over the sea: the ground under each from the nearest land contour.
    assert sorted(m[3] for m in h12["landmark"] if m[2] == "mast") == [119, 131, 142]
    # Roads: major and minor at zoom 12, paths from 13, ice roads never.
    assert {r[0] for r in roads12["road"]} == {1, 2}
    assert {r[0] for r in path13["road"]} == {3}
    assert "road" not in sea13
    assert rail12["rail"] and len(rail12["rail"][0][0]) >= 4
    assert lake11["lake"] and all(len(ring) >= 6 for rings in lake11["lake"] for ring in rings)
    # Big buildings by their outline, small ones as points, the church as a landmark.
    assert [row[0] for row in shed14["buildarea"]] == ["industry"]
    assert any(m[2] == "church" for m in church13["landmark"])
    assert len(houses13["building"]) >= 5 and {b[2] for b in houses13["building"]} == {1}
    assert chart.status()["layers"]["missing"] == []


def test_join_heights():
    marks = vchart.LayerBuilder("point")
    marks.point(("mast", None, None, None), 1000, 1000)
    marks.point(("mast", "120", None, "TV"), 5000, 5000)
    marks.point(("chimney", None, None, None), 9000, 9000)
    labels = vchart.LayerBuilder("point")
    labels.point(("mast", None, "(75)"), 1100, 1050)
    labels.point(("mast", 40, None), 9050, 9000)  # beside the chimney, but a mast's height
    out = vchart.join_heights(marks.layer, labels.layer)
    assert [out.props[out.pi[i]] for i in range(out.n)] == [("mast", 75, None), ("mast", 120, "TV"),
                                                             ("chimney", None, None)]


def test_layers_a_service_lacks_are_empty_and_complete(tmp_path):
    asked = []
    lacking = {"rajoitettu:PrecautionaryArea_A", "rajoitettu:TrafficSeparationZone_A", "masto", "avoin:Rdocal_P"}

    async def fetch(key, bbox):
        asked.append(key)
        return await fake_chart_layer(key, bbox)

    fetch.catalog = lambda service: [n for n in fake_chart_layer.catalog(service) if n not in lacking]
    chart = VectorChart(tmp_path, None, fetch, mml_key="test")
    (tss, ok), (marks, ok12) = _tiles(chart, (12, 59.9, 24.4), (12, 60.11, 24.43))
    assert ok and ok12 and not chart.errors
    assert "tss.prec" not in asked and "call" not in asked and "landmark.mast" not in asked
    # The misspelt zone is all there is: asked for once a block, drawn once.
    assert asked.count("tss.zone") == asked.count("tss.lane") == 2
    assert [r[0] for r in tss["tss"]].count("zone") == 1
    assert not any(m[2] == "mast" for m in marks.get("landmark", ()))
    assert set(chart.status()["layers"]["missing"]) == lacking
    bx, by = blocks_for(*tile_at(59.9, 24.4, 12))[0]
    meta = vchart.read_meta(tmp_path / "blocks" / f"{bx}_{by}.tss.fwc")
    assert meta["missing"] == [] and "rajoitettu:PrecautionaryArea_A" in meta["absent"]


def test_unknown_layer_reply_counts_as_absent(tmp_path):
    async def fetch(key, bbox):
        if key == "tss.prec":
            raise vchart._HTTPError(400, '<ows:Exception exceptionCode="InvalidParameterValue" locator="typeName">'
                                         '<ows:ExceptionText>Feature type rajoitettu:PrecautionaryArea_A unknown')
        if key == "pilot":
            raise vchart._HTTPError(503, "Service Unavailable")
        return await fake_chart_layer(key, bbox)

    chart = VectorChart(tmp_path, None, fetch)  # no catalog: every name is tried
    tile, ok = _tiles(chart, (12, 59.9, 24.4))[0]
    assert ok and tile["tss"]
    assert "tss" not in chart.errors and chart.errors["pilot"].startswith("HTTP 503")
    assert chart.status()["layers"]["missing"] == ["rajoitettu:PrecautionaryArea_A"]


def test_depths_are_never_taken_for_absent(tmp_path):
    async def fetch(key, bbox):
        if key == "depth":
            raise vchart._HTTPError(400, "Feature type rajoitettu:DepthArea_A unknown")
        return await fake_chart_layer(key, bbox)

    fetch.catalog = lambda service: [n for n in fake_chart_layer.catalog(service) if not n.endswith("DepthArea_A")]
    chart = VectorChart(tmp_path, None, fetch)
    tile, ok = _tiles(chart, (12, 60.005, 24.4))[0]
    # Tried again later, not a blank block (just the base map's sea and land meanwhile).
    assert not ok and all(row[0] == 4 for row in tile.get("depth", ())) and "depth" in chart.errors


def test_capabilities_parsing_and_matching():
    caps = """<?xml version="1.0"?><wfs:WFS_Capabilities><ows:ServiceIdentification><ows:Title>T</ows:Title>
      </ows:ServiceIdentification><wfs:FeatureTypeList>
      <wfs:FeatureType><wfs:Name>rajoitettu:DepthArea_A</wfs:Name><wfs:Title>Depth</wfs:Title></wfs:FeatureType>
      <FeatureType><Name> rajoitettu:TrafficSeaparationZone_A </Name></FeatureType>
      </wfs:FeatureTypeList><fes:Filter_Capabilities><fes:Functions><fes:Function name="x"/></fes:Functions>
      </fes:Filter_Capabilities></wfs:WFS_Capabilities>"""
    assert vchart.wfs_type_names(caps) == {"rajoitettu:DepthArea_A", "rajoitettu:TrafficSeaparationZone_A"}
    assert vchart._wfs_match("rajoitettu:depthArea_A", {"DepthArea_A"}) == "DepthArea_A"
    assert vchart._wfs_match("avoin:Pontoon_L", {"rajoitettu:DepthArea_A"}) is None
    assert vchart._mml_match("korkeuskayra", {"Korkeus_kayra", "rakennus"}) == "Korkeus_kayra"
    assert vchart._mml_match("masto", {"mastonkorkeus"}) is None
    url, params = vchart._with_limit("https://x/items?limit=1000&offset=2000&api-key=k", None, 500)
    assert params is None and "limit=500" in url and "offset=2000" in url and "limit=1000" not in url


def test_misread_capabilities_are_not_trusted(tmp_path):
    chart = VectorChart(tmp_path, None)
    chart._set_caps(vchart.TRAFICOM_WFS, {"something:Else"}, save=False)
    assert vchart.TRAFICOM_WFS not in chart._caps
    assert chart._resolve("rajoitettu:DepthArea_A") == "rajoitettu:DepthArea_A"
    chart._set_caps(vchart.TRAFICOM_WFS, {"rajoitettu:DepthArea_A"})
    assert chart._resolve("rajoitettu:PrecautionaryArea_A") is None
    again = VectorChart(tmp_path, None)  # kept on disk across restarts
    again._load_caps()
    assert again._resolve("rajoitettu:PrecautionaryArea_A") is None and again._resolve("rajoitettu:DepthArea_A")


def test_overview_tiles(tmp_path, monkeypatch):
    chart = VectorChart(tmp_path, None, fake_chart_layer, mml_key="test")
    # Blocks get on disk as the map is looked at zoomed in; overviews are made from them.
    _tiles(chart, *[(10, lat, lon) for lat in (59.85, 59.95, 60.05) for lon in (24.1, 24.4, 24.7)])
    (t9, ok9), (t8, ok8), (empty, ok_empty), (sea, ok_sea) = _tiles(
        chart, (9, 60.0, 24.4), (8, 60.0, 24.4), (9, 65.0, 25.0), (8, 55.0, 18.0))
    for t in (t9, t8):
        assert t["land"] and t["depth"] and 0 < t["cover"] < 1
        assert t["tss"] and {row[0] for row in t["tss"]} <= set(vchart.OVERVIEW_TSS)
        assert t["contour"] and {row[0] for row in t["contour"]} <= set(vchart.OVERVIEW_CONTOURS)
        assert {row[1] for row in t["fline"]} == {1}  # merchant fairways only, the class carried along
        assert t["aid"] and all(a[2] in vchart.MAJOR_AIDS for a in t["aid"])
        assert {n[2] for n in t.get("name", ())} <= {"Suomenlahti", "Kirkkonummi"}  # seas and towns only
        for key in ("sounding", "rock", "height", "building", "sign", "heritage", "farea"):
            assert key not in t
    assert "Suomenlahti" in [n[2] for n in t8["name"]]  # (at 59.80, south of the zoom-9 tile)
    # Zoom 8 is made from zoom 9's tiles, as calm as zoom 7: its lighthouses, no sector lights.
    assert {a[2] for a in t9["aid"]} == {"m", "s"} and {a[2] for a in t8["aid"]} == {"m"}
    assert not ok9 and not ok8  # not every block of them is there yet
    # Nothing fetched up north: only the base map (Natural Earth's land, lakes and sea).
    assert empty["cover"] == 0 and not ok_empty
    assert set(empty) <= {"e", "cover", "land", "depth", "lake"} and all(row[0] == 4 for row in empty.get("depth", ()))
    # Nothing Finnish out there at all: the base map's sea.
    assert ok_sea and set(sea) <= {"e", "depth", "land", "lake"} and {row[0] for row in sea["depth"]} == {4}
    assert list((tmp_path / "overview").iterdir())
    assert not chart._memory_bytes or len(chart._memory) <= vchart.MEMORY_BLOCKS  # nothing kept for overviews
    # Kept, and read back from disk after a restart.
    again = VectorChart(tmp_path, None, fake_chart_layer, mml_key="test")
    assert json.dumps(_tiles(again, (9, 60.0, 24.4))[0][0]) == json.dumps(t9)
    # Another block of it fetched: shown as it was for a while (and not complete), then cut again.
    _tiles(again, (10, 60.15, 24.1))
    (stale, ok), = _tiles(again, (9, 60.0, 24.4))
    assert json.dumps(stale) == json.dumps(t9) and not ok
    monkeypatch.setattr(vchart, "OVERVIEW_RECUT", 0)
    (recut, _), = _tiles(again, (9, 60.0, 24.4))
    assert recut["cover"] > t9["cover"]
    # Without the Land Survey key its names aren't on overview tiles either.
    (no_key, _), = _tiles(VectorChart(tmp_path, None, fake_chart_layer), (9, 60.0, 24.4))
    assert "name" not in no_key and no_key["depth"]


def test_ram_is_let_go_when_nobody_looks(tmp_path, monkeypatch):
    monkeypatch.setattr(vchart, "IDLE_FORGET", 0.2)

    async def run():
        chart = VectorChart(tmp_path, None, fake_chart_layer)
        await chart.tile(*tile_at(60.005, 24.4, 12))
        await chart.tile(*tile_at(60.0, 24.4, 9))
        assert chart._memory
        for _ in range(3):  # still being looked at: kept
            await asyncio.sleep(0.1)
            await chart.tile(*tile_at(60.005, 24.4, 12))
        assert chart._memory
        await asyncio.sleep(0.4)
        assert not chart._memory and not chart._coast and chart._memory_bytes == 0
        tile, ok = await chart.tile(*tile_at(60.005, 24.4, 12))  # read back from disk
        assert ok and tile["depth"] and chart._memory

    asyncio.run(run())


def test_overview_level_is_skipped_by_read_block(tmp_path):
    full = vchart.layers_from_rows(_dense_rows(islands=5))
    levels = vchart.make_levels(full)
    old, new = tmp_path / "old.fwc", tmp_path / "new.fwc"
    vchart.write_block(old, {"v": 2, "missing": []}, levels)
    vchart.write_block(new, {"v": 2, "missing": ["aid"]}, levels, vchart.make_overview(full))
    assert vchart.read_meta(new)["missing"] == ["aid"]
    for i in range(len(vchart.LEVELS)):
        a, b = vchart.read_block(old, i)[1], vchart.read_block(new, i)[1]
        assert set(a) == set(b) and all(a[k].co == b[k].co for k in a)
    ov_new, ov_old = vchart.read_overview(new), vchart.read_overview(old)  # old files: from their first level
    assert set(ov_new) == {"depth", "contour"} == set(ov_old)
    assert len(ov_new["depth"].co) < len(levels[0]["depth"].co)
    assert all(float(p[0]) in vchart.OVERVIEW_CONTOURS for p in ov_new["contour"].props)


def test_dense_land_block_stays_small(tmp_path):
    import random
    rnd = random.Random(2)
    _, bx, by = tile_at(60.1, 24.4, 11)
    x0, y0, x1, y1 = block_bounds(bx, by)

    def pt():
        return rnd.uniform(x0, x1), rnd.uniform(y0, y1)

    builders = {k: vchart.LayerBuilder(vchart.SOURCES[k][2]) for k in ("height", "building", "buildarea")}
    contours = []
    for _ in range(600):
        cx, cy = pt()
        r = rnd.uniform(100, 600)
        contours.append({"geometry": {"type": "LineString", "coordinates": [
            [cx + r * math.cos(a) * (1 + 0.1 * math.sin(9 * a)), cy + r * math.sin(a)]
            for a in (2 * math.pi * i / 400 for i in range(401))]},
            "properties": {"korkeusarvo": 5 * rnd.randint(1, 12)}})
    buildings = []
    for _ in range(6000):
        cx, cy = pt()
        w, h = rnd.uniform(8, 160), rnd.uniform(8, 100)  # web-mercator metres: half that on the ground
        buildings.append({"geometry": {"type": "Polygon", "coordinates": [[[cx, cy], [cx + w, cy], [cx + w, cy + h],
                                                                            [cx, cy + h], [cx, cy]]]},
                          "properties": {"kohdeluokka": 42211}})
    vchart.build_into(builders["height"], bx, by, "height", contours)
    vchart.build_into(builders["building"], bx, by, "building", buildings, extra=builders["buildarea"])
    built = vchart.finish_part({k: b.layer for k, b in builders.items()})
    kept = len(built["height"].co) // 2
    assert kept < 600 * 401 * 0.7  # full detail simplified by about half a metre
    assert built["building"].n == 6000 and built["buildarea"].n > 0
    assert {built["building"].props[i][1] for i in built["building"].pi} == {1, 2, 3}
    levels = vchart.make_levels(built)
    path = tmp_path / f"{bx}_{by}.land.fwc"
    vchart.write_block(path, {"v": 2, "missing": []}, levels, vchart.make_overview(built))
    outline = len(built["buildarea"].co) // 2  # every building's corners, for zoom 14 and closer
    assert built["buildarea"].n > 5900 and outline <= 5 * built["buildarea"].n
    assert path.stat().st_size < 8 * (kept + 6000 + outline)  # compressed: under the arrays' 8 bytes a vertex
    assert levels[0] == {}  # nothing of it zoomed out (zoom 11 and below)
    # Zoom 13 keeps only the biggest outlines; the rest are squares there.
    assert 0 < levels[1]["buildarea"].n < built["buildarea"].n / 4
    assert all(vchart._multiple(p[0], 10) for p in levels[1]["height"].props)
    assert len(levels[1]["height"].co) < len(built["height"].co)
    assert sum(L.nbytes() for L in built.values()) < 10 * (kept + 6000) + 14 * outline + 50_000
    assert vchart.read_overview(path) == {}


def test_major_light_characters_zoomed_out(tmp_path):
    async def run():
        chart = VectorChart(tmp_path, None, fake_chart_layer, mml_key="test")
        t11, _ = await chart.tile(*tile_at(60.005, 24.40, 11))
        t13, _ = await chart.tile(*tile_at(60.005, 24.40, 13))
        return t11, t13

    t11, t13 = asyncio.run(run())
    assert any(t == "LFl(2) 15s" for _, _, t in t11.get("light", ()))  # Porkkala lighthouse
    assert len(t11.get("light", ())) < len(t13.get("light", ())) or len(t13["light"]) == 1


def test_simulated_coast_has_cables_and_depths(tmp_path):
    from ferrywatch import simscene
    chart = VectorChart(tmp_path, None, fake_chart_layer, mml_key="test")
    lon, lat = simscene._lonlat(2.6, 6.9)  # on the cable across the western bay
    tile, ok = asyncio.run(chart.tile(*tile_at(lat, lon, 12)))
    assert ok
    assert tile["cable"] and all(kind == "cable" and len(line) >= 4 for kind, line in tile["cable"])
    assert {row[0] for row in tile["depth"]} >= {1, 2, 3, 4}
    assert tile["rock"] and tile["sounding"]


def _covered(rows, x, y):
    """The rows (of [first, ...rings] or [[...rings]]) whose rings hold a point, even-odd."""
    def inside(ring):
        hit = False
        pts = list(zip(ring[0::2], ring[1::2]))
        j = len(pts) - 1
        for i, (xi, yi) in enumerate(pts):
            xj, yj = pts[j]
            if (yi > y) != (yj > y) and x < (xj - xi) * (y - yi) / (yj - yi) + xi:
                hit = not hit
            j = i
        return hit
    return [row for row in rows if sum(inside(r) for r in row if isinstance(r, list)) % 2]


def _square(x0, y0, x1, y1):
    return [(x0, y0), (x1, y0), (x1, y1), (x0, y1)]


def test_dredged_and_unsurveyed_holes_are_water():
    # A block off Porkkala's coast (inside Finnish waters, away from the sea border) whose
    # depth area has two holes: a dredged area 11 m deep and an unsurveyed area.
    _, bx, by = tile_at(59.95, 24.3, vchart.BLOCK_Z)
    assert not vchart.near_sea_border(bx, by)
    whole, dredged, unsurveyed = _square(0, 0, 65536, 65536), _square(8000, 8000, 24000, 24000), \
        _square(40000, 40000, 56000, 56000)
    full = vchart.layers_from_rows({
        "depth": [[[10, 20], None, [whole, dredged, unsurveyed]]],
        "tss": [[["dredged", None, 11.0], None, [dredged]], [["unsurveyed", None, None], None, [unsurveyed]]],
    })
    levels = vchart.make_levels(full)
    overview = vchart.make_overview(full)
    for z in (8, 9, 10, 11, 12, 14):
        data = overview if z <= vchart.OVERVIEW_LEVEL[0] else levels[vchart.level_for(z)]
        n = 2 ** (z - vchart.BLOCK_Z)
        if z >= vchart.BLOCK_Z:
            # The tile with the dredged area's middle in it (and, at zoom 11, the others').
            size = vchart.UNITS / n
            tx, ty = bx * n + int(16000 // size), by * n + int(16000 // size)
            ox, oy = (tx - bx * n) * size, (ty - by * n) * size
            k = vchart.EXTENT / size
            spots = {"dredged": (16000, 16000), "unsurveyed": (48000, 48000), "deep": (32000, 32000)}
            spots = {name: ((px - ox) * k, (py - oy) * k) for name, (px, py) in spots.items()
                     if z == vchart.BLOCK_Z or name == "dredged"}
        else:
            m = 2 ** (vchart.BLOCK_Z - z)
            tx, ty = bx // m, by // m
            k = vchart.EXTENT / (vchart.UNITS * m)
            ox, oy = (bx - tx * m) * vchart.UNITS, (by - ty * m) * vchart.UNITS
            spots = {"dredged": ((ox + 16000) * k, (oy + 16000) * k),
                     "unsurveyed": ((ox + 48000) * k, (oy + 48000) * k)}
        tile = vchart.make_tile(z, tx, ty, {(bx, by): data})
        for name, (x, y) in spots.items():
            bands = [row[0] for row in _covered(tile["depth"], x, y)]
            want = {"dredged": [4], "unsurveyed": [vchart.UNSURVEYED], "deep": [4]}[name]
            assert bands == want, (z, name, bands)
        kinds = {row[0] for row in tile.get("tss", ())}
        if z >= vchart.WATER_TSS_LIMITS_Z:
            assert kinds == {"dredged", "unsurveyed"} if z <= vchart.BLOCK_Z else "dredged" in kinds
        else:
            assert not kinds & set(vchart.WATER_TSS)  # zoomed out, only the water


def test_dredged_area_takes_the_band_of_its_least_depth():
    whole, hole = _square(0, 0, 65536, 65536), _square(8000, 8000, 24000, 24000)
    layers = vchart.layers_from_rows({
        "depth": [[[10, 20], None, [whole, hole]]],
        "tss": [[["dredged", None, 5.5], None, [hole]]],
    })
    tile = vchart.make_tile(11, 0, 0, {(0, 0): layers})
    assert [row[0] for row in _covered(tile["depth"], 16000 * 512 / 65536, 16000 * 512 / 65536)] == [2]
    # A tss part from before PART_REV (no least depth): deeper water, and fetched again.
    old = vchart.layers_from_rows({"depth": [[[10, 20], None, [whole, hole]]],
                                   "tss": [[["dredged", None], None, [hole]]]})
    tile = vchart.make_tile(11, 0, 0, {(0, 0): old})
    assert [row[0] for row in _covered(tile["depth"], 125, 125)] == [4]
    assert vchart._fetch_again({"missing": []}, "1_2.tss.fwc")
    assert not vchart._fetch_again({"missing": [], "rev": vchart.PART_REV["tss"]}, "1_2.tss.fwc")
    assert not vchart._fetch_again({"missing": []}, "1_2.fwc")
    assert vchart._fetch_again({"missing": ["depth"]}, "1_2.fwc")


def test_sea_border_gap_is_sea_and_islands_land():
    # A block on the Gulf of Finland's sea border south of Porkkala, where Traficom's depths
    # stop short of FINNISH_WATERS's border: they cover the block's north half only, with an
    # island in them (a depth area from 0 m round it) and a shoal that came without its own
    # depth area (as south of Åland, Oct 2026).
    _, bx, by = tile_at(59.74, 24.3, vchart.BLOCK_Z)
    assert vchart.near_sea_border(bx, by)
    north, island = _square(0, 0, 65536, 30000), _square(20000, 10000, 26000, 16000)
    shore, shoal = _square(19000, 9000, 27000, 17000), _square(40000, 10000, 46000, 16000)
    layers = vchart.layers_from_rows({"depth": [[[20, 50], None, [north, shore, shoal]],
                                                [[0, 3], None, [shore, island]]]})
    k = vchart.EXTENT / vchart.UNITS
    tile = vchart.make_tile(11, bx, by, {(bx, by): layers})
    # Find a spot in the gap that's inside FINNISH_WATERS (the border crosses the block).
    gap = next((x, y) for y in range(34000, 65536, 2000) for x in range(1000, 65536, 4000)
               if vchart._in_finnish_waters(bx, by, x, y))
    gx, gy = gap[0] * k, gap[1] * k
    assert [row[0] for row in _covered(tile["depth"], gx, gy)] == [4]
    assert not any(_covered([[r]], gx, gy) for r in tile["land"])
    ix, iy = 23000 * k, 13000 * k
    assert not _covered(tile["depth"], ix, iy)
    assert any(_covered([[r]], ix, iy) for r in tile["land"])
    sx, sy = 43000 * k, 13000 * k
    assert [row[0] for row in _covered(tile["depth"], sx, sy)] == [4]
    assert not any(_covered([[r]], sx, sy) for r in tile["land"])
    # Away from the border, land is the whole Finnish area under the depths, as before.
    assert not vchart.near_sea_border(*tile_at(60.1, 24.4, vchart.BLOCK_Z)[1:])
    assert not vchart.near_sea_border(*tile_at(65.8, 24.2, vchart.BLOCK_Z)[1:])  # Tornio


def test_sample_has_tiles_and_block_levels(tmp_path):
    chart = VectorChart(tmp_path, None, fake_chart_layer)
    sample = asyncio.run(chart.sample(24.4, 60.005, zooms=(12, 10)))
    z12 = "/".join(map(str, tile_at(60.005, 24.4, 12)))
    assert set(sample["tiles"]) == {z12, "/".join(map(str, tile_at(60.005, 24.4, 10)))}
    assert sample["tiles"][z12]["tile"]["depth"]
    levels = sample["block"]["levels"]
    assert set(levels) == {"overview", "0", "1", "2"}
    assert levels["0"]["layers"]["depth"]["rows"] == len(levels["0"]["depth"]) > 0
    assert levels["2"]["depth"] is None  # the full detail only as counts
    json.dumps(sample)  # saved as a file


def _ring(cx, cy, r, n=48, wobble=0.15, phase=0.0):
    return [(cx + r * (1 + wobble * math.sin(5 * a + phase)) * math.cos(a),
             cy + r * (1 + wobble * math.sin(5 * a + phase)) * math.sin(a))
            for a in (2 * math.pi * i / n for i in range(n))]


def test_zoomed_out_tiles_keep_shallows_and_islands():
    """A real-shaped archipelago: one deep area over the whole block with hundreds of holes,
    25 of them holding 6-10, 3-6 and 0-3 m rings round an island and the rest islets. Every
    zoom from 8 to 12 keeps the shallows and the islands (the overview cuts zooms 8-9,
    LEVELS[0] zooms 10-11)."""
    bx, by = 1162, 595  # south of Porkkala, in Finnish waters
    rows, holes, spots = [], [], []
    m = vchart.UNITS * vchart.TILE_BUFFER // vchart.EXTENT
    for i in range(5):
        for j in range(5):
            cx, cy = 6554 + i * 13107, 6554 + j * 13107
            r = 1500 + 1000 * ((i * 7 + j * 3) % 5) / 4
            edges = [_ring(cx, cy, r + d, phase=i + j) for d in (0, 1200, 2400, 3600)]
            for (d1, d2), outer, inner in (((0, 3), 1, 0), ((3, 6), 2, 1), ((6, 10), 3, 2)):
                rows.append([[d1, d2], None, [edges[outer], edges[inner]]])
            holes.append(edges[3])
            f = 1 + 0.15 * math.sin(i + j)  # the rings' wobble at angle 0
            spots.append([(cx, cy, None), *((cx + f * (r + d), cy, band) for d, band in ((600, 1), (1800, 2), (3000, 3)))])
    for i in range(32):  # islets between them
        for j in range(32):
            cx, cy = 1024 + i * 2048, 1024 + j * 2048
            if all(math.dist((cx, cy), (6554 + a * 13107, 6554 + b * 13107)) > 6400 for a in range(5) for b in range(5)):
                holes.append(_ring(cx, cy, 200, n=12))
    assert len(holes) > 100
    box = [(-m, -m), (vchart.UNITS + m, -m), (vchart.UNITS + m, vchart.UNITS + m), (-m, vchart.UNITS + m)]
    rows.append([[10, 20], None, [box, *holes]])
    full = vchart.layers_from_rows({"depth": rows})
    levels, overview = vchart.make_levels(full), vchart.make_overview(full)
    for z in (8, 9, 10, 11, 12):
        data = overview if z < vchart.BLOCK_MIN_Z else levels[vchart.level_for(z)]
        if z >= vchart.BLOCK_Z:
            n = 2 ** (z - vchart.BLOCK_Z)
            tx, ty, ox, oy, k = bx * n, by * n, 0, 0, vchart.EXTENT * n / vchart.UNITS
        else:
            n = 2 ** (vchart.BLOCK_Z - z)
            tx, ty = bx // n, by // n
            ox, oy, k = (bx - tx * n) * vchart.UNITS, (by - ty * n) * vchart.UNITS, vchart.EXTENT / (vchart.UNITS * n)
        tile = vchart.make_tile(z, tx, ty, {(bx, by): data})
        assert tile["land"]
        land = right = total = 0
        wrong = []
        for island in spots:
            for x, y, band in island:
                px, py = (x + ox) * k, (y + oy) * k
                if not (0 <= px < vchart.EXTENT and 0 <= py < vchart.EXTENT):
                    continue
                if z == 8 and band is not None:
                    continue  # 60-75 m bands, under a pixel at zoom 8: only the islands there
                covered = _covered(tile["depth"], px, py)
                total += 1
                wrong.append((band, [row[0] for row in covered]))
                if band is None:
                    land += not covered and bool(_covered([[r] for r in tile["land"]], px, py))
                    right += not covered
                else:
                    right += [row[0] for row in covered][-1:] == [band]
        from collections import Counter
        bad = Counter((b, tuple(c)) for b, c in wrong if (c[-1:] != [b] if b is not None else bool(c)))
        assert total and right / total >= 0.9, (z, right, total, bad)
        assert land >= 0.9 * total / (1 if z == 8 else 4), (z, land, total)


def test_files_with_drawn_contours_are_fetched_again(tmp_path):
    # 0.16.5 drew contours along depth-area edges and marked the files "fill".
    assert vchart._fetch_again({"missing": [], "fill": 1}, "1_2.fwc")
    chart = VectorChart(tmp_path, None, fake_chart_layer)

    async def run():
        z, x, y = tile_at(60.005, 24.4, 12)
        await chart.tile(z, x, y)
        key = vchart.blocks_for(z, x, y)[0]
        path = chart._path(*key)
        assert "fill" not in vchart.read_meta(path)
        assert not await chart._gap_filled(path)
        head, full = vchart.read_block(path, len(vchart.LEVELS) - 1)
        vchart.write_block(path, {**{k: v for k, v in head.items() if k != "ov"}, "fill": 1},
                           vchart.make_levels(full), vchart.make_overview(full))
        os.utime(path, (1000.0, time.time() - 2 * vchart.FAILED_RETRY))
        chart._filled.clear()
        chart._forget()
        assert await chart._gap_filled(path)
        await chart._ensure_part(*key, "")
        assert "fill" not in vchart.read_meta(path)
        assert time.time() - path.stat().st_mtime < 60  # fetched again
        assert not await chart._gap_filled(path)

    asyncio.run(run())


def test_lake_names_on_islands_wait_for_close_zooms():
    # An island (a hole in the depth area) with a lake on it: the lake's name doesn't take the
    # island's place until zoomed right in.
    island = [(20000, 20000), (40000, 20000), (40000, 40000), (20000, 40000)]
    shore = [(19000, 19000), (41000, 19000), (41000, 41000), (19000, 41000)]
    box = [(0, 0), (65536, 0), (65536, 65536), (0, 65536)]
    rows = {"depth": [[["10", "20"], None, [box, shore]], [["0", "3"], None, [shore, island]]],
            "name": [[["Träsket", "swe", 36200], 30000.0, 28000.0],
                     [["Träskön eller Storlandet", "swe", None], 30000.0, 32000.0],
                     [["Kyrkfjärden", "swe", 36490], 25000.0, 18000.0]]}
    layers = vchart.layers_from_rows(rows)

    def names(z):
        n = 2 ** (z - vchart.BLOCK_Z)  # the tile with the lake in it
        tile = vchart.make_tile(z, n * 1162 + 30000 * n // 65536, n * 595 + 28000 * n // 65536, {(1162, 595): layers})
        return sorted(r[2] for r in tile.get("name", []))

    assert names(13) == ["Kyrkfjärden", "Träskön eller Storlandet"]
    assert "Träsket" in names(15)


def test_leading_line_solid_only_along_the_fairway(tmp_path):
    # The simulator's Dragesvik leading line runs from its rear mark past the front mark
    # out to sea in the south, and its boat route joins it 1.4 km south of the front mark;
    # a directional light on Svartö has a narrow white beam.
    async def run():
        chart = VectorChart(tmp_path, None, fake_chart_layer, mml_key="test")
        lead_tile, _ = await chart.tile(*tile_at(59.9876, 24.0918, 14))
        dir_tile, _ = await chart.tile(*tile_at(59.9982, 24.1756, 14))
        return lead_tile, dir_tile

    lead_tile, dir_tile = asyncio.run(run())
    # Dashed by the marks, solid only from where the route joins it on out to sea.
    (bearing, line, solid), = lead_tile["lead"]
    front = next(a for a in lead_tile["aid"] if a[5] == "Dragesvik alempi")
    assert solid and all(len(piece) >= 4 for piece in solid)
    assert min(min(piece[1::2]) for piece in solid) > front[1] + 150
    assert abs(front[7] - (bearing + 180) % 360) < 0.5  # the mark's bearing out to sea
    assert all(len(a) == 7 or a[7] is None for a in lead_tile["aid"] if a[5] != "Dragesvik alempi")
    light = next(a for a in dir_tile["aid"] if a[2] == "d")
    assert light[5] == "Svartö suunta" and len(light) == 7  # not on a leading line, not leaning
    assert sorted(s[4] for s in dir_tile["sector"] if s[:2] == light[:2]) == ["p", "v", "vi"]


def test_spar_buoys_lean_clear_of_each_other():
    from ferrywatch.vchart import LayerBuilder, spar_leans
    aids = LayerBuilder("point")
    aids.point(("Viitta", 1, "E", "lone"), 10000, 10000)
    aids.point(("Viitta", 1, "E", "left"), 30000, 10000)
    aids.point(("Viitta", 2, "E", "right"), 30150, 10000)
    aids.point(("Poiju", 1, "E", "buoy"), 50000, 10000)
    fline = LayerBuilder("line")
    fline.line((None, None), [(50350, 8000), (50350, 10600)])  # just right of the buoy
    leans = spar_leans({"aid": aids.layer, "fline": fline.layer})
    assert leans[(10000, 10000)] == 0  # nothing in its way: upright
    assert leans[(30000, 10000)] < 0 < leans[(30150, 10000)]  # side by side: apart
    assert all(abs(a) <= 50 for a in leans.values())
    assert leans[(50000, 10000)] <= 10  # not its usual lean to the right, over the fairway


def _big_depth_answer():
    """A Traficom depth area as the NAS got it around the Archipelago Sea: one MultiPolygon
    whose island holes reach far outside the block asked for."""
    def square(x, y, r):
        return [[x - r, y - r], [x + r, y - r], [x + r, y + r], [x - r, y + r], [x - r, y - r]]
    holes_in = [square(1000.5 + i * 10, 1000.25, 2) for i in range(5)]
    holes_out = [square(50000 + i * 10, 50000, 2) for i in range(200)]
    far_poly = [square(90000, 90000, 100)]
    feature = {"type": "Feature", "id": "DepthArea_A.1",
               "geometry": {"type": "MultiPolygon",
                            "coordinates": [[square(0, 0, 100000), *holes_in, *holes_out], far_poly]},
               "geometry_name": "geom",
               "properties": {"DRVAL1": 10.0, "DRVAL2": 20.0, "OBJNAM": "[not] coordinates"}}
    return {"type": "FeatureCollection", "features": [feature], "numberMatched": 1, "numberReturned": 1}


def test_lean_geojson_keeps_only_what_reaches_the_block():
    body = json.dumps(_big_depth_answer()).encode()
    for size in (1, 7, 64, len(body)):  # any chunking, even mid-number or mid-key
        lean = vchart.LeanGeoJSON((0, 0, 2000, 2000))
        for i in range(0, len(body), size):
            lean.feed(body[i:i + size])
        page = lean.close()
        (feature,) = page["features"]
        assert feature["properties"] == {"DRVAL1": 10.0, "DRVAL2": 20.0, "OBJNAM": "[not] coordinates"}
        (poly,) = feature["geometry"]["coordinates"]  # the far polygon dropped whole
        assert len(poly) == 6 and poly[1][0] == [998.5, 998.25]  # outer ring and the 5 holes inside
        assert lean.kept == 6 and lean.dropped == 201


def test_page_too_big_for_one_feature_is_read_lean(tmp_path, monkeypatch):
    asked = []

    async def once(self, url, params, what):
        asked.append(int(params["count"]))
        raise vchart._TooBig("too big")

    async def lean(self, url, params, what):
        asked.append(("lean", params["count"]))
        return _big_depth_answer()

    monkeypatch.setattr(VectorChart, "_get_once", once)
    monkeypatch.setattr(VectorChart, "_get_lean", lean)
    chart = VectorChart(tmp_path, None)
    params = {"bbox": "0,0,2000,2000,EPSG:3857"}
    features = asyncio.run(chart._paged("https://example.org", params, "depth", None))
    assert len(features) == 1
    assert asked[0] == vchart.PAGE and asked[-2:] == [1, ("lean", "1")]  # halved all the way down first


def test_one_feature_over_the_page_limit_is_read_in_parts(tmp_path, monkeypatch):
    # Through the real reader: LEAN_MAX was once replaced by another constant of that name
    # (50, for spar buoys' lean), so every such feature was refused and its blocks never drawn.
    assert vchart.LEAN_MAX >= 16 * vchart.MAX_RESPONSE
    body = json.dumps(_big_depth_answer()).encode()
    monkeypatch.setattr(vchart, "MAX_RESPONSE", len(body) // 3)

    class Content:
        async def iter_chunked(self, n):
            for i in range(0, len(body), 1000):
                yield body[i:i + 1000]

    class Resp:
        status = 200

        def __init__(self):
            self.content = Content()

        async def __aenter__(self):
            return self

        async def __aexit__(self, *exc):
            return False

    class Session:
        def get(self, *a, **kw):
            return Resp()

    chart = VectorChart(tmp_path, Session())
    params = {"bbox": "0,0,2000,2000,EPSG:3857"}
    (feature,) = asyncio.run(chart._paged("https://example.org", params, "depth", None))
    assert len(feature["geometry"]["coordinates"][0]) == 6  # the parts in the block


def test_unreachable_service_is_left_alone_longer_each_time(tmp_path, monkeypatch):
    calls = []

    async def once(self, url, params, what):
        calls.append(url)
        raise asyncio.TimeoutError()

    monkeypatch.setattr(VectorChart, "_get_once", once)
    chart = VectorChart(tmp_path, None)
    try:
        asyncio.run(chart._get_bytes("https://example.org", None, "lake"))
    except asyncio.TimeoutError:
        pass
    assert len(calls) == 1  # no connection at all: not asked again at once
    now = time.time()
    pauses = []
    for _ in range(7):
        chart._service_down(vchart.MML_API)
        pauses.append(round(chart._down[vchart.MML_API] - now, -1))
    assert pauses[:3] == [vchart.SERVICE_DOWN_FOR, 2 * vchart.SERVICE_DOWN_FOR, 4 * vchart.SERVICE_DOWN_FOR]
    assert pauses[-1] == vchart.SERVICE_DOWN_MAX


def test_busy_answer_is_asked_again(tmp_path, monkeypatch):
    monkeypatch.setattr(vchart, "GET_RETRIES", (0, 0))
    calls = []

    async def once(self, url, params, what):
        calls.append(url)
        if len(calls) < 2:
            raise vchart._HTTPError(403, "<html><head><title>403 Forbidden</title></head></html>")
        return bytearray(b"{}")

    monkeypatch.setattr(VectorChart, "_get_once", once)
    chart = VectorChart(tmp_path, None)
    assert asyncio.run(chart._get_bytes("https://example.org", None, "sign")) == bytearray(b"{}")
    assert len(calls) == 2


def test_tinted_lanes_are_cut_at_their_block_edge():
    # A lane over two blocks: each block keeps it a margin past its edge. Zoomed out, where
    # one tile holds both blocks, the two copies must meet at the edge and not overlap.
    m = vchart.UNITS * vchart.TILE_BUFFER // vchart.EXTENT
    u = vchart.UNITS

    def block(x0, x1, kind):
        ring = [[x0, 20000], [x1, 20000], [x1, 40000], [x0, 40000]]
        return vchart.layers_from_rows({"tss": [[[kind, 90], [x0, 20000, x1, 40000], [ring]]]})

    def area(flat):
        pts = list(zip(flat[::2], flat[1::2]))
        return abs(sum(x0 * y1 - x1 * y0 for (x0, y0), (x1, y1) in zip(pts, pts[1:] + pts[:1]))) / 2

    for kind in ("lane", "zone"):
        tile = vchart.make_tile(10, 0, 0, {(0, 0): block(30000, u + m, kind), (1, 0): block(-m, 30000, kind)})
        rows = [r for r in tile["tss"] if r[0] == kind]
        assert len(rows) == 2
        xs = sorted(round(min(r[2][::2]), 1) for r in rows) + sorted(round(max(r[2][::2]), 1) for r in rows)
        assert 256.0 in xs[:2] and 256.0 in xs[2:]  # one piece ends, the other starts, at the edge
        k = vchart.EXTENT / (2 * u)
        assert abs(sum(area(r[2]) for r in rows) - u * k * 20000 * k) < 50  # an overlap would add ~1900
    # Outlined areas keep their margin (drawing a line twice doesn't darken it).
    tile = vchart.make_tile(10, 0, 0, {(0, 0): block(30000, u + m, "prec"), (1, 0): block(-m, 30000, "prec")})
    assert max(max(r[2][::2]) for r in tile["tss"] if min(r[2][::2]) < 200) > 256


def test_land_heights_in_millimetres():
    # The Land Survey's contour heights are millimetres; metres stay as they are.
    assert vchart._height_m(5000) == 5 and vchart._height_m(2500) == 2.5 and vchart._height_m(20) == 20
    tile = {}
    vchart._format(tile, {"height": [[(20000,), [0, 0, 5, 5]], [(2500,), [0, 0, 5, 5]]]}, 15, {})
    assert [m for m, _ in tile["height"]] == [20, 2.5]


def test_buildings_true_size():
    _, bx, by = tile_at(60.1, 24.4, 11)
    x0, y0, x1, y1 = block_bounds(bx, by)
    cx, cy = (x0 + x1) / 2, (y0 + y1) / 2
    house = {"geometry": {"type": "Polygon", "coordinates": [[[cx, cy], [cx + 24, cy], [cx + 24, cy + 20],
                                                              [cx, cy + 20], [cx, cy]]]},
             "properties": {"kohdeluokka": 42211}}
    shed = {"geometry": {"type": "Polygon", "coordinates": [[[cx + 50, cy], [cx + 56, cy], [cx + 56, cy + 6],
                                                             [cx + 50, cy + 6], [cx + 50, cy]]]},
            "properties": {"kohdeluokka": 42211}}
    points, outlines = vchart.LayerBuilder("point"), vchart.LayerBuilder("area")
    vchart.build_into(points, bx, by, "building", [house, shed], extra=outlines)
    # About 12 x 10 m on the ground at 60°N: a 11 m square's area, and its outline; the shed has no outline.
    assert [p[2] for p in points.layer.props] == [11, 3] and outlines.layer.n == 1
    rows = {"building": [[10, 10, points.layer.props[0]], [30, 10, points.layer.props[1]]]}
    z14, z13 = {}, {}
    vchart._format(z14, rows, 14, {})
    vchart._format(z13, rows, 13, {})
    assert z14["building"] == [[30, 10, 1, 3]]  # the house by its outline
    assert z13["building"] == [[10, 10, 1, 11], [30, 10, 1, 3]]
    # Files from before 0.24 have no side: drawn by size class.
    old = {}
    vchart._format(old, {"building": [[1, 2, (42211, 1)]]}, 14, {})
    assert old["building"] == [[1, 2, 1, None]]


def test_narrow_white_sector_has_the_usual_length(tmp_path):
    # The simulator's Rönnbåda has a 7° white sector over a boat route leg longer than the usual
    # wedge, so it gets the usual 1 km. A tile further along than sectors are sent for gets the
    # wedge alone.
    from ferrywatch.simscene import _lonlat
    async def run():
        chart = VectorChart(tmp_path, None, fake_chart_layer, mml_key="test")
        near, _ = await chart.tile(*tile_at(*reversed(_lonlat(9.6, 3.9)), 15))
        far, _ = await chart.tile(*tile_at(*reversed(_lonlat(9.75, 3.15)), 16))
        return near, far

    near, far = asyncio.run(run())
    rows = [r for r in near["sector"] if r[4] == "v" and len(r) == 7]
    assert len(rows) == 1  # only the narrow white one, not the green or red
    metres_per_unit = 40075016 * math.cos(math.radians(60.0)) / 2 ** 15 / vchart.EXTENT
    assert 880 < rows[0][5] * metres_per_unit < 1080
    assert abs(rows[0][6] - rows[0][5] * 4 / 3) <= 1  # its dotted edges, a third further
    assert far.get("wedge") and far["wedge"][0][2:4] == rows[0][2:4]
    # The directional light's narrow beam isn't a wedge.
    assert not any(len(r) > 5 for r in near["sector"] if r[2] in (39, 43, 47))


def test_wedge_reach_by_fairway_line():
    from ferrywatch.vchart import WEDGE_MIN, WEDGE_REACH, _wedge_reach
    # The wedge points south (y down), 8° wide.
    across = [(-3000, 7000, 3000, 7000)]
    along = [(0, 2000, 0, 30000)]
    assert _wedge_reach(0, 0, 356, 8, []) == WEDGE_REACH
    assert _wedge_reach(0, 0, 356, 8, across) == WEDGE_REACH  # a fairway crossing it doesn't count
    assert _wedge_reach(0, 0, 356, 8, along) == WEDGE_REACH  # a long leg: never longer than usual
    assert 4000 <= _wedge_reach(0, 0, 356, 8, [(0, 1000, 0, 4000)]) <= 4300  # a leg turning off sooner
    assert _wedge_reach(0, 0, 356, 8, [(0, 100, 0, 600)]) == WEDGE_MIN


def test_wedges_that_meet_stop_short_of_each_other():
    from ferrywatch.vchart import WEDGE_GAP, WEDGE_REACH as R, _untangle
    # One east from the origin; one north from below, reaching across the first near its own
    # end. The second stops short; the first, met halfway along, keeps its length.
    reach, shapes = {1: R, 2: R}, {1: (0, 0, 266, 8), 2: (0.55 * R, 0.9 * R, 176, 8)}
    _untangle(reach, shapes)
    assert reach[1] == R
    edge = 0.9 * R - 0.55 * R * math.tan(math.radians(4))  # where it meets the first's edge
    assert abs(reach[2] - (edge - WEDGE_GAP)) < 0.03 * R
    # Apart, or from one light: untouched.
    reach, shapes = {1: R, 2: R, 3: R}, {1: (0, 0, 266, 8), 2: (0, 3 * R, 266, 8), 3: (0, 0, 86, 8)}
    _untangle(reach, shapes)
    assert reach == {1: R, 2: R, 3: R}


def test_service_report_names_providers(tmp_path):
    chart = VectorChart(tmp_path, None, fake_chart_layer)
    chart._ok_at = {vchart.TRAFICOM_WFS: 100.0, vchart.TRAFICOM_OPEN_WFS: 200.0, vchart.VAYLA_WFS: 50.0}
    chart._fail_since = {vchart.VAYLA_WFS: 60.0, vchart.MML_API: 70.0}
    rows = {r["name"].split()[0]: r for r in chart.service_report()}
    assert rows["Traficom"] == {"name": rows["Traficom"]["name"], "ok": 200.0, "failing": None}
    assert rows["Väylä"]["ok"] == 50.0 and rows["Väylä"]["failing"] == 60.0
    assert rows["Land"]["ok"] is None and rows["Land"]["failing"] == 70.0


def test_rocks_merge_when_zoomed_out_and_none_goes_missing():
    from ferrywatch.vchart import ROCK_SCALE, ROCK_SIGN, merge_rocks
    under, above = (38511,), (38513,)
    # A tight cluster of five rocks, one above water, and a lone rock well away.
    cluster = [[100 + dx, 100 + dy, above if dx == 3 else under] for dx, dy in ((0, 0), (3, 2), (5, 5), (1, 6), (6, 1))]
    rows = {"rock": cluster + [[400, 300, under]], "rockpt": [[50, 50, under]], "rockctr": [[250, 250, under]]}
    merge_rocks(rows, 12, 10, 20)
    assert rows["rock"] == [[400, 300, under]]
    signs = sorted(map(tuple, rows["rockpt"]))
    # The cluster's sign stands on one of its rocks and shows the one above water; the small
    # cluster's middle from "rockctr" has its sign ("rockpt" isn't used alongside it).
    assert len(signs) == 2 and signs[1] == (250, 250, under)
    assert [signs[0][0], signs[0][1]] in [r[:2] for r in cluster] and signs[0][2][0] == 38513
    # Every rock has a sign within about a sign's width.
    cell = ROCK_SIGN * ROCK_SCALE[12]
    shown = [tuple(r[:2]) for r in rows["rock"] + rows["rockpt"]]
    for x, y, _ in cluster:
        assert min(math.hypot(x - sx, y - sy) for sx, sy in shown) < 1.6 * cell
    # Zoomed in, each rock its own sign.
    rows = {"rock": [list(r) for r in cluster]}
    merge_rocks(rows, 14, 10, 20)
    assert len(rows["rock"]) + len(rows["rockpt"]) <= 5


def test_rock_merging_is_the_same_in_neighbouring_tiles():
    from ferrywatch.vchart import EXTENT, merge_rocks
    under = (38511,)
    # Rocks along the edge between tile x=10 and x=11, given to both in their own units.
    world = [(10 * EXTENT + 500 + i * 7, 3 * EXTENT + 200 + (i % 3) * 5) for i in range(8)]
    out = []
    for tx in (10, 11):
        rows = {"rock": [[gx - tx * EXTENT, gy - 3 * EXTENT, under] for gx, gy in world]}
        merge_rocks(rows, 12, tx, 3)
        out.append(sorted((r[0] + tx * EXTENT, r[1] + 3 * EXTENT) for r in rows["rock"] + rows["rockpt"]))
    assert out[0] == out[1] and 1 <= len(out[0]) < len(world)


def test_chart_rocks_add_to_the_land_surveys():
    from ferrywatch.vchart import add_chart_rocks
    rows = {"rock": [[100, 100, (38511,)]],
            "trock": [[101, 99, ("rock", 3, 2.0)], [300, 200, ("rock", 4, 0.2)], [400, 50, ("rock", 2, None)]]}
    add_chart_rocks(rows, 14)
    assert "trock" not in rows
    # The one on top of the Land Survey's rock is the same rock; the rest become rocks awash
    # and above water.
    assert rows["rock"] == [[100, 100, (38511,)], [300, 200, (38512,)], [400, 50, (38513,)]]


def test_landmark_top_is_its_height_over_the_ground():
    from ferrywatch.vchart import LayerBuilder, landmark_top
    b = LayerBuilder("line")
    b.line((20000,), [(0, 0), (100, 0)])  # a 20 m contour, in millimetres, close by
    b.line((40000,), [(5000, 5000), (5100, 5000)])  # a higher one, too far off
    data = {"height": b.layer}
    assert landmark_top(data, ("mast", 61000, "Husö"), 50, 200) == ("mast", 81, "Husö")
    assert landmark_top({}, ("mast", 61000, None), 50, 200) == ("mast", 61, None)  # no contours: its own height
    assert landmark_top({}, ("chimney", 45, None), 0, 0) == ("chimney", 45, None)  # already metres
    assert landmark_top({}, ("church", None, None), 0, 0) == ("church", None, None)


def test_openstreetmap_stands_in_for_cables_and_reserves(tmp_path):
    chart = VectorChart(tmp_path, None, None)
    queries = []

    async def overpass(query, sink, what, near):
        queries.append(query)
        sink({"type": "way", "tags": {}, "geometry": [(24.40, 60.00), (24.45, 60.01)]})
        sink({"type": "relation", "tags": {}, "members": [{"role": "outer", "geometry": [(24.0, 60.0), (24.1, 60.0), (24.1, 60.1)]},
                                                          {"role": "outer", "geometry": [(24.2, 60.0)]}]})

    chart.foreign._overpass = overpass
    bbox = (*vchart.lonlat_to_mercator(24.3, 59.9), *vchart.lonlat_to_mercator(24.5, 60.1))
    feats = asyncio.run(chart._fetch_osm("osm:reserve", bbox, (0, 0)))
    assert [len(f["geometry"]["coordinates"]) for f in feats] == [2, 3]  # a one-point member is no line
    assert '"leisure"="nature_reserve"' in queries[0] and "out geom(59.90000,24.30000,60.10000,24.50000)" in queries[0]
    # Cables come from OpenStreetMap only while Traficom has none.
    chart._caps[vchart.TRAFICOM_WFS] = {"rajoitettu:CableSubmarine_L"}
    chart._caps[vchart.TRAFICOM_OPEN_WFS] = set()
    targets, _ = chart._targets("cable")
    assert [n for _, n, _ in targets] == ["rajoitettu:CableSubmarine_L", "osm:pipe"]


# --- all of Finland: the base map, zoomed far out (Nov 2026) ---------------------------------

def _ring_box(x0, y0, x1, y1):
    return [x0, y0, x1, y0, x1, y1, x0, y1]


def test_merge_tiles_halves_children_into_their_quarters():
    def child(depth_band):
        return {"e": 512, "cover": 0.5,
                "land": [_ring_box(100, 100, 200, 200)],
                "depth": [[depth_band, _ring_box(-24, -24, 536, 536), _ring_box(100, 100, 200, 200)]],
                "contour": [[50, [-24, 300, 536, 310]],  # a long one, across the child
                            [50, [250, 250, 260, 250, 260, 260, 250, 260, 250, 250]],  # a small ring
                            [20, [-24, 400, 536, 400]]],  # too shallow this far out
                "aid": [[300, 300, "m", 1, 1, "Kallbådan", "W"], [310, 310, "s", 1, 1, "x", ""]],
                "name": [[256, 256, "Suomenlahti", "w"], [100, 100, "Kirkkonummi", "s"]]}

    children = [(dx, dy, child(4 if dx else 1)) for dy in (0, 1) for dx in (0, 1)]
    tile = vchart.merge_tiles(6, iter(children))
    assert tile["e"] == 512 and tile["cover"] == 0.5
    # Each child's land square, halved into its quarter.
    assert sorted(_bbox_flat(r) for r in tile["land"]) == [(50, 50, 100, 100), (50, 306, 100, 356),
                                                          (306, 50, 356, 100), (306, 306, 356, 356)]
    assert [row[0] for row in tile["depth"]] == [4, 4, 1, 1]  # deep first
    # Areas reach a unit past where the quarters meet (no seam), and the buffer at the edges.
    assert _bbox_flat(tile["depth"][-1][1])[2] == 257 and min(_bbox_flat(r[1])[0] for r in tile["depth"]) == -12
    # The 50 m lines kept, end to end at the middle; the small ring and the 20 m line not.
    assert {row[0] for row in tile["contour"]} == {50} and len(tile["contour"]) == 4
    assert sorted(_bbox_flat(r[1])[0] for r in tile["contour"]) == [-12, -12, 256, 256]
    assert "aid" not in tile  # no marks this far out
    assert [n[2] for n in tile["name"]] == ["Suomenlahti"] * 4 and tile["name"][0][:2] == [128, 128]
    closer = vchart.merge_tiles(7, iter(children))
    assert {a[2] for a in closer["aid"]} == {"m"} and "Kirkkonummi" in [n[2] for n in closer["name"]]
    assert {row[0] for row in closer["contour"]} == {20, 50}


def _bbox_flat(flat):
    xs, ys = flat[0::2], flat[1::2]
    return min(xs), min(ys), max(xs), max(ys)


def test_zoomed_far_out_tiles_are_made_from_their_children(tmp_path, monkeypatch):
    chart = VectorChart(tmp_path, None, fake_chart_layer, mml_key="test")
    chart.set_foreign(False)  # (quicker: 64 zoom-8 tiles go into a zoom-5 one)
    _tiles(chart, *[(10, lat, lon) for lat in (59.95, 60.05) for lon in (24.1, 24.4)])

    async def run():
        z7 = await chart.tile_gz(*tile_at(60.0, 24.4, 7))
        z5 = await chart.tile_gz(*tile_at(60.0, 24.4, 5))
        again = await chart.tile_gz(*tile_at(60.0, 24.4, 5))
        return z7, z5, again

    (b7, ok7), (b5, ok5), (again, _) = asyncio.run(run())
    t7, t5 = json.loads(gzip.decompress(b7)), json.loads(gzip.decompress(b5))
    assert not ok7 and not ok5  # most of their blocks aren't there yet
    assert t7["depth"] and t7["land"] and t7["lake"] and {r[0] for r in t7.get("contour", ())} <= {20, 50, 100, 200}
    assert t5["land"] and t5["lake"] and t5["depth"] and "aid" not in t5
    assert again == b5  # kept on disk, served as it is
    kept = list((tmp_path / "overview").rglob("*.gz"))
    assert {p.parent.name for p in kept} >= {"5", "6", "7", "8"}
    # Older than PYRAMID_RECUT: shown as it was, while it's made again behind.
    monkeypatch.setattr(vchart, "PYRAMID_RECUT", 0)
    (stale, ok), = [asyncio.run(chart.tile_gz(*tile_at(60.0, 24.4, 5)))]
    assert stale == b5 and not ok


def test_base_map_where_the_chart_has_nothing():
    # Inland (Saimaa, zoom 8): Natural Earth's land and its lakes, no sea.
    saimaa = vchart.make_tile(*tile_at(61.3, 28.5, 8), {}, vchart.BASE_ALL)
    assert saimaa["land"] and len(saimaa["lake"]) >= 3 and "depth" not in saimaa
    # Off Tallinn, outside Finnish waters: the sea only with the foreign side off (with it on,
    # the depth model draws it); land and lakes either way.
    z, x, y = tile_at(59.5, 24.9, 10)
    off = vchart.make_tile(z, x, y, {}, vchart.BASE_ALL)
    on = vchart.make_tile(z, x, y, {}, vchart.BASE_FINNISH)
    assert [row[0] for row in off["depth"]] == [4] and "depth" not in on
    assert off["land"] == on["land"]
    # A block with depth areas covers its part: no base map there.
    rows = {"depth": [[[10, 20], None, [[(-3072, -3072), (68608, -3072), (68608, 68608), (-3072, 68608)]]]]}
    key = blocks_for(11, *tile_at(60.0, 24.4, 11)[1:])[0]
    tile = vchart.make_tile(11, *key, {key: vchart.layers_from_rows(rows)}, vchart.BASE_ALL)
    assert [row[0] for row in tile["depth"]] == [4] and "lake" not in tile


def test_base_sea_is_its_own_polygons():
    # Not a box with the land as holes: Natural Earth's land comes in pieces, and the panel's
    # hairline round water areas would draw the edge where two meet across the land.
    tile = vchart.make_tile(*tile_at(60.1, 24.9, 8), {}, vchart.BASE_ALL)
    sea = [ring for band, *rings in tile["depth"] for ring in rings]
    assert sea and tile["land"]
    assert not any(ring in tile["land"] for ring in sea)


def test_zoomed_out_depth_areas_end_at_their_blocks_edge():
    # Zoomed out, a block's water areas reach a unit past its edge inside the tile (where the
    # next block's take over), and out to the buffer at the tile's own edges: the panel can
    # tell those cuts from the areas' own straight edges.
    square = [(-3072, -3072), (68608, -3072), (68608, 68608), (-3072, 68608)]
    layers = vchart.layers_from_rows({"depth": [[[10, 20], None, [square]]]})
    z, x, y = tile_at(60.0, 24.4, 10)
    left, right = blocks_for(z, x, y)[:2]
    tile = vchart.make_tile(z, x, y, {left: layers, right: layers})
    boxes = sorted((min(r[0::2]), min(r[1::2]), max(r[0::2]), max(r[1::2])) for _, r in tile["depth"])
    assert boxes == [(-12, -12, 257, 257), (255, -12, 524, 257)]  # the blocks' margin is 12 units here


def test_zoomed_out_contours_leave_out_single_shoals():
    small = [(30000, 45000), (31000, 45000), (31000, 46000), (30000, 46000), (30000, 45000)]
    long_line = [(-3072, 40000), (68608, 41000)]
    rows = {"contour": [[[20], None, small], [[20], None, long_line]]}
    key = blocks_for(11, *tile_at(60.0, 24.4, 11)[1:])[0]
    z9 = vchart.make_tile(9, key[0] >> 2, key[1] >> 2, {key: vchart.layers_from_rows(rows)})
    assert len(z9["contour"]) == 1
    z12 = vchart.make_tile(12, key[0] * 2, key[1] * 2 + 1, {key: vchart.layers_from_rows(rows)})
    assert len(z12["contour"]) == 2  # closer in, every one
    # Zooms 10-12 leave out the smallest rings too (ben: "make the zooms less messy"), from
    # zoom 13 every one: a ring about 60 m across shows from zoom 13, one about 150 m from 12.
    tiny = [(30000, 50000), (30400, 50000), (30400, 50400), (30000, 50400), (30000, 50000)]
    rows["contour"].append([[3], None, tiny])
    layers = vchart.layers_from_rows(rows)

    def depths(z, x, y):
        return sorted(row[0] for row in vchart.make_tile(z, x, y, {key: layers}).get("contour", ()))

    assert depths(10, key[0] >> 1, key[1] >> 1) == [20]
    assert depths(11, *key) == [20]
    assert depths(12, key[0] * 2, key[1] * 2 + 1) == [20, 20]
    assert depths(13, key[0] * 4 + 1, key[1] * 4 + 3) == [3]


def test_zoomed_out_contours_judged_whole_across_block_edges():
    """A ring across the edge between two blocks comes as a piece in each (each block keeps
    its own square and a margin). Judged piece by piece, the cut pieces were kept and drew a
    dotted line along every block edge zoomed out (ben, Dec 2026). Joined across the edge,
    a ring is judged as a whole in both blocks' tiles: a small one left out on both sides,
    a large one kept on both, and a line going on past the blocks always kept."""
    U, M = vchart.UNITS, vchart.LINE_MARGIN
    key = blocks_for(11, *tile_at(60.0, 24.4, 11)[1:])[0]
    bx, by = key[0] & ~1, key[1] & ~1
    left, right = (bx, by), (bx + 1, by)

    def ring(cx, cy, r, n=24):
        return [(cx + r * math.cos(2 * math.pi * t / n), cy + r * math.sin(2 * math.pi * t / n)) for t in range(n + 1)]

    lines = [(20, ring(U, 20000, 5000)),  # 10,000 units across: under zoom 10's least, cut by the edge
             (20, ring(U, 45000, 11000)),  # 22,000 across: kept
             (10, [(-M, 60000), (2 * U + M, 61000)])]  # goes on past both blocks

    def block(dx):
        rows = []
        for depth, pts in lines:
            own = [(round(x - dx), round(y)) for x, y in pts]
            for part in vchart.clip_line(own, -M, -M, U + M, U + M):
                rows.append([[depth], None, [(round(x), round(y)) for x, y in part]])
        return vchart.layers_from_rows({"contour": rows})

    blocks = {left: block(0), right: block(U)}
    pieces = {k: vchart.contour_pieces(v["contour"]) for k, v in blocks.items()}
    whole = vchart.judge_contours(pieces, vchart.JUDGE_TOL * vchart.LEVELS[0][1])
    for k in blocks:  # (a ring starting in a block comes as two pieces there, joined at its start)
        assert {s for s in whole[k] if s is not None} == {10000, 22000, -1}, (k, whole[k])

    def depths(w):
        return sorted(row[0] for row in vchart.make_tile(10, bx >> 1, by >> 1, blocks, None, w).get("contour", ()))

    judged, alone = depths(whole), depths(None)
    assert judged.count(10) == 2 and judged.count(20) == 3, judged  # the long line and the large ring, a piece a block (two where it starts)
    assert alone.count(20) == 6, alone
    assert alone.count(20) > judged.count(20)  # judged by pieces: the small ring's halves stayed
    small = [i for i, s in enumerate(whole[left]) if s == 10000]
    assert small and all(sz is not None and sz * 512 / (2 * U) < vchart.CONTOUR_MIN_AT[10] for sz in
                         (whole[left][i] for i in small))
    # A ring that reaches a block round the tile that isn't there is kept rather than cut.
    only_left = vchart.judge_contours({left: pieces[left]}, vchart.JUDGE_TOL * vchart.LEVELS[0][1])
    assert {s for s in only_left[left] if s is not None} == {-1}
    # The blocks round a zoom-10 tile, one deep: 4 x 4 less its own 2 x 2.
    ring_keys = vchart.ring_of(10, bx >> 1, by >> 1, 1)
    assert len(ring_keys) == 12 and left not in ring_keys and (bx - 1, by - 1) in ring_keys


def test_crowded_lit_marks_thinned_zoomed_out():
    # Lit spar buoys every 6 units along a fairway, a sector light among them, and a lone
    # lit buoy out at sea (what one looks for).
    def aid(x, y, kind="v"):
        return [x, y, kind, 1, 1, None, "W"]
    fairway = [aid(20 + 6 * i, 200) for i in range(80)]
    light = aid(200, 205, "s")
    lone = aid(300, 450, "p")
    aids = fairway + [light, lone]
    for z, (x, y) in ((10, (1000, 500)), (11, (2000, 1000))):
        cell = vchart.AID_THIN[z]
        thin = vchart.thin_aids(aids, z, x, y)
        assert light in thin and lone in thin
        kept = [a for a in thin if a in fairway]
        cells = [(a[0] // cell, a[1] // cell) for a in kept]
        assert len(set(cells)) == len(cells) and (200 // cell, 205 // cell) not in cells  # one a cell, none by the light
        assert 4 <= len(kept) <= 512 / cell, (z, len(kept))
        if z == 11:  # room for the neighbours: none right beside another, nor by the light
            assert all(math.hypot(a[0] - b[0], a[1] - b[1]) >= 0.8 * cell for a in kept for b in kept if a is not b)
            assert all(math.hypot(a[0] - 200, a[1] - 205) >= cell for a in kept)
        # The tile to the right judges the marks by their shared edge alike.
        shift = [[a[0] - 512, *a[1:]] for a in aids]
        right = vchart.thin_aids(shift, z, x + 1, y)
        near_edge = lambda rows, dx: {(a[0] + dx, a[1]) for a in rows if 512 - 60 <= a[0] + dx <= 512 + 60}
        assert near_edge(thin, 0) == near_edge(right, 512)
    assert vchart.thin_aids(aids, 12, 4000, 2000) == aids  # closer in, every one


def test_water_of_leaves_out_drying_areas_inner_foreign_bands_and_lakes():
    def sq(a, b):
        return [a, a, b, a, b, b, a, b]
    tile = {"e": 512, "depth": [[4, sq(0, 100)], [0, sq(10, 20)], [5, sq(30, 40)]],
            "xdepth": [[1, sq(200, 400)], [2, sq(250, 350)], [4, sq(300, 320)]],
            "lake": [[sq(450, 460)]]}
    w = vchart.water_of(tile, *tile_at(59.5, 21.0, 12))  # open sea: no Natural Earth lakes near
    assert w["e"] == 512
    assert w["water"] == [[sq(0, 100)], [sq(30, 40)], [sq(200, 400)]]
    assert w["lake"] == [[sq(450, 460)]]
    # Lohjanjärvi, a big lake near the coast, is taken out even where the chart has no lake of its own.
    lohja = vchart.water_of({}, *tile_at(60.23, 23.9, 9))
    assert lohja["water"] == [] and lohja["lake"]


def test_water_tiles_for_the_sea_layers(tmp_path):
    chart = VectorChart(tmp_path, None, fake_chart_layer)
    coords = tile_at(60.005, 24.4, 12)

    async def run():
        whole, ok = await chart.tile(*coords)
        body, ok2 = await chart.water_gz(*coords)
        again, _ = await chart.water_gz(*coords)
        return whole, ok, body, ok2, again

    whole, ok, body, ok2, again = asyncio.run(run())
    water = json.loads(gzip.decompress(body))
    assert ok and ok2 and again == body and len(chart._water) == 1
    wet = [rings for band, *rings in whole["depth"] if band >= 1]
    assert wet and water["water"][:len(wet)] == wet
    assert len(body) < len(gzip.compress(json.dumps(whole).encode()))


def _signed(flat):
    n = len(flat) - len(flat) % 2
    return sum(flat[i] * flat[(i + 3) % n] - flat[(i + 2) % n] * flat[i + 1] for i in range(0, n, 2))


def test_land_abroad_turns_the_same_way_as_the_base_map():
    """Sweden's land (FOREIGN) and Natural Earth's base land under it must go the same way
    round: with opposite turns the panel's nonzero fill cancelled them and Haparanda's land
    and islands came out see-through (Nov 2026)."""
    from ferrywatch import foreign
    for lat, lon in ((65.75, 23.8), (59.45, 24.5)):  # Haparanda, Tallinn
        bx, by = tile_at(lat, lon, vchart.BLOCK_Z)[1:]
        layers = foreign.BlockBuilder(bx, by, None).finish(True)
        assert layers.get("xland") is not None and layers["xland"].n
        for z in (11, 10):
            s = vchart.BLOCK_Z - z
            tile = vchart.make_tile(z, bx >> s, by >> s, {(bx, by): layers}, vchart.BASE_FINNISH)
            land = tile.get("land", [])
            assert len(land) >= 2
            assert all(_signed(ring) <= 0 for ring in land)
    assert vchart.land_ring([0, 0, 0, 10, 10, 10, 10, 0]) == [0, 0, 0, 10, 10, 10, 10, 0]
    assert _signed(vchart.land_ring([0, 0, 10, 0, 10, 10, 0, 10])) < 0


def test_zoomed_out_bothnian_bay_maze_of_20m_lines_thinned():
    # The open Bay of Bothnia (ben, Dec 2026): 20 m rings a few km across all over a flat
    # 10-30 m seabed made zooms 8-9 a maze; zoomed out only the bigger shapes stay.
    loop = [(10000, 10000), (40000, 10000), (40000, 30000), (10000, 30000), (10000, 10000)]
    big = [(5000, 5000), (60000, 5000), (60000, 60000), (5000, 60000), (5000, 5000)]
    key = blocks_for(11, *tile_at(65.0, 24.4, 11)[1:])[0]
    layers = vchart.layers_from_rows({"contour": [[[20], None, loop], [[20], None, big]]})

    def count(z):
        s = 11 - z
        return len(vchart.make_tile(z, key[0] >> s, key[1] >> s, {key: layers}).get("contour", ()))

    assert count(9) == 1 and count(10) == 2 and count(11) == 2


def test_bay_of_bothnia_border_follows_the_real_one():
    # ben, Dec 2026: a white strip between Finland's and Sweden's depths that never filled.
    # FINNISH_WATERS ran up to 10 km west of the real border there, so the Swedish depths
    # stopped short and Traficom has none past the border.
    from ferrywatch.charts import _inside
    assert not _inside(23.95, 65.40) and not _inside(22.5, 64.5) and not _inside(21.6, 63.85)
    assert _inside(24.10, 65.40) and _inside(22.9, 64.5) and _inside(21.95, 63.85)
    # Foreign parts built before it moved are made again up there, not elsewhere.
    hap = tile_at(65.4, 23.9, vchart.BLOCK_Z)[1:]
    tal = tile_at(59.45, 24.5, vchart.BLOCK_Z)[1:]
    assert vchart.part_rev("fx", hap) == 2 and vchart.part_rev("fx", tal) == 1
    assert vchart._fetch_again({"rev": 1}, f"{hap[0]}_{hap[1]}.fx.fwc")
    assert not vchart._fetch_again({"rev": 1}, f"{tal[0]}_{tal[1]}.fx.fwc")
    assert vchart.part_rev("", hap) == 0


def test_swedish_depths_reach_the_real_border_in_the_bay_of_bothnia():
    from ferrywatch import foreign

    class Flat:
        def depth_m(self, mx, my, lon, lat):
            return 15.0

    _, bx, by = tile_at(65.40, 24.0, vchart.BLOCK_Z)
    built = foreign.BlockBuilder(bx, by, Flat()).finish(True)
    tile = vchart.make_tile(11, bx, by, {(bx, by): built})
    to_b = vchart.to_block(bx, by)

    def wet(lon, lat):
        x, y = to_b(*vchart.lonlat_to_mercator(lon, lat))
        k = vchart.EXTENT / vchart.UNITS
        return vchart._in_water({"depth": [[4, *rings] for _, *rings in tile["xdepth"]]}, x * k, y * k)

    minx, miny, maxx, maxy = vchart.block_bounds(bx, by)
    (w, s), (e, n) = vchart.mercator_to_lonlat(minx, miny), vchart.mercator_to_lonlat(maxx, maxy)
    lat = (s + n) / 2
    border = 24.137 + (lat - 65.515) * (24.137 - 21.5) / (65.515 - 63.667)
    assert w < border < e
    assert wet(border - 0.02, lat)  # Sweden's side, right up to the border
    assert not wet(border + 0.05, lat)  # Finland's, from Traficom


def test_heritage_sites_in_a_box_for_the_other_maps(tmp_path):
    async def run():
        chart = VectorChart(tmp_path, None, fake_chart_layer, mml_key="test")
        near = await chart.heritage_in(59.99, 24.56, 60.01, 24.60)
        wide = await chart.heritage_in(55.0, 15.0, 65.0, 30.0)
        return near, wide

    near, wide = asyncio.run(run())
    falken = next(s for s in near if s[3] == "Falken")
    assert abs(falken[0] - 60.0005) < 1e-4 and abs(falken[1] - 24.58) < 1e-4
    assert falken[2] == 1203 and falken[5] == 1  # a wooden wreck
    assert all(59.99 <= s[0] <= 60.01 and 24.56 <= s[1] <= 24.60 for s in near)
    assert wide == []  # only for a close look
