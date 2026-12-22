"""0.85.12: a machine killed at the wrong moment leaves the files written last with their names
but without their contents. Such an empty file is asked for again, never taken for "nothing
here"."""

import asyncio
import gzip
import json
import os
import time
from datetime import date
from pathlib import Path

import pytest
from test_tilecache import FakeResponse, FakeSession

from ferrywatch import climate, diskfiles, overlays, recentsat, simclimate, snow, vchart
from ferrywatch.tilecache import TileCache


def lose(path: Path) -> None:
    """What a killed machine does to a file it hadn't put on the disk yet."""
    mode = path.stat().st_mode
    path.unlink()
    path.touch()
    os.chmod(path, mode | 0o200)
    assert path.stat().st_size == 0


def test_nothing_here_and_lost_contents_are_told_apart(tmp_path):
    path = tmp_path / "a" / "1.png"
    diskfiles.write(path, b"PNG")
    assert path.read_bytes() == b"PNG" and diskfiles.filled(path) and diskfiles.answered(path)
    diskfiles.write(path, b"")
    assert diskfiles.answered(path) and not diskfiles.filled(path)
    diskfiles.write(path, b"PNG", durable=True)  # over a "nothing here", and it can be replaced again
    assert diskfiles.filled(path) and not list(tmp_path.rglob("*.tmp"))
    lose(path)
    assert not diskfiles.answered(path) and not diskfiles.filled(path)
    assert not diskfiles.answered(tmp_path / "none") and not diskfiles.filled(tmp_path / "none")


def test_a_lost_map_tile_is_fetched_again(tmp_path):
    session = FakeSession({"chart": FakeResponse(200, b"PNG"), "sea": FakeResponse(404)})
    cache = TileCache(tmp_path, session)

    def ask(url, y):
        return asyncio.run(cache.get("chart", 5, 1, y, url))
    path = ask("chart", 1)
    assert ask("sea", 2) is None and ask("sea", 2) is None
    assert session.calls == ["chart", "sea"]
    lose(path)
    lose(cache.path("chart", 5, 1, 2))
    assert ask("chart", 1) == path and path.read_bytes() == b"PNG"
    assert ask("sea", 2) is None and ask("sea", 2) is None
    assert session.calls == ["chart", "sea", "chart", "sea"]
    lose(path)
    session.responses["chart"] = FakeResponse(500)
    assert ask("chart", 1) is None and ask("chart", 1) is None  # still unknown, so asked each time
    assert session.calls[4:] == ["chart", "chart"]


def test_a_lost_satellite_picture_is_fetched_again(tmp_path):
    r = recentsat.RecentSatellite(tmp_path, None)
    answers = [b"WEBP", b"", b"WEBP"]
    asked = []

    async def download(day, z, x, y):
        asked.append(day)
        return answers[len(asked) - 1]
    r._download = download

    def tile():
        return asyncio.run(r.tile("2026-06-20", 10, 581, 296))
    path = tile()
    assert path.read_bytes() == b"WEBP" and tile() == path and len(asked) == 1
    lose(path)
    assert tile() is None and tile() is None and len(asked) == 2  # no picture after all: remembered
    lose(path)
    assert tile() == path and len(asked) == 3


def test_a_saved_area_counts_and_fetches_what_was_lost(tmp_path):
    from test_mapsources import _KV

    from ferrywatch import mapsources

    ms = mapsources.MapSources(tmp_path, session=None, store=_KV())
    row = ms._layers["espoo-ortokartta-1969"]
    box = (60.15, 24.70, 60.17, 24.74)
    tiles = list(ms._save_tiles(box, [row["id"]], 15))
    for i, t in enumerate(tiles):
        diskfiles.write(ms._kept_path(t), b"" if i == 0 else b"PNG")
    assert ms.save_plan(box, [row["id"]], 15)["have"] == len(tiles)
    lose(ms._kept_path(tiles[-1]))
    assert ms.save_plan(box, [row["id"]], 15)["have"] == len(tiles) - 1
    asked = []

    async def tile(layer, z, x, y):
        asked.append((z, x, y))
    ms.tile = tile

    async def save():
        await ms.save_start(box, [row["id"]], 15)
        await ms._save_task
    asyncio.run(save())
    assert asked == [tiles[-1][1:]]


def test_lost_chart_tiles_are_cut_again(tmp_path):
    chart = vchart.VectorChart(tmp_path, None, None, "")
    path = tmp_path / "10" / "1_2.gz"
    vchart._write_tile(path, b"tile", time.time())
    assert vchart._fresh_tile(path, []) == b"tile" and vchart._age(path) < 5
    lose(path)
    assert vchart._fresh_tile(path, []) is None and vchart._age(path) is None

    async def overview():
        await chart._keep_overview(8, 145, 74, b"zoomed out", {"made": 1})
        kept = await chart._overview_kept(8, 145, 74)
        lose(chart._overview_path(8, 145, 74))
        return kept, await chart._overview_kept(8, 145, 74), await chart._overview_kept(8, 145, 74, body=False)
    assert asyncio.run(overview()) == ((b"zoomed out", {"made": 1}), None, None)


@pytest.mark.parametrize("name", ["buildings", "parcels"])
def test_lost_building_and_property_squares_are_fetched_again(tmp_path, name):
    from test_mapsources import _KV

    from ferrywatch import buildings, mapsources, parcels

    if name == "buildings":
        kept, zoom = buildings.Buildings(tmp_path, None), buildings.TILE_Z
    else:
        kept, zoom = parcels.Parcels(tmp_path, None, _KV()), parcels.TILE_Z
    at = mapsources._tile_xy(60.17, 24.94, zoom)
    down = []

    async def fetch(*a):
        if down:
            raise ValueError("down")
        return [[60.17, 24.94, 1931]]
    kept._fetch = fetch

    def rows():
        body = asyncio.run(kept.tile(*at))
        return body and json.loads(gzip.decompress(body))["rows"]
    assert rows() == [[60.17, 24.94, 1931]]
    lose(kept._path(*at))
    down.append(1)
    assert rows() is None  # not an empty answer
    down.clear()
    assert rows() == [[60.17, 24.94, 1931]]


def test_a_lost_drawn_layer_tile_is_drawn_again(tmp_path):
    drawn = []

    async def draw(ts, z, x, y):
        drawn.append(ts)
        return b"PNG"

    async def times(session, now):
        return [100]
    ov = overlays.Overlays(tmp_path, None)
    ov.register(overlays.Overlay(id="ice", title="Ice", kind="local", tile=draw, times=times, attribution="",
                                 max_age=3600))
    o = ov.registry["ice"]
    path = asyncio.run(ov._local_tile(o, 100, 6, 36, 18))
    lose(path)
    assert asyncio.run(ov._local_tile(o, 100, 6, 36, 18)).read_bytes() == b"PNG" and drawn == [100, 100]


def test_a_lost_forecast_hour_brings_the_run_again(tmp_path):
    now = time.time()
    hours = [int(now // 3600) * 3600 + i * 3600 for i in range(3)]
    fetched = []

    async def points(session, now_):
        fetched.append(now_)
        b = overlays.RunBuilder(hours, ["t"], [(60.0, 24.0), (60.0, 25.0)], [10.0])
        for i in range(2):
            for t in hours:
                b.set(i, t, 0, 1.5)
        return b.run()

    async def main():
        ov = overlays.Overlays(tmp_path, None)
        ov.register(overlays.Overlay(id="temp", title="Temp", kind="points", points=points, attribution="",
                                     max_age=3600))
        assert await ov.points("temp", hours[0], now) and len(fetched) == 1
        lose(tmp_path / "points" / "temp" / f"{hours[2]}.bin")
        assert await ov.points("temp", hours[1], now) and len(fetched) == 1
        ov._run_tried.clear()  # a minute later
        assert (await ov.points("temp", hours[2], now))["points"][0] == [60.0, 24.0, 1.5]
        assert len(fetched) == 2
    asyncio.run(main())


def test_a_lost_ship_photo_is_looked_up_again(tmp_path):
    from ferrywatch.photos import PhotoCache

    photos = PhotoCache(tmp_path, None)
    photos.save_upload(230184000, b"JPEG", "image/jpeg")
    path = photos.path(230184000)
    assert path.read_bytes() == b"JPEG" and photos.public_info(230184000)["uploaded"]
    lose(path)
    assert photos.path(230184000) is None and photos.public_info(230184000) is None


def test_a_station_that_lost_its_history_is_collected_again(tmp_path, caplog):
    def start():
        c = climate.ClimateHistory(tmp_path / "climate", None, simclimate.fake_get, today=lambda: date(2026, 11, 30),
                                   pace=0)
        s = snow.SnowHistory(tmp_path / "snow", None, simclimate.simsnow.fake_get, today=lambda: date(2026, 11, 30))
        s.fmi_fed_by = c
        c.snow = s
        return s, c

    def run(*steps):
        async def go():
            for step in steps:
                await step()
        asyncio.run(go())

    s, c = start()
    run(s.mend, c.mend, s.smhi_catalogue, s.smhi_backfill_step, s.smhi_backfill_step,
        c.smhi_catalogue, c.smhi_backfill_step, c.smhi_backfill_step, c.fmi_backfill_step)
    snowy, kept = s.state["se_done"]
    warm, fine = c.state["se_done"]
    before = s.series(snowy).tobytes(), c.series(warm, "t").to_bytes()
    assert c.state["fi_backs"]

    s, c = start()  # nothing was lost
    run(s.mend, c.mend)
    assert s.state["se_done"] == [snowy, kept] and c.state["se_done"] == [warm, fine] and c.state["fi_backs"]
    assert "lost" not in caplog.text

    lose(s._path(snowy))
    lose(c._path(warm, "t"))
    s, c = start()
    run(s.mend, c.mend)
    assert s.state["se_done"] == [kept] and c.state["se_done"] == [fine] and c.state["fi_backs"]
    assert "Snow: 1 stations had lost their history" in caplog.text
    run(s.smhi_backfill_step, c.smhi_backfill_step)
    assert (s.series(snowy).tobytes(), c.series(warm, "t").to_bytes()) == before

    # Lost under an earlier version, and filled up from that day on since: found once.
    for h, day in ((s, {len(s.series(snowy)) - 1: 5}), (c, None)):
        h.state.pop("mended")
        h._save("state.json", h.state)
        if day:
            lose(s._path(snowy))
            s._kept.clear()
            s.put(snowy, day)
    fi = next(k for k, m in s.cat.items() if m["src"] == "fmi")
    last = max(i for i, v in enumerate(s.series(fi)) if v != snow.MISSING)
    lose(s._path(fi))
    s._kept.clear()
    s.put(fi, {last: 3})
    s, c = start()
    run(c.mend, s.mend)
    assert s.state["se_done"] == [kept] and c.state["se_done"] == [fine, warm]
    # Finland's history comes for all stations at once: the latest days, then back from there.
    assert c.state["fi_backs"] == {} and c.state["recent"] == 0
    s, c = start()
    assert s.state["mended"] and c.state["mended"]


def test_a_light_pollution_atlas_cut_short_is_made_again(tmp_path):
    from ferrywatch import lightpollution as lp

    asked = []

    async def get(url):
        asked.append(url)
        raise ValueError("down")
    atlas = lp.Atlas(tmp_path, None, get)
    atlas.path.write_bytes(b"")
    with pytest.raises(ValueError, match="down"):
        asyncio.run(atlas.ready())
    assert asked
