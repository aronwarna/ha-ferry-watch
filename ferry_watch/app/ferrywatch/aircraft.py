"""Rescue and Border Guard aircraft from adsb.fi's open ADS-B data.

Fetched only while the Aircraft switch is on: every 10 s while a panel is open, and
every 30 s otherwise, for the flight history (airhistory.py), which stores thinned
positions on disk. In memory each aircraft keeps its latest position and a short trail.

adsb.fi asks for personal, non-commercial use, at most one request a second,
and a credit with a link, which the panel shows.
"""

from __future__ import annotations

import asyncio
import logging
import time
from typing import Any, Callable

import aiohttp

from .config import USER_AGENT

_LOGGER = logging.getLogger(__name__)

# All of the Finnish coast, from the Gulf of Finland to Tornio, and Åland: 250 nautical miles
# (adsb.fi's widest) around the middle of the Gulf of Bothnia's coast.
API_URL = "https://opendata.adsb.fi/api/v2/lat/62.0/lon/24.0/dist/250"
POLL_SECONDS = 10
BACKGROUND_SECONDS = 30  # with no panel open, only for the history
TRAIL_POINTS = 60  # about 10 minutes
FORGET_SECONDS = 120
HELICOPTER_TYPES = {"EC35", "EC45", "H145", "EC30", "EC55", "A109", "A119", "A139", "A169", "AS32",
                    "AS50", "AS55", "AS65", "EC25", "EC75", "H160", "H215", "NH90", "S76", "S92", "B06",
                    "B407", "B429", "R44", "R66", "MD52", "MI8", "EXPL"}
# Readable names for the ICAO type codes these aircraft use, for when adsb.fi's own
# description is missing.
TYPE_NAMES = {
    "EC35": "Airbus H135", "EC45": "Airbus H145", "H145": "Airbus H145", "EC30": "Airbus H130",
    "EC55": "Airbus H155", "H160": "Airbus H160", "AS32": "Airbus Super Puma", "H215": "Airbus H215 Super Puma",
    "AS50": "Airbus AS350 Écureuil", "AS55": "Airbus AS355 Écureuil 2", "AS65": "Airbus Dauphin",
    "EC25": "Airbus H225", "EC75": "Airbus H175", "A109": "Leonardo AW109", "A119": "Leonardo AW119 Koala",
    "A139": "Leonardo AW139", "A169": "Leonardo AW169", "NH90": "NH90", "S76": "Sikorsky S-76",
    "S92": "Sikorsky S-92", "B06": "Bell 206 JetRanger", "B407": "Bell 407", "B429": "Bell 429",
    "R44": "Robinson R44", "R66": "Robinson R66", "MD52": "MD 520N", "EXPL": "MD 902 Explorer",
    "MI8": "Mil Mi-8", "D228": "Dornier 228", "D328": "Dornier 328", "C295": "Airbus C295",
    "LJ35": "Learjet 35", "B350": "Beechcraft King Air 350", "PC12": "Pilatus PC-12",
}
ROLES = {"FinnHEMS": "Medical helicopter", "Border Guard": "Border Guard", "Police": "Police"}

# Border Guard registrations: helicopters OH-HV.., Dornier patrol planes OH-MV...
OPERATORS = (("OH-HV", "Border Guard"), ("OH-MV", "Border Guard"), ("OH-HP", "Police"))


def operator(reg: str, flight: str) -> str | None:
    for prefix, name in OPERATORS:
        if reg.startswith(prefix):
            return name
    if "HEMS" in flight.upper():
        return "FinnHEMS"
    return None


def _title(text: Any) -> str | None:
    """adsb.fi's descriptions are upper case ('AIRBUS HELICOPTERS H-145'); make them readable."""
    if not text:
        return None
    text = str(text).strip()
    if text != text.upper():
        return text  # already mixed case
    words = []
    for word in text.split():
        keep = any(c.isdigit() for c in word) or word in ("AB", "MD", "NH")
        words.append(word if keep else word.capitalize())
    return " ".join(words)


def interesting(ac: dict[str, Any]) -> bool:
    """Finnish helicopters (medical, Border Guard, police) and Border Guard planes."""
    reg = str(ac.get("r") or "").upper()
    if not reg.startswith("OH-"):
        return False
    return (ac.get("category") == "A7" or str(ac.get("t") or "").upper() in HELICOPTER_TYPES
            or operator(reg, str(ac.get("flight") or "")) is not None)


class AircraftWatcher:
    def __init__(self, session: aiohttp.ClientSession, enabled: Callable[[], bool],
                 publish: Callable[[list[dict[str, Any]]], None], history: Any = None,
                 watching: Callable[[], bool] | None = None):
        self.session = session
        self.enabled = enabled  # the switch
        self.watching = watching or enabled  # the switch on and a panel open
        self.publish = publish
        self.history = history
        self.aircraft: dict[str, dict[str, Any]] = {}
        self.error: str | None = None
        self._wake: asyncio.Event | None = None

    def wake(self) -> None:
        """A panel opened: poll now rather than at the end of a 30 s background wait."""
        if self._wake:
            self._wake.set()

    async def run(self) -> None:
        self._wake = asyncio.Event()
        while True:
            if self.enabled():
                await self.poll()
            elif self.aircraft:
                self.aircraft.clear()
            try:
                await asyncio.wait_for(self._wake.wait(), POLL_SECONDS if self.watching() else BACKGROUND_SECONDS)
            except asyncio.TimeoutError:
                pass
            self._wake.clear()

    async def poll(self) -> None:
        try:
            async with self.session.get(API_URL, headers={"User-Agent": USER_AGENT},
                                        timeout=aiohttp.ClientTimeout(total=8)) as resp:
                resp.raise_for_status()
                data = await resp.json(content_type=None)
            if not isinstance(data, dict):
                raise ValueError("an answer that isn't the usual list of aircraft")
            self.update(data.get("ac") or data.get("aircraft") or [], time.time())
        except Exception as err:  # noqa: BLE001 - an odd answer is tried again like a missing one
            if self.error is None:
                _LOGGER.warning("Could not read aircraft from adsb.fi: %s", str(err) or type(err).__name__)
            self.error = str(err) or type(err).__name__
            return
        self.error = None
        if self.watching():
            self.publish(self.snapshot())

    def update(self, rows: list[dict[str, Any]], now: float) -> None:
        for ac in rows:
            try:
                self._see(ac, now)
            except (AttributeError, KeyError, TypeError, ValueError) as err:
                _LOGGER.debug("Skipped an odd aircraft row: %r", err)
        for hexid in [h for h, e in self.aircraft.items() if now - e["ts"] > FORGET_SECONDS]:
            del self.aircraft[hexid]
        if self.history:
            self.history.tick(now)

    def _see(self, ac: dict[str, Any], now: float) -> None:
        """One aircraft's row: where it is now, and its trail and history if it moved."""
        if not interesting(ac) or ac.get("lat") is None or ac.get("lon") is None:
            return
        hexid = str(ac.get("hex") or ac["r"]).lower()
        reg = str(ac["r"]).upper()
        flight = str(ac.get("flight") or "").strip()
        alt = ac.get("alt_baro")
        seen = now - float(ac.get("seen_pos") or 0)
        entry = self.aircraft.get(hexid) or {"hex": hexid, "trail": []}
        type_code = str(ac.get("t") or "").upper()
        entry.update({
            "reg": reg,
            "callsign": flight or None,
            "type": ac.get("t"),
            "type_name": _title(ac.get("desc")) or TYPE_NAMES.get(type_code),
            "owner": _title(ac.get("ownOp")),
            "year": ac.get("year"),
            "operator": operator(reg, flight),
            "helicopter": ac.get("category") == "A7" or str(ac.get("t") or "").upper() in HELICOPTER_TYPES,
            "lat": ac["lat"], "lon": ac["lon"],
            "alt_ft": 0 if alt == "ground" else alt,
            "gs_kn": ac.get("gs"),
            "climb_fpm": ac.get("baro_rate"),
            "squawk": ac.get("squawk"),
            "emergency": ac.get("emergency") if ac.get("emergency") not in (None, "none") else None,
            "track": ac.get("track"),
            "ts": seen,
        })
        self.aircraft[hexid] = entry
        trail = entry["trail"]
        if not trail or trail[-1][:2] != [ac["lat"], ac["lon"]]:
            trail.append([ac["lat"], ac["lon"]])
            del trail[:-TRAIL_POINTS]
            if self.history:
                try:
                    entry["flight_id"] = self.history.record(entry, seen)
                except Exception:  # noqa: BLE001 - the live map must keep working
                    _LOGGER.exception("Could not store an aircraft position")

    def snapshot(self) -> list[dict[str, Any]]:
        return list(self.aircraft.values())
