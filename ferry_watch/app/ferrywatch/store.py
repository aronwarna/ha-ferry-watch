"""SQLite storage for ships, positions, voyages and vessel metadata.

Volumes are tiny (a few rows a minute), so plain synchronous sqlite3 on the
event loop is fine.
"""

from __future__ import annotations

import json
import sqlite3
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Iterable

SCHEMA = """
CREATE TABLE IF NOT EXISTS ships (
    mmsi INTEGER PRIMARY KEY,
    name TEXT NOT NULL,
    color TEXT NOT NULL,
    wiki TEXT,
    auto_resolve INTEGER NOT NULL DEFAULT 0,
    added_ts INTEGER NOT NULL
);
CREATE TABLE IF NOT EXISTS positions (
    mmsi INTEGER NOT NULL,
    ts INTEGER NOT NULL,
    lat REAL NOT NULL,
    lon REAL NOT NULL,
    sog REAL,
    cog REAL,
    heading INTEGER
);
CREATE INDEX IF NOT EXISTS positions_mmsi_ts ON positions (mmsi, ts);
CREATE TABLE IF NOT EXISTS voyages (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    mmsi INTEGER NOT NULL,
    start_ts INTEGER NOT NULL,
    from_port TEXT
);
CREATE INDEX IF NOT EXISTS voyages_mmsi_start ON voyages (mmsi, start_ts);
CREATE TABLE IF NOT EXISTS meta (
    mmsi INTEGER PRIMARY KEY,
    name TEXT,
    destination TEXT,
    imo INTEGER,
    call_sign TEXT,
    ship_type INTEGER,
    updated_ts INTEGER
);
CREATE TABLE IF NOT EXISTS zones (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    name TEXT NOT NULL,
    role TEXT NOT NULL,
    shape TEXT NOT NULL,
    points TEXT NOT NULL,
    created_ts INTEGER NOT NULL
);
CREATE TABLE IF NOT EXISTS passages (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    mmsi INTEGER NOT NULL,
    ts INTEGER NOT NULL,
    route TEXT NOT NULL,
    direction TEXT NOT NULL,
    zone_id INTEGER,
    lat REAL,
    lon REAL,
    sog REAL,
    notified INTEGER NOT NULL DEFAULT 0,
    note TEXT
);
CREATE INDEX IF NOT EXISTS passages_mmsi_route_ts ON passages (mmsi, route, ts);
CREATE INDEX IF NOT EXISTS passages_ts ON passages (ts);
CREATE TABLE IF NOT EXISTS kv (
    key TEXT PRIMARY KEY,
    value TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS vessels (
    mmsi INTEGER PRIMARY KEY,
    name TEXT,
    norm TEXT,
    type INTEGER,
    length INTEGER,
    destination TEXT,
    updated INTEGER
);
CREATE INDEX IF NOT EXISTS vessels_norm ON vessels (norm);
-- Sea ice on the inner route, one row per winter day (see ice.py).
CREATE TABLE IF NOT EXISTS ice_days (
    day TEXT PRIMARY KEY,
    checked_ts INTEGER NOT NULL,
    state TEXT,
    conc REAL,
    thick_cm REAL,
    thick_ts INTEGER,
    snow_cm REAL
);
"""

# Columns added after the first release: (table, column, type).
ADDED_COLUMNS = [
    ("passages", "wind_ms", "REAL"),
    ("passages", "gust_ms", "REAL"),
    ("passages", "wind_dir", "REAL"),
    ("passages", "water_c", "REAL"),
    ("passages", "vis_km", "REAL"),
    ("passages", "ice", "TEXT"),
    ("passages", "ice_cm", "REAL"),
    ("passages", "ice_conc", "REAL"),
    # When the ship passed its route's timing place off Porkkala on that passage (inner:
    # between Utterböte and Östra Styrskär; outer: the meridian), for the stats.
    ("passages", "porkkala_ts", "INTEGER"),
    ("meta", "eta_ts", "INTEGER"),
    ("meta", "draught", "REAL"),
    ("vessels", "imo", "INTEGER"),
]


@dataclass
class Position:
    mmsi: int
    ts: int
    lat: float
    lon: float
    sog: float | None = None
    cog: float | None = None
    heading: int | None = None

    def as_dict(self) -> dict[str, Any]:
        return {
            "mmsi": self.mmsi,
            "ts": self.ts,
            "lat": self.lat,
            "lon": self.lon,
            "sog": self.sog,
            "cog": self.cog,
            "heading": self.heading,
        }


class Store:
    def __init__(self, path: Path | str):
        self.path = Path(path)
        self.db = sqlite3.connect(str(self.path), check_same_thread=False)
        self.db.row_factory = sqlite3.Row
        self.db.execute("PRAGMA journal_mode=WAL")
        self.db.execute("PRAGMA synchronous=NORMAL")
        # RAM: a 2 MB page cache (SQLite's usual, said outright), sorting and grouping for the
        # stats on disk rather than in memory, and all of SQLite held under 8 MB.
        self.db.execute("PRAGMA cache_size=-2000")
        self.db.execute("PRAGMA temp_store=FILE")
        self.db.execute("PRAGMA soft_heap_limit=8000000")
        self.db.executescript(SCHEMA)
        for table, column, kind in ADDED_COLUMNS:
            have = {row[1] for row in self.db.execute(f"PRAGMA table_info({table})")}
            if column not in have:
                self.db.execute(f"ALTER TABLE {table} ADD COLUMN {column} {kind}")
        self.db.commit()

    def close(self) -> None:
        self.db.close()

    # --- ships -----------------------------------------------------------

    def ships(self) -> list[dict[str, Any]]:
        rows = self.db.execute("SELECT * FROM ships ORDER BY added_ts, rowid").fetchall()
        return [dict(r) for r in rows]

    def ship(self, mmsi: int) -> dict[str, Any] | None:
        row = self.db.execute("SELECT * FROM ships WHERE mmsi = ?", (mmsi,)).fetchone()
        return dict(row) if row else None

    def add_ship(self, mmsi: int, name: str, color: str, wiki: str | None = None,
                 auto_resolve: bool = False) -> None:
        self.db.execute(
            "INSERT OR IGNORE INTO ships (mmsi, name, color, wiki, auto_resolve, added_ts) "
            "VALUES (?, ?, ?, ?, ?, ?)",
            (mmsi, name, color, wiki, int(auto_resolve), int(time.time())),
        )
        self.db.commit()

    def remove_ship(self, mmsi: int) -> None:
        ship = self.ship(mmsi)
        if ship:
            # Keep the name and colour so its passages still show up in the stats.
            former = self.kv_get("former_ships", {})
            former[str(mmsi)] = {"name": ship["name"], "color": ship["color"]}
            self.kv_set("former_ships", former)
        self.db.execute("DELETE FROM ships WHERE mmsi = ?", (mmsi,))
        self.db.commit()

    # Ships that never send phone alerts. The four ferries alert; ships added later don't
    # until their Alerts switch is turned on.
    def alerts_on(self, mmsi: int) -> bool:
        return mmsi not in self.kv_get("quiet_ships", [])

    def set_alerts(self, mmsi: int, on: bool) -> None:
        quiet = set(self.kv_get("quiet_ships", []))
        if on:
            quiet.discard(mmsi)
        else:
            quiet.add(mmsi)
        self.kv_set("quiet_ships", sorted(quiet))

    def change_mmsi(self, old: int, new: int) -> None:
        """Move a ship and its history to a new MMSI (after a re-flag)."""
        with self.db:
            for table in ("ships", "positions", "voyages", "passages"):
                self.db.execute(f"UPDATE {table} SET mmsi = ? WHERE mmsi = ?", (new, old))
            self.db.execute("UPDATE ships SET auto_resolve = 0 WHERE mmsi = ?", (new,))
        if not self.alerts_on(old):
            self.set_alerts(old, True)
            self.set_alerts(new, False)

    # --- positions -------------------------------------------------------

    def insert_position(self, p: Position) -> None:
        self.db.execute(
            "INSERT INTO positions (mmsi, ts, lat, lon, sog, cog, heading) VALUES (?, ?, ?, ?, ?, ?, ?)",
            (p.mmsi, p.ts, p.lat, p.lon, p.sog, p.cog, p.heading),
        )
        self.db.commit()
        self._counted(1)

    def last_position(self, mmsi: int) -> Position | None:
        row = self.db.execute(
            "SELECT * FROM positions WHERE mmsi = ? ORDER BY ts DESC LIMIT 1", (mmsi,)
        ).fetchone()
        return Position(**dict(row)) if row else None

    def first_position_ts(self, mmsi: int) -> int | None:
        row = self.db.execute("SELECT MIN(ts) FROM positions WHERE mmsi = ?", (mmsi,)).fetchone()
        return row[0] if row else None

    def track(self, mmsi: int, since_ts: int, until_ts: int | None = None,
              speed: bool = False) -> list[list[float]]:
        """Positions as compact [lat, lon, ts] triples, oldest first; with speed, [lat, lon, ts, sog]."""
        if until_ts is None:
            until_ts = 2**62
        rows = self.db.execute(
            "SELECT lat, lon, ts, sog FROM positions WHERE mmsi = ? AND ts >= ? AND ts <= ? ORDER BY ts",
            (mmsi, since_ts, until_ts),
        ).fetchall()
        return [list(r) if speed else [r[0], r[1], r[2]] for r in rows]

    def voyage_around(self, mmsi: int, ts: int, stop_speed: float, max_span: int,
                      min_stop: int) -> tuple[int, int]:
        """The trip around ts, port to port: from the end of the last stop of at least
        min_stop seconds before it to the start of the first one after it, at most max_span
        either side. Shorter stops (a call at Mariehamn on the way) don't end the trip."""
        rows = self.db.execute(
            "SELECT ts, sog FROM positions WHERE mmsi = ? AND ts >= ? AND ts <= ? ORDER BY ts",
            (mmsi, ts - max_span, ts + max_span),
        ).fetchall()
        # Stops as [first stopped ts, last stopped ts, first moving ts after (or None)].
        stops: list[list] = []
        for t, sog in rows:
            stopped = sog is not None and sog < stop_speed
            if stopped:
                if stops and stops[-1][2] is None:
                    stops[-1][1] = t
                else:
                    stops.append([t, t, None])
            elif sog is not None and stops and stops[-1][2] is None:
                stops[-1][2] = t
        start, end = ts - max_span, ts + max_span
        for first, last, moved in stops:
            long = (moved if moved is not None else ts + max_span) - first >= min_stop
            if not long:
                continue
            if last < ts:
                start = last
            elif first > ts and end == ts + max_span:
                end = first
        return start, end

    def stopped_since(self, mmsi: int, stop_speed: float) -> int | None:
        """Start of the stop the ship is currently in, or None if it is moving."""
        last_moving = self.db.execute(
            "SELECT MAX(ts) FROM positions WHERE mmsi = ? AND sog >= ?", (mmsi, stop_speed)
        ).fetchone()[0]
        row = self.db.execute(
            "SELECT MIN(ts) FROM positions WHERE mmsi = ? AND ts > ?", (mmsi, last_moving or 0)
        ).fetchone()
        return row[0] if row else None

    def prune(self, older_than_ts: int) -> int:
        cur = self.db.execute("DELETE FROM positions WHERE ts < ?", (older_than_ts,))
        self.db.commit()
        self._counted(-cur.rowcount)
        return cur.rowcount

    def prune_untracked(self, older_than_ts: int) -> int:
        """Remove old history of ships that aren't configured (fleet ships): they only
        need their current voyage."""
        untracked = "mmsi NOT IN (SELECT mmsi FROM ships)"
        cur = self.db.execute(f"DELETE FROM positions WHERE ts < ? AND {untracked}", (older_than_ts,))
        self.db.execute(f"DELETE FROM voyages WHERE start_ts < ? AND {untracked}", (older_than_ts,))
        self.db.commit()
        self._counted(-cur.rowcount)
        return cur.rowcount

    def position_count(self) -> int:
        """Counting means reading the whole table (a million rows after 60 days, a second or
        more on the NAS, on the main loop), so it is counted once and then kept up to date as
        rows come and go (counted again once a day): Settings shows it on every refresh."""
        now = time.monotonic()
        kept = getattr(self, "_count_kept", None)
        if kept and now - kept[0] < 86400:
            return kept[1]
        n = self.db.execute("SELECT COUNT(*) FROM positions").fetchone()[0]
        self._count_kept = [now, n]
        return n

    def _counted(self, change: int) -> None:
        kept = getattr(self, "_count_kept", None)
        if kept:
            kept[1] = max(0, kept[1] + change)

    # --- voyages ---------------------------------------------------------

    def start_voyage(self, mmsi: int, start_ts: int, from_port: str | None) -> None:
        self.db.execute(
            "INSERT INTO voyages (mmsi, start_ts, from_port) VALUES (?, ?, ?)",
            (mmsi, start_ts, from_port),
        )
        self.db.commit()

    def voyages_from(self, mmsi: int, port: str, since_ts: int) -> int:
        """How many voyages the ship started from a port since a time."""
        return self.db.execute(
            "SELECT COUNT(*) FROM voyages WHERE mmsi = ? AND from_port = ? AND start_ts >= ?",
            (mmsi, port, since_ts),
        ).fetchone()[0]

    def current_voyage(self, mmsi: int) -> dict[str, Any] | None:
        row = self.db.execute(
            "SELECT * FROM voyages WHERE mmsi = ? ORDER BY start_ts DESC LIMIT 1", (mmsi,)
        ).fetchone()
        return dict(row) if row else None

    # --- metadata --------------------------------------------------------

    def upsert_meta(self, mmsi: int, meta: dict[str, Any]) -> None:
        self.db.execute(
            "INSERT INTO meta (mmsi, name, destination, imo, call_sign, ship_type, updated_ts, eta_ts, draught) "
            "VALUES (:mmsi, :name, :destination, :imo, :call_sign, :ship_type, :updated_ts, :eta_ts, :draught) "
            "ON CONFLICT(mmsi) DO UPDATE SET name=excluded.name, destination=excluded.destination, "
            "imo=excluded.imo, call_sign=excluded.call_sign, ship_type=excluded.ship_type, "
            "updated_ts=excluded.updated_ts, eta_ts=excluded.eta_ts, draught=excluded.draught",
            {
                "mmsi": mmsi,
                "name": meta.get("name"),
                "destination": meta.get("destination"),
                "imo": meta.get("imo"),
                "call_sign": meta.get("call_sign"),
                "ship_type": meta.get("ship_type"),
                "updated_ts": meta.get("updated_ts") or int(time.time()),
                "eta_ts": meta.get("eta_ts"),
                "draught": meta.get("draught"),
            },
        )
        self.db.commit()

    def meta(self, mmsi: int) -> dict[str, Any] | None:
        row = self.db.execute("SELECT * FROM meta WHERE mmsi = ?", (mmsi,)).fetchone()
        return dict(row) if row else None

    # --- zones -----------------------------------------------------------

    @staticmethod
    def _zone(row: sqlite3.Row) -> dict[str, Any]:
        zone = dict(row)
        zone["points"] = json.loads(zone["points"])
        return zone

    def zones(self) -> list[dict[str, Any]]:
        rows = self.db.execute("SELECT * FROM zones ORDER BY id").fetchall()
        return [self._zone(r) for r in rows]

    def zone(self, zone_id: int) -> dict[str, Any] | None:
        row = self.db.execute("SELECT * FROM zones WHERE id = ?", (zone_id,)).fetchone()
        return self._zone(row) if row else None

    def add_zone(self, name: str, role: str, shape: str, points: list[list[float]]) -> int:
        cur = self.db.execute(
            "INSERT INTO zones (name, role, shape, points, created_ts) VALUES (?, ?, ?, ?, ?)",
            (name, role, shape, json.dumps(points), int(time.time())),
        )
        self.db.commit()
        return cur.lastrowid

    def update_zone(self, zone_id: int, name: str, points: list[list[float]]) -> None:
        self.db.execute("UPDATE zones SET name = ?, points = ? WHERE id = ?",
                        (name, json.dumps(points), zone_id))
        self.db.commit()

    def delete_zone(self, zone_id: int) -> None:
        self.db.execute("DELETE FROM zones WHERE id = ?", (zone_id,))
        self.db.commit()

    # --- passages --------------------------------------------------------

    def add_passage(self, p: dict[str, Any]) -> int:
        cur = self.db.execute(
            "INSERT INTO passages (mmsi, ts, route, direction, zone_id, lat, lon, sog) "
            "VALUES (:mmsi, :ts, :route, :direction, :zone_id, :lat, :lon, :sog)",
            p,
        )
        self.db.commit()
        return cur.lastrowid

    def set_passage_result(self, passage_id: int, notified: bool, note: str) -> None:
        self.db.execute("UPDATE passages SET notified = ?, note = ? WHERE id = ?",
                        (int(notified), note, passage_id))
        self.db.commit()

    def passages_unhandled(self, since_ts: int) -> list[dict[str, Any]]:
        """Passages since a time that nothing was decided about: the app stopped while
        their alert was on its way."""
        return [dict(r) for r in self.db.execute(
            "SELECT * FROM passages WHERE ts >= ? AND note IS NULL ORDER BY ts", (since_ts,))]

    def set_passage_wind(self, passage_id: int, wind_ms: float | None, gust_ms: float | None,
                         wind_dir: float | None) -> None:
        self.db.execute("UPDATE passages SET wind_ms = ?, gust_ms = ?, wind_dir = ? WHERE id = ?",
                        (wind_ms, gust_ms, wind_dir, passage_id))
        self.db.commit()

    PASSAGE_CONDITIONS = ("wind_ms", "gust_ms", "wind_dir", "water_c", "vis_km", "ice", "ice_cm", "ice_conc")

    def set_passage_conditions(self, passage_id: int, **values: Any) -> None:
        """Weather and ice at the time of a passage (any of PASSAGE_CONDITIONS)."""
        cols = [c for c in values if c in self.PASSAGE_CONDITIONS]
        if cols:
            self.db.execute(f"UPDATE passages SET {', '.join(f'{c} = ?' for c in cols)} WHERE id = ?",
                            (*(values[c] for c in cols), passage_id))
            self.db.commit()

    def delete_auto_outer(self, mmsi: int, since_ts: int) -> int:
        """Drop the ship's outer passages at the Porkkala meridian since a time: an inner
        passage just showed it took the inner route after all."""
        cur = self.db.execute("DELETE FROM passages WHERE mmsi = ? AND route = 'outer' AND zone_id = 0 AND ts >= ?",
                              (mmsi, since_ts))
        self.db.commit()
        return cur.rowcount

    def set_porkkala_ts(self, passage_id: int, ts: int) -> None:
        self.db.execute("UPDATE passages SET porkkala_ts = ? WHERE id = ?", (ts, passage_id))
        self.db.commit()

    def passage_without_porkkala(self, mmsi: int, since_ts: int) -> dict[str, Any] | None:
        """The ship's latest passage since a time not yet timed at its timing place."""
        row = self.db.execute("SELECT * FROM passages WHERE mmsi = ? AND ts >= ? AND porkkala_ts IS NULL "
                              "ORDER BY ts DESC LIMIT 1", (mmsi, since_ts)).fetchone()
        return dict(row) if row else None

    def passages_to_time(self, since_ts: int) -> list[dict[str, Any]]:
        """Passages since a time with no timing-place time yet, and every inner one."""
        return [dict(r) for r in self.db.execute(
            "SELECT id, mmsi, ts, route, porkkala_ts FROM passages WHERE ts >= ? "
            "AND (porkkala_ts IS NULL OR route = 'inner') ORDER BY ts", (since_ts,))]

    def recent_passages_for(self, mmsi: int, limit: int = 12) -> list[dict[str, Any]]:
        """Latest passages at the route lines, the ship's own first, then the other ships'
        (for predictions); outer passages at the Porkkala meridian (zone 0) aren't lines."""
        rows = self.db.execute(
            "SELECT * FROM passages WHERE zone_id IS NOT 0 ORDER BY mmsi = ? DESC, ts DESC LIMIT ?", (mmsi, limit)
        ).fetchall()
        return [dict(r) for r in rows]

    def count_passages(self, mmsi: int, route: str, direction: str, since_ts: int) -> int:
        return self.db.execute(
            "SELECT COUNT(*) FROM passages WHERE mmsi = ? AND route = ? AND direction = ? AND ts >= ?",
            (mmsi, route, direction, since_ts),
        ).fetchone()[0]

    def passages_since(self, ts: int, limit: int = 60) -> list[list]:
        """Passages off Porkkala since ts, oldest first, compact for the panel's "Today":
        [time at the timing place (or crossing), mmsi, route, direction]."""
        rows = self.db.execute(
            "SELECT COALESCE(porkkala_ts, ts), mmsi, route, direction FROM passages "
            "WHERE ts >= ? AND route IN ('inner', 'outer') ORDER BY ts DESC LIMIT ?", (ts, limit)).fetchall()
        return [list(r) for r in reversed(rows)]

    def latest_passage(self, mmsi: int) -> dict[str, Any] | None:
        """The ship's newest passage off Porkkala, either route: {ts, route, direction, porkkala_ts}."""
        row = self.db.execute(
            "SELECT ts, route, direction, porkkala_ts FROM passages WHERE mmsi = ? ORDER BY ts DESC LIMIT 1", (mmsi,)
        ).fetchone()
        return dict(row) if row else None

    def last_passage(self, mmsi: int, route: str) -> dict[str, Any] | None:
        row = self.db.execute(
            "SELECT * FROM passages WHERE mmsi = ? AND route = ? ORDER BY ts DESC LIMIT 1", (mmsi, route)
        ).fetchone()
        return dict(row) if row else None

    def passages(self, limit: int = 50, route: str | None = None, direction: str | None = None,
                 before_ts: int | None = None, since_ts: int | None = None,
                 mmsis: list[int] | None = None, offset: int = 0) -> list[dict[str, Any]]:
        sql, args = "SELECT * FROM passages WHERE 1=1", []
        if mmsis:
            sql += f" AND mmsi IN ({','.join('?' * len(mmsis))})"
            args.extend(mmsis)
        if since_ts is not None:
            sql += " AND ts >= ?"
            args.append(since_ts)
        if route:
            sql += " AND route = ?"
            args.append(route)
        if direction:
            sql += " AND direction = ?"
            args.append(direction)
        if before_ts is not None:
            sql += " AND ts < ?"
            args.append(before_ts)
        sql += " ORDER BY ts DESC LIMIT ? OFFSET ?"
        args.extend((limit, max(0, offset)))
        return [dict(r) for r in self.db.execute(sql, args).fetchall()]

    def passage_rows(self) -> list[tuple]:
        """Every passage as (ts, mmsi, route, direction, wind_ms, wind_dir, ice, notified,
        speed in knots, time at its timing place off Porkkala), oldest first, for the stats."""
        return [tuple(r) for r in self.db.execute(
            "SELECT ts, mmsi, route, direction, round(wind_ms, 1), round(wind_dir), ice, notified, round(sog, 1), "
            "porkkala_ts "
            "FROM passages ORDER BY ts").fetchall()]

    # --- sea ice -----------------------------------------------------------

    def set_ice_day(self, row: dict[str, Any]) -> None:
        self.db.execute("INSERT OR REPLACE INTO ice_days (day, checked_ts, state, conc, thick_cm, thick_ts, snow_cm) "
                        "VALUES (:day, :checked_ts, :state, :conc, :thick_cm, :thick_ts, :snow_cm)", row)
        self.db.commit()

    def ice_day(self, day: str) -> dict[str, Any] | None:
        row = self.db.execute("SELECT * FROM ice_days WHERE day = ?", (day,)).fetchone()
        return dict(row) if row else None

    # --- vessel directory ------------------------------------------------
    # Digitraffic's list of every vessel seen in Finnish waters, refreshed daily. Kept here
    # rather than in memory, for ship search and for naming the ships in "Other ships".

    def replace_vessels(self, rows: Iterable[tuple]) -> int:
        """Replace the directory with (mmsi, name, norm, type, length, destination, updated[, imo])
        rows. They may come from a generator; nothing changes if it fails part way."""
        padded = (tuple(r) + (None,) * (8 - len(r)) for r in rows)
        with self.db:
            self.db.execute("DELETE FROM vessels")
            cur = self.db.executemany(
                "INSERT OR REPLACE INTO vessels (mmsi, name, norm, type, length, destination, updated, imo) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?)", padded)
        return cur.rowcount

    def vessel_imos_known(self) -> bool:
        """Whether the directory was read since IMO numbers were kept (0.33.0)."""
        return self.db.execute("SELECT 1 FROM vessels WHERE imo IS NOT NULL LIMIT 1").fetchone() is not None

    def vessel_count(self) -> int:
        return self.db.execute("SELECT COUNT(*) FROM vessels").fetchone()[0]

    def search_vessels(self, norm: str, limit: int = 15) -> list[dict[str, Any]]:
        """Vessels whose normalised name contains `norm` (or whose MMSI starts with it):
        exact matches first, then names starting with it."""
        if not norm:
            return []
        like = norm.replace("!", "!!").replace("%", "!%").replace("_", "!_")
        sql = "SELECT mmsi, name, type, length, destination, imo FROM vessels WHERE norm LIKE ? ESCAPE '!'"
        args: list[Any] = [f"%{like}%"]
        if norm.isdigit():
            sql += " OR CAST(mmsi AS TEXT) LIKE ?"
            args.append(f"{norm}%")
        sql += " ORDER BY norm = ? DESC, norm LIKE ? ESCAPE '!' DESC, norm LIMIT ?"
        args += [norm, f"{like}%", limit]
        return [dict(r) for r in self.db.execute(sql, args).fetchall()]

    def vessels_by_imo(self, imo: int) -> list[dict[str, Any]]:
        """Directory rows with this IMO number (one ship, sometimes under an old MMSI too)."""
        return [dict(r) for r in self.db.execute(
            "SELECT mmsi, name, type, length, destination, imo FROM vessels WHERE imo = ? ORDER BY updated DESC LIMIT 3",
            (imo,)).fetchall()]

    def vessels_named(self, norm: str) -> list[int]:
        return [r[0] for r in self.db.execute("SELECT mmsi FROM vessels WHERE norm = ?", (norm,))]

    def vessel_info(self, mmsis: Iterable[int]) -> dict[int, dict[str, Any]]:
        mmsis = list(mmsis)
        out: dict[int, dict[str, Any]] = {}
        for i in range(0, len(mmsis), 500):
            chunk = mmsis[i:i + 500]
            rows = self.db.execute(
                "SELECT mmsi, name, type, length, destination, imo FROM vessels "
                f"WHERE mmsi IN ({','.join('?' * len(chunk))})", chunk).fetchall()
            out.update({r["mmsi"]: dict(r) for r in rows})
        return out

    # --- key/value -------------------------------------------------------

    def kv_get(self, key: str, default: Any = None) -> Any:
        row = self.db.execute("SELECT value FROM kv WHERE key = ?", (key,)).fetchone()
        return json.loads(row[0]) if row else default

    def kv_set(self, key: str, value: Any) -> None:
        self.db.execute(
            "INSERT INTO kv (key, value) VALUES (?, ?) ON CONFLICT(key) DO UPDATE SET value=excluded.value",
            (key, json.dumps(value)),
        )
        self.db.commit()
