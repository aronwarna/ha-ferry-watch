"""Weather layers over the map: one registry that the ice chart, rain radar and wind plug into.

Each overlay says where its pictures or numbers come from and lists the times it has
(radar frames, forecast hours, ice chart days); the panel picks a time with its shared time
bar and asks for that frame. Two kinds:

- "tiles": map tiles from an upstream WMS or WMTS, fetched through a TileCache of the
  overlays' own, so frames expire on the overlay's own schedule (radar in hours, not the
  chart's month) and a size limit of their own keeps them from crowding out chart tiles.
- "points": numbers on a grid of points (a wind forecast), fetched as one run to a small
  file on disk and handed to the panel one time at a time as compact JSON. A big run (the
  weather model's dozen fields on 700 points for 48 hours) comes as compact arrays and is
  kept as one small binary file per time, so only the time asked for is ever read. Several
  overlays can share one run (temperature, clouds and pressure are one forecast), each
  sending the panel only its own fields.
- "local": pictures made here rather than fetched (the light pollution atlas), static or
  per time, with the value at a tapped place.

Nothing is fetched until a panel asks. A source that is down is logged once, shown with
its switch and in Settings, and never stops the rest of the app.
"""

from __future__ import annotations

import asyncio
import json
from array import array
import logging
import math
import os
import re
import time
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Awaitable, Callable

import aiohttp

from . import diskfiles
from .tilecache import TileCache

_LOGGER = logging.getLogger(__name__)

MAX_BYTES = 80 * 1024 * 1024  # overlay tiles on disk, apart from the chart's 300 MB
MAX_TIMES = 500  # times listed per overlay (the newest)
RETRY = 120  # s before a failed time list or points run is asked for again
PRUNE_EVERY = 1800  # s between removals of expired frames while overlays are in use
WARM_MAX = 120  # tiles waiting to have their other frames fetched (Overlay.warm), at most
WARM_PARALLEL = 4  # of those fetches at a time (the tile cache allows 6 a source)
LIST_WAIT = 1.5  # s the list waits for a slow source before answering without its new times
LIST_WAIT_OLD = 0.3  # s it waits when an older run of a points layer can be shown meanwhile
OLD_SHOWN = 12 * 3600  # s past its max_age that a points run is still shown while the new one comes
RUN_KEPT = 60  # s a points run stays parsed in memory after it was last asked for
MISSING = -32768  # no value, in a binary run
HISTORY_STEPS = ("day", "week", "month", "year")
HISTORY_MAX = 62  # days asked for in one history request

LocalTileFn = Callable[[int, int, int, int], Awaitable[bytes | tuple[bytes | None, bool] | None]]
ValueFn = Callable[[float, float, int], Awaitable[dict[str, Any] | None]]

TimesFn = Callable[[aiohttp.ClientSession | None, float], Awaitable[list[float]]]
PointsFn = Callable[[aiohttp.ClientSession | None, float], Awaitable[dict[str, Any]]]


@dataclass
class Overlay:
    """One weather layer. `url` is the upstream address of one tile, with any of {z} {x} {y},
    {bbox} (the tile's EPSG:3857 box, for WMS), {time} (ISO 8601 in UTC), {date} (YYYY-MM-DD)
    and {ts} (Unix seconds). `times` lists what the source has; `points` (points overlays)
    fetches a whole run: {"times": [ts], "fields": [name], "points": [[lat, lon]],
    "values": {"<ts>": [[value per field] per point]}}, whose times are then the list."""

    id: str
    title: str
    kind: str  # "tiles" or "points"
    attribution: str
    max_age: float  # s a fetched frame (or points run) is kept before it's fetched again
    url: str = ""
    times: TimesFn | None = None
    points: PointsFn | None = None
    note: str = ""  # one line under its switch
    color: str = "#0ea5e9"  # the switch row's dot
    opacity: float = 0.7  # until the viewer picks their own
    min_zoom: int = 3
    max_zoom: int = 10  # the deepest zoom fetched; closer in, the panel enlarges these
    tile_size: int = 256
    bounds: tuple[float, float, float, float] | None = None  # south, west, north, east
    valid_for: float | None = None  # s a frame stays up after its time (default: the step)
    frame_ms: int = 500  # time bar speed while playing
    refresh: float = 600  # s a time list is reused
    season: Callable[[float], bool] | None = None  # listed only while this says so
    # Points overlays: a line for Settings about the run in use (the wind against the
    # stations), given the run and the time; None says nothing.
    check: Callable[[dict[str, Any], float], str | None] | None = None
    # Points overlays sharing another's run (by id), sending only these of its fields.
    run_of: str = ""
    fields: list[str] | None = None
    hidden: bool = False  # a run other overlays share, without a switch of its own
    # How the panel shows it: "field" layers colour the whole map (one at a time, as on
    # Windy), "top" ones go over it and mix freely.
    group: str = "top"
    icon: str = ""
    static: bool = False  # one picture for all times (not on the time bar)
    tile: LocalTileFn | None = None  # "local": the PNG of one tile at a time
    value: ValueFn | None = None  # the value at a place and time, for a tap on the map
    # Static layers with days to choose from (the ice chart): the panel shows a day picker,
    # and `info` (given now) adds what the panel needs for it to the listing.
    pickable: bool = False
    info: Callable[[float], dict[str, Any]] | None = None
    sea: bool = False  # tiles cut to the drawn chart's water by the panel (as the sea layers)
    tile_rev: str = ""  # "local": changed when the drawing changes, so kept tiles are made again
    max_times: int = 0  # times listed at most (0: MAX_TIMES)
    # Tiles overlays that carry on past their source's newest frame with pictures made here
    # (the radar's extrapolation): `future(ts, z, x, y)` gives the path of such a tile, and
    # `future_from()` the newest real frame's time (None while there is no forecast).
    future: Callable[[int, int, int, int], Awaitable[Path | None]] | None = None
    future_from: Callable[[], int | None] | None = None
    sparse: bool = False  # points: a time sends only the points with a value then
    # Tiles: a tile asked for has the same tile of the source's other frames fetched in the
    # background, so playing the time bar (the radar's last hour) doesn't wait at each frame.
    warm: bool = False
    # Points overlays with a history (snow, climate): any day, week, month or year on
    # demand, for the shared playback through a past winter or the years.
    # `history(days, step)` gives the run for those days (UTC day numbers since 1970):
    # {"fields", "points": [[lat, lon]], "info", "values": [[v per field, per point] flat,
    # per day]}, where a "day" step is that day's value and a coarser step the value for the
    # week, month or year it starts (a snapshot or a mean, as suits the layer).
    # `history_info(now)` says what it has: {"from": {step: ts}, "to": ts, "prefer": step}.
    history: Callable[[list[int], str], dict[str, Any]] | None = None
    history_info: Callable[[float], dict[str, Any]] | None = None
    # s a frame may stand in for later times its source has none for (the ice chart, drawn
    # only twice a week early in the winter): shown then, marked as held.
    hold: float = 0
    # What it colours: "land", "sea", "all" or "" (marks, lines or patches that mix with
    # anything). Land and sea each show one layer's colours; the others make way.
    surface: str = ""
    lines: bool = False  # can be drawn as labelled lines (contours) instead of colours

    def tile_url(self, ts: int, z: int, x: int, y: int) -> str:
        values = {"z": z, "x": x, "y": y, "ts": ts, "time": iso(ts), "date": iso(ts)[:10]}
        if "{bbox}" in self.url:
            values["bbox"] = ",".join(f"{v:.2f}" for v in bbox_3857(z, x, y))
        return self.url.format(**values)


# --- times ------------------------------------------------------------------------------

def iso(ts: float) -> str:
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(ts))


def every(step: int, count: int, lag: float = 0, ahead: int = 0) -> TimesFn:
    """Times on a regular step, for sources that publish on a clock: the newest `count`
    at least `lag` seconds old (a radar frame takes a few minutes to appear), and `ahead`
    more after now (forecast hours). every(300, 12, lag=300) is the last hour of 5-minute
    radar frames."""
    async def times(session: aiohttp.ClientSession | None, now: float) -> list[float]:
        last = int((now - lag) // step * step)
        return [last - i * step for i in range(count - 1, -1, -1)] + [last + i * step for i in range(1, ahead + 1)]
    return times


_DURATION = re.compile(r"P(?:(\d+)W)?(?:(\d+)D)?(?:T(?:(\d+)H)?(?:(\d+)M)?(?:(\d+(?:\.\d+)?)S)?)?$")


def parse_duration(text: str) -> float:
    """Seconds in an ISO 8601 duration such as PT5M, PT1H or P1D."""
    m = _DURATION.match(text.strip())
    if not m or not any(m.groups()):
        raise ValueError(f"not a duration: {text!r}")
    w, d, h, mi, s = (float(g) if g else 0.0 for g in m.groups())
    return (((w * 7 + d) * 24 + h) * 60 + mi) * 60 + s


def parse_instant(text: str) -> int:
    """Unix seconds of an ISO 8601 time; a time without a zone is UTC."""
    t = datetime.fromisoformat(text.strip().replace("Z", "+00:00"))
    if t.tzinfo is None:
        t = t.replace(tzinfo=timezone.utc)
    return int(t.timestamp())


def parse_time_dimension(text: str, limit: int = MAX_TIMES) -> list[int]:
    """Times in a WMS or WMTS time dimension, as GetCapabilities gives them: a list of
    instants, start/end/step intervals, or both, comma separated. The newest `limit`."""
    times: set[int] = set()
    for part in text.split(","):
        part = part.strip()
        if not part:
            continue
        bits = part.split("/")
        if len(bits) == 1:
            times.add(parse_instant(bits[0]))
            continue
        if len(bits) != 3:
            raise ValueError(f"not a time interval: {part!r}")
        start, end, step = parse_instant(bits[0]), parse_instant(bits[1]), parse_duration(bits[2])
        if step <= 0 or end < start:
            raise ValueError(f"not a time interval: {part!r}")
        n = int((end - start) // step)
        first = max(0, n + 1 - limit)  # only the newest; a dimension can span years
        times.update(int(start + i * step) for i in range(first, n + 1))
    return sorted(times)[-limit:]


def step_of(times: list[int]) -> float | None:
    """The usual gap between an overlay's times (the median), None with fewer than two."""
    gaps = sorted(b - a for a, b in zip(times, times[1:]) if b > a)
    return float(gaps[len(gaps) // 2]) if gaps else None


# --- tiles ------------------------------------------------------------------------------

HALF_WORLD = 20037508.342789244  # m, web mercator


def bbox_3857(z: int, x: int, y: int) -> tuple[float, float, float, float]:
    """A tile's box in web mercator metres: min x, min y, max x, max y."""
    size = 2 * HALF_WORLD / 2**z
    return (-HALF_WORLD + x * size, HALF_WORLD - (y + 1) * size, -HALF_WORLD + (x + 1) * size, HALF_WORLD - y * size)


def tile_bounds(z: int, x: int, y: int) -> tuple[float, float, float, float]:
    """A tile's south, west, north, east in degrees."""
    def lat(row: float) -> float:
        return math.degrees(math.atan(math.sinh(math.pi * (1 - 2 * row / 2**z))))
    return lat(y + 1), x / 2**z * 360 - 180, lat(y), (x + 1) / 2**z * 360 - 180


def overlaps(a: tuple[float, float, float, float], b: tuple[float, float, float, float]) -> bool:
    return a[0] < b[2] and b[0] < a[2] and a[1] < b[3] and b[1] < a[3]


# --- the registry -----------------------------------------------------------------------

class Overlays:
    def __init__(self, directory: Path, session: aiohttp.ClientSession | None, tile_session: Any = None):
        self.dir = directory
        self.session = session
        # The simulator hands in a session that draws its own test tiles.
        self.cache = TileCache(directory / "tiles", tile_session or session, max_bytes=MAX_BYTES)
        self.registry: dict[str, Overlay] = {}
        self._times: dict[str, tuple[float, list[int]]] = {}  # id -> (when listed, times)
        self._errors: dict[str, str] = {}  # time lists and points runs that failed last time
        self._logged: set[str] = set()  # overlays whose failure is in the log already
        self._runs: dict[str, dict[str, Any]] = {}  # points runs, parsed, kept briefly
        self._run_tried: dict[str, float] = {}
        self._drop: dict[str, asyncio.TimerHandle] = {}
        self._locks: dict[str, asyncio.Lock] = {}
        self._pruned = time.time()  # housekeeping prunes at start; this is for in between
        self._prune_task: asyncio.Task | None = None
        self._loads: dict[str, asyncio.Task] = {}  # time lists being fetched for the list
        self._renew: dict[str, asyncio.Task] = {}  # points runs being fetched behind an old one
        self._warm_q: dict[tuple[str, int, int, int], None] = {}  # tiles whose other frames to fetch (Overlay.warm)
        self._warm_task: asyncio.Task | None = None

    def register(self, overlay: Overlay) -> None:
        if overlay.kind == "tiles" and (not overlay.url or not overlay.times):
            raise ValueError(f"{overlay.id}: a tiles overlay needs url and times")
        if overlay.kind == "points" and not overlay.points and not overlay.run_of:
            raise ValueError(f"{overlay.id}: a points overlay needs points")
        if overlay.kind == "local" and not (overlay.tile and overlay.times):
            raise ValueError(f"{overlay.id}: a local overlay needs tile and times")
        if overlay.kind not in ("tiles", "points", "local") or "/" in overlay.id:
            raise ValueError(f"{overlay.id}: bad kind or id")
        self.registry[overlay.id] = overlay
        if overlay.kind in ("tiles", "local"):
            self.cache.max_ages[overlay.id] = overlay.max_age

    def _lock(self, key: str) -> asyncio.Lock:
        return self._locks.setdefault(key, asyncio.Lock())

    def _source(self, overlay: Overlay) -> Overlay:
        """The overlay whose run this one shows: itself, or the one it shares."""
        return self.registry.get(overlay.run_of, overlay) if overlay.run_of else overlay

    def error(self, overlay: Overlay) -> str | None:
        src = self._source(overlay)
        return self._errors.get(overlay.id) or self._errors.get(src.id) or self.cache.failing.get(overlay.id)

    def _note(self, overlay: Overlay) -> None:
        """Log a failure once, when it starts, and the recovery."""
        err = self.error(overlay)
        if err and overlay.id not in self._logged:
            self._logged.add(overlay.id)
            _LOGGER.warning("Could not read the %s overlay: %s", overlay.title, err)
        elif not err and overlay.id in self._logged:
            self._logged.discard(overlay.id)
            _LOGGER.info("The %s overlay works again", overlay.title)

    # --- times ---

    async def times(self, overlay: Overlay, now: float | None = None) -> list[int]:
        """The times the overlay has now; the last good list while its source is down."""
        now = now or time.time()
        if overlay.kind == "points":
            run = await self._run(self._source(overlay), now)
            return run["times"] if run else []
        cached = self._times.get(overlay.id)
        if cached and now - cached[0] < overlay.refresh:
            return cached[1]
        async with self._lock(overlay.id):
            cached = self._times.get(overlay.id)
            if cached and now - cached[0] < overlay.refresh:
                return cached[1]
            old = cached[1] if cached else []
            try:
                listed = await overlay.times(self.session, now)
                times = sorted({int(t) for t in listed})[-(overlay.max_times or MAX_TIMES):]
            except Exception as err:  # noqa: BLE001 - a broken source never stops the rest
                self._errors[overlay.id] = str(err) or type(err).__name__
                self._times[overlay.id] = (now - overlay.refresh + RETRY, old)
                self._note(overlay)
                return old
            self._errors.pop(overlay.id, None)
            self._times[overlay.id] = (now, times)
            self._note(overlay)
            return times

    def forget_times(self, overlay_id: str) -> None:
        """An overlay's day list is made again on the next ask (it found new days)."""
        self._times.pop(overlay_id, None)

    async def listing(self, with_times: set[str], now: float | None = None) -> list[dict[str, Any]]:
        """Every overlay in season for the panel, with the times of those in `with_times`
        (the ones switched on: the others' sources aren't asked)."""
        now = now or time.time()
        shown = [o for o in self.registry.values() if not o.hidden and (not o.season or o.season(now))]

        async def times(o: Overlay) -> tuple[list[int] | None, bool]:
            return await self._times_soon(o, now) if o.id in with_times else (None, False)

        got = await asyncio.gather(*(times(o) for o in shown))
        out = []
        for o, (times, loading) in zip(shown, got):
            check = None
            run = self._runs.get(self._source(o).id) if o.check and times is not None else None
            if run and run.get("binary"):
                run = await self._check_view(o, run, now)
            if run:
                try:
                    check = o.check(run, now)
                except Exception:  # noqa: BLE001 - a check never stops the listing
                    _LOGGER.debug("Check of the %s overlay failed", o.title, exc_info=True)
            info = None
            if o.info and times is not None:
                try:
                    info = o.info(now)
                except Exception:  # noqa: BLE001 - never stops the listing
                    _LOGGER.debug("Info of the %s overlay failed", o.title, exc_info=True)
            out.append({
                "id": o.id, "title": o.title, "kind": o.kind, "note": o.note, "color": o.color,
                "attribution": o.attribution, "opacity": o.opacity, "min_zoom": o.min_zoom,
                "max_zoom": o.max_zoom, "tile_size": o.tile_size, "bounds": o.bounds,
                "valid_for": o.valid_for or step_of(times or []) or 86400, "frame_ms": o.frame_ms,
                "refresh": o.refresh, "times": times, "error": self.error(o), "check": check,
                "group": o.group, "icon": o.icon, "static": o.static, "has_value": o.value is not None,
                "pickable": o.pickable, "info": info,
                "sea": o.sea, "loading": loading, "rev": o.tile_rev,
                "forecast_from": o.future_from() if o.future_from and times is not None else None,
                "history": self._history_info(o, now) if times is not None else None,
                "hold": o.hold, "surface": o.surface, "lines": o.lines,
                "run": self.run_stamp(o) if o.kind == "points" and times is not None else None,
            })
        return out

    def _history_info(self, o: Overlay, now: float) -> dict[str, Any] | None:
        if not o.history or not o.history_info:
            return None
        try:
            return o.history_info(now)
        except Exception:  # noqa: BLE001 - never stops the listing
            _LOGGER.debug("History info of the %s overlay failed", o.title, exc_info=True)
            return None

    async def history(self, overlay_id: str, days: list[int], step: str) -> dict[str, Any] | None:
        """Frames of a points overlay for any days (see Overlay.history)."""
        o = self.registry.get(overlay_id)
        if not o or not o.history or step not in HISTORY_STEPS or not days or len(days) > HISTORY_MAX:
            return None
        days = sorted(set(days))
        run = await asyncio.to_thread(o.history, days, step)
        run["times"] = [d * 86400 for d in days]
        run["step"] = step
        return run

    async def _times_soon(self, o: Overlay, now: float) -> tuple[list[int], bool]:
        """The overlay's times within LIST_WAIT, else the ones known so far (none the first
        time) and True: a slow source (a summer of algae reports) never holds up the list,
        and so the panel's switch; its fetch goes on and the panel asks again shortly."""
        task = self._loads.get(o.id)
        if task is None or task.done() or task.get_loop() is not asyncio.get_running_loop():
            task = asyncio.ensure_future(self.times(o, now))
            self._loads[o.id] = task
            task.add_done_callback(lambda t, i=o.id: self._loaded(i, t))
        wait = LIST_WAIT
        if o.kind == "points":
            src = self._source(o)
            run = self._runs.get(src.id)
            try:
                fetched = run["fetched"] if run else self._run_path(src).stat().st_mtime
            except OSError:
                fetched = None
            if fetched is not None and now - fetched < src.max_age + OLD_SHOWN:
                wait = LIST_WAIT_OLD
        try:
            return await asyncio.wait_for(asyncio.shield(task), wait), False
        except asyncio.TimeoutError:
            return await self._known_times(o), True

    def _loaded(self, overlay_id: str, task: asyncio.Task) -> None:
        if self._loads.get(overlay_id) is task:
            del self._loads[overlay_id]
        if not task.cancelled() and task.exception():  # times() keeps its own errors; this is a bug
            _LOGGER.warning("Times of the %s overlay failed", overlay_id, exc_info=task.exception())

    async def _known_times(self, o: Overlay) -> list[int]:
        """What the overlay had before the fetch now running (a stale run on the disk too)."""
        if o.kind != "points":
            cached = self._times.get(o.id)
            return cached[1] if cached else []
        src = self._source(o)
        run = self._runs.get(src.id) or await asyncio.to_thread(_read_run, self._run_path(src))
        if run and src.id not in self._runs:  # what the panel is shown meanwhile (see run_stamp)
            self._runs[src.id] = run
            self._keep(src.id)
        return list(run["times"]) if run else []

    async def _check_view(self, o: Overlay, run: dict[str, Any], now: float) -> dict[str, Any] | None:
        """A shared binary run as a check expects it: the overlay's fields, the hours
        around now (the stations' readings are from the last hour)."""
        src = self._source(o)
        names = o.fields or run["fields"]
        pick = [run["fields"].index(f) for f in names if f in run["fields"]]
        hours = [t for t in run["times"] if abs(t - now) <= 2 * 3600]
        values = {}
        for t in hours:
            rows = await asyncio.to_thread(_read_values, self._run_path(src), t, run)
            if rows is not None:
                values[str(t)] = [[r[i] for i in pick] for r in rows]
        if not values:
            return None
        return {"times": [int(t) for t in values], "fields": [run["fields"][i] for i in pick],
                "points": run["points"], "values": values}

    # --- tiles ---

    async def tile(self, overlay_id: str, ts: int, z: int, x: int, y: int) -> Path | None:
        """One tile of one frame, from the disk or fetched; None where there is none."""
        o = self.registry.get(overlay_id)
        if (not o or o.kind not in ("tiles", "local")
                or not (o.min_zoom <= z <= o.max_zoom and 0 <= x < 2**z and 0 <= y < 2**z)):
            return None
        if o.bounds and not overlaps(o.bounds, tile_bounds(z, x, y)):
            return None
        if ts not in await self.times(o):  # only times the source has: nothing else is fetched or kept
            return None
        if o.kind == "local":
            return await self._local_tile(o, ts, z, x, y)
        if o.future and o.future_from and (o.future_from() or ts) < ts:
            try:
                return await o.future(ts, z, x, y)
            except Exception as err:  # noqa: BLE001 - the forecast frames are an extra
                _LOGGER.debug("%s: no forecast tile: %s", o.id, err)
                return None
        path = await self.cache.get(f"{o.id}/{ts}", z, x, y, o.tile_url(ts, z, x, y))
        self._note(o)
        self._maybe_prune()
        if o.warm and path is not None:
            self._warm(o, z, x, y)
        return path

    def _warm(self, o: Overlay, z: int, x: int, y: int) -> None:
        """Have the tile's other frames fetched in the background (Overlay.warm)."""
        key = (o.id, z, x, y)
        if key in self._warm_q:
            return
        self._warm_q[key] = None
        while len(self._warm_q) > WARM_MAX:  # the oldest wishes go: the view has moved on
            self._warm_q.pop(next(iter(self._warm_q)))
        if self._warm_task is None or self._warm_task.done():
            self._warm_task = asyncio.create_task(self._warm_run())

    async def _warm_run(self) -> None:
        limit = asyncio.Semaphore(WARM_PARALLEL)  # most of the fetches stay free for what's on screen

        async def one(o: Overlay, ts: int, z: int, x: int, y: int) -> None:
            async with limit:
                await self.cache.get(f"{o.id}/{ts}", z, x, y, o.tile_url(ts, z, x, y))
        while self._warm_q:
            key = next(reversed(self._warm_q))  # the newest wish first: what is on screen now
            del self._warm_q[key]
            o = self.registry.get(key[0])
            if o is None or self.cache.failing.get(o.id):
                continue  # a service that fails isn't asked for more
            _, z, x, y = key
            base = o.future_from() if o.future_from else None
            times = [t for t in await self.times(o) if base is None or t <= base]  # forecast frames are made here
            todo = await asyncio.to_thread(
                lambda: [t for t in times if not diskfiles.answered(self.cache.path(f"{o.id}/{t}", z, x, y))])
            try:
                await asyncio.gather(*(one(o, t, z, x, y) for t in todo))
            except Exception as err:  # noqa: BLE001 - only a head start: the panel asks again
                _LOGGER.debug("%s: frames not fetched ahead: %s", o.id, err)

    async def _local_tile(self, o: Overlay, ts: int, z: int, x: int, y: int) -> Path | None:
        """A tile made here, kept on disk like a fetched one (and pruned with them)."""
        path = self.cache.dir / f"{o.id}{'-' + o.tile_rev if o.tile_rev else ''}/{ts}" / str(z) / str(x) / f"{y}.png"
        if diskfiles.filled(path):
            return path
        async with self._lock(f"{o.id}/{ts}/{z}/{x}/{y}"):
            if diskfiles.filled(path):
                return path
            try:
                body = await o.tile(ts, z, x, y)
            except Exception as err:  # noqa: BLE001 - a broken source never stops the rest
                self._errors[o.id] = str(err) or type(err).__name__
                self._note(o)
                return None
            self._errors.pop(o.id, None)
            self._note(o)
            final = True
            if isinstance(body, tuple):  # (picture, final): not final is drawn again next time
                body, final = body
            if not body:
                return None
            if not final:
                path = path.with_name(f"{y}.partial.png")
            await asyncio.to_thread(_write_bytes, path, body)
        self._locks.pop(f"{o.id}/{ts}/{z}/{x}/{y}", None)
        return path

    async def value(self, overlay_id: str, lat: float, lon: float, ts: int) -> dict[str, Any] | None:
        """What an overlay says at a place (a tap on the map), for those that can say."""
        o = self.registry.get(overlay_id)
        if not o or not o.value:
            return None
        return await o.value(lat, lon, ts)

    def _maybe_prune(self) -> None:
        # Radar frames should leave the disk within hours; housekeeping only runs every 6.
        now = time.time()
        if now - self._pruned >= PRUNE_EVERY and not (self._prune_task and not self._prune_task.done()):
            self._pruned = now
            self._prune_task = asyncio.create_task(asyncio.to_thread(self.prune))

    def prune(self) -> int:
        removed = self.cache.prune()
        if removed:
            _LOGGER.debug("Removed %s old overlay tiles", removed)
        return removed

    # --- points ---

    def _run_path(self, overlay: Overlay) -> Path:
        return self.dir / "points" / f"{overlay.id}.json"

    async def _run(self, overlay: Overlay, now: float, old_ok: bool = False) -> dict[str, Any] | None:
        """The overlay's latest run: from memory, the disk, or fetched when old. With old_ok an
        old run answers at once and the new one is fetched behind it: the weather layers show
        when the panel opens instead of after FMI's few seconds (an old run is what a failed
        fetch leaves anyway)."""
        run = self._runs.get(overlay.id)
        if run and now - run["fetched"] < overlay.max_age:
            self._keep(overlay.id)
            return run
        if old_ok:
            run = run or await asyncio.to_thread(_read_run, self._run_path(overlay))
            if run and now - run["fetched"] < overlay.max_age + OLD_SHOWN:
                self._runs[overlay.id] = run
                self._keep(overlay.id)
                if now - run["fetched"] >= overlay.max_age:
                    self._renew_soon(overlay, now)
                return run
        async with self._lock(overlay.id):
            path = self._run_path(overlay)
            run = self._runs.get(overlay.id) or await asyncio.to_thread(_read_run, path)
            old = not run or now - run["fetched"] >= overlay.max_age
            if old and now - self._run_tried.get(overlay.id, 0) >= RETRY:
                self._run_tried[overlay.id] = now
                try:
                    fresh = await overlay.points(self.session, now)
                    binary = bool(fresh.get("times")) and isinstance(fresh["values"].get(str(fresh["times"][0])), array)
                    fresh = _check_binary(fresh) if binary else _check_run(fresh)
                except Exception as err:  # noqa: BLE001 - a broken source never stops the rest
                    self._errors[overlay.id] = str(err) or type(err).__name__
                else:
                    self._errors.pop(overlay.id, None)
                    run = {**fresh, "fetched": now}
                    if binary:
                        run = await asyncio.to_thread(_write_binary, path, run)
                    else:
                        await asyncio.to_thread(_write_run, path, run)
                self._note(overlay)
            if run:
                self._runs[overlay.id] = run
                self._keep(overlay.id)
            return run

    def _renew_soon(self, overlay: Overlay, now: float) -> None:
        """Fetch the overlay's new run in the background, once at a time."""
        task = self._renew.get(overlay.id)
        if task and not task.done():
            return
        task = asyncio.ensure_future(self._run(overlay, now))
        self._renew[overlay.id] = task

        def done(t: asyncio.Task, oid: str = overlay.id) -> None:
            if self._renew.get(oid) is t:
                del self._renew[oid]
            if not t.cancelled() and t.exception():  # _run keeps a source's errors; this is a bug
                _LOGGER.warning("New run of the %s overlay failed", oid, exc_info=t.exception())
        task.add_done_callback(done)

    def run_stamp(self, overlay: Overlay) -> int | None:
        """When the run a points overlay shows now was fetched: the panel asks for its frames
        with it, so a new run is never answered from the browser's cache of the old one."""
        run = self._runs.get(self._source(overlay).id)
        return int(run["fetched"]) if run else None

    def _keep(self, overlay_id: str) -> None:
        """Keep a parsed run for RUN_KEPT seconds after it was last used, then let it go."""
        handle = self._drop.pop(overlay_id, None)
        if handle:
            handle.cancel()
        try:
            loop = asyncio.get_running_loop()
        except RuntimeError:
            return
        self._drop[overlay_id] = loop.call_later(RUN_KEPT, self._runs.pop, overlay_id, None)

    async def points(self, overlay_id: str, ts: int, now: float | None = None) -> dict[str, Any] | None:
        """One time of a points overlay: {"time", "fields", "points": [[lat, lon, *values]]}."""
        o = self.registry.get(overlay_id)
        if not o or o.kind != "points":
            return None
        src = self._source(o)
        now = now or time.time()
        run = await self._run(src, now, old_ok=True)
        values = await self._values(src, run, ts)
        if values is None and run and now - run["fetched"] >= src.max_age:
            # A time only the new run has (or one it just removed): wait for it.
            run = await self._run(src, now)
            values = await self._values(src, run, ts)
        if values is None:
            return None
        fields = run["fields"]
        if o.fields:
            pick = [fields.index(f) for f in o.fields if f in fields]
            fields = [fields[i] for i in pick]
            values = [[v[i] for i in pick] for v in values]
        pairs = zip(run["points"], values)
        if o.sparse:
            pairs = ((p, v) for p, v in pairs if any(x is not None for x in v))
        return {"time": ts, "fields": fields, "points": [[*p, *v] for p, v in pairs],
                **({"info": run["info"]} if run.get("info") else {})}

    async def _values(self, src: Overlay, run: dict[str, Any] | None, ts: int) -> list | None:
        if not run:
            return None
        if run.get("binary"):
            return await self._read_hour(_read_values, src, run, ts)
        return run["values"].get(str(ts))

    async def _read_hour(self, read: Callable, src: Overlay, run: dict[str, Any], ts: int) -> Any:
        """One time of a binary run from its file; None if the run hasn't got it."""
        if ts not in run["times"]:
            return None
        rows = await asyncio.to_thread(read, self._run_path(src), ts, run)
        if rows is None:
            run["fetched"] = 0  # its file has lost its contents (see diskfiles.py): fetched again
        return rows

    def run_now(self, overlay_id: str) -> dict[str, Any] | None:
        """A run already in memory, without fetching (for one overlay drawing on another's)."""
        return self._runs.get(overlay_id)

    async def run_for(self, overlay_id: str, now: float | None = None) -> dict[str, Any] | None:
        o = self.registry.get(overlay_id)
        return await self._run(self._source(o), now or time.time()) if o else None

    async def series(self, overlay_id: str, lat: float, lon: float, fields: list[str], start: float,
                     end: float) -> list[list[float | None]]:
        """[[time, value per field]] at the run's grid point nearest a place, between two times."""
        o = self.registry.get(overlay_id)
        if not o:
            return []
        run = await self._run(self._source(o), time.time())
        if not run or not run["points"]:
            return []
        k = math.cos(math.radians(lat))
        near = min(range(len(run["points"])),
                   key=lambda i: (run["points"][i][0] - lat) ** 2 + ((run["points"][i][1] - lon) * k) ** 2)
        pick = [run["fields"].index(f) for f in fields if f in run["fields"]]
        out = []
        for t in run["times"]:
            if not start <= t <= end:
                continue
            rows = await self.values_at(overlay_id, t)
            if rows:
                out.append([t, *(rows[near][i] for i in pick)])
        return out

    async def values_at(self, overlay_id: str, ts: int) -> list[list[float | None]] | None:
        """All of a run's values at one of its times (for overlays computed from another's)."""
        o = self.registry.get(overlay_id)
        if not o:
            return None
        src = self._source(o)
        run = await self._run(src, time.time())
        if not run or ts not in run["times"]:
            return None
        if run.get("binary"):
            return await self._read_hour(_read_values, src, run, ts)
        return run["values"].get(str(ts))

    async def raw_values(self, overlay_id: str, ts: int) -> array | list | None:
        """Like values_at, but a binary run's hour as its stored array('h') (points x fields,
        value x the field's scale, MISSING for none): 2 bytes a value instead of a Python
        float each, for an overlay that reads many hours of another's."""
        o = self.registry.get(overlay_id)
        if not o:
            return None
        src = self._source(o)
        run = await self._run(src, time.time())
        if not run or ts not in run["times"]:
            return None
        if run.get("binary"):
            return await self._read_hour(_read_array, src, run, ts)
        return run["values"].get(str(ts))


def _check_run(run: dict[str, Any]) -> dict[str, Any]:
    """A points run in the shape the panel expects, or ValueError."""
    times = sorted(int(t) for t in run["times"])
    fields = [str(f) for f in run["fields"]]
    points = [[round(float(lat), 4), round(float(lon), 4)] for lat, lon in run["points"]]
    values = {}
    for t in times:
        rows = run["values"][str(t)]
        if len(rows) != len(points) or any(len(r) != len(fields) for r in rows):
            raise ValueError(f"run values at {t} don't match its points and fields")
        values[str(t)] = [[None if v is None else round(float(v), 1) for v in r] for r in rows]
    return {"times": times, "fields": fields, "points": points, "values": values,
            **({"info": run["info"]} if run.get("info") else {})}


def _read_run(path: Path) -> dict[str, Any] | None:
    try:
        run = json.loads(path.read_text())
    except (OSError, ValueError):
        return None
    return run if isinstance(run, dict) and "fetched" in run else None


def _write_run(path: Path, run: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(run, separators=(",", ":")))
    os.replace(tmp, path)


# --- binary runs: one small file per time -------------------------------------------------

def _check_binary(run: dict[str, Any]) -> dict[str, Any]:
    """A run whose values are arrays('h') of points x fields, value x scale, MISSING for none."""
    times = sorted(int(t) for t in run["times"])
    fields = [str(f) for f in run["fields"]]
    points = [[round(float(lat), 4), round(float(lon), 4)] for lat, lon in run["points"]]
    scale = [float(s) for s in run.get("scale") or [10] * len(fields)]
    if len(scale) != len(fields):
        raise ValueError("a scale per field")
    n = len(points) * len(fields)
    for t in times:
        a = run["values"][str(t)]
        if not isinstance(a, array) or a.typecode != "h" or len(a) != n:
            raise ValueError(f"run values at {t} don't match its points and fields")
    return {"times": times, "fields": fields, "points": points, "scale": scale, "values": run["values"],
            **({"info": run["info"]} if run.get("info") else {})}


def _write_binary(path: Path, run: dict[str, Any]) -> dict[str, Any]:
    """The values as <id>/<time>.bin beside the run's description (which is what stays in
    memory); files of times no longer in the run are removed."""
    folder = path.with_suffix("")
    folder.mkdir(parents=True, exist_ok=True)
    for t in run["times"]:
        tmp = folder / f"{t}.tmp"
        tmp.write_bytes(run["values"][str(t)].tobytes())
        os.replace(tmp, folder / f"{t}.bin")
    keep = {f"{t}.bin" for t in run["times"]}
    for f in folder.iterdir():
        if f.name not in keep:
            f.unlink(missing_ok=True)
    meta = {k: v for k, v in run.items() if k != "values"}
    meta["binary"] = True
    _write_run(path, meta)
    return meta


def _read_array(path: Path, ts: int, run: dict[str, Any]) -> array | None:
    try:
        raw = (path.with_suffix("") / f"{ts}.bin").read_bytes()
    except OSError:
        return None
    a = array("h")
    a.frombytes(raw)
    return a if len(a) == len(run["points"]) * len(run["fields"]) else None


def _read_values(path: Path, ts: int, run: dict[str, Any]) -> list[list[float | None]] | None:
    try:
        raw = (path.with_suffix("") / f"{ts}.bin").read_bytes()
    except OSError:
        return None
    a = array("h")
    a.frombytes(raw)
    nf = len(run["fields"])
    scale = run.get("scale") or [10] * nf
    if len(a) != len(run["points"]) * nf:
        return None
    return [[None if a[i + j] == MISSING else round(a[i + j] / scale[j], 2) for j in range(nf)]
            for i in range(0, len(a), nf)]


def _write_bytes(path: Path, body: bytes) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    tmp.write_bytes(body)
    os.replace(tmp, path)


class RunBuilder:
    """Collects a binary run point by point: one array per time, all missing to begin with."""

    def __init__(self, times: list[int], fields: list[str], points: list[tuple[float, float]],
                 scale: list[float] | None = None):
        self.times, self.fields, self.points = list(times), list(fields), [list(p) for p in points]
        self.scale = scale or [10.0] * len(fields)
        self._index = {t: i for i, t in enumerate(self.times)}
        n = len(points) * len(fields)
        self.values = {t: array("h", [MISSING]) * n for t in self.times}
        self.filled = {t: 0 for t in self.times}

    def set(self, point: int, ts: int, field: int, value: float | None) -> None:
        a = self.values.get(ts)
        if a is None or value is None or value != value:  # NaN
            return
        a[point * len(self.fields) + field] = max(-32767, min(32767, round(value * self.scale[field])))
        if field == 0:
            self.filled[ts] += 1

    def run(self, min_share: float = 0.5, info: dict[str, Any] | None = None) -> dict[str, Any]:
        """Times with a first field for at least min_share of the points."""
        times = [t for t in self.times if self.filled[t] >= min_share * len(self.points)]
        if not times:
            raise ValueError("no values in the answer")
        return {"times": times, "fields": self.fields, "points": self.points, "scale": self.scale,
                "values": {str(t): self.values[t] for t in times}, **({"info": info} if info else {})}
