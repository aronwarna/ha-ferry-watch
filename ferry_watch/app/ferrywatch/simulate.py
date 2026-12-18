"""Offline simulator for development (FW_SIMULATE=1).

Feeds made-up but plausible ferry movements through the normal tracker, so
the panel can be developed and tested without the live Digitraffic feed.
Never used in a normal install.
"""

from __future__ import annotations

import asyncio
import logging
import math
import os
import random
import time
from typing import Any

from .geo import distance_m
from .store import Position, Store
from .tracker import Tracker

_LOGGER = logging.getLogger(__name__)

KNOTS = 0.514444

HELSINKI_OLYMPIA = (60.1600, 24.9560)
HELSINKI_KATAJANOKKA = (60.1650, 24.9660)
OUT_OF_HELSINKI = [(60.1420, 24.9840), (60.1200, 24.9900)]
INNER_ROUTE = [(60.1100, 24.8500), (60.0900, 24.6800), (60.0500, 24.5200), (59.9900, 24.3600),
               (59.9500, 24.1000), (59.8800, 23.8000), (59.8000, 23.4500), (59.7600, 23.0500),
               (59.7200, 22.7000), (59.6500, 22.0000)]
OUTER_ROUTE = [(60.0500, 24.9500), (59.9500, 24.7000), (59.8600, 24.4000), (59.8000, 24.0500),
               (59.7500, 23.6000), (59.7000, 23.1000), (59.6500, 22.4000)]

# (mmsi, path, seconds docked before departing, departure relative to now, speed kn)
SCENARIOS = [
    (230184000, [HELSINKI_OLYMPIA, *OUT_OF_HELSINKI, *INNER_ROUTE], 90 * 60, -150 * 60, 17.0),
    (265004000, [*reversed(INNER_ROUTE), *reversed(OUT_OF_HELSINKI), HELSINKI_OLYMPIA], 0, -200 * 60, 16.5),
    (230713000, [HELSINKI_KATAJANOKKA], 10**6, 0, 0.0),
    (230361000, [HELSINKI_KATAJANOKKA, *OUT_OF_HELSINKI, *OUTER_ROUTE], 60 * 60, -95 * 60, 18.5),
]

HELSINKI_WEST = (60.1560, 24.9200)
TALLINN = [(60.1300, 24.9100), (60.0500, 24.8800), (59.8000, 24.8300), (59.5500, 24.7800), (59.4440, 24.7700)]
VUOSAARI = (60.2050, 25.1900)
UTO_ROUTE = [(60.1630, 22.1380), (60.0900, 21.9500), (59.9700, 21.7600), (59.8600, 21.5300), (59.7830, 21.3700)]
VUOSAARI_WEST = [(60.1500, 25.2000), (60.0500, 25.1000), (59.8500, 24.7000), (59.7000, 23.8000), (59.5500, 22.5000)]

# Fleet ships for the Fleets tab (made-up MMSIs), plus the four ferries' fleets.
FLEET_MEMBERS = {
    276000101: {"fleet": "tallink", "name": "Megastar"},
    276000102: {"fleet": "tallink", "name": "MyStar"},
    276000103: {"fleet": "viking", "name": "Viking XPRS"},
    230000104: {"fleet": "finnlines", "name": "Finnstar"},
    230000105: {"fleet": "finnlines", "name": "Finnmaid"},
    230000106: {"fleet": "finferries", "name": "Utö"},
    230000107: {"fleet": "rescue", "name": "PV Turva"},
    276000108: {"fleet": "eckero", "name": "Finlandia"},
    311000109: {"fleet": "cruise", "name": "Nordic Aurora"},
    230000110: {"fleet": "harbour", "name": "Luotsi Porkkala"},
    230000111: {"fleet": "suomenlinna", "name": "Suokki"},
    230184000: {"fleet": "tallink", "name": "Silja Serenade"},
    265004000: {"fleet": "tallink", "name": "Silja Symphony"},
    230713000: {"fleet": "viking", "name": "Viking Cinderella"},
    230361000: {"fleet": "viking", "name": "Gabriella"},
}
FLEET_SCENARIOS = [
    (276000101, [HELSINKI_WEST, *TALLINN], 60 * 60, -40 * 60, 25.0),
    (276000102, [*reversed(TALLINN), HELSINKI_WEST], 60 * 60, -70 * 60, 25.0),
    (276000103, [TALLINN[-1], *reversed(TALLINN[:-1]), HELSINKI_KATAJANOKKA], 45 * 60, -20 * 60, 22.0),
    (230000104, [VUOSAARI, *VUOSAARI_WEST], 2 * 3600, -180 * 60, 21.0),
    (230000105, [VUOSAARI], 10**6, 0, 0.0),
    (230000106, UTO_ROUTE, 30 * 60, -90 * 60, 11.0),
    (230000107, [(59.98, 24.60), (59.93, 24.30), (59.90, 23.90)], 10 * 60, -30 * 60, 8.0),
    (276000108, [*reversed(TALLINN), (60.1500, 24.9150)], 30 * 60, -55 * 60, 24.0),
    (311000109, [(60.1490, 24.9230)], 10**6, 0, 0.0),
    (230000110, [(60.0450, 24.4200), (59.9700, 24.3300), (59.9300, 24.3600)], 5 * 60, -10 * 60, 14.0),
    (230000111, [(60.1680, 24.9530), (60.1450, 24.9850)], 5 * 60, -5 * 60, 7.0),
]


def _bearing(a: tuple[float, float], b: tuple[float, float]) -> float:
    lat1, lat2 = math.radians(a[0]), math.radians(b[0])
    dl = math.radians(b[1] - a[1])
    x = math.sin(dl) * math.cos(lat2)
    y = math.cos(lat1) * math.sin(lat2) - math.sin(lat1) * math.cos(lat2) * math.cos(dl)
    return (math.degrees(math.atan2(x, y)) + 360) % 360


def _point_along(path, metres: float):
    """Position, bearing and whether the end was reached, `metres` along the path."""
    for a, b in zip(path, path[1:]):
        seg = distance_m(*a, *b)
        if metres <= seg:
            f = metres / seg
            return (a[0] + (b[0] - a[0]) * f, a[1] + (b[1] - a[1]) * f), _bearing(a, b), False
        metres -= seg
    end = path[-1]
    brg = _bearing(path[-2], path[-1]) if len(path) > 1 else 0.0
    return end, brg, True


def _message(path, dock_s: int, depart_ts: float, speed: float, ts: float) -> dict:
    if ts < depart_ts or len(path) == 1:
        lat, lon = path[0]
        return {"time": int(ts), "lat": lat, "lon": lon, "sog": 0.0, "cog": 0.0, "heading": 180}
    (lat, lon), brg, done = _point_along(path, (ts - depart_ts) * speed * KNOTS)
    # Reported speed picks up after leaving port and wanders a little, so the
    # speed-coloured track has something to show (positions still move evenly).
    elapsed = ts - depart_ts
    sog = 0.0 if done else round(speed * min(1.0, 0.3 + elapsed / 1500) + 1.5 * math.sin(elapsed / 700), 1)
    return {"time": int(ts), "lat": lat, "lon": lon, "sog": sog, "cog": round(brg, 1),
            "heading": int(brg)}


async def run_simulation(tracker: Tracker, fleet_tracker: Tracker | None = None,
                         backfill_hours: float = 4.0, step: float = 3.0) -> None:
    start = time.time()
    plans = [(tracker, m, p, d, start + rel, s) for m, p, d, rel, s in SCENARIOS]
    if fleet_tracker:
        # Ships of fleets switched on later join in then (the tracker ignores the others).
        plans += [(fleet_tracker, m, p, d, start + rel, s) for m, p, d, rel, s in FLEET_SCENARIOS]
    metas = {
        230184000: "STOCKHOLM", 265004000: "HELSINKI", 230713000: "STOCKHOLM", 230361000: "STOCKHOLM",
    }
    for i, (mmsi, dest) in enumerate(metas.items()):
        # The crew-entered ETA, packed as AIS sends it (UTC month, day, hour, minute).
        eta = time.gmtime(start + (5 + 4 * i) * 3600)
        packed = eta.tm_mon << 16 | eta.tm_mday << 11 | eta.tm_hour << 6 | (eta.tm_min // 15 * 15)
        tracker.on_metadata(mmsi, {"destination": dest, "eta": packed, "draught": 68 + i,
                                   "timestamp": int(start * 1000)})

    # Backfill history in 10 s steps (only the docked period before departure counts as port).
    ts = start - backfill_hours * 3600
    while ts < start:
        for t, mmsi, path, dock_s, depart, speed in plans:
            if ts >= depart - dock_s or len(path) == 1:
                t.on_location(mmsi, _message(path, dock_s, depart, speed, ts))
        ts += 10
    while True:
        now = time.time()
        for t, mmsi, path, dock_s, depart, speed in plans:
            t.on_location(mmsi, _message(path, dock_s, depart, speed, now))
        await asyncio.sleep(step)


def seed_history(store: Store, days: int = 290) -> None:
    """Made-up passages for trying the stats view (FW_SIM_HISTORY=1). Each night one Silja
    and one Viking ship leaves Helsinki and the other comes back in the morning; about
    half the trips use the inner route."""
    if store.passages(limit=1):
        return
    rng = random.Random(7)
    pairs = [(230184000, 265004000), (230361000, 230713000)]
    start = time.time() - days * 86400
    for day in range(days):
        midnight = start - start % 86400 + day * 86400 - 3 * 3600  # roughly local midnight in Finland
        for out_ship, in_ship in pairs:
            if day % 2:
                out_ship, in_ship = in_ship, out_ship
            for mmsi, direction, hour in ((in_ship, "east", 8.6), (out_ship, "west", 17.4)):
                ts = int(midnight + (hour + rng.uniform(-0.6, 0.6)) * 3600)
                if ts > time.time() - 3600:
                    continue
                # Calm weather favours the inner route, a gale and ice the outer one.
                wind = round(rng.gammavariate(2.6, 3.0), 1)
                month = time.localtime(ts).tm_mon
                ice = None
                if month in (12, 1, 2, 3, 4):
                    ice = "ice" if month in (1, 2, 3) and rng.random() < 0.6 else "open"
                share = (0.8, 0.62, 0.38, 0.12)[min(3, int(wind // 5))] * (0.5 if ice == "ice" else 1)
                route = "inner" if rng.random() < share else "outer"
                pid = store.add_passage({"mmsi": mmsi, "ts": ts, "route": route, "direction": direction,
                                         "zone_id": None, "lat": 59.98, "lon": 24.4, "sog": 17.0})
                store.set_passage_result(pid, False, "made-up history")
                water = 9 - 8 * math.cos((time.localtime(ts).tm_yday - 30) / 365 * 2 * math.pi)
                store.set_passage_conditions(
                    pid, wind_ms=wind, gust_ms=round(wind * rng.uniform(1.2, 1.6), 1),
                    wind_dir=rng.choice((0, 45, 90, 135, 180, 200, 225, 225, 250, 270, 315)),
                    water_c=round(max(-0.3, water + rng.uniform(-1, 1)), 1), vis_km=round(rng.uniform(4, 40), 1),
                    ice=ice, ice_cm=rng.choice((18.0, 24.0, 31.0)) if ice == "ice" else None,
                    ice_conc=rng.choice((60.0, 90.0, 100.0)) if ice == "ice" else (0.0 if ice else None))
    # A track for each ship's latest inner passage each way, so next-passage predictions
    # have something to go on.
    west = [*OUT_OF_HELSINKI, *INNER_ROUTE]
    east = west[::-1]
    for (mmsi, direction), path in [((m, d), west if d == "west" else east)
                                    for pair in pairs for m in pair for d in ("west", "east")]:
        p = next((r for r in store.passages(limit=40, route="inner", direction=direction) if r["mmsi"] == mmsi), None)
        if not p:
            continue
        porkkala = path.index(INNER_ROUTE[3])
        at = sum(distance_m(*a, *b) for a, b in zip(path[:porkkala], path[1:porkkala + 1]))
        speed = 17.0 * KNOTS
        for back in range(3 * 3600, -1, -60):
            (lat, lon), brg, _ = _point_along(path, max(0.0, at - back * speed))
            store.insert_position(Position(mmsi=p["mmsi"], ts=p["ts"] - back, lat=lat, lon=lon,
                                           sog=17.0, cog=round(brg, 1), heading=int(brg)))


class FakeHA:
    """Stands in for Home Assistant during development (FW_FAKE_HA=1): the phone sits
    on the coast at Porkkala and notifications are written to the log."""

    def __init__(self, phone: tuple[float, float] = (60.115, 24.45)):
        self.phone = phone
        self.calls: list[tuple[str, dict[str, Any]]] = []
        self.events: list[tuple[str, dict[str, Any]]] = []
        self.states: dict[str, tuple[str, dict[str, Any]]] = {}

    async def phone_location(self, entity: str, notify_service: str, max_age: float):
        return self.phone[0], self.phone[1], 30.0

    async def friendly_name(self, entity: str):
        return "Galaxy S22"

    async def phone_state(self, entity: str):
        return {"lat": self.phone[0], "lon": self.phone[1], "ts": time.time() - 30, "accuracy": 15}

    async def call_service(self, service: str, data: dict[str, Any]) -> None:
        self.calls.append((service, data))
        _LOGGER.info("FAKE %s: %s", service, data)

    async def set_state(self, entity: str, state: str, attributes: dict[str, Any]) -> None:
        self.states[entity] = (state, attributes)

    async def fire_event(self, event_type: str, data: dict[str, Any]) -> None:
        self.events.append((event_type, data))
        _LOGGER.info("FAKE event %s: %s", event_type, data)


async def simulate_aircraft(watcher, step: float = 5.0) -> None:
    """A FinnHEMS helicopter flying to Porkkala and a Border Guard plane on patrol, recorded
    while the switch is on like the real ones."""
    start = time.time()
    while True:
        if watcher.enabled():
            t = time.time() - start
            heli_f = (t % 900) / 900
            a = (t % 1200) / 1200 * 2 * math.pi
            rows = [
                {"hex": "461f01", "r": "OH-HMV", "t": "H145", "category": "A7", "flight": "FINNHEMS10",
                 "lat": 60.317 + (59.98 - 60.317) * heli_f, "lon": 24.963 + (24.40 - 24.963) * heli_f,
                 "alt_baro": 1500, "gs": 130, "track": 235, "seen_pos": 1, "baro_rate": -640,
                 "desc": "AIRBUS HELICOPTERS H-145", "ownOp": "Skarven Helicopters Oy", "year": "2019"},
                {"hex": "461f02", "r": "OH-MVL", "t": "D228", "category": "A1", "flight": "FGU2",
                 "lat": 59.85 + 0.12 * math.sin(a), "lon": 23.9 + 0.5 * math.cos(a),
                 "alt_baro": 1000, "gs": 150, "track": (math.degrees(-a) + 360) % 360, "seen_pos": 2,
                 "ownOp": "SUOMEN RAJAVARTIOLAITOS"},
            ]
            watcher.update(rows, time.time())
            if watcher.watching():
                watcher.publish(watcher.snapshot())
        await asyncio.sleep(step)


# Made-up rescue flights for the aircraft history (FW_SIM_HISTORY=1):
# (hex, registration, type, type name, callsign, helicopter, base, knots, cruise feet)
AIR_FLEET = [
    ("461f01", "OH-HMV", "H145", "Airbus Helicopters H-145", "FINNHEMS10", True, (60.317, 24.963), 130, 1500),
    ("461f03", "OH-HVK", "A169", None, "FGU11", True, (60.317, 24.963), 125, 1000),
    ("461f02", "OH-MVL", "D228", None, "FGU2", False, (60.514, 22.262), 170, 1500),
    ("461f04", "OH-HPC", "EC35", None, "POLICE21", True, (60.254, 25.042), 115, 1200),
    ("461f05", "OH-HFD", "R44", "Robinson R-44 Raven", None, True, (60.254, 25.042), 95, 800),
]
HEMS_CALLS = [(60.0, 24.4), (60.25, 24.07), (60.39, 25.66), (59.83, 22.95), (60.12, 24.44), (60.04, 24.0),
              (60.16, 24.74), (59.95, 23.4), (60.47, 25.1), (60.2, 23.7)]
BG_PATROL = [(60.12, 24.6), (59.97, 24.38), (59.9, 23.9), (59.83, 23.1), (59.87, 24.2), (60.05, 24.75)]
DORNIER_PATROL = [(60.1, 21.9), (59.78, 21.4), (59.7, 22.6), (59.78, 24.0), (59.9, 25.4), (60.0, 26.2),
                  (59.95, 25.0), (59.86, 23.6), (59.95, 22.4)]
POLICE_LOOP = [(60.17, 24.94), (60.2, 24.65), (60.3, 24.8), (60.25, 25.1), (60.18, 25.05)]


def _fly(recorder, plane, path, start_ts) -> None:
    """Feed one made-up flight through the history recorder, a report every 15 s."""
    from .aircraft import operator
    hexid, reg, type_, type_name, callsign, heli, _base, kn, cruise = plane
    speed = kn * KNOTS
    seconds = sum(distance_m(*a, *b) for a, b in zip(path, path[1:])) / speed
    entry = {"hex": hexid, "reg": reg, "type": type_, "type_name": type_name, "callsign": callsign,
             "operator": operator(reg, callsign or ""), "helicopter": heli, "gs_kn": kn}
    t = 0.0
    while t <= seconds and start_ts + t <= time.time():  # nothing from the future
        (lat, lon), brg, _ = _point_along(path, t * speed)
        wobble = math.sin(t / 97) * 0.004
        climb = min(1.0, t / 240, (seconds - t) / 240)
        entry.update(lat=lat + wobble, lon=lon + wobble * 2, track=round(brg + 8 * math.sin(t / 61), 1),
                     alt_ft=max(1, round(cruise * climb * (1 + 0.25 * math.sin(t / 400)))))
        recorder.record(entry, start_ts + t, commit=False)
        t += 15


def seed_aircraft_history(recorder, days: int = 45) -> None:
    """A month and a half of rescue flights, the latest within the last hour."""
    if recorder.count():
        return
    rng = random.Random(11)
    now = time.time()
    hems, bg, dornier, police, robin = AIR_FLEET
    for day in range(days, -1, -1):
        midnight = now - now % 86400 - day * 86400 - 3 * 3600
        flights = []
        for _ in range(rng.choice((1, 2, 2, 3))):
            dest = rng.choice(HEMS_CALLS)
            flights.append((hems, [hems[6], dest, (dest[0] + 0.01, dest[1] + 0.02), hems[6]], rng.uniform(7, 21)))
        if rng.random() < 0.5:
            flights.append((bg, [bg[6], *rng.sample(BG_PATROL, 4), bg[6]], rng.uniform(8, 16)))
        if rng.random() < 0.3:
            flights.append((dornier, [dornier[6], *DORNIER_PATROL, dornier[6]], rng.uniform(8, 12)))
        if rng.random() < 0.5:
            flights.append((police, [police[6], *rng.sample(POLICE_LOOP, 3), police[6]], rng.uniform(10, 22)))
        if rng.random() < 0.15:
            flights.append((robin, [robin[6], (60.1, 24.5), (60.0, 24.38), (60.06, 24.1), robin[6]],
                            rng.uniform(11, 17)))
        for plane, path, hour in flights:
            start = midnight + hour * 3600
            if day == 0:  # today: a medical flight in the last hour, the others earlier
                start = now - rng.uniform(0.5, 1.0) * 3600 if plane is hems else now - rng.uniform(3, 9) * 3600
            if start < now - 600:
                _fly(recorder, plane, path, start)
    recorder.db.commit()
    recorder.tick(now + 3600)  # finish them all; the live aircraft carry on from here


# --- ice (Dec-Apr): FMI's manual observations and the Copernicus ice chart ---------------

async def fake_ice_fetch(url: str, params: dict[str, Any]) -> Any:
    """Thick ice at Porkkala from January to March, none otherwise."""
    month = time.localtime().tm_mon
    if "copernicus" in url:
        conc = 90.0 if month in (1, 2, 3) else 0.0
        return '{"type": "FeatureCollection", "features": [{"properties": {"value": %s}}]}' % conc
    members = ""
    if month in (1, 2, 3):
        when = time.strftime("%Y-%m-%dT10:00:00Z", time.gmtime(time.time() - 3 * 86400))
        for param, value in (("ICE_PT1S_INSTANT", 28.0), ("SNDICE_PT1M_AVG", 6.0)):
            members += ('<wfs:member><omso:PointTimeSeriesObservation><om:observedProperty xlink:href='
                        f'"https://opendata.fmi.fi/meta?observableProperty=observation&amp;param={param}"/>'
                        f'<om:result><wml2:MeasurementTimeseries gml:id="obs-obs-1-1-{param}"><wml2:point>'
                        f'<wml2:MeasurementTVP><wml2:time>{when}</wml2:time><wml2:value>{value}</wml2:value>'
                        '</wml2:MeasurementTVP></wml2:point></wml2:MeasurementTimeseries></om:result>'
                        '</omso:PointTimeSeriesObservation></wfs:member>')
    return ('<wfs:FeatureCollection xmlns:wfs="http://www.opengis.net/wfs/2.0" '
            'xmlns:om="http://www.opengis.net/om/2.0" xmlns:omso="http://inspire.ec.europa.eu/schemas/omso/3.0" '
            'xmlns:gml="http://www.opengis.net/gml/3.2" xmlns:xlink="http://www.w3.org/1999/xlink" '
            'xmlns:wml2="http://www.opengis.net/waterml/2.0">' + members + "</wfs:FeatureCollection>")


# --- other ships, the vessel directory, sea conditions and faults ----------------------

# Made-up general traffic for the "Other ships" layer: (mmsi, AIS name, AIS type, length,
# destination, path, speed kn). Ships go to the end of their path and back.
_WEST_LANE = [(59.93, 26.60), (59.88, 25.60), (59.83, 24.60), (59.80, 23.80), (59.70, 22.80)]
_EAST_LANE = [(59.74, 22.80), (59.76, 23.80), (59.79, 24.60), (59.84, 25.60), (59.89, 26.60)]
TRAFFIC = [
    (219000201, "NORDIC LIGHT", 70, 190, "RUULU", _WEST_LANE, 13.0),
    (636000202, "BALTIC TRADER", 79, 140, "DEHAM", _WEST_LANE, 11.5),
    (255000203, "AMBER STAR", 80, 183, "FIPOR", list(reversed(_WEST_LANE)), 12.0),
    (244000204, "MARE NOSTRUM", 70, 120, "FIKTK", _EAST_LANE, 10.5),
    (230000205, "KILPI TANKER", 89, 228, "FIPOR", [(59.75, 23.0), (59.86, 24.8), (60.05, 25.45), (60.28, 25.55)], 12.5),
    (538000206, "OCEAN GRACE", 70, 225, "FIHEL", [(59.70, 22.80), (59.86, 24.70), (60.13, 25.05), (60.19, 25.17)], 12.0),
    (230000207, "KALASTAJA", 30, 24, None, [(59.88, 23.95), (59.92, 24.05), (59.90, 24.15)], 6.0),
    (230000208, "MERITUULI", 30, 18, None, [(60.02, 24.75), (59.97, 24.85)], 5.0),
    (230000209, "AALLOTAR", 36, 12, None, [(60.05, 24.42), (60.00, 24.55), (59.97, 24.40)], 5.5),
    (230000210, "HELMI", 37, 9, None, [(60.12, 24.60), (60.08, 24.75)], 7.0),
    (276000211, "TALLINK SHUTTLE", 60, 212, "EETLL", [(60.15, 24.92), (59.80, 24.83), (59.45, 24.76)], 24.0),
    (273000212, "VOLGO BALT", 70, 139, "RUULU", _EAST_LANE, 9.5),
    (230000213, "TURVA II", 33, 40, None, [(59.98, 24.25), (59.95, 24.45)], 4.0),
    (999000214, "", 70, 0, None, [(59.84, 24.10), (59.86, 24.60)], 10.0),  # not in the directory
]
_EXTRA_VESSELS = [  # only for trying ship search
    (230000301, "ARANDA", 58, 60, "FIHEL"), (230000302, "GEOMARI", 58, 30, "FIHEL"),
    (230000303, "SILJA STAR", 37, 12, None), (265000304, "SERENADE OF THE SEAS", 60, 293, "SESTO"),
]


def _shuttle(path, metres: float):
    """Position and bearing `metres` along a path that is sailed there and back forever."""
    loop = [*path, *reversed(path[:-1])]
    total = sum(distance_m(*a, *b) for a, b in zip(loop, loop[1:]))
    (lat, lon), brg, _ = _point_along(loop, metres % total if total else 0)
    return lat, lon, brg


def _crowd() -> list[tuple]:
    """FW_FAKE_TRAFFIC_N=<n> more made-up ships spread over the Baltic, for load tests: each
    sails a straight 40 km leg back and forth."""
    import random
    n = int(os.environ.get("FW_FAKE_TRAFFIC_N") or 0)
    rnd = random.Random(7)
    out = []
    for i in range(n):
        lat, lon = rnd.uniform(57.5, 65.5), rnd.uniform(17.5, 30.0)
        brg = rnd.uniform(0, 2 * math.pi)
        end = (lat + 0.36 * math.cos(brg), lon + 0.72 * math.sin(brg))
        speed = rnd.choice([0.0, 0.0, 6.0, 10.0, 12.0, 14.0, 18.0])
        out.append((240_000_000 + i, None, rnd.choice([30, 36, 37, 52, 60, 70, 80, 0]), 100, None,
                    [(lat, lon), end], speed))
    return out


_CROWD: list[tuple] | None = None


def fake_traffic(lat: float | None, lon: float | None, radius_km: float, now: float | None = None) -> dict[str, Any]:
    """Stand-in for Digitraffic's /locations?latitude&longitude&radius (lat None: every ship)."""
    global _CROWD
    if _CROWD is None:
        _CROWD = _crowd()
    now = now or time.time()
    features = []
    for i, (mmsi, _name, _type, _length, _dest, path, speed) in enumerate([*TRAFFIC, *_CROWD]):
        plat, plon, brg = _shuttle(path, now * speed * KNOTS + i * 7919)
        if lat is not None and distance_m(lat, lon, plat, plon) > radius_km * 1000:
            continue
        ts_ms = int(now * 1000) - (i % 250) * 3000
        features.append({
            "mmsi": mmsi, "type": "Feature",
            "geometry": {"type": "Point", "coordinates": [plon, plat]},
            "properties": {"mmsi": mmsi, "sog": speed, "cog": round(brg, 1), "navStat": 0, "rot": 0,
                           "posAcc": True, "raim": False, "heading": int(brg), "timestamp": 30,
                           "timestampExternal": ts_ms},
        })
    return {"type": "FeatureCollection", "features": features}


def fake_vessel_list() -> str:
    """Stand-in for Digitraffic's vessel list (JSON text), for the vessel directory."""
    import json
    now_ms = int(time.time() * 1000)
    rows = [(m, info["name"].upper(), 60, 200, None) for m, info in FLEET_MEMBERS.items()]
    rows += [(m, n, t, length, d) for m, n, t, length, d, _p, _s in TRAFFIC if n]
    rows += _EXTRA_VESSELS
    rows += [(m, f"TEST {m % 100000}", t, length, None) for m, _n, t, length, _d, _p, _s in _crowd()]
    return json.dumps([{"mmsi": m, "name": n, "shipType": t, "referencePointA": length // 2,
                        "referencePointB": length - length // 2, "referencePointC": 10, "referencePointD": 10,
                        "posType": 1, "draught": 60, "imo": 0, "callSign": "", "eta": 0,
                        "timestamp": now_ms, "destination": d or ""} for m, n, t, length, d in rows])


# Along the coast and archipelago (lat, lon) boxes, for the FW_FAKE_*_N crowds: about where
# the real faults and warnings cluster.
COAST_BOXES = [(59.80, 60.30, 21.20, 27.80), (59.75, 60.45, 19.60, 23.20), (60.40, 62.40, 21.00, 21.70)]


def coast_points(n: int, seed: int) -> list[tuple[float, float]]:
    rnd = random.Random(seed)
    out = []
    for i in range(n):
        s, nth, w, e = COAST_BOXES[i % len(COAST_BOXES)]
        out.append((rnd.uniform(s, nth), rnd.uniform(w, e)))
    return out


def fake_faults() -> dict[str, Any]:
    """Stand-in for Digitraffic's aids-to-navigation faults: two near the made-up chart, plus
    FW_FAKE_FAULTS_N=<n> along the coast (about 120 is what Digitraffic has in a normal week)."""
    day = 86400
    now = time.time()
    rows = [
        (24.62, 59.975, "Unlit", now - 16 * day, "Kallbådan", "Kallbådan", "Sector light", "Porkkala–Helsinki"),
        (24.47, 59.958, "Buoy missing", now - 3 * day, "Porkala W", "Porkala V", "Spar buoy", "Porkkala inner route"),
    ]
    for j, (lat, lon) in enumerate(coast_points(int(os.environ.get("FW_FAKE_FAULTS_N") or 0), 11)):
        rows.append((lon, lat, ["Unlit", "Buoy missing", "Damaged", "Light faulty"][j % 4], now - (j % 40) * day,
                     f"Test mark {j}", f"Test mark {j}", "Lateral buoy", "Test fairway"))
    return {"type": "FeatureCollection", "features": [{
        "type": "Feature", "geometry": {"type": "Point", "coordinates": [lon, lat]},
        "properties": {"id": i, "entry_timestamp": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(since)),
                       "fixed_timestamp": None, "type": kind, "domain": "C_NAVIGATION", "state": "Avoin",
                       "fixed": False, "aton_id": 1000 + i, "aton_name_fi": fi, "aton_name_sv": sv,
                       "aton_type": aton, "fairway_number": 5000 + i, "fairway_name_fi": fairway,
                       "fairway_name_sv": fairway, "area_number": 1, "area_description": "Gulf of Finland"},
    } for i, (lon, lat, kind, since, fi, sv, aton, fairway) in enumerate(rows)]}


async def fake_faults_fetch() -> dict[str, Any]:
    return fake_faults()


async def fake_traffic_fetch(lat: float | None, lon: float | None, radius_km: int, from_ms: int) -> Any:
    data = fake_traffic(lat, lon, radius_km)
    if lat is None:
        import json
        return json.dumps(data)  # as the real one: text, read a ship at a time
    return data


def fake_fmi(params: dict[str, Any]) -> str:
    """Stand-in for an FMI open data request: a 'simple' WFS answer with plausible values
    that drift slowly, one element per parameter and time like the real thing."""
    now = time.time()
    t = now - now % 600 - 600
    drift = math.sin(now / 5400)
    values = {
        "ws_10min": 6.5 + 2.5 * drift, "wg_10min": 9.0 + 3 * drift, "wd_10min": 215 + 20 * drift, "t2m": 9.4,
        "vis": 24000.0 - 4000 * drift, "wawa": 0.0, "n_man": 6.0,
        "WATLEV": 160.0 + 30 * drift, "TW_PT1H_AVG": 12.7,
        "WaveHs": 0.8 + 0.3 * drift, "ModalWDi": 220.0, "TWATER": 12.4,
    }
    members = []
    for step in (2, 1, 0):
        ts = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(t - step * 600))
        for name in str(params.get("parameters", "")).split(","):
            value = values.get(name)
            members.append(
                "<wfs:member><BsWfs:BsWfsElement><BsWfs:Location><gml:Point><gml:pos>59.92 24.35 </gml:pos>"
                f"</gml:Point></BsWfs:Location><BsWfs:Time>{ts}</BsWfs:Time>"
                f"<BsWfs:ParameterName>{name}</BsWfs:ParameterName>"
                f"<BsWfs:ParameterValue>{'NaN' if value is None else round(value, 1)}</BsWfs:ParameterValue>"
                "</BsWfs:BsWfsElement></wfs:member>")
    return ('<?xml version="1.0" encoding="UTF-8"?><wfs:FeatureCollection '
            'xmlns:wfs="http://www.opengis.net/wfs/2.0" xmlns:gml="http://www.opengis.net/gml/3.2" '
            'xmlns:BsWfs="http://xml.fmi.fi/schema/wfs/2.0">' + "".join(members) + "</wfs:FeatureCollection>")


async def fake_fmi_fetch(params: dict[str, Any]) -> str:
    return fake_fmi(params)


# --- a made-up archipelago for the vector chart ----------------------------------------

SIM_ISLANDS = [  # lon, lat, radius in metres
    (24.40, 60.005, 1400), (24.47, 60.02, 900), (24.33, 60.03, 1100), (24.55, 59.99, 600),
    (24.25, 59.995, 800), (24.60, 60.03, 1300), (24.43, 59.965, 450), (24.70, 60.00, 700),
    (24.36, 59.975, 350), (24.52, 60.045, 500),
]
# Depth bands as multiples of an island's radius: shore, 3 m, 6 m, 10 m.
SIM_BANDS = (1.0, 1.25, 1.5, 1.8)


def _spread_islands(islands):
    """Drop islands whose depth bands would overlap a bigger one's (the made-up depth
    areas must not overlap, like real ones)."""
    from .vchart import lonlat_to_mercator
    kept = []
    for lon, lat, r in sorted(islands, key=lambda i: -i[2]):
        x, y = lonlat_to_mercator(lon, lat)
        if all(math.hypot(x - kx, y - ky) > (r + kr) * 2 * SIM_BANDS[-1] * 1.4 for kx, ky, kr in kept):
            kept.append((x, y, r))
            yield lon, lat, r


SIM_ISLANDS = list(_spread_islands(SIM_ISLANDS))
SIM_FAIRWAY = [(24.95, 60.05), (24.62, 59.975), (24.38, 59.945), (24.0, 59.935)]
# The boat route joins the main fairway, as they do in the real data (a way round the
# islands for the route tool to be dragged onto).
SIM_BOAT_ROUTE = [(24.37, 60.06), (24.395, 60.032), (24.445, 60.0), (24.5, 59.98), (24.515, 59.9619)]
SIM_SMALL_ROUTE = [(24.5, 59.98), (24.53, 60.0), (24.56, 60.03)]
# Wrecks and underwater sites: lon, lat, register id, name, class, sub-type, dating, accuracy
SIM_HERITAGE = [
    (24.416, 59.930, 1181, "Salmö 2", 0, "hylyt (puu)", "historiallinen", "Ohjeellinen (10 - 100 m)"),
    (24.58, 60.0005, 1203, "Falken", 0, "hylyt (puu)", "historiallinen", "Tarkka (< 10 m)"),
    (24.52, 59.990, 1310, "Alku", 1, "hylyt (metalli)", "moderni", "Tarkka (< 10 m)"),
    (24.455, 59.975, 1422, None, 3, "hylyt (puu)", "ajoittamaton", "Suuntaa antava (100 - 1000 m)"),
    (24.48, 60.012, 1501, "Ankkurilöytö", 4, "löytöpaikat", "historiallinen", "Ohjeellinen (10 - 100 m)"),
    # Defences on land: two on islands, one far inland that the chart leaves out.
    (24.404, 60.011, 2101, "Porkkalan tykkiasema", 1, "tykkiasemat, taisteluhaudat", "toinen maailmansota",
     "Tarkka (< 10 m)"),
    (24.474, 60.023, 2102, "Rönnskär bunkkeri", 2, "bunkkerit", "toinen maailmansota", "Ohjeellinen (10 - 100 m)"),
    (24.40, 60.30, 2103, "Inland trench", 1, "taisteluhaudat", "toinen maailmansota", "Tarkka (< 10 m)"),
]


# A stretch of mainland north of the islands (lon, lat), open to the north.
# West of 24.2°E its edge is the top of the Porkkala-like stretch of coast (simscene.py).
SIM_MAINLAND = [(23.96, 60.10), (24.20, 60.10), (24.25, 60.074), (24.33, 60.071),
                (24.40, 60.073), (24.47, 60.079), (24.53, 60.09), (24.58, 60.11), (24.61, 60.13),
                (24.62, 60.45), (23.96, 60.45)]
# The traffic separation scheme south of Porkkala: lanes running east-west with a separation
# zone between them, a precautionary area at the east end (lat ranges, lon range).
SIM_TSS_WEST, SIM_TSS_EAST = 23.75, 24.92
# Where the made-up Finnish depths stop short of the sea border: (west, east, south) degrees.
SIM_DATA_SOUTH = (23.9, 24.9, 59.80)


def _lat_m(y: float) -> float:
    return math.degrees(2 * math.atan(math.exp(y / 20037508.342789244 * math.pi)) - math.pi / 2)
SIM_LANE_NORTH = (59.905, 59.935)  # westbound
SIM_TSS_ZONE = (59.89, 59.905)
SIM_LANE_SOUTH = (59.86, 59.89)  # eastbound
# Landmarks: lon, lat, kind, height (None: the height is a separate label, as MML keeps them)
SIM_LANDMARKS = [(24.43, 60.112, "mast", 131), (24.425, 60.108, "mast", None), (24.437, 60.107, "mast", 59),
                 (24.36, 60.09, "chimney", 45), (24.20, 60.10, "wind", 150), (24.39, 60.008, "tower", 20)]
SIM_HEIGHT_LABELS = [(24.4256, 60.1084, "mast", 82)]


def _sim_box(lon0: float, lat0: float, lon1: float, lat1: float):
    return _sim_line([(lon0, lat0), (lon1, lat0), (lon1, lat1), (lon0, lat1), (lon0, lat0)])


def _sim_building(lon: float, lat: float, w: float, h: float):
    """A building w x h ground metres (web-mercator metres are about twice that at 60°N)."""
    from .vchart import lonlat_to_mercator
    x, y = lonlat_to_mercator(lon, lat)
    return [[x - w, y - h], [x + w, y - h], [x + w, y + h], [x - w, y + h], [x - w, y - h]]


def fake_chart_catalog(service: str) -> list[str]:
    """Stand-in for the services' capabilities: every layer the chart asks for is there."""
    from .vchart import SOURCES, service_of, source_names
    return [name for key in SOURCES for _, name in source_names(key) if service_of(name) == service]


def _sim_ring(lon: float, lat: float, radius: float, scale: float, wobble: float = 0.22):
    from .vchart import lonlat_to_mercator
    cx, cy = lonlat_to_mercator(lon, lat)
    r = radius * 2  # metres -> web-mercator metres at 60°N
    seed = lon * 97 + lat * 31
    pts = []
    for i in range(48):
        a = 2 * math.pi * i / 48
        f = 1 + wobble * math.sin(3 * a + seed) + 0.5 * wobble * math.sin(7 * a + 2 * seed)
        pts.append([cx + r * scale * f * math.cos(a), cy + r * scale * f * math.sin(a)])
    pts.append(pts[0])
    return pts


def _sim_line(points):
    from .vchart import lonlat_to_mercator
    return [list(lonlat_to_mercator(lon, lat)) for lon, lat in points]


async def fake_chart_layer(key: str, bbox) -> list[dict]:
    """Stand-in for the WFS services: islands with depth bands, contours, soundings,
    a fairway with buoys and a boat route; west of them a stretch of coast like
    Porkkala's (simscene.py)."""
    from . import simscene
    # FW_FAKE_SLOW="reserve:60,cable:30": layers that take that many seconds (a busy service).
    for item in (os.environ.get("FW_FAKE_SLOW") or "").split(","):
        name, _, secs = item.partition(":")
        if name and key.split(".")[0] == name.strip():
            await asyncio.sleep(float(secs or 60))
    feats = _fake_chart_layer(key, bbox)
    sx0, sy0, sx1, sy1 = simscene.box()
    minx, miny, maxx, maxy = bbox
    if minx < sx1 + 2000 and maxx > sx0 - 2000 and miny < sy1 + 2000 and maxy > sy0 - 2000:
        if key == "sounding":  # the made-up soundings are strewn everywhere, land included
            feats = [f for f in feats if not (sx0 <= f["geometry"]["coordinates"][0] <= sx1
                                              and sy0 <= f["geometry"]["coordinates"][1] <= sy1)]
        feats = feats + simscene.scene().get(key, [])
    return feats


def _fake_finland(key: str, bbox) -> list[dict]:
    """FW_FAKE_FINLAND=1: depths for all of Finland's waters from the base map (Natural
    Earth's sea in FINNISH_WATERS as 10-50 m, its lakes as 3-6 m) instead of the made-up
    gulf, to look at the whole country zoomed out."""
    from .vchart import clip_ring, ne_base
    minx, miny, maxx, maxy = bbox
    feats = []
    if key != "depth":
        return feats
    if os.environ.get("FW_FAKE_FINLAND_SEA") == "patch":
        return _fake_patchwork(bbox)
    base = ne_base()
    # FW_FAKE_FINLAND_SEA="3,6": the sea that shallow instead (light blue: seams show white).
    sea = [float(v) for v in (os.environ.get("FW_FAKE_FINLAND_SEA") or "10,50").split(",")]
    for kind, d1, d2 in (("fi_sea", sea[0], sea[1]), ("lakes", 3, 6)):
        polys = []  # one feature of them all, as the base map's pieces meet edge to edge
        for (x0, y0, x1, y1), poly in base[kind]:
            if x1 < minx or x0 > maxx or y1 < miny or y0 > maxy:
                continue
            rings = []
            for co in poly:
                part = clip_ring([(co[i], co[i + 1]) for i in range(0, len(co), 2)], minx, miny, maxx, maxy)
                if len(part) >= 3:
                    rings.append([list(p) for p in part] + [list(part[0])])
            if rings:
                polys.append(rings)
        if polys:
            feats.append({"geometry": {"type": "MultiPolygon", "coordinates": polys},
                          "properties": {"DRVAL1": d1, "DRVAL2": d2}})
    return feats


PATCH_CELL = 1500.0  # mercator metres


def _fake_patchwork(bbox) -> list[dict]:
    """FW_FAKE_FINLAND_SEA=patch: the sea as a patchwork of small depth areas sharing their
    edges, shallow (light blue) and deep (white) mixed, as in the archipelago: any seam
    between them, or where the chart's blocks meet, shows when zoomed out. Whole areas, as
    the WFS gives them (not cut at the box)."""
    minx, miny, maxx, maxy = bbox
    s = PATCH_CELL

    def h(*key: int) -> float:
        return random.Random(hash(key) & 0xFFFFFFFF).random()

    def vertex(i: int, j: int) -> list[float]:
        return [i * s + (h(1, i, j) - 0.5) * 0.5 * s, j * s + (h(2, i, j) - 0.5) * 0.5 * s]

    def mid(a: tuple[int, int], b: tuple[int, int]) -> list[float]:
        (i0, j0), (i1, j1) = sorted([a, b])
        p, q = vertex(i0, j0), vertex(i1, j1)
        return [(p[0] + q[0]) / 2 + (h(3, i0, j0, i1, j1) - 0.5) * 0.3 * s,
                (p[1] + q[1]) / 2 + (h(4, i0, j0, i1, j1) - 0.5) * 0.3 * s]

    bands = ((0, 3), (3, 6), (6, 10), (10, 20), (20, 50))
    feats = []
    for i in range(math.floor(minx / s) - 1, math.ceil(maxx / s) + 1):
        for j in range(math.floor(miny / s) - 1, math.ceil(maxy / s) + 1):
            corners = [(i, j), (i + 1, j), (i + 1, j + 1), (i, j + 1)]
            ring = []
            for c, d in zip(corners, corners[1:] + corners[:1]):
                ring += [vertex(*c), mid(c, d)]
            xs, ys = [p[0] for p in ring], [p[1] for p in ring]
            if max(xs) < minx or min(xs) > maxx or max(ys) < miny or min(ys) > maxy:
                continue
            d1, d2 = bands[int(h(5, i, j) * len(bands))]
            feats.append({"geometry": {"type": "Polygon", "coordinates": [ring + [ring[0]]]},
                          "properties": {"DRVAL1": d1, "DRVAL2": d2}})
    return feats


def _fake_chart_layer(key: str, bbox) -> list[dict]:
    import random
    from . import simscene
    minx, miny, maxx, maxy = bbox
    b = SIM_BANDS
    bands = [(0, 3, b[0], b[1]), (3, 6, b[1], b[2]), (6, 10, b[2], b[3])]
    feats: list[dict] = []
    if os.environ.get("FW_FAKE_FINLAND") and not (23.6 <= (minx + maxx) / 2 * 180 / 20037508.342789244 <= 25.0
                                                  and 59.7 <= _lat_m((miny + maxy) / 2) <= 60.2):
        return _fake_finland(key, bbox)
    if key == "depth":
        # Traficom's depths end at the Finnish sea border (the Estonian side is drawn from
        # the foreign stand-ins below).
        # South of Porkkala they stop a few km short of it, as Traficom's seem to (the tan
        # band ben saw at zoom 10), and the dredged and unsurveyed areas are holes in them:
        # in S-57 those aren't depth areas.
        # FW_FAKE_DEPTH_SOUTH="59.92": they stop further north, away from the sea border (the
        # tan strips ben saw south of Ekenäs at zoom 9, Oct 2026).
        from .vchart import FINNISH_WATERS_M, clip_ring, lonlat_to_mercator
        cut = lonlat_to_mercator(0, float(os.environ.get("FW_FAKE_DEPTH_SOUTH") or SIM_DATA_SOUTH[2]))[1]
        lon_mid = (minx + maxx) / 2 * 180 / 20037508.342789244
        bottom = max(miny, cut) if SIM_DATA_SOUTH[0] <= lon_mid <= SIM_DATA_SOUTH[1] else miny
        outer = [list(p) for p in clip_ring(FINNISH_WATERS_M, minx, bottom, maxx, maxy)] if bottom < maxy else []
        if len(outer) < 3:
            return []
        outer.append(outer[0])
        holes = [area["geometry"]["coordinates"][0] for tag in ("dredged", "unsurveyed")
                 for area in _fake_routeing_and_land(f"tss.{tag}")]
        feats.append({"geometry": {"type": "Polygon", "coordinates": [outer] + [
            _sim_ring(lon, lat, r, b[3]) for lon, lat, r in SIM_ISLANDS] + [_sim_line(SIM_MAINLAND + SIM_MAINLAND[:1]),
                                                                              simscene.box_ring()] + holes},
            "properties": {"DRVAL1": 10, "DRVAL2": 50}})
        for d1, d2, inner, outer_s in bands:
            for lon, lat, r in SIM_ISLANDS:
                feats.append({"geometry": {"type": "Polygon", "coordinates": [
                    _sim_ring(lon, lat, r, outer_s), _sim_ring(lon, lat, r, inner)]},
                    "properties": {"DRVAL1": d1, "DRVAL2": d2}})
    elif key == "contour":
        for depth, s in ((3, SIM_BANDS[1]), (6, SIM_BANDS[2]), (10, SIM_BANDS[3])):
            for lon, lat, r in SIM_ISLANDS:
                feats.append({"geometry": {"type": "LineString", "coordinates": _sim_ring(lon, lat, r, s)},
                              "properties": {"VALDCO": depth}})
        if os.environ.get("FW_FAKE_CROWD"):
            # Small 20 m rings round single shoals all over the gulf (the clutter zoomed out).
            rnd = random.Random(5)
            for _ in range(300):
                lon, lat, r = rnd.uniform(23.7, 25.0), rnd.uniform(59.82, 59.95), rnd.uniform(60, 700)
                feats.append({"geometry": {"type": "LineString", "coordinates": _sim_ring(lon, lat, r, 1.0, 0.2)},
                              "properties": {"VALDCO": 20}})
        # Deeper contours out in the gulf, for the overview.
        for depth, lat in ((20, 59.955), (50, 59.875)):
            line = [(23.8 + i * 0.05, lat + 0.004 * math.sin(i)) for i in range(25)]
            feats.append({"geometry": {"type": "LineString", "coordinates": _sim_line(line)},
                          "properties": {"VALDCO": depth}})
    elif key == "sounding":
        # One on each 800 m square, the same whichever box asks: neighbouring blocks'
        # margins then hold the same soundings, as Traficom's real ones do (made up per box,
        # they differed, and soundings on the blocks' edges were drawn cut in half).
        from .foreign import in_finland_m
        cell = 800.0
        for cx in range(math.floor(minx / cell), math.floor(maxx / cell) + 1):
            for cy in range(math.floor(miny / cell), math.floor(maxy / cell) + 1):
                rnd = random.Random(cx * 1_000_003 + cy)
                x, y = (cx + rnd.random()) * cell, (cy + rnd.random()) * cell
                if not (minx <= x <= maxx and miny <= y <= maxy) or not in_finland_m(x, y):
                    continue  # Traficom's soundings end at the sea border too
                feats.append({"geometry": {"type": "Point", "coordinates": [x, y]},
                              "properties": {"DEPTH": round(rnd.uniform(4, 60), 1)}})
    elif key == "fline":
        feats.append({"geometry": {"type": "LineString", "coordinates": _sim_line(SIM_FAIRWAY)},
                      "properties": {"mitoitussyvays": 10.0, "jnro": 4070}})
        feats.append({"geometry": {"type": "LineString", "coordinates": _sim_line(SIM_BOAT_ROUTE)},
                      "properties": {"mitoitussyvays": 2.4, "jnro": 4007}})
        feats.append({"geometry": {"type": "LineString", "coordinates": _sim_line(SIM_SMALL_ROUTE)},
                      "properties": {"mitoitussyvays": None, "jnro": 4050}})
    elif key == "route":
        for line, vl, jnro in ((SIM_FAIRWAY, 1, 4070), (SIM_BOAT_ROUTE, 4, 4007), (SIM_SMALL_ROUTE, 6, 4050)):
            feats.append({"geometry": {"type": "LineString", "coordinates": _sim_line(line)},
                          "properties": {"vaylaluokkakoodi": vl, "jnro": jnro}})
    elif key == "farea":
        line = _sim_line(SIM_FAIRWAY)
        left = [[x, y + 700] for x, y in line]
        right = [[x, y - 700] for x, y in line][::-1]
        feats.append({"geometry": {"type": "Polygon", "coordinates": [left + right + [left[0]]]},
                      "properties": {"tyyppikoodi": 1, "mitoitussyvays": 10.0, "jnro": 4070}})
        feats.append({"geometry": {"type": "Polygon", "coordinates": [_sim_ring(24.53, 60.015, 300, 1.0, 0.05)]},
                      "properties": {"tyyppikoodi": 2, "mitoitussyvays": None, "jnro": None}})
    elif key == "restrict":
        feats.append({"geometry": {"type": "Polygon", "coordinates": [_sim_ring(24.385, 60.02, 600, 1.0, 0.1)]},
                      "properties": {"rajoitustyypit": "01", "suuruus": 10}})
    elif key == "lead":
        feats.append({"geometry": {"type": "LineString", "coordinates": _sim_line([(24.66, 59.99), (24.62, 59.975), (24.52, 59.938)])},
                      "properties": {"suunta": 234.8}})
    elif key == "sector":
        from .vchart import lonlat_to_mercator
        x, y = lonlat_to_mercator(24.62, 59.975)
        for a, b, colour in ((200, 238, "vi"), (238, 246, "v"), (246, 290, "p"), (40, 70, "v")):
            feats.append({"geometry": {"type": "Point", "coordinates": [x, y]},
                          "properties": {"alkukulma": a, "loppukulma": b, "vari": colour}})
        # Plain lights have one all-round "sector" that gives their colour.
        for lon, lat, colour in ((24.40, 60.005, "v"), (24.80, 60.020, "vi"), (24.66, 59.99, "v"), (24.70, 59.992, "v")):
            feats.append({"geometry": {"type": "Point", "coordinates": list(lonlat_to_mercator(lon, lat))},
                          "properties": {"alkukulma": 0, "loppukulma": 360, "vari": colour}})
    elif key == "aid":
        from .vchart import lonlat_to_mercator
        aids = [
            (24.80, 60.030, "Viitta", 1, "E", "Rönnskär 1"), (24.80, 60.020, "Viitta", 2, "K", "Rönnskär 2"),
            (24.70, 59.992, "Poiju", 3, "K", "Kallbåda N"), (24.55, 59.968, "Viitta", 4, "E", "Stora S"),
            (24.47, 59.958, "Viitta", 5, "E", "Porkala W"), (24.30, 59.952, "Viitta", 6, "E", "Rönn E"),
            (24.40, 60.005, "Merimajakka", 99, "K", "Porkkala majakka"),
            (24.62, 59.975, "Sektoriloisto", 99, "K", "Kallbådan"), (24.66, 59.99, "Linjamerkki", 99, "K", "Linja ylempi"),
            (24.43, 59.965, "Kummeli", 99, "E", "Kummeli"), (24.395, 60.032, "Viitta", 7, "E", "Kari"),
            (24.445, 60.0, "Viitta", 8, "E", "Turvavesi"), (24.5, 59.98, "Poiju", 9, "E", "Erikois"),
            (24.36, 59.975, "Reunamerkki", 2, "K", "Reuna"),
        ]
        if os.environ.get("FW_FAKE_CROWD"):
            # FW_FAKE_CROWD=1: lit spar buoys in pairs every 300 m along the main fairway and
            # round a harbour, as along the real coastal fairways (the piles of flares ben saw).
            for (lon0, lat0), (lon1, lat1) in zip(SIM_FAIRWAY, SIM_FAIRWAY[1:]):
                steps = int(math.hypot((lon1 - lon0) * 0.5, lat1 - lat0) * 111000 / 300)
                for i in range(steps):
                    t = i / steps
                    lon, lat = lon0 + (lon1 - lon0) * t, lat0 + (lat1 - lat0) * t
                    for side, cat in ((0.0012, 1), (-0.0012, 2)):
                        aids.append((lon, lat + side, "Viitta", cat, "K", f"Crowd {i}"))
            for i in range(24):
                a = 2 * math.pi * i / 24
                aids.append((24.53 + 0.012 * math.cos(a), 60.015 + 0.006 * math.sin(a), "Viitta", 1 + i % 2, "K", f"Harbour {i}"))
        for lon, lat, kind, cat, lit, name in aids:
            feats.append({"geometry": {"type": "MultiPoint", "coordinates": [list(lonlat_to_mercator(lon, lat))]},
                          "properties": {"turvalaitetyyppifi": kind, "navigointilajikoodi": cat,
                                         "valaistu": lit, "nimifi": name}})
    elif key == "light":
        from .vchart import lonlat_to_mercator
        for lon, lat, text in ((24.40, 60.005, "LFl(2) 15s"), (24.62, 59.975, "Iso WRG 4s"),
                               (24.66, 59.99, "Q"), (24.80, 60.020, "Fl G 3s")):
            feats.append({"geometry": {"type": "Point", "coordinates": list(lonlat_to_mercator(lon, lat))},
                          "properties": {"viralvalotunnuse": text}})
    elif key == "shore":
        feats.append({"geometry": {"type": "LineString", "coordinates": _sim_line([(24.3905, 60.0115), (24.388, 60.016)])},
                      "properties": {}})
    elif key == "rock":
        from .vchart import lonlat_to_mercator
        rnd = random.Random(int(minx) ^ int(miny) ^ 7)
        for lon, lat, r in SIM_ISLANDS:
            cx, cy = lonlat_to_mercator(lon, lat)
            for _ in range(int(r / 60)):
                a = rnd.uniform(0, 2 * math.pi)
                d = 2 * r * rnd.uniform(SIM_BANDS[0] * 1.05, SIM_BANDS[2])
                feats.append({"geometry": {"type": "Point", "coordinates": [cx + d * math.cos(a), cy + d * math.sin(a)]},
                              "properties": {"kohdeluokka": rnd.choice((38511, 38511, 38512, 38513))}})
    elif key == "rockarea":
        feats.append({"geometry": {"type": "Polygon", "coordinates": [_sim_ring(24.505, 60.005, 250, 1.0)]},
                      "properties": {"kohdeluokka": 38511}})
    elif key == "heritage":
        from .vchart import lonlat_to_mercator
        for lon, lat, site, name, cls, sub, dating, acc in SIM_HERITAGE:
            x, y = lonlat_to_mercator(lon, lat)
            if minx <= x <= maxx and miny <= y <= maxy:
                feats.append({"geometry": {"type": "Point", "coordinates": [x, y]},
                              "properties": {"mjtunnus": site, "kohdenimi": name, "_class": cls,
                                             "tyyppi": "alusten hylyt" if "hylyt" in sub else
                                             "puolustusvarustukset" if site > 2000 else sub,
                                             "vedenalainen": "e" if site > 2000 else "k",
                                             "alatyyppi": sub, "ajoitus": dating, "paikannustarkkuus": acc}})
    elif key == "wreck":
        from .vchart import lonlat_to_mercator
        for lon, lat, code in ((24.58, 60.0, 16721), (24.35, 60.0, 16722), (24.49, 59.995, 16712)):
            feats.append({"geometry": {"type": "Point", "coordinates": list(lonlat_to_mercator(lon, lat))},
                          "properties": {"kohdeluokka": code}})
    elif key == "name":
        from .vchart import lonlat_to_mercator
        names = [(24.40, 60.005, "Rönnskär", "swe", 35070), (24.40, 60.003, "Rönnskari", "fin", 35070),
                 (24.47, 60.02, "Stora Fågelskär", "swe", 35070), (24.33, 60.03, "Långholmen", "swe", 35070),
                 (24.60, 60.03, "Porkkala", "fin", 48120), (24.50, 59.94, "Porkkalanselkä", "fin", 36490),
                 (24.25, 59.995, "Kallbådan", "swe", 35070), (24.70, 60.00, "Mäkiluoto", "fin", 35070),
                 (24.44, 60.12, "Kirkkonummi", "fin", 48111), (24.60, 59.80, "Suomenlahti", "fin", 36490)]
        for lon, lat, text, lang, code in names:
            feats.append({"geometry": {"type": "Point", "coordinates": list(lonlat_to_mercator(lon, lat))},
                          "properties": {"teksti": text, "kieli": lang, "kohdeluokka": code}})
    else:
        feats = _fake_routeing_and_land(key)
    return feats


def _fake_routeing_and_land(key: str) -> list[dict]:
    """Traffic separation, harbour structures, signs and land detail for the made-up chart.
    Keys of layers with several sources come as "layer.tag"."""
    from .vchart import lonlat_to_mercator

    def area(coords, **props):
        return {"geometry": {"type": "Polygon", "coordinates": [coords]}, "properties": props}

    def line(points, **props):
        return {"geometry": {"type": "LineString", "coordinates": _sim_line(points)}, "properties": props}

    def point(lon, lat, **props):
        return {"geometry": {"type": "Point", "coordinates": list(lonlat_to_mercator(lon, lat))}, "properties": props}

    w, e = SIM_TSS_WEST, SIM_TSS_EAST
    if key == "tss.lane":
        return [area(_sim_box(w, SIM_LANE_NORTH[0], e, SIM_LANE_NORTH[1]), ORIENT=270),
                area(_sim_box(w, SIM_LANE_SOUTH[0], e, SIM_LANE_SOUTH[1]), ORIENT=90)]
    if key == "tss.zone":  # both of Traficom's spellings have it: kept once
        return [area(_sim_box(w + 0.05, SIM_TSS_ZONE[0], e, SIM_TSS_ZONE[1]))]
    if key == "tss.prec":
        return [area(_sim_ring(e + 0.07, 59.8975, 1600, 1.0, 0.0))]
    if key == "tss.dredged":
        return [area(_sim_box(24.405, 60.0625, 24.425, 60.068), DRVAL1=4.5)]
    if key == "tss.unsurveyed":
        return [area(_sim_ring(24.75, 60.05, 400, 1.0, 0.1))]
    if key == "tssline.sep":
        return [line([(w, SIM_TSS_ZONE[0] + 0.0075), (w + 0.05, SIM_TSS_ZONE[0] + 0.0075)])]
    if key == "tssline.bnd":
        return [line([(w, SIM_LANE_NORTH[1]), (e, SIM_LANE_NORTH[1])]), line([(w, SIM_LANE_SOUTH[0]), (e, SIM_LANE_SOUTH[0])])]
    if key == "tssline.vts":
        return [area(_sim_box(23.6, 59.7, 25.2, 60.25), OBJNAM="Helsinki VTS")]
    if key == "tssline.call":
        return [line([(24.30, 59.93), (24.30, 59.965)])]
    if key == "pilot":
        return [point(24.62, 59.95, OBJNAM="Porkkala")]
    if key == "call":
        return [point(24.30, 59.947, OBJNAM="Porkkala", COMCHA="71", ORIENT=180)]
    if key == "pier.pontoon":
        return [line([(24.400, 60.0732), (24.400, 60.0712)]),
                area(_sim_box(24.4035, 60.0722, 24.4045, 60.0716))]
    if key == "pier.berth":
        return [line([(24.392, 60.0716), (24.396, 60.0717)])]
    if key == "sign":
        return [point(24.395, 60.034, vlmlajityyppi=11, vlmtyyppi="Nopeusrajoitus", rajoitusarvo=10,
                      nimifi="Porkkalan salmi"),
                point(24.45, 60.002, vlmlajityyppi=13, vlmtyyppi="Aallokon aiheuttamisen kielto", rajoitusarvo=0,
                      nimifi=None),
                point(24.475, 60.032, vlmlajityyppi=6, vlmtyyppi="Ankkurin käyttökielto", rajoitusarvo=None,
                      nimifi="Rönnskär")]
    if key == "lake.lake":
        return [area(_sim_ring(24.30, 60.16, 700, 1.0))]
    if key == "lake.river":
        return [area(_sim_box(24.495, 60.10, 24.50, 60.16))]
    if key == "height":
        feats = []
        for lon, lat, r in SIM_ISLANDS:  # islands rise 5 m a ring
            for i, s in enumerate((0.75, 0.5, 0.25)[:max(1, int(r // 400))]):
                feats.append(line_ring(lon, lat, r, s, korkeusarvo=5 * (i + 1)))
        for i, m in enumerate(range(10, 70, 5)):  # the mast hill on the mainland
            feats.append(line_ring(24.43, 60.11, 1800 - 130 * i, 1.0, korkeusarvo=m))
        return feats
    if key == "road":
        return [line([(23.96, 60.125), (24.30, 60.12), (24.45, 60.13), (24.61, 60.14)], kohdeluokka=12121),
                line([(24.40, 60.125), (24.405, 60.10), (24.40, 60.076)], kohdeluokka=12141),
                line([(24.392, 60.0), (24.41, 60.012)], kohdeluokka=12313),
                line([(24.40, 60.076), (24.40, 60.03)], kohdeluokka=12312)]  # an ice road: not drawn
    if key == "rail":
        return [line([(23.96, 60.20), (24.61, 60.215)], kohdeluokka=14111)]
    if key == "building":
        feats = []
        for i in range(24):  # houses along the shore
            lon, lat = 24.34 + 0.007 * i, 60.089 + 0.003 * math.sin(i)
            feats.append(area(_sim_building(lon, lat, 6 + (i % 4) * 4, 5 + (i % 3) * 3), kohdeluokka=42211))
        feats.append(area(_sim_building(24.395, 60.0755, 80, 50), kohdeluokka=42241))  # a harbour shed
        feats.append(area(_sim_building(24.45, 60.122, 15, 10), kohdeluokka=42270))  # the church
        feats.append(area(_sim_building(24.40, 60.006, 5, 4), kohdeluokka=42231))  # a cabin on Rönnskär
        return feats
    if key.startswith("landmark."):
        kind = key.split(".")[1]
        return [point(lon, lat, korkeus=h) for lon, lat, k, h in SIM_LANDMARKS if k == kind]
    if key.startswith("markh."):
        kind = key.split(".")[1]
        return [point(lon, lat, korkeusarvo=h) for lon, lat, k, h in SIM_HEIGHT_LABELS if k == kind]
    return []


def line_ring(lon: float, lat: float, radius: float, scale: float, **props) -> dict:
    return {"geometry": {"type": "LineString", "coordinates": _sim_ring(lon, lat, radius, scale, 0.15)},
            "properties": props}


fake_chart_layer.catalog = fake_chart_catalog
# Outside Finnish waters: a made-up depth model and OpenStreetMap (see foreign.py).
from .simforeign import fake_dtm as _fake_dtm, fake_osm as _fake_osm  # noqa: E402
fake_chart_layer.foreign_dtm = _fake_dtm
fake_chart_layer.foreign_osm = _fake_osm
