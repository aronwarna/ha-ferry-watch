"""A phone notification when the northern lights are likely to be seen where the phone is.

Every 15 minutes the Northern lights layer's latest nowcast (aurora.py: NOAA's chance of
aurora overhead, times the darkness, times the clear sky) is read at the phone's last known
place. When the chance of seeing them reaches the set level, one notification goes out,
and the same note shows in an open panel. At most one a night, unless the chance later
climbs well past the one already sent; none from the set hour (21:00) until morning.

Set in the panel (Settings, stored with the panel's preferences): fw-aurora-alert ("1"/"0",
on unless "0"), fw-aurora-level (percent, 50) and fw-aurora-until (hour, 21).
"""

from __future__ import annotations

import asyncio
import logging
import math
import time
from typing import TYPE_CHECKING, Any

import aiohttp

from . import aurora

if TYPE_CHECKING:
    from .__main__ import FerryWatch

_LOGGER = logging.getLogger(__name__)

EVERY = 900
FIRST_WAIT = 120  # s after start, so the layers have had their first fetch
LEVEL = 50  # % chance of seeing them, by default (ben: "at least a 50% chance")
UNTIL = 21  # no notification from this local hour until morning, by default
MORNING = 6  # ...when the quiet ends (it's light by then in the winter anyway: nothing to send)
AGAIN_BY = 20  # a second one the same night only when the chance has risen this much more
PHONE_MAX_AGE = 6 * 3600  # s: the phone's last place is good enough for a 100 km grid
LAST_KEY = "aurora_alert_last"


def settings(prefs: dict[str, Any]) -> tuple[bool, int, int]:
    """(on, level %, quiet from hour) from the panel's preferences."""
    on = prefs.get("fw-aurora-alert", "1") != "0"

    def number(key: str, default: int, lo: int, hi: int) -> int:
        try:
            return max(lo, min(hi, int(float(prefs.get(key, default)))))
        except (TypeError, ValueError):
            return default
    return on, number("fw-aurora-level", LEVEL, 50, 90), number("fw-aurora-until", UNTIL, 0, 24)


def night_of(now: float) -> str:
    """The evening a time belongs to (02:00 on the 9th is the night of the 8th)."""
    return time.strftime("%Y-%m-%d", time.localtime(now - 12 * 3600))


def quiet_hours(now: float, until: int) -> bool:
    """From the set hour until the morning: no notification. 24 means never quiet."""
    hour = time.localtime(now).tm_hour
    return until < 24 and (hour >= until or hour < MORNING)


def value_at(run: dict[str, Any], rows: list, lat: float, lon: float) -> dict[str, float | None] | None:
    """The nowcast's fields at the grid point nearest a place (within about 150 km)."""
    points = run.get("points") or []
    if not points or not rows:
        return None
    k = math.cos(math.radians(lat))
    i = min(range(len(points)), key=lambda j: (points[j][0] - lat) ** 2 + ((points[j][1] - lon) * k) ** 2)
    if (points[i][0] - lat) ** 2 + ((points[i][1] - lon) * k) ** 2 > 1.4 ** 2:
        return None
    return dict(zip(run["fields"], rows[i]))


def should_send(seen: float, level: int, last: dict[str, Any] | None, night: str) -> bool:
    if seen < level:
        return False
    if not last or last.get("night") != night:
        return True
    return seen >= (last.get("seen") or 0) + AGAIN_BY


def message(v: dict[str, float | None]) -> tuple[str, str]:
    seen = v.get("seen") or 0
    cloud = v.get("cloud")
    sky = ("clear sky" if cloud < 20 else f"{cloud:.0f}% cloud") if cloud is not None else "clouds unknown"
    text = f"{seen:.0f}% chance of seeing them where you are now ({sky}). Look north, away from lights."
    return "Northern lights", text


class AuroraWatch:
    def __init__(self, fw: FerryWatch):
        self.fw = fw
        self.last_check: dict[str, Any] = {}

    async def run(self) -> None:
        await asyncio.sleep(FIRST_WAIT)
        while True:
            try:
                await self.check()
            except asyncio.CancelledError:
                raise
            except Exception:  # noqa: BLE001 - never let this stop the app
                _LOGGER.exception("Northern lights check failed")
            await asyncio.sleep(EVERY)

    async def _phone(self) -> tuple[float, float] | None:
        ha, opts = self.fw.ha, self.fw.options
        fix_of = getattr(ha, "_phone_fix", None)
        try:
            # The last place the phone reported: not asked for a new one every 15 minutes.
            fix = await fix_of(opts.phone_entity) if fix_of else \
                await ha.phone_location(opts.phone_entity, opts.notify_service, PHONE_MAX_AGE)
        except (aiohttp.ClientError, asyncio.TimeoutError):
            return None
        return (fix[0], fix[1]) if fix and fix[2] <= PHONE_MAX_AGE else None

    async def check(self, now: float | None = None) -> str:
        """One look; what it found, for the log and the tests."""
        now = now or time.time()
        fw = self.fw
        on, level, until = settings(fw.store.kv_get("prefs", {}) or {})
        result = self._note(now, "off")
        if not on:
            return result["why"]
        if not fw.ha or not fw.overlays or aurora.ID not in fw.overlays.registry:
            return self._note(now, "no Home Assistant")["why"]
        if quiet_hours(now, until):
            return self._note(now, f"quiet after {until}:00")["why"]
        phone = await self._phone()
        if not phone:
            return self._note(now, "phone location unknown")["why"]
        run = await fw.overlays.run_for(aurora.ID, now)
        if not run or not run.get("times"):
            return self._note(now, "no aurora nowcast")["why"]
        t = run["times"][-1]
        v = value_at(run, await fw.overlays.values_at(aurora.ID, t), *phone)
        if not v or v.get("seen") is None:
            return self._note(now, "outside the nowcast")["why"]
        seen = float(v["seen"])
        night = night_of(now)
        last = fw.store.kv_get(LAST_KEY, None)
        if not should_send(seen, level, last, night):
            return self._note(now, f"{seen:.0f}% (alert from {level}%)", seen)["why"]
        title, text = message(v)
        data: dict[str, Any] = {"tag": "ferry_watch_aurora", "group": "ferry_watch", "channel": "Ferry Watch"}
        url = await fw.notifier.get_panel_url()
        if url:
            data["clickAction"] = url
            data["url"] = url
        await fw.notifier._deliver(title, text, data)
        fw.store.kv_set(LAST_KEY, {"night": night, "seen": round(seen), "ts": now})
        web = getattr(fw, "web", None)
        if web is not None:
            web.broadcast({"type": "aurora", "title": title, "text": text, "seen": round(seen)})
        _LOGGER.info("Northern lights notification sent: %s", text)
        return self._note(now, f"sent at {seen:.0f}%", seen)["why"]

    def _note(self, now: float, why: str, seen: float | None = None) -> dict[str, Any]:
        self.last_check = {"ts": now, "why": why, "seen": seen}
        return self.last_check
