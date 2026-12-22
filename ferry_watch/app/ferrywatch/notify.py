"""Phone notifications: inner-route passages and feed problems."""

from __future__ import annotations

import asyncio
import logging
import secrets
import time
from datetime import datetime, timezone
from typing import TYPE_CHECKING, Any

import aiohttp

from . import config
from .eta import estimate
from .geo import PORKKALA, centre, distance_m, point_in_polygon, sun_info
from .mapimage import http_tile_fetcher, render
from .passages import DIRECTION_LABELS
from .store import Store
from .weather import alert_parts

if TYPE_CHECKING:
    from .__main__ import FerryWatch

_LOGGER = logging.getLogger(__name__)

TRACK_MINUTES = 40  # track shown in the notification picture
PHONE_IN_PICTURE_M = 25_000
FEED_SILENCE = 30 * 60
FEED_WARN_FROM, FEED_WARN_UNTIL = 6, 21  # local hours
MAX_PASSAGE_AGE = 10 * 60  # don't alert about passages detected from old data
# Seconds before a failed alert is tried again, the last one over and over while the passage
# is fresh: a Home Assistant restart on a small machine takes a few minutes.
SEND_RETRIES = (15, 30)
UNSURE_TRIES = 3  # tries that may have reached the phone after all (no answer in time)
IMAGE_KEEP_DAYS = 14
LAST_INNER_ENTITY = "sensor.ferry_watch_last_inner_passage"
WEATHER_WAIT = 3  # seconds an alert may wait for fresh sea conditions
WEATHER_MAX_AGE = 900
WIND_MATCH = 40 * 60  # a wind or visibility observation this close to a passage is stored with it
WATER_MATCH = 3 * 3600  # sea temperature is an hourly mean and changes slowly


def feed_warning_hours(now: float | None = None) -> bool:
    """Feed warnings only go out by day; inner passages happen around 08-10 and 17-19."""
    return FEED_WARN_FROM <= time.localtime(now).tm_hour < FEED_WARN_UNTIL


def clock(ts: float) -> str:
    return time.strftime("%H:%M", time.localtime(ts))


def sun_place(store: Store) -> tuple[float, float]:
    """Where sun times are worked out for: the middle of my area, else Porkkala."""
    zones = [z for z in store.zones() if z["role"] == "phone"]
    return centre(zones[0]["points"]) if zones else PORKKALA


def conditions_line(conditions: dict[str, Any] | None, sun: dict[str, Any] | None, now: float) -> str | None:
    """'Wind SW 9 m/s, visibility 20 km, sunset 18:12.' from what is fresh."""
    parts = alert_parts(conditions, now) if conditions else []
    if sun and sun.get("rise") and now < sun["rise"]:
        parts.append(f"sunrise {clock(sun['rise'])}")
    elif sun and sun.get("set"):
        parts.append(f"sunset {clock(sun['set'])}")
    if not parts:
        return None
    text = ", ".join(parts)
    return text[0].upper() + text[1:] + "."


async def ha_answers(ha) -> bool:
    """Whether Home Assistant is there to send through and to ask where the phone is."""
    if not ha:
        return False
    check = getattr(ha, "reachable", None)
    return await check() if check else True


async def ha_starting(ha) -> bool:
    """Whether Home Assistant is still starting, so what it doesn't know yet may come."""
    check = getattr(ha, "starting", None)
    return await check() if check else False


def may_have_arrived(err: Exception) -> bool:
    """Whether a failed send can have reached Home Assistant all the same: no answer in time
    or a connection lost half way. A refused connection or an error answer can't."""
    if isinstance(err, aiohttp.ClientResponseError):
        return err.status in (502, 504)
    return not isinstance(err, aiohttp.ClientConnectorError)


class Notifier:
    def __init__(self, fw: FerryWatch):
        self.fw = fw
        self.panel_url: str | None = None
        self.feed_warned = False
        self._tasks: set[asyncio.Task] = set()

    # --- passages ---------------------------------------------------------

    def on_passage(self, passage: dict[str, Any]) -> None:
        # An open panel shows it at once (the ship's chip and a short note on the map).
        web = getattr(self.fw, "web", None)
        if web is not None:
            web.broadcast({"type": "passage", "passage": {k: passage.get(k) for k in (
                "mmsi", "ts", "route", "direction", "porkkala_ts")}})
        self._start(passage)

    def _start(self, passage: dict[str, Any]) -> None:
        task = asyncio.create_task(self.handle(passage))
        self._tasks.add(task)
        task.add_done_callback(self._tasks.discard)

    def resume(self) -> None:
        """Carry on with alerts that were on their way when the app last stopped."""
        for passage in self.fw.store.passages_unhandled(int(time.time()) - MAX_PASSAGE_AGE):
            self._start(passage)

    async def handle(self, passage: dict[str, Any]) -> None:
        notified, note = await self._alert(passage)
        self.fw.store.set_passage_result(passage["id"], notified, note)
        await self.publish_to_ha(passage, notified, note)
        await self._store_conditions(passage)

    async def _conditions(self, wait: float = WEATHER_WAIT) -> dict[str, Any] | None:
        """Sea conditions for an alert: refreshed if older than WEATHER_MAX_AGE, but never
        waiting more than `wait` seconds for FMI (the last values are used then)."""
        weather = getattr(self.fw, "weather", None)
        if not weather:
            return None
        try:
            return await weather.latest(WEATHER_MAX_AGE, wait=wait)
        except Exception:  # noqa: BLE001 - conditions are a nicety; the alert must go out
            _LOGGER.exception("Could not read sea conditions")
            return weather.conditions()

    async def _store_conditions(self, passage: dict[str, Any]) -> None:
        """Keep the weather with the passage, for every passage whether or not a panel is
        open: wind at Mäkiluoto, sea temperature, visibility (observations close in time
        only) and, in winter, the day's ice on the inner route."""
        if not passage.get("id") or time.time() - passage["ts"] > WIND_MATCH:
            return
        cond = await self._conditions(wait=10) or {}
        near = lambda key, limit: (v := cond.get(key)) and abs(v["ts"] - passage["ts"]) <= limit and v  # noqa: E731
        values: dict[str, Any] = {}
        if wind := near("wind", WIND_MATCH):
            values.update(wind_ms=wind["ms"], gust_ms=wind["gust"], wind_dir=wind["dir"])
        if water := near("water", WATER_MATCH):
            values["water_c"] = water["c"]
        if vis := near("visibility", WIND_MATCH):
            values["vis_km"] = vis["km"]
        ice = getattr(self.fw, "ice", None)
        if ice:
            try:
                day = await ice.current(passage["ts"])
            except Exception:  # noqa: BLE001 - the weather is still worth keeping
                _LOGGER.exception("Could not read the ice")
                day = None
            if day:
                values.update(ice=day["state"], ice_cm=day["thick_cm"], ice_conc=day["conc"])
        self.fw.store.set_passage_conditions(passage["id"], **values)

    async def _alert(self, passage: dict[str, Any]) -> tuple[bool, str]:
        """Send the phone alert if this passage calls for one; returns (sent, note). While
        Home Assistant is away (a restart, an update) or can't take it, it is tried again for
        as long as the passage is fresh: this alert is the one that matters. A try that may
        have got through is repeated only twice, so that a Home Assistant slow to answer
        doesn't make the phone buzz over and over."""
        tries = unsure = 0
        while True:
            sent, note, again = await self._alert_try(passage)
            tries += 1
            unsure += again == "unsure"
            wait = SEND_RETRIES[min(tries, len(SEND_RETRIES)) - 1]
            if (sent or not again or unsure >= UNSURE_TRIES
                    or time.time() - passage["ts"] + wait > MAX_PASSAGE_AGE):
                if tries > 1:
                    note = f"{note} (on try {tries})" if sent else f"{note} (tried {tries} times)"
                    _LOGGER.warning("Alert for passage %s: %s", passage.get("id"), note)
                return sent, note
            if tries == 1:
                _LOGGER.warning("Alert for passage %s not sent yet (%s), trying again", passage.get("id"), note)
            await asyncio.sleep(wait)

    async def _alert_try(self, passage: dict[str, Any]) -> tuple[bool, str, str | None]:
        """One try: (sent, note, whether to try again: None, "yes", or "unsure" when this one
        may have reached the phone after all)."""
        store = self.fw.store
        sending = False
        try:
            if passage["route"] != "inner":
                return False, "outer route", None
            if not store.alerts_on(passage["mmsi"]):
                return False, "alerts off for this ship", None
            ha = self.fw.ha
            if not ha and not config.NTFY_URL:
                return False, "Home Assistant not connected", None
            if time.time() - passage["ts"] > MAX_PASSAGE_AGE:
                return False, "detected late (old data)", None
            weather = getattr(self.fw, "weather", None)
            if weather:  # fetch the sea conditions while the phone is asked where it is
                weather.start_refresh(WEATHER_MAX_AGE)
            opts = self.fw.options
            phone_zones = [z for z in store.zones() if z["role"] == "phone"]
            if not await ha_answers(ha):
                # Home Assistant is down or not set up: the alert goes out the other way,
                # without the area check (nothing else knows where the phone is).
                if not config.NTFY_URL:
                    return False, "Home Assistant not answering", "yes"
                sending = True
                await self.send_passage(passage, None, conditions=await self._conditions(), ntfy=True)
                return True, "sent through ntfy (Home Assistant not answering, area not checked)", None
            phone = await ha.phone_location(opts.phone_entity, opts.notify_service,
                                            opts.phone_max_age_minutes * 60)
            if opts.require_phone_area and phone_zones:
                if not phone:
                    if await ha_starting(ha):
                        return False, "Home Assistant still starting", "yes"
                    return False, "phone location unknown", None
                if not any(point_in_polygon(phone[0], phone[1], z["points"]) for z in phone_zones):
                    return False, "phone outside your area", None
            sending = True
            await self.send_passage(passage, phone[:2] if phone else None, conditions=await self._conditions())
            return True, "sent", None
        except (aiohttp.ClientError, asyncio.TimeoutError) as err:
            return (False, f"sending failed: {str(err) or type(err).__name__}",
                    "unsure" if sending and may_have_arrived(err) else "yes")
        except Exception:  # noqa: BLE001 - never let a notification bug stop tracking
            _LOGGER.exception("Notification for passage %s failed", passage.get("id"))
            return False, "error, see log", None

    async def publish_to_ha(self, passage: dict[str, Any], notified: bool, note: str) -> None:
        """Fire a ferry_watch_passage event, and keep the last-inner-passage sensor current,
        for anyone who wants their own automations."""
        if not self.fw.ha:
            return
        ship = self.fw.store.ship(passage["mmsi"])
        data = {
            "ship": ship["name"] if ship else f"MMSI {passage['mmsi']}",
            "mmsi": passage["mmsi"],
            "route": passage["route"],
            "direction": DIRECTION_LABELS.get(passage["direction"], passage["direction"]),
            "time": datetime.fromtimestamp(passage["ts"], timezone.utc).isoformat(),
            "speed_kn": passage.get("sog"),
            "latitude": passage.get("lat"),
            "longitude": passage.get("lon"),
            "alert_sent": notified,
            "alert_note": note,
        }
        try:
            await self.fw.ha.fire_event("ferry_watch_passage", data)
            if passage["route"] == "inner":
                await self.publish_last_inner(data)
        except (aiohttp.ClientError, asyncio.TimeoutError) as err:
            _LOGGER.warning("Could not send the passage to Home Assistant: %s", err)

    async def publish_last_inner(self, data: dict[str, Any] | None = None) -> None:
        """sensor.ferry_watch_last_inner_passage; with no data, restore it from the database
        (states set through the API don't survive a Home Assistant restart)."""
        if data is None:
            rows = self.fw.store.passages(limit=1, route="inner")
            if not rows:
                return
            row = rows[0]
            ship = self.fw.store.ship(row["mmsi"])
            data = {
                "ship": ship["name"] if ship else f"MMSI {row['mmsi']}",
                "mmsi": row["mmsi"],
                "direction": DIRECTION_LABELS.get(row["direction"], row["direction"]),
                "time": datetime.fromtimestamp(row["ts"], timezone.utc).isoformat(),
                "speed_kn": row["sog"],
                "alert_sent": bool(row["notified"]),
            }
        attrs = {
            "friendly_name": "Ferry Watch last inner passage",
            "device_class": "timestamp",
            "icon": "mdi:ferry",
            **{k: data[k] for k in ("ship", "mmsi", "direction", "speed_kn", "alert_sent") if k in data},
        }
        await self.fw.ha.set_state(LAST_INNER_ENTITY, data["time"], attrs)

    def build_message(self, passage: dict[str, Any], phone: tuple[float, float] | None,
                      now: float | None = None, conditions: dict[str, Any] | None = None) -> tuple[str, str]:
        now = now or time.time()
        ship = self.fw.store.ship(passage["mmsi"])
        name = ship["name"] if ship else f"MMSI {passage['mmsi']}"
        title = f"{name}: {passage['route']} route"
        label = DIRECTION_LABELS[passage["direction"]]
        parts = [label[0].upper() + label[1:]]
        if passage.get("sog"):
            parts[0] += f", {passage['sog']:.0f} kn"
        message = parts[0] + "."
        if phone:
            eta = estimate(self.fw.store, passage, (passage["lat"], passage["lon"]), passage.get("sog"), phone)
            if eta:
                # From the passage, not from now: an alert held up on the way comes later.
                at = passage["ts"] + eta["seconds"]
                minutes = max(1, round((at - now) / 60))
                message += (f" Passes nearest you in about {minutes} min ({clock(at)})." if at > now
                            else f" Passed nearest you at about {clock(at)}.")
        line = conditions_line(conditions, sun_info(*sun_place(self.fw.store), now), now)
        if line:
            message += f"\n{line}"
        return title, message

    async def send_passage(self, passage: dict[str, Any], phone: tuple[float, float] | None,
                           test: bool = False, conditions: dict[str, Any] | None = None,
                           ntfy: bool = False) -> None:
        title, message = self.build_message(passage, phone, conditions=conditions)
        if test:
            title = f"Test: {title}"
        data: dict[str, Any] = {
            "tag": f"ferry_watch_{passage['mmsi']}",
            "group": "ferry_watch",
            "channel": "Ferry Watch",
            "priority": "high",
            "ttl": 0,
        }
        url = await self.get_panel_url()
        if url:
            data["clickAction"] = url  # Android
            data["url"] = url  # iOS
        photo = self.fw.photos.remote_url(passage["mmsi"]) if self.fw.photos else None
        if photo:
            data["icon_url"] = photo
        image = await self.picture(passage, phone)
        if image:
            data["image"] = image
        await self._deliver(title, message, data, ntfy=ntfy)
        self.fw.store.kv_set("last_notification", {
            "passage_id": passage.get("id"), "mmsi": passage["mmsi"], "ts": time.time(),
        })
        _LOGGER.info("Notification sent: %s. %s", title, message)

    async def _deliver(self, title: str, message: str, data: dict[str, Any], ntfy: bool = False) -> None:
        """Through Home Assistant's notify service; through ntfy instead when asked to, when
        there is no Home Assistant, or when Home Assistant fails and ntfy is set up."""
        ha = self.fw.ha
        if ha and not ntfy:
            try:
                await ha.call_service(self.fw.options.notify_service,
                                      {"title": title, "message": message, "data": data})
                return
            except (aiohttp.ClientError, asyncio.TimeoutError) as err:
                if not config.NTFY_URL:
                    raise
                _LOGGER.warning("Home Assistant didn't take the notification (%s); sending through ntfy", err)
        if not config.NTFY_URL:
            raise RuntimeError("No way to send notifications is set up")
        base, _, topic = config.NTFY_URL.rpartition("/")
        body: dict[str, Any] = {"topic": topic, "title": title, "message": message, "tags": ["ferry"]}
        if data.get("priority") == "high":
            body["priority"] = 4
        click = data.get("clickAction")
        if click and click.startswith("http"):
            body["click"] = click
        if str(data.get("image", "")).startswith("http"):
            body["attach"] = data["image"]
        async with self.fw.session.post(base, json=body, timeout=aiohttp.ClientTimeout(total=15)) as resp:
            resp.raise_for_status()

    async def picture(self, passage: dict[str, Any], phone: tuple[float, float] | None) -> str | None:
        """Render the map picture into HA's media folder; returns its /media/local URL.
        Standalone, it is kept in the app's own folder and served by the app, under a name
        that can't be guessed (the phone loads it without logging in); with no public
        address set there is nowhere to load it from, so no picture is drawn."""
        if config.STANDALONE and not config.PUBLIC_URL:
            return None
        try:
            config.MEDIA_DIR.mkdir(parents=True, exist_ok=True)
        except OSError:
            return None
        mmsi = passage["mmsi"]
        state = self.fw.tracker.ships.get(mmsi)
        last = state.last if state else None
        ship = (last.lat, last.lon, last.heading if last.heading is not None else last.cog) if last \
            else (passage["lat"], passage["lon"], None)
        points = [(p[0], p[1]) for p in self.fw.store.track(mmsi, int(time.time()) - TRACK_MINUTES * 60)]
        extra = [phone] if phone and distance_m(*phone, *ship[:2]) <= PHONE_IN_PICTURE_M else None
        color = (self.fw.store.ship(mmsi) or {}).get("color", "#2563eb")
        try:
            png = await render(points, ship, color, http_tile_fetcher(self.fw.session), extra=extra)
        except Exception:  # noqa: BLE001 - a missing picture must not block the notification
            _LOGGER.exception("Could not draw the notification picture")
            return None
        name = f"passage-{passage.get('id') or int(time.time())}.png"
        if config.STANDALONE:
            name = f"{name[:-4]}-{secrets.token_urlsafe(9)}.png"
        (config.MEDIA_DIR / name).write_bytes(png)
        if config.STANDALONE:
            return f"{config.PUBLIC_URL}/api/notify/picture/{name}"
        return f"/media/local/ferry_watch/{name}"

    def cleanup_pictures(self) -> None:
        cutoff = time.time() - IMAGE_KEEP_DAYS * 86400
        try:
            for path in config.MEDIA_DIR.glob("passage-*.png"):
                if path.stat().st_mtime < cutoff:
                    path.unlink(missing_ok=True)
        except OSError:
            pass

    async def get_panel_url(self) -> str | None:
        """Frontend URL of this app's panel, so tapping a notification opens it."""
        if config.STANDALONE:
            return config.PUBLIC_URL or None
        if self.panel_url or not config.SUPERVISOR_TOKEN:
            return self.panel_url
        try:
            async with self.fw.session.get(
                f"{config.SUPERVISOR_API}/addons/self/info",
                headers={"Authorization": f"Bearer {config.SUPERVISOR_TOKEN}"},
                timeout=aiohttp.ClientTimeout(total=10),
            ) as resp:
                resp.raise_for_status()
                info = (await resp.json())["data"]
            # HA registers an app's sidebar panel at /<slug> (needs "Show in sidebar" on).
            self.panel_url = f"/{info['slug']}"
        except (aiohttp.ClientError, asyncio.TimeoutError, KeyError) as err:
            _LOGGER.warning("Could not look up the panel URL: %s", err)
        return self.panel_url

    async def send_test(self) -> str:
        """Send a sample passage notification for the ship that moved most recently."""
        ha = self.fw.ha
        if not ha and not config.NTFY_URL:
            raise RuntimeError("Not connected to Home Assistant, and no ntfy address is set")
        states = [s for s in self.fw.tracker.ships.values() if s.last]
        if not states:
            raise RuntimeError("No ship positions yet")
        state = max(states, key=lambda s: ((s.last.sog or 0) > 1, s.last.ts))
        p = state.last
        passage = {
            "id": None, "mmsi": state.mmsi, "ts": p.ts, "route": "inner",
            "direction": "east" if p.cog is not None and 0 < p.cog < 180 else "west",
            "lat": p.lat, "lon": p.lon, "sog": p.sog,
        }
        opts = self.fw.options
        if not await ha_answers(ha):
            if not config.NTFY_URL:
                raise RuntimeError("Home Assistant is not answering")
            await self.send_passage(passage, None, test=True, conditions=await self._conditions(), ntfy=True)
            return ("Sent through ntfy, because Home Assistant is not answering. Real alerts go the same way "
                    "until it is back, without checking where your phone is.")
        phone = await ha.phone_location(opts.phone_entity, opts.notify_service,
                                        opts.phone_max_age_minutes * 60)
        await self.send_passage(passage, phone[:2] if phone else None, test=True, conditions=await self._conditions())
        phone_zones = [z for z in self.fw.store.zones() if z["role"] == "phone"]
        if not phone:
            return "Sent. Your phone's location is unknown, so real alerts would be skipped."
        if phone_zones and not any(point_in_polygon(phone[0], phone[1], z["points"]) for z in phone_zones):
            return "Sent. Your phone is outside your area right now, so a real alert would be skipped."
        return "Sent. Your phone is in your area, so a real alert would go out."

    # --- feed watchdog ------------------------------------------------------

    async def watch_feed(self) -> None:
        started = time.time()
        while True:
            await asyncio.sleep(60)
            feed = self.fw.feed
            if not feed or not (self.fw.ha or config.NTFY_URL) or not self.fw.options.notify_feed_problems:
                continue
            last = feed.last_message_ts or started
            silent = time.time() - last > FEED_SILENCE
            try:
                if silent and not self.feed_warned and feed_warning_hours():
                    await self._feed_message(
                        "Ferry Watch: no ship data",
                        f"No ship positions since {clock(last)}. Passages can't be detected until it's back.")
                    self.feed_warned = True
                elif not silent and self.feed_warned:
                    await self._feed_message("Ferry Watch: ship data is back", "Live positions are arriving again.")
                    self.feed_warned = False
            except (aiohttp.ClientError, asyncio.TimeoutError, RuntimeError) as err:
                _LOGGER.warning("Could not send feed notification: %s", err)

    async def _feed_message(self, title: str, message: str) -> None:
        data = {"tag": "ferry_watch_feed", "group": "ferry_watch", "channel": "Ferry Watch"}
        url = await self.get_panel_url()
        if url:
            data["clickAction"] = url
        await self._deliver(title, message, data)
