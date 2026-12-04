"""FMI's daily ice chart as a map overlay, drawn here in the ice chart's own colours.

The Finnish Ice Service's analysts draw the Baltic ice chart each day of the ice season
(the PDF on FMI's ice conditions page). The same chart, as numbers on a 1 km grid, is the
Copernicus Marine product SEAICE_BAL_SEAICE_L4_NRT_OBSERVATIONS_011_004: ice concentration
(%) and ice thickness (cm). Neither needs an account through the open WMTS, which serves
both as pictures. They are read here as grey pictures with a fixed range (black the lowest
value, white the highest), 25 tiles a layer at zoom 6 covering 53-66 N, 9-31 E, which turns
them back into numbers (calibrated against a few of the service's own point readings), and
kept per day as two small greyscale PNGs.

Map tiles are drawn from those with Pillow: the drift ice classes in the WMO colours the
ice chart uses (open water, very open, open, close and very close drift ice, and solid ice:
fast or consolidated), the thickness in cm written on the ice, and everything cut to the
water of the drawn chart (as the sea layers are) so the 1 km grid doesn't run over the
shore. A tap reads the class, concentration and thickness.

The days are the service's own (from its time dimension); the panel shows the newest, and
any earlier day of this or last winter can be picked, which is also how it can be looked at
before the ice comes.
"""

from __future__ import annotations

import asyncio
import bisect
import calendar
import io
import json
import logging
import math
import os
import time
from pathlib import Path
from typing import Any, Awaitable, Callable

import aiohttp

from .config import USER_AGENT
from .ice import CHART_URL
from .overlays import Overlay, Overlays, iso, parse_time_dimension, tile_bounds
from . import icemap
from .seaice import times_from_capabilities

_LOGGER = logging.getLogger(__name__)

ID = "ice-chart"
PRODUCT = "SEAICE_BAL_SEAICE_L4_NRT_OBSERVATIONS_011_004"
CONC_LAYER = f"{PRODUCT}/FMI-BAL-SEAICE_CONC-L4-NRT-OBS/ice_concentration"
THICK_LAYER = f"{PRODUCT}/FMI-BAL-SEAICE_THICK-L4-NRT-OBS/ice_thickness"
# Before SMHI's open charts (November 2017): the same analysts' charts, digitised and
# reprocessed, daily since the winter of 1980-81 on the same service. Its days are stamped
# at noon (midnight finds nothing in older winters), and older winters have charts only
# on some days: those are found by asking for one small tile a day (OldDays).
MY_PRODUCT = "SEAICE_BAL_PHY_L4_MY_011_019"
MY_CONC_LAYER = f"{MY_PRODUCT}/cmems_obs-si_bal_seaice-conc_my_1km_202112/ice_concentration"
MY_THICK_LAYER = f"{MY_PRODUCT}/cmems_obs-si_bal_phy-sit_my_l4-1km_P1D-m_202211/ice_thickness"
MY_FROM = calendar.timegm((1980, 11, 3, 0, 0, 0, 0, 0, 0))
MY_UNTIL = calendar.timegm((2017, 11, 1, 0, 0, 0, 0, 0, 0))  # SMHI's charts from here (icemap.FIRST_DAY)
PROBE = (36, 16)  # the zoom-6 tile asked for to see whether an old day has a chart (Bothnian Bay)
# The product's own capabilities (about 0.2 MB): the service's ?layer= is ignored, and
# without the product in the path it lists every Copernicus layer (over 80 MB).
CAPS_URL = f"{CHART_URL}/{PRODUCT}"
ATTRIBUTION = "Ice chart: Finnish Ice Service (FMI) via E.U. Copernicus Marine Service"

# The grid: zoom-6 web mercator tiles over the product's area (53-66 N, 9-31 E), about
# 1.2 km a pixel at 60 N, as fine as the product's own 1 km.
GRID_Z = 6
COLS = range(33, 38)
ROWS = range(16, 21)
TILE = 256
GRID_W, GRID_H = TILE * len(COLS), TILE * len(ROWS)
X0, Y0 = COLS[0] * TILE, ROWS[0] * TILE  # the grid's corner in zoom-6 world pixels
NONE = 255  # no value (land, or outside the product)

# Each layer as grey: (layer, top of the range). Concentration 0-100 %; thickness 0-200 cm
# (the Bothnian Bay's fast ice reaches about 120).
LAYERS = {"conc": (CONC_LAYER, 100.0), "thick": (THICK_LAYER, 200.0)}
MY_LAYERS = {"conc": (MY_CONC_LAYER, 100.0), "thick": (MY_THICK_LAYER, 200.0)}


def layers_for(day: int) -> dict[str, tuple[str, float]]:
    return MY_LAYERS if day < MY_UNTIL else LAYERS


def time_for(day: int) -> str:
    return iso(day)[:10] + "T12:00:00Z" if day < MY_UNTIL else iso(day)
GREY = "cmap:gray,range:0/{top:g},noClamp"
TILE_URL = (CHART_URL + "?SERVICE=WMTS&REQUEST=GetTile&VERSION=1.0.0&LAYER={layer}&STYLE={style}"
            "&TILEMATRIXSET=EPSG:3857&TILEMATRIX={z}&TILEROW={y}&TILECOL={x}&FORMAT=image/png&TIME={time}")
INFO_URL = (CHART_URL + "?SERVICE=WMTS&REQUEST=GetFeatureInfo&VERSION=1.0.0&LAYER={layer}&STYLE={style}"
            "&TILEMATRIXSET=EPSG:3857&TILEMATRIX={z}&TILEROW={y}&TILECOL={x}&I={i}&J={j}"
            "&INFOFORMAT=application/json&TIME={time}")
CALIBRATE_N = 8  # point readings a day's grey is checked against
TIMEOUT = 30
PARALLEL = 4
KEEP_DAYS = 12000  # day grids kept on disk (two small PNGs each): every winter since 1980
RETRY_S = 120  # a day that couldn't be read is asked for again after this

# Drift ice classes as on the ice chart (WMO colour code for total concentration):
# (from %, name, short, RGB). Below the first, open water: not coloured.
CLASSES = [
    (1, "Open water (under 1/10 ice)", "<1/10", (165, 208, 250)),
    (10, "Very open drift ice (1-3/10)", "1-3/10", (150, 232, 170)),
    (35, "Open drift ice (4-6/10)", "4-6/10", (250, 226, 70)),
    (65, "Close drift ice (7-8/10)", "7-8/10", (246, 142, 48)),
    (85, "Very close drift ice (9-10/10)", "9-10/10", (222, 52, 52)),
    (99.5, "Fast or consolidated ice (10/10)", "10/10", (160, 165, 175)),
]
ALPHA = 235
EDGE_ALPHA = 150
LABEL_Z = 7  # thickness numbers from this zoom
LABEL_STEP = 160  # world pixels between them (at every zoom, so they stay apart on screen)
OUT = 512  # pixels a side of a drawn tile (sharp on phones; shown at 256 CSS px)

# Below this zoom the 1 km grid is finer than the screen (its own land mask is enough), so it
# isn't cut to the drawn chart's water, which zoomed out may not be made yet or have no depths.
CUT_Z = 9

KEEP_SHARE = 0.1  # under this share of the ice left by the water cut, it's shown uncut

PENDING = object()  # the chart's water for a tile isn't there yet

Get = Callable[[str], Awaitable[bytes]]
Water = Callable[[int, int, int], Awaitable[tuple[dict[str, Any], bool] | None]]


# --- days ---------------------------------------------------------------------------------

def season_start(ts: float) -> int:
    """1 November of the ice season `ts` is in (or the one just over, June to October)."""
    t = time.gmtime(ts)
    year = t.tm_year if t.tm_mon >= 11 else t.tm_year - 1
    return calendar.timegm((year, 11, 1, 0, 0, 0, 0, 0, 0))


def last_season(ts: float) -> tuple[int, int]:
    """The previous ice season, 1 November to 31 May."""
    start = season_start(season_start(ts) - 86400)
    end_year = time.gmtime(start).tm_year + 1
    return start, calendar.timegm((end_year, 6, 1, 0, 0, 0, 0, 0, 0))


def in_season(ts: float) -> bool:
    return time.gmtime(ts).tm_mon in (11, 12, 1, 2, 3, 4, 5)


def keep_days(days: list[int], now: float) -> list[int]:
    """This winter's and last winter's days (November to May) up to now."""
    start = last_season(now)[0]
    return [d for d in days if start <= d <= now and in_season(d)]


def fallback_days(now: float) -> list[int]:
    """Every day of this and last winter until yesterday, if the service can't list its own."""
    last = int(now // 86400 * 86400) - 86400
    return keep_days(list(range(last_season(now)[0], last + 1, 86400)), now)


def peak_day(days: list[int], now: float) -> int | None:
    """Last winter's usual widest ice (late February), as near as the days have it."""
    start = last_season(now)[0]
    year = time.gmtime(start).tm_year + 1
    want = calendar.timegm((year, 2, 25, 0, 0, 0, 0, 0, 0))
    old = [d for d in days if d < season_start(now)]
    return min(old, key=lambda d: abs(d - want)) if old else None


# --- grey to numbers ----------------------------------------------------------------------

def _lstar(g: int) -> float:
    """CIE lightness (0-1) of an sRGB grey: cmocean's "gray" runs evenly in lightness."""
    c = g / 255
    lin = c / 12.92 if c <= 0.04045 else ((c + 0.055) / 1.055) ** 2.4
    f = lin ** (1 / 3) if lin > 216 / 24389 else (24389 / 27 * lin + 16) / 116
    return max(0.0, min(1.0, (116 * f - 16) / 100))


MODELS: dict[str, Callable[[int], float]] = {"lightness": _lstar, "linear": lambda g: g / 255}


def lut(model: str, top: float, scale: float = 1.0) -> list[int]:
    """Grey level -> stored value (0-254), by a model of how the grey was made."""
    fn = MODELS.get(model, _lstar)
    return [min(254, max(0, round(fn(g) * top * scale))) for g in range(256)]


def pick_model(pairs: list[tuple[int, float]], top: float) -> str:
    """The grey model closest to the service's own readings: [(grey, value)]."""
    if not pairs:
        return "lightness"
    def err(name: str) -> float:
        return sum((MODELS[name](g) * top - v) ** 2 for g, v in pairs)
    return min(MODELS, key=err)


# --- the day's grid -----------------------------------------------------------------------

def decode_tiles(tiles: dict[tuple[int, int], bytes | None], table: list[int]) -> bytes:
    """Grey tiles (col, row) -> one L grid of stored values, NONE where see-through."""
    from PIL import Image

    grid = Image.new("L", (GRID_W, GRID_H), NONE)
    for (col, row), body in tiles.items():
        if not body:
            continue
        img = Image.open(io.BytesIO(body))
        img = img.convert("LA") if img.mode not in ("LA", "L") else img
        if img.mode == "L":
            grey, alpha = img, Image.new("L", img.size, 255)
        else:
            grey, alpha = img.split()
        values = grey.point(table)
        none = Image.new("L", img.size, NONE)
        mask = alpha.point(lambda a: 255 if a >= 128 else 0)
        none.paste(values, (0, 0), mask)
        grid.paste(none, ((col - COLS[0]) * TILE, (row - ROWS[0]) * TILE))
    return _png(grid)


def _png(img: Any) -> bytes:
    out = io.BytesIO()
    img.save(out, "PNG", compress_level=6)
    return out.getvalue()


def stats(conc_png: bytes, thick_png: bytes) -> dict[str, Any]:
    """How much ice the day has: pixels with any ice, and the thickest."""
    from PIL import Image

    conc = Image.open(io.BytesIO(conc_png))
    hist = conc.histogram()
    ice = sum(hist[1:NONE])
    sea = sum(hist[:NONE])
    thick = Image.open(io.BytesIO(thick_png))
    th = thick.histogram()
    top = max((v for v in range(NONE) if th[v]), default=0)
    return {"ice_px": ice, "sea_px": sea, "share": round(ice / sea, 4) if sea else 0, "max_cm": top}


class Grids:
    """Day grids on disk: <dir>/<YYYY-MM-DD>/conc.png, thick.png, meta.json."""

    def __init__(self, directory: Path, session: aiohttp.ClientSession | None, get: Get | None = None):
        self.dir = directory
        self.session = session
        self.get = get or self._get
        self._locks: dict[int, asyncio.Lock] = {}
        self._open: dict[int, tuple[Any, Any, dict[str, Any]]] = {}  # day -> (conc, thick, meta), last two
        self.models: dict[str, str] = {}
        self.failed: dict[int, tuple[float, Exception]] = {}  # day -> (when, why) of the last failed read
        self._read: dict[str, list[float]] | None = None
        self._loading: asyncio.Future | None = None
        self._recent: dict[str, list[float]] = {}  # days read while the disk was being looked through

    async def _get(self, url: str) -> bytes:
        if self.session is None:
            raise ValueError("no connection")
        async with self.session.get(url, headers={"User-Agent": USER_AGENT},
                                    timeout=aiohttp.ClientTimeout(total=TIMEOUT)) as resp:
            if resp.status in (204, 404):
                return b""
            resp.raise_for_status()
            return await resp.read()

    def _path(self, day: int) -> Path:
        return self.dir / iso(day)[:10]

    def read_days(self) -> dict[str, list[float]]:
        """The days read so far: {ts: [share of the sea with ice, thickest cm]} (the disk is
        looked through once, then kept up to date as days are read). The app's own paths
        await load() first: on the NAS the first look takes seconds (thousands of folders)
        and must not hold up the main loop."""
        if self._read is None:
            self._read = {**self._scan(), **self._recent}
        return self._read

    async def load(self) -> dict[str, list[float]]:
        """read_days(), the disk looked through in a thread the first time."""
        if self._read is None:
            if self._loading is None:
                self._loading = asyncio.ensure_future(asyncio.to_thread(self._scan))
            got = await asyncio.shield(self._loading)
            if self._read is None:
                self._read = {**got, **self._recent}
        return self._read

    def read_so_far(self) -> dict[str, list[float]]:
        """The days read, for the panel: what is known now, without looking at the disk
        (that is started in the background when it hasn't been yet)."""
        if self._read is None:
            if self._loading is None:
                try:
                    asyncio.get_running_loop().create_task(self.load())
                except RuntimeError:  # no loop: look now
                    return dict(self.read_days())
            return dict(self._recent)
        return dict(self._read)

    def kept(self, day: int) -> bool:
        return str(day) in self.read_days()

    def _scan(self) -> dict[str, list[float]]:
        out: dict[str, list[float]] = {}
        try:
            folders = [p for p in self.dir.iterdir() if p.is_dir() and not p.name.endswith(".tmp")]
        except OSError:
            return out
        for p in folders:
            try:
                meta = json.loads((p / "meta.json").read_text())
                day = calendar.timegm(time.strptime(p.name, "%Y-%m-%d"))
            except (OSError, ValueError):
                continue
            out[str(day)] = [meta.get("share", 0), meta.get("max_cm", 0)]
        return out

    def meta(self, day: int) -> dict[str, Any] | None:
        try:
            return json.loads((self._path(day) / "meta.json").read_text())
        except (OSError, ValueError):
            return None

    async def ready(self, day: int) -> tuple[Any, Any, dict[str, Any]] | None:
        """The day's grids (PIL images), read from the service the first time."""
        hit = self._open.get(day)
        if hit:
            return hit
        lock = self._locks.setdefault(day, asyncio.Lock())
        async with lock:
            hit = self._open.get(day)
            if hit:
                return hit
            path = self._path(day)
            if not (path / "meta.json").exists():
                when, why = self.failed.get(day, (0.0, None))
                if why is not None and time.time() - when < RETRY_S:
                    raise why  # still failing: said again (the panel shows it) without asking again
                try:
                    await self._build(day)
                except Exception as err:
                    self.failed[day] = (time.time(), err)
                    raise
                self.failed.pop(day, None)
            loaded = await asyncio.to_thread(_load, path)
            if loaded is None:
                return None
            self._open[day] = loaded
            while len(self._open) > 2:
                self._open.pop(next(iter(self._open)))
            return loaded

    async def store(self, day: int) -> bool:
        """Read a day to disk without opening it (the background fill): True when read now."""
        await self.load()
        if self.kept(day) or day in self._open:
            return False
        lock = self._locks.setdefault(day, asyncio.Lock())
        async with lock:
            if self.kept(day) or (self._path(day) / "meta.json").exists():
                return False
            when, why = self.failed.get(day, (0.0, None))
            if why is not None and time.time() - when < RETRY_S:
                raise why
            try:
                await self._build(day)
            except Exception as err:
                self.failed[day] = (time.time(), err)
                raise
            self.failed.pop(day, None)
            return True

    async def _tiles(self, name: str, day: int) -> dict[tuple[int, int], bytes | None]:
        layer, top = layers_for(day)[name]
        sem = asyncio.Semaphore(PARALLEL)
        style = GREY.format(top=top)

        errors: list[str] = []

        async def one(col: int, row: int) -> tuple[tuple[int, int], bytes | None]:
            url = TILE_URL.format(layer=layer, style=style, z=GRID_Z, x=col, y=row, time=time_for(day))
            async with sem:
                try:
                    return (col, row), await self.get(url)
                except Exception as err:  # noqa: BLE001 - one missing tile leaves a hole, no more
                    errors.append(f"{type(err).__name__}: {err}" if str(err) else type(err).__name__)
                    _LOGGER.debug("Ice chart tile %s %d/%d failed: %s", name, col, row, err)
                    return (col, row), None
        got = dict(await asyncio.gather(*(one(c, r) for r in ROWS for c in COLS)))
        if errors:
            _LOGGER.warning("Ice chart %s for %s: %d of %d tiles failed (%s)", name, iso(day)[:10],
                            len(errors), len(got), errors[0])
        if errors and len(errors) == len(got):
            raise ConnectionError(f"Copernicus didn't answer: {errors[0]}")
        return got

    async def _calibrate(self, name: str, day: int, tiles: dict[tuple[int, int], bytes | None]) -> str:
        """Which grey model fits: a few pixels with different greys, read as numbers from
        the service, compared with what each model makes of them. Kept once found."""
        layer, top = layers_for(day)[name]
        if layer in self.models:
            return self.models[layer]
        picks = await asyncio.to_thread(_calibration_pixels, tiles, CALIBRATE_N)
        pairs: list[tuple[int, float]] = []
        for (col, row, i, j, grey) in picks:
            url = INFO_URL.format(layer=layer, style=GREY.format(top=top), z=GRID_Z, x=col, y=row, i=i, j=j,
                                  time=time_for(day))
            try:
                value = parse_info(await self.get(url))
            except Exception as err:  # noqa: BLE001
                _LOGGER.debug("Ice chart reading failed: %s", err)
                continue
            if value is not None:
                pairs.append((grey, value))
        if len(pairs) < 3:
            return "lightness"  # not settled: asked again with the next day
        model = pick_model(pairs, top)
        self.models[layer] = model
        _LOGGER.info("Ice chart %s: grey read as %s (%d readings)", name, model, len(pairs))
        return model

    async def _build(self, day: int) -> None:
        conc_tiles = await self._tiles("conc", day)
        if not any(conc_tiles.values()):
            raise ValueError(f"no ice chart for {iso(day)[:10]}")
        thick_tiles = await self._tiles("thick", day)
        out: dict[str, bytes] = {}
        for name, tiles in (("conc", conc_tiles), ("thick", thick_tiles)):
            model = await self._calibrate(name, day, tiles)
            out[name] = await asyncio.to_thread(decode_tiles, tiles, lut(model, layers_for(day)[name][1]))
        meta = {"day": iso(day)[:10], "made": int(time.time()), **await asyncio.to_thread(stats, out["conc"], out["thick"])}
        if not meta["sea_px"]:
            # Pictures came but held no sea at all: something is off with the answer, so the
            # day is not kept as "no ice" for good; asked again later.
            raise ValueError(f"the ice chart for {meta['day']} came back empty")
        path = self._path(day)
        tmp = path.with_name(path.name + ".tmp")
        await asyncio.to_thread(_write_day, tmp, path, out, meta)
        (self._read if self._read is not None else self._recent)[str(day)] = [meta.get("share", 0), meta.get("max_cm", 0)]
        await asyncio.to_thread(self.prune)
        _LOGGER.info("Ice chart for %s read: ice on %.1f%% of the sea, thickest %d cm",
                     meta["day"], 100 * meta["share"], meta["max_cm"])

    def prune(self) -> None:
        if self._read is not None and len(self._read) <= KEEP_DAYS:
            return  # well within (the folders, thousands on the NAS, are listed only when not)
        try:
            days = sorted(p for p in self.dir.iterdir() if p.is_dir() and not p.name.endswith(".tmp"))
        except OSError:
            return
        for old in days[:-KEEP_DAYS]:
            if self._read is not None:
                try:
                    self._read.pop(str(calendar.timegm(time.strptime(old.name, "%Y-%m-%d"))), None)
                except ValueError:
                    pass
            for f in old.iterdir():
                f.unlink(missing_ok=True)
            old.rmdir()


class OldDays:
    """Which days before SMHI's charts (1980-2017) have a chart in the reprocessed product:
    the service lists every day, but older winters were charted only on some. One small
    tile a day tells (a chart day has the sea drawn, an empty day is all clear). Kept on
    disk for good: <dir>/old_days.json {"YYYY-MM-DD": 1 or 0}."""

    def __init__(self, directory: Path, get: Callable[[str], Awaitable[bytes]]):
        self.path = directory / "old_days.json"
        self.get = get
        self._known: dict[str, int] | None = None
        # Worked out once and kept up to date as days are checked: the background fill asks
        # what is left after every download, and going through the 7,800 days since 1980
        # each time held up the app's main loop for seconds on the NAS (0.83).
        self._winters: dict[int, list[tuple[int, str]]] | None = None  # winter -> [(day, "YYYY-MM-DD")]
        self._left: dict[int, list[int]] | None = None  # winter -> days not checked yet
        self._found: list[int] | None = None  # chart days, sorted
        self._found_by_winter: dict[int, list[int]] | None = None

    def known(self) -> dict[str, int]:
        if self._known is None:
            try:
                self._known = json.loads(self.path.read_text())
            except (OSError, ValueError):
                self._known = {}
        return self._known

    def winters(self) -> dict[int, list[tuple[int, str]]]:
        """Every day the product could have, by winter (its 1 November): [(day, name)]."""
        if self._winters is None:
            out: dict[int, list[tuple[int, str]]] = {}
            for d in self.all_days():
                out.setdefault(season_start(d), []).append((d, iso(d)[:10]))
            self._winters = out
        return self._winters

    def days(self) -> list[int]:
        """The days found to have a chart, oldest first."""
        if self._found is None:
            day_of = {name: d for days in self.winters().values() for d, name in days}
            out = []
            for k, v in self.known().items():
                if v:
                    d = day_of.get(k)
                    if d is None:
                        try:
                            d = calendar.timegm(time.strptime(k, "%Y-%m-%d"))
                        except ValueError:
                            continue
                    out.append(d)
            self._found = sorted(out)
        return self._found

    def days_of(self, winter: int) -> list[int]:
        """The chart days found in one winter."""
        if self._found_by_winter is None:
            by: dict[int, list[int]] = {}
            for d in self.days():
                by.setdefault(season_start(d), []).append(d)
            self._found_by_winter = by
        return self._found_by_winter.get(winter, [])

    @staticmethod
    def all_days() -> list[int]:
        """Every ice-season day (November to May) the product could have."""
        return [d for d in range(MY_FROM, MY_UNTIL, 86400) if in_season(d)]

    def _unchecked(self) -> dict[int, list[int]]:
        if self._left is None:
            known = self.known()
            self._left = {w: [d for d, name in days if name not in known] for w, days in self.winters().items()}
        return self._left

    def to_check(self, winter: int | None = None) -> list[int]:
        left = self._unchecked()
        if winter is not None:
            return list(left.get(winter, ()))
        return [d for w in sorted(left) for d in left[w]]

    def left(self) -> int:
        """How many days are still to be checked."""
        return sum(len(v) for v in self._unchecked().values())

    async def check(self, days: list[int]) -> int:
        """Ask about some days (4 at a time); how many had a chart."""
        sem = asyncio.Semaphore(PARALLEL)
        layer, top = MY_LAYERS["conc"]

        async def one(day: int) -> tuple[int, int | None]:
            url = TILE_URL.format(layer=layer, style=GREY.format(top=top), z=GRID_Z, x=PROBE[0], y=PROBE[1],
                                  time=time_for(day))
            async with sem:
                try:
                    body = await self.get(url)
                except Exception as err:  # noqa: BLE001 - asked again later
                    _LOGGER.debug("Old ice chart day %s not checked: %s", iso(day)[:10], err)
                    return day, None
            return day, int(await asyncio.to_thread(_painted, body) > 0)
        got = await asyncio.gather(*(one(d) for d in days))
        known = self.known()
        done: set[int] = set()
        for day, has in got:
            if has is not None:
                known[iso(day)[:10]] = has
                done.add(day)
        if done and self._left is not None:
            for w in {season_start(d) for d in done}:
                if w in self._left:
                    self._left[w] = [d for d in self._left[w] if d not in done]
        if any(has for _, has in got):
            self._found = self._found_by_winter = None
        if done:
            await asyncio.to_thread(self._save, dict(known))
        return sum(1 for _, has in got if has)

    def _save(self, known: dict[str, int]) -> None:
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            tmp = self.path.with_suffix(".tmp")
            tmp.write_text(json.dumps(known, separators=(",", ":")))
            tmp.replace(self.path)
        except OSError as err:
            _LOGGER.warning("Old ice chart days not saved: %s", err)


def _write_day(tmp: Path, path: Path, out: dict[str, bytes], meta: dict[str, Any]) -> None:
    tmp.mkdir(parents=True, exist_ok=True)
    for name, body in out.items():
        (tmp / f"{name}.png").write_bytes(body)
    (tmp / "meta.json").write_text(json.dumps(meta))
    if path.exists():
        for f in path.iterdir():
            f.unlink()
        path.rmdir()
    os.replace(tmp, path)


def _load(path: Path) -> tuple[Any, Any, dict[str, Any]] | None:
    from PIL import Image

    try:
        conc = Image.open(path / "conc.png")
        conc.load()
        thick = Image.open(path / "thick.png")
        thick.load()
        meta = json.loads((path / "meta.json").read_text())
    except (OSError, ValueError):
        return None
    return conc, thick, meta


def _calibration_pixels(tiles: dict[tuple[int, int], bytes | None], n: int) -> list[tuple[int, int, int, int, int]]:
    """Up to n pixels (col, row, i, j, grey) spread over the greys the tiles have."""
    from PIL import Image

    seen: dict[int, tuple[int, int, int, int, int]] = {}
    for (col, row), body in sorted(tiles.items()):
        if not body:
            continue
        img = Image.open(io.BytesIO(body)).convert("LA")
        px = img.load()
        for j in range(8, TILE, 16):
            for i in range(8, TILE, 16):
                g, a = px[i, j]
                if a >= 250 and g // 16 not in seen:
                    seen[g // 16] = (col, row, i, j, g)
    picks = sorted(seen.values(), key=lambda p: p[4])
    if len(picks) <= n:
        return picks
    step = (len(picks) - 1) / (n - 1)
    return [picks[round(k * step)] for k in range(n)]


def parse_info(body: bytes) -> float | None:
    """The number in a GetFeatureInfo answer (JSON): the first feature's value."""
    try:
        data = json.loads(body)
    except ValueError:
        return None
    feats = data.get("features") if isinstance(data, dict) else None
    if not feats:
        return None
    props = feats[0].get("properties") or {}
    for key in ("value", "Value", "val"):
        if isinstance(props.get(key), (int, float)):
            return float(props[key])
    for v in props.values():
        if isinstance(v, (int, float)) and not isinstance(v, bool):
            return float(v)
    return None


# --- drawing ------------------------------------------------------------------------------

def class_of(conc: float) -> int | None:
    """Index into CLASSES, None for open water."""
    found = None
    for i, (lo, *_rest) in enumerate(CLASSES):
        if conc >= lo:
            found = i
    return found


def _palette() -> tuple[list[int], list[int]]:
    """Concentration (0-254) -> palette index, and the palette (index 0 see-through)."""
    pal = [0, 0, 0]
    for *_, rgb in CLASSES:
        pal += list(rgb)
    index = []
    for v in range(256):
        c = class_of(v) if v != NONE else None
        index.append(0 if c is None else c + 1)
    return index, pal


def _world_box(z: int, x: int, y: int) -> tuple[float, float, float, float]:
    """The tile's box in the grid's pixels."""
    k = 2 ** (GRID_Z - z)
    return (x * TILE * k - X0, y * TILE * k - Y0, (x + 1) * TILE * k - X0, (y + 1) * TILE * k - Y0)


def water_mask(water: dict[str, Any], size: int, crop: tuple[float, float, float] = (0, 0, 1)) -> Any:
    """The water of a chart tile (vchart.water_of) as an L mask, 255 on the water.
    `crop` (x, y, k) takes the part of a lower zoom's tile at offset x, y (0-1) of size k."""
    from PIL import Image, ImageChops, ImageDraw

    e = water.get("e") or 512
    ox, oy, k = crop
    scale = size / (e * k)

    def pts(ring: list[float]) -> list[tuple[float, float]]:
        return [((ring[i] - ox * e) * scale, (ring[i + 1] - oy * e) * scale) for i in range(0, len(ring) - 1, 2)]

    def fill(groups: list[list[list[float]]]) -> Any:
        out = Image.new("L", (size, size), 0)
        for rings in groups:
            if not rings:
                continue
            part = Image.new("1", (size, size), 0)
            for ring in rings:
                if len(ring) < 6:
                    continue
                one = Image.new("1", (size, size), 0)
                ImageDraw.Draw(one).polygon(pts(ring), fill=1)
                part = ImageChops.logical_xor(part, one)  # even-odd, as the panel fills them
            out = ImageChops.lighter(out, part.convert("L"))
        return out

    mask = fill(water.get("water") or [])
    lakes = water.get("lake") or []
    if lakes:
        mask = ImageChops.subtract(mask, fill(lakes))
    return mask


_FONT: dict[int, Any] = {}


def _font(px: int) -> Any:
    from PIL import ImageFont

    if px not in _FONT:
        try:
            _FONT[px] = ImageFont.load_default(size=px)
        except Exception:  # noqa: BLE001 - Pillow without FreeType: its small bitmap font
            _FONT[px] = ImageFont.load_default()
    return _FONT[px]


def _painted(png: bytes | None) -> int:
    """Pixels with any colour in a drawn tile."""
    if not png:
        return 0
    from PIL import Image

    hist = Image.open(io.BytesIO(png)).getchannel("A").histogram()
    return sum(hist[1:])


def draw_tile(conc: Any, thick: Any, z: int, x: int, y: int, water: Any | None, size: int = OUT) -> bytes | None:
    """One map tile of a day's chart; `water` an L mask of the tile's water, or None."""
    from PIL import Image, ImageChops, ImageDraw, ImageFilter

    bx0, by0, bx1, by1 = _world_box(z, x, y)
    if bx1 <= 0 or by1 <= 0 or bx0 >= GRID_W or by0 >= GRID_H:
        return None
    data = (bx0, by0, bx1, by1)
    # Smooth between the 1 km cells: concentration with "none" as 0 and a mask of where
    # there are values, both stretched bilinearly.
    c0 = conc.point([0 if v == NONE else v for v in range(256)])
    valid = conc.point([0 if v == NONE else 255 for v in range(256)])
    c = c0.transform((size, size), Image.Transform.EXTENT, data, Image.Resampling.BILINEAR, fillcolor=0)
    cell = size / ((bx1 - bx0) or 1)  # output pixels per grid cell
    if cell > 2:
        # Zoomed in, the 1 km cells would show as steps along the class lines: smoothed
        # over about half a cell (from a margin around the tile, so tiles still meet).
        pad = (bx1 - bx0) * 0.25
        big = c0.transform((size * 3 // 2, size * 3 // 2), Image.Transform.EXTENT,
                           (bx0 - pad, by0 - pad, bx1 + pad, by1 + pad), Image.Resampling.BILINEAR, fillcolor=0)
        big = big.filter(ImageFilter.GaussianBlur(min(cell * 0.8, 80)))
        m = size // 4
        c = big.crop((m, m, m + size, m + size))
    ok = valid.transform((size, size), Image.Transform.EXTENT, data, Image.Resampling.BILINEAR, fillcolor=0)
    index, pal = _palette()
    cls = c.point(index)
    if not cls.getbbox():
        return None
    painted = cls.point([0] + [ALPHA] * 255)
    alpha = ImageChops.multiply(painted, ok.point(lambda v: 255 if v >= 128 else 0))
    if water is not None:
        alpha = ImageChops.multiply(alpha, water)
    if not alpha.getbbox():
        return None
    img = cls.copy()
    img.putpalette(pal)
    img = img.convert("RGBA")
    img.putalpha(alpha)
    # Thin dark lines between the classes, as the chart's analysts draw their areas.
    edges = cls.convert("L").filter(ImageFilter.FIND_EDGES).point(lambda v: EDGE_ALPHA if v else 0)
    ImageDraw.Draw(edges).rectangle((0, 0, size - 1, size - 1), outline=0)  # the filter's own edge
    edges = ImageChops.multiply(edges, alpha.point(lambda v: 255 if v else 0))
    if edges.getbbox():
        img.alpha_composite(Image.merge("RGBA", (*[Image.new("L", img.size, 40)] * 3, edges)))
    if z >= LABEL_Z:
        _labels(img, conc, thick, z, x, y, water, size)
    return _png(img)


def _labels(img: Any, conc: Any, thick: Any, z: int, x: int, y: int, water: Any | None, size: int) -> None:
    """Thickness (cm) on the ice, on a lattice fixed to the world so tiles agree."""
    from PIL import ImageDraw

    draw = ImageDraw.Draw(img)
    font = _font(max(11, size // 24))
    k = size / TILE
    world0x, world0y = x * TILE, y * TILE
    first_x = math.ceil((world0x - LABEL_STEP / 2) / LABEL_STEP) * LABEL_STEP + LABEL_STEP / 2
    first_y = math.ceil((world0y - LABEL_STEP / 2) / LABEL_STEP) * LABEL_STEP + LABEL_STEP / 2
    gk = 2 ** (GRID_Z - z)
    margin = 18
    wy = first_y
    while wy < world0y + TILE:
        wx = first_x
        while wx < world0x + TILE:
            px, py = (wx - world0x) * k, (wy - world0y) * k
            if margin * k / 2 <= px <= size - margin * k / 2 and margin * k / 4 <= py <= size - margin * k / 4:
                gx, gy = int(wx * gk - X0), int(wy * gk - Y0)
                if 0 <= gx < GRID_W and 0 <= gy < GRID_H:
                    cv, tv = conc.getpixel((gx, gy)), thick.getpixel((gx, gy))
                    wet = water is None or water.getpixel((min(size - 1, int(px)), min(size - 1, int(py)))) >= 128
                    if cv != NONE and cv >= CLASSES[1][0] and tv != NONE and tv > 0 and wet:
                        draw.text((px, py), str(tv), font=font, fill=(17, 24, 39, 255), anchor="mm",
                                  stroke_width=max(2, size // 200), stroke_fill=(255, 255, 255, 230))
            wx += LABEL_STEP
        wy += LABEL_STEP


def value_at(conc: Any, thick: Any, lat: float, lon: float) -> tuple[int, int] | None:
    """Stored concentration and thickness at a place, None outside or on land."""
    n = 2 ** GRID_Z * TILE
    wx = (lon + 180) / 360 * n
    s = math.sin(math.radians(lat))
    wy = (0.5 - math.log((1 + s) / (1 - s)) / (4 * math.pi)) * n
    gx, gy = int(wx - X0), int(wy - Y0)
    if not (0 <= gx < GRID_W and 0 <= gy < GRID_H):
        return None
    cv = conc.getpixel((gx, gy))
    if cv == NONE:
        return None
    tv = thick.getpixel((gx, gy))
    return cv, (0 if tv == NONE else tv)


# --- the overlay --------------------------------------------------------------------------

async def list_days(session: aiohttp.ClientSession | None, now: float, get: Get | None = None) -> list[int]:
    """The days the service has, of this and last winter."""
    try:
        if get is not None:
            xml = (await get(CAPS_URL + "?SERVICE=WMTS&REQUEST=GetCapabilities&VERSION=1.0.0")).decode()
        elif session is not None:
            params = {"SERVICE": "WMTS", "REQUEST": "GetCapabilities", "VERSION": "1.0.0"}
            async with session.get(CAPS_URL, params=params, headers={"User-Agent": USER_AGENT},
                                   timeout=aiohttp.ClientTimeout(total=TIMEOUT)) as resp:
                resp.raise_for_status()
                xml = await resp.text()
        else:
            xml = ""
        found = keep_days([d // 86400 * 86400 for d in times_from_capabilities(xml, CONC_LAYER, limit=800)], now)
        if found:
            return sorted(set(found))
        _LOGGER.debug("Ice chart: no days in GetCapabilities, assuming daily")
    except Exception as err:  # noqa: BLE001
        _LOGGER.debug("Ice chart GetCapabilities failed (%s), assuming daily", err)
    return fallback_days(now)


FILL_AHEAD = 10 * 86400  # the background fill takes the days just after the one shown first
FILL_PAUSE = 2.0  # s between background downloads (all winters in about two hours)
FILL_RETRY = 1800  # s before a day that failed is tried again in the background
FILL_RETRY_PAUSE = 300  # s the fill waits when the service doesn't answer at all
PROBE_BATCH = 28  # old days checked at a time (one small tile each)
PROBE_PAUSE = 1.0  # s between those batches
LIST_REFRESH = 3 * 3600  # s the day list is reused (shorter while old days are being found)
HOLD = 4 * 86400  # s a chart stands in for days without one (Monday's until Thursday's)
CHART_NEAR = 4 * 86400  # a raster day this close to a chart day is left out


def merge_days(raster: list[int], chart: list[int]) -> list[int]:
    """The layer's days: every chart day, and raster days only where the chart has none
    near (before its first, or a long gap). Early and late in the winter the analysts draw
    the chart only twice a week; filling those weeks with the raster made playback jump
    between the sharp chart and the blurry picture every frame."""
    if not chart:
        return sorted(raster)
    cs = sorted(chart)
    out = set(cs)
    for d in raster:
        i = bisect.bisect_left(cs, d)
        near = min((abs(cs[j] - d) for j in (i - 1, i) if 0 <= j < len(cs)), default=None)
        if near is None or near > CHART_NEAR:
            out.add(d)
    return sorted(out)


class IceChart:
    def __init__(self, directory: Path, session: aiohttp.ClientSession | None, water: Water | None = None,
                 get: Get | None = None, maps: icemap.IceMaps | None = None):
        self.grids = Grids(directory, session, get)
        self.old = OldDays(directory, self.grids.get)
        self.session = session
        self.water = water
        self.get = get
        self.maps = maps  # the analysts' chart (SMHI), drawn first where it has the day
        self.days: list[int] = []
        self.chart_days: set[int] = set()
        self.overlay: Overlay | None = None
        self.registry: Overlays | None = None
        self._reading: asyncio.Task | None = None
        self._fill: asyncio.Task | None = None
        self._focus: int | None = None

    async def times(self, session: Any, now: float) -> list[float]:
        raster = await list_days(self.session, now, self.get)
        chart: list[int] = []
        if self.maps is not None:
            try:
                chart = await self.maps.days(icemap.FIRST_DAY, now)
            except Exception as err:  # noqa: BLE001 - the raster's days still work
                _LOGGER.warning("SMHI ice chart days could not be listed: %s", err)
        self.chart_days = set(chart)
        # Before SMHI's charts: the reprocessed days found so far (more as they're found).
        self.days = merge_days(sorted(set(raster) | set(self.old.days())), chart)
        self._listed_again()
        # The newest day is read straight away, so the panel can say whether it has ice
        # (and show last winter's instead if not).
        if self.days and self._summary(self.days[-1]) is None and not self._reading:
            self._reading = asyncio.create_task(self._read_latest(self.days[-1]))
        # Asked only while the layer is on: its winters' charts come down in the background.
        self._start_fill()
        return self.days

    async def _read_latest(self, day: int) -> None:
        try:
            if day in self.chart_days and self.maps is not None:
                try:
                    await self.maps.ready(day)
                    return
                except Exception as err:  # noqa: BLE001 - the raster instead
                    _LOGGER.warning("Could not read SMHI's ice chart for %s: %s", iso(day)[:10], err)
            await self.grids.ready(day)
        except Exception as err:  # noqa: BLE001 - shown again when a tile is asked for
            _LOGGER.warning("Could not read the ice chart for %s: %s", iso(day)[:10], err)
        finally:
            self._reading = None

    def _summary(self, day: int) -> list[float] | None:
        """[share of the sea with ice, thickest cm, km² or None] of a day read before."""
        if self.maps is not None:
            got = self.maps.summary(day)
            if got is not None:
                return got
        meta = self.grids.meta(day)
        return None if meta is None else [meta.get("share", 0), meta.get("max_cm", 0), None]

    async def _chart_day(self, ts: int) -> icemap.Day | None:
        """The analysts' chart of the day, None where it hasn't the day or can't be read."""
        if self.maps is None or ts not in self.chart_days:
            return None
        try:
            day = await self.maps.ready(ts)
        except Exception as err:  # noqa: BLE001 - the raster instead
            _LOGGER.debug("SMHI ice chart for %s not read: %s", iso(ts)[:10], err)
            return None
        self._read_ahead(ts)
        return day

    def _read_ahead(self, ts: int) -> None:
        """The day shown steers the background fill: the days after it come first."""
        self._focus = ts
        self._start_fill()

    def _start_fill(self) -> None:
        if self.maps is None and not self.days:
            return
        if self._fill is None or self._fill.done():
            self._fill = asyncio.create_task(self._fill_days())

    def _next_to_fill(self) -> int | None:
        """The next chart day to download: those just after the day shown first (playing
        goes that way), then the nearest to it, newest first when nothing is shown."""
        maps = self.maps
        if maps is None:
            return None
        now = time.time()
        focus = self._focus if self._focus is not None else max(self.chart_days, default=0)
        # Every winter since 2017 (about 1,800 days, 1-1.5 GB), one at a time.
        failed = maps.failed
        todo = [d for d in self.chart_days if not maps.kept(d)
                and not (d in failed and now - failed[d][0] < FILL_RETRY)]
        if not todo:
            return None
        # The days just after the one shown first (playing goes that way), then its winter,
        # then this winter and last, then older winters newest first.
        since = last_season(now)[0]
        shown = season_start(focus)
        shown_end = season_start(shown + 400 * 86400)  # the next winter's 1 November

        def order(d: int) -> tuple[int, int]:
            in_shown = shown <= d < shown_end
            first = 0 if 0 <= d - focus <= FILL_AHEAD else 1 if in_shown else 2 if d >= since else 3
            return first, abs(d - focus) if d >= since or in_shown else -d
        return min(todo, key=order)

    def _old_focus(self) -> int | None:
        """The winter shown, when it is one from before SMHI's charts."""
        if self._focus is not None and self._focus < MY_UNTIL:
            return season_start(self._focus)
        return None

    def _old_winters(self) -> list[int]:
        """The winters before 2017: the one shown first, then newest back to 1980."""
        winter = self._old_focus()
        return ([winter] if winter is not None else []) + sorted(set(self.old.winters()) - {winter}, reverse=True)

    def _next_probe(self, winter: int | None = None) -> list[int] | None:
        """Old days still to be checked for a chart (one winter's, a batch at a time)."""
        if winter is None and not self.old.left():
            return None
        for w in [winter] if winter is not None else self._old_winters():
            unchecked = self.old.to_check(w)
            if unchecked:
                return unchecked[:PROBE_BATCH]
        return None

    def _next_grid(self, winter: int | None = None) -> int | None:
        """An old chart day whose grids aren't read yet: the days after the one shown first."""
        now = time.time()
        failed = self.grids.failed
        for w in [winter] if winter is not None else self._old_winters():
            todo = [d for d in self.old.days_of(w) if not self.grids.kept(d)
                    and not (d in failed and now - failed[d][0] < FILL_RETRY)]
            if todo:
                focus = self._focus if self._focus is not None and season_start(self._focus) == w else w
                return min(todo, key=lambda d: (0 if d >= focus else 1, abs(d - focus)))
        return None

    def _next_job(self) -> tuple[str, Any] | None:
        """What the background fill does next:
        1. the SMHI days just after the day shown (playing goes that way);
        2. the winter shown, when it is an older one (find its chart days, read them);
        3. find which old days have charts, back to 1980 (quick: puts them on the calendar);
        4. SMHI's charts since 2017;
        5. the older winters' grids, newest first."""
        chart_day = self._next_to_fill() if self.maps is not None else None
        focus = self._focus
        if chart_day is not None and focus is not None and 0 <= chart_day - focus <= FILL_AHEAD:
            return "chart", chart_day
        winter = self._old_focus()
        if winter is not None:
            probe = self._next_probe(winter)
            if probe:
                return "probe", probe
            grid = self._next_grid(winter)
            if grid is not None:
                return "grid", grid
        probe = self._next_probe()
        if probe:
            return "probe", probe
        if chart_day is not None:
            return "chart", chart_day
        grid = self._next_grid()
        return ("grid", grid) if grid is not None else None

    async def _fill_days(self) -> None:
        """Every winter's charts, read one at a time while the layer is on, so any day on
        the bar opens from the NAS's own copy: SMHI's since 2017 first (the winter shown
        before them when it is an older one), then the reprocessed ones back to 1980."""
        got = old = 0
        # What is on disk already, looked up in threads (thousands of files on the NAS).
        await self.grids.load()
        if self.maps is not None:
            await self.maps.load_kept()
        while True:
            job = self._next_job()
            if job is None:
                break
            kind, what = job
            try:
                if kind == "chart":
                    got += bool(await self.maps.store(what))
                elif kind == "probe":
                    found = await self.old.check(what)
                    if found:
                        self._listed_again(found=True)
                    await asyncio.sleep(PROBE_PAUSE)
                    continue
                else:
                    old += bool(await self.grids.store(what))
            except Exception as err:  # noqa: BLE001 - skipped for a while, the rest go on
                _LOGGER.debug("Ice chart %s for %s not read: %s", kind, what if kind == "probe" else iso(what)[:10], err)
                if kind == "probe":
                    await asyncio.sleep(FILL_RETRY_PAUSE)  # the service is down: wait a while
            await asyncio.sleep(FILL_PAUSE)
        if got or old:
            _LOGGER.info("Ice charts: %d SMHI days and %d older days read in the background", got, old)

    def _listed_again(self, found: bool = False) -> None:
        """Newly found old days go on the bar soon: the day list is made again every few
        minutes while old days are being found, and once more when the last are found."""
        left = self.old.left()
        if self.overlay is not None:
            self.overlay.refresh = 300 if left else LIST_REFRESH
        if found and self.registry is not None and not left:
            self.registry.forget_times(ID)

    async def _water(self, z: int, x: int, y: int) -> tuple[Any | None, bool]:
        """The tile's water mask and whether it's final (the chart may still be downloading)."""
        if self.water is None or z < CUT_Z:
            return None, True
        wz = min(z, 12)
        k = 2 ** (z - wz)
        try:
            got = await self.water(wz, x // k, y // k)
        except Exception as err:  # noqa: BLE001 - no water: drawn uncut, asked again
            _LOGGER.debug("Ice chart: no water for %d/%d/%d: %s", z, x, y, err)
            return None, False
        if got is None:
            return PENDING, False
        water, complete = got
        if not water.get("water"):
            # No water in the drawn chart here (not made yet, or a zoomed-out tile without
            # depth areas): the ice chart's own land mask is trusted rather than cutting
            # everything away.
            return None, complete
        crop = ((x % k) / k, (y % k) / k, 1 / k)
        return await asyncio.to_thread(water_mask, water, OUT, crop), complete

    async def tile(self, ts: int, z: int, x: int, y: int) -> tuple[bytes | None, bool]:
        s, w, n, e = tile_bounds(z, x, y)
        if n < 53 or s > 66 or e < 9 or w > 31:
            return None, True
        chart = await self._chart_day(ts)
        if chart is not None:
            return await asyncio.to_thread(icemap.draw_tile, chart, z, x, y), True
        if self._focus != ts:
            self._read_ahead(ts)  # an older winter shown: the background fill turns to it
        day = await self.grids.ready(ts)
        if day is None:
            return None, False
        conc, thick, meta = day
        if not meta.get("ice_px"):
            return None, True
        water, final = await self._water(z, x, y)
        if water is PENDING:
            water = None  # the chart is still coming: drawn uncut now, cut when asked again
        body = await asyncio.to_thread(draw_tile, conc, thick, z, x, y, water)
        if water is not None:
            # The drawn chart's water should keep most of the ice (the ice chart has its own
            # 1 km land mask). If it keeps hardly any, the two disagree (the chart may be
            # missing depths here): the ice is shown uncut rather than not at all.
            uncut = await asyncio.to_thread(draw_tile, conc, thick, z, x, y, None)
            if uncut is not None and _painted(body) < KEEP_SHARE * _painted(uncut):
                _LOGGER.info("Ice chart tile %d/%d/%d: the drawn chart's water left little of the ice, drawn uncut",
                             z, x, y)
                body = uncut
        # Drawn from the raster where the analysts' chart has the day but couldn't be read:
        # not kept, so the sharper one replaces it once it can be read.
        return body, final and not (ts in self.chart_days)

    async def value(self, lat: float, lon: float, ts: int) -> dict[str, Any] | None:
        day = self._day_for(ts)
        if day is None:
            return None
        chart = await self._chart_day(day)
        if chart is not None:
            area = await asyncio.to_thread(chart.at, lat, lon)
            if area is None:
                return {"day": chart.day, "class": "No ice", "short": "", "conc": 0, "thick": 0, "src": "chart"}
            return icemap.describe(area, chart.day)
        got = await self.grids.ready(day)
        if got is None:
            return None
        conc, thick, meta = got
        v = value_at(conc, thick, lat, lon)
        if v is None:
            return None
        cv, tv = v
        c = class_of(cv)
        return {"day": meta.get("day"), "conc": cv, "thick": tv if c is not None else 0,
                "class": CLASSES[c][1] if c is not None else "No ice", "short": CLASSES[c][2] if c is not None else ""}

    def _day_for(self, ts: int) -> int | None:
        if not self.days:
            return None
        if ts in self.days:
            return ts
        older = [d for d in self.days if d <= ts]
        return older[-1] if older else self.days[0]

    def info(self, now: float) -> dict[str, Any]:
        """For the panel's day picker: the newest day and whether it has ice, last winter's
        usual peak, and the day to show first (the newest, or the peak while the newest
        has no ice)."""
        latest = self.days[-1] if self.days else None
        summary = self._summary(latest) if latest else None
        has_ice = None if summary is None else bool(summary[0] or summary[1])
        peak = peak_day(self.days, now)
        default = peak if has_ice is False and peak else latest
        grids_read = self.grids.read_so_far()
        read: dict[str, list[Any]] = dict(grids_read)
        if self.maps is not None:
            read.update(self.maps.summaries())
        failed = {str(d): str(err) or type(err).__name__ for d, (_t, err) in self.grids.failed.items()}
        if self.maps is not None:
            for d, (_t, err) in self.maps.failed.items():
                if str(d) not in grids_read:  # the raster didn't stand in for it either
                    failed.setdefault(str(d), str(err) or type(err).__name__)
        return {"latest": latest, "latest_ice": has_ice, "latest_share": summary[0] if summary else None,
                "max_cm": summary[1] if summary else None, "peak": peak, "default": default,
                "season_start": season_start(now), "read": read, "failed": failed,
                "chart_days": len(self.chart_days), "source": "chart" if self.chart_days else "raster",
                "listing_error": self.maps.listing_error if self.maps is not None else None}


TILE_REV = "2"  # bump when the drawing changes: kept and cached tiles are drawn again


def overlay(chart: IceChart, **changes: Any) -> Overlay:
    kw: dict[str, Any] = dict(
        id=ID, title="Sea ice", kind="local", times=chart.times, tile=chart.tile, value=chart.value,
        pickable=True, info=chart.info, max_age=400 * 86400, refresh=LIST_REFRESH, color="#38bdf8", icon="ice", opacity=0.85,
        min_zoom=4, max_zoom=12, bounds=(53.0, 9.0, 66.0, 31.0), valid_for=86400, frame_ms=800, sea=True,
        tile_rev=TILE_REV, max_times=12000, surface="sea",
        # Early and late in the winter the chart comes twice a week: a day without one shows
        # the last chart (marked as held) when the playback steps day by day with other layers.
        hold=HOLD,
        attribution=(icemap.ATTRIBUTION if chart.maps is not None else ATTRIBUTION),
        note="The ice services' daily ice chart: how close the ice is (chart colours), grey for fast ice, "
             "roof marks for ridged ice, thickness in cm. Tap the ice for what it is.",
    )
    kw.update(changes)
    o = Overlay(**kw)
    chart.overlay = o
    return o


def register(registry: Overlays, directory: Path, session: aiohttp.ClientSession | None,
             water: Water | None = None, get: Get | None = None, maps: icemap.IceMaps | None = None,
             **changes: Any) -> IceChart:
    chart = IceChart(directory, session, water, get, maps)
    chart.registry = registry
    registry.register(overlay(chart, **changes))
    return chart
