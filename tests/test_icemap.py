"""SMHI's daily ice chart (icemap.py): reading the shapefile, a tap, drawing, the store."""

import asyncio
import io
import time

from PIL import Image

from ferrywatch import icechart as ic
from ferrywatch import icemap as im
from ferrywatch.overlays import Overlays, parse_instant
from ferrywatch.simoverlays import fake_icemap_get, shapefile_zip

DAY = parse_instant("2026-02-25")
# A square of heavily ridged 9+/10 ice in the Gulf of Bothnia with a hole of open water,
# and grey fast ice by the coast.
SQUARE = [[20.0, 63.0], [22.0, 63.0], [22.0, 64.0], [20.0, 64.0], [20.0, 63.0]]
HOLE = [[20.8, 63.4], [21.2, 63.4], [21.2, 63.6], [20.8, 63.6], [20.8, 63.4]]
FAST = [[22.0, 63.0], [23.0, 63.0], [23.0, 64.0], [22.0, 64.0], [22.0, 63.0]]
AREAS = [[91, 5, 4, 20, 30, 45, [SQUARE, HOLE]], [92, 8, 0, 35, 50, 80, [FAST]], [98, 1, 0, 0, 0, 0, [HOLE]]]


def _day():
    return im.Day(im.parse_zip(shapefile_zip(AREAS, "2026-02-25")))


def test_parse_and_tap():
    data = im.parse_zip(shapefile_zip(AREAS, "2026-02-25"))
    assert len(data["areas"]) == 2  # ice free (98) left out
    d = im.Day(data)
    a = d.at(63.8, 20.5)
    assert a and a["c"] == 91 and a["d"] == 4
    assert d.at(63.5, 21.0) is None  # in the hole
    t = im.describe(a, "2026-02-25")
    assert t["class"] == "Very close drift ice" and t["short"] == "9+/10" and t["deform"] == "Heavily ridged ice"
    assert (t["min"], t["max"]) == (20, 45)
    fast = im.describe(d.at(63.5, 22.5), "2026-02-25")
    assert fast["class"] == "Fast ice"
    assert d.thickest() == 80


def test_colours():
    assert im.colour_of(91, 5) == im.COLOURS[-1][1]
    assert im.colour_of(92, im.FAST) == im.FAST_COLOUR
    assert im.colour_of(10, 2) == im.COLOURS[1][1]


def test_draw_tile():
    d = _day()
    z = 7
    wx, wy = im._world(20.5, 63.8, z)
    x, y = int(wx // 256), int(wy // 256)
    img = Image.open(io.BytesIO(im.draw_tile(d, z, x, y))).convert("RGBA")
    px = img.getpixel((int((wx - x * 256) * 2), int((wy - y * 256) * 2)))
    assert px[3] > 200 and px[0] > 150  # red-ish 9+/10
    hx, hy = im._world(21.0, 63.5, z)
    if int(hx // 256) == x and int(hy // 256) == y:
        assert img.getpixel((int((hx - x * 256) * 2), int((hy - y * 256) * 2)))[3] == 0  # the hole
    # Far from any ice: nothing.
    assert im.draw_tile(d, 7, 0, 0) is None


def test_labels_do_not_pile_up():
    d = _day()
    z = 8
    wx, wy = im._world(21.0, 63.5, z)
    labels = im.labels_near(d, z, int(wx // 256), int(wy // 256))
    for i, (ax, ay, _) in enumerate(labels):
        for bx, by, _ in labels[i + 1:]:
            assert abs(ax - bx) >= im.LABEL_BOX[0] or abs(ay - by) >= im.LABEL_BOX[1]
    assert any(text == "20-45" for *_, text in labels)


def test_store_and_overlay(tmp_path):
    async def run():
        maps = im.IceMaps(tmp_path / "maps", None, fake_icemap_get)
        now = time.time()
        start, _ = ic.last_season(now)
        days = await maps.days(start, now)
        assert days and all(time.gmtime(d).tm_mon in (11, 12, 1, 2, 3, 4, 5) for d in days)
        got = await maps.ready(DAY)
        assert got is not None and got.has_ice and maps.kept(DAY)
        assert maps.summary(DAY)[0] > 0
        # Read from disk the second time.
        again = im.IceMaps(tmp_path / "maps", None, None)
        assert (await again.ready(DAY)) is not None

        reg = Overlays(tmp_path / "ov", None)
        chart = ic.register(reg, tmp_path / "ic", None, None, None, maps)
        await chart.times(None, DAY + 86400)
        body, final = await chart.tile(DAY, 7, 72, 32)
        assert body and final
        v = await chart.value(65.0, 24.5, DAY)
        assert v and v["src"] == "chart"
        assert str(DAY) in chart.info(DAY + 86400)["read"]
    asyncio.run(run())


def test_raster_days_only_where_the_chart_has_none():
    day = 86400
    chart = [10 * day, 13 * day, 17 * day]  # twice a week
    raster = list(range(0, 40 * day, day))
    days = ic.merge_days(raster, chart)
    # Between chart days: no raster days in between (playback stays on the chart).
    assert [d for d in days if 10 * day <= d <= 17 * day] == chart
    # Far from any chart day the raster still fills in.
    assert 0 in days and 39 * day in days and 5 * day in days and 7 * day not in days and 21 * day not in days
    assert ic.merge_days(raster, []) == raster


def test_background_fill_downloads_every_chart_day(tmp_path, monkeypatch):
    monkeypatch.setattr(ic, "FILL_PAUSE", 0)
    monkeypatch.setattr(ic.OldDays, "all_days", staticmethod(lambda: []))  # the older winters: below

    async def run():
        maps = im.IceMaps(tmp_path / "maps", None, fake_icemap_get)
        reg = Overlays(tmp_path / "ov", None)
        chart = ic.register(reg, tmp_path / "ic", None, None, None, maps)
        now = parse_instant("2026-02-10")
        days = await chart.times(None, now)
        chart.chart_days = set(sorted(chart.chart_days)[-12:])  # a short winter for the test
        chart._focus = sorted(chart.chart_days)[3]
        # The days just after the one shown come first.
        assert chart._next_to_fill() == sorted(chart.chart_days)[3]
        await chart._fill_days()
        assert days and all(maps.kept(d) for d in chart.chart_days)
        assert all(str(d) in maps.summaries() for d in chart.chart_days)
        assert chart._next_to_fill() is None
        assert await maps.store(sorted(chart.chart_days)[0]) is False  # already kept
    asyncio.run(run())


def test_older_winters_found_and_read(tmp_path, monkeypatch):
    """Before 2017: which days have a chart is found by one tile a day, then those days'
    grids are read from the reprocessed product; they go on the bar."""
    monkeypatch.setattr(ic, "FILL_PAUSE", 0)
    monkeypatch.setattr(ic, "PROBE_PAUSE", 0)
    monkeypatch.setattr(ic, "MY_FROM", parse_instant("1990-01-29"))  # two weeks of one winter
    monkeypatch.setattr(ic, "MY_UNTIL", parse_instant("1990-02-12"))
    from ferrywatch.simoverlays import fake_icechart_get

    async def run():
        reg = Overlays(tmp_path / "ov", None)
        chart = ic.register(reg, tmp_path / "ic", None, None, fake_icechart_get, None)
        assert len(chart.old.all_days()) == 14
        chart._focus = parse_instant("1990-02-01")
        assert chart._next_job()[0] == "probe"
        await chart._fill_days()
        found = chart.old.days()
        # The sim charts old winters on Mondays and Thursdays only.
        assert [time.gmtime(d).tm_wday for d in found] == [0, 3] * 2
        assert all(chart.grids.kept(d) for d in found)
        days = await chart.times(None, parse_instant("1990-03-01"))
        assert set(found) <= set(days)
        assert ic.time_for(found[0]).endswith("T12:00:00Z")
        body, _ = await chart.tile(found[0], 6, 36, 16)
        assert body
    asyncio.run(run())


def test_small_islands_stay_clear_at_every_zoom():
    """The ice covers the same water zoomed out as zoomed in: an island a few hundred metres
    across (a hole in the ice area) isn't lost to the simplified outline zoomed out."""
    isle = [[21.500, 63.500], [21.512, 63.500], [21.512, 63.505], [21.500, 63.505], [21.500, 63.500]]
    d = im.Day(im.parse_zip(shapefile_zip([[91, 5, 0, 20, 30, 45, [SQUARE, isle]]], "2026-02-25")))
    for z in (7, 8, 9, 10):
        wx, wy = im._world(21.506, 63.5025, z)
        x, y = int(wx // 256), int(wy // 256)
        img = Image.open(io.BytesIO(im.draw_tile(d, z, x, y))).convert("RGBA")
        assert img.getpixel((int((wx - x * 256) * 2), int((wy - y * 256) * 2)))[3] < 200, z  # the island (edge line at most)
        ox, oy = im._world(21.3, 63.3, z)
        if int(ox // 256) == x and int(oy // 256) == y:
            assert img.getpixel((int((ox - x * 256) * 2), int((oy - y * 256) * 2)))[3] > 200, z  # ice round it


def test_old_days_worked_out_once(tmp_path, monkeypatch):
    """The background fill asks what is left after every download: the ~7,800 days since 1980
    are gone through once and then kept up to date, not again each time (that held up the
    app's main loop for seconds on the NAS in 0.83)."""
    from ferrywatch.simoverlays import fake_icechart_get

    calls = []
    real = ic.OldDays.all_days
    monkeypatch.setattr(ic.OldDays, "all_days", staticmethod(lambda: calls.append(1) or real()))
    old = ic.OldDays(tmp_path, fake_icechart_get)
    n = old.left()
    assert n == len(real()) > 7000
    first = old.to_check()[:8]
    winter = ic.season_start(first[0])
    for _ in range(50):
        old.to_check(), old.left(), old.to_check(winter), old.days_of(winter)
    assert len(calls) == 1
    found = asyncio.run(old.check(first))
    assert old.left() == n - 8 and not set(first) & set(old.to_check()) and not set(first) & set(old.to_check(winter))
    assert len(old.days()) == found == len(old.days_of(winter)) and found
    again = ic.OldDays(tmp_path, fake_icechart_get)  # read back from disk
    assert again.left() == n - 8 and again.days() == old.days()


def test_grids_looked_through_off_the_main_loop(tmp_path):
    """The disk of day grids is looked through in a thread; the panel meanwhile gets the days
    read so far, and a day read while it runs isn't lost."""
    g = ic.Grids(tmp_path, None)
    for name, share in (("2011-02-01", 0.5), ("2011-02-04", 0.7)):
        (tmp_path / name).mkdir()
        (tmp_path / name / "meta.json").write_text('{"share": %s, "max_cm": 30}' % share)

    async def run():
        assert g.read_so_far() == {}  # starts the look in the background
        g._recent["1"] = [0.1, 5]  # a day read meanwhile
        got = await g.load()
        assert len(got) == 3 and got["1"] == [0.1, 5]
        assert g.kept(parse_instant("2011-02-04")) and g.read_so_far() == got
    asyncio.run(run())


def test_day_summaries_kept_when_noted_at_once(tmp_path):
    """Days noted from several threads at once (the background fill, the newest day, the
    panel's days) all stay in the summary: none lost to another's older copy."""
    import threading

    maps = im.IceMaps(tmp_path, None, fake_icemap_get)
    d = _day()
    days = [DAY + i * 86400 for i in range(40)]
    start = threading.Barrier(len(days))

    def note(day):
        start.wait()
        maps._note_summary(day, d)
    threads = [threading.Thread(target=note, args=(day,)) for day in days]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert all(str(day) in maps.summaries() for day in days)
    again = im.IceMaps(tmp_path, None, fake_icemap_get)  # and on disk
    assert len(again.summaries()) == len(days)
