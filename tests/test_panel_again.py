"""0.85.15: the panel catches up by itself after a phone's sleep, a restart of the app or a
spell without network: the live connection (static/live.js) and what couldn't be fetched
(static/again.js), both under Node with a clock of their own, and the app's part in it."""

import asyncio
import json
import shutil
import subprocess
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from aiohttp.test_utils import TestClient, TestServer
from test_tilecache import FakeResponse, FakeSession

import ferrywatch.web as webmod
from ferrywatch import diskfiles, mapsources
from ferrywatch.tilecache import TileCache

STATIC = Path(__file__).resolve().parents[1] / "ferry_watch" / "app" / "ferrywatch" / "static"
NODE = shutil.which("node")
needs_node = pytest.mark.skipif(NODE is None, reason="needs Node")

CLOCK = r"""
let now = 1e12, ids = 0;
const timers = new Map();
const clock = {
  Date: { now: () => now },
  setTimeout: (fn, ms = 0) => { timers.set(++ids, { at: now + ms, fn }); return ids; },
  clearTimeout: (id) => { timers.delete(id); },
};
const settle = () => new Promise((resolve) => setImmediate(resolve));
async function pass(seconds) {
  const end = now + seconds * 1000;
  await settle();
  for (;;) {
    const next = [...timers].filter(([, t]) => t.at <= end).sort((a, b) => a[1].at - b[1].at || a[0] - b[0])[0];
    if (!next) break;
    timers.delete(next[0]);
    now = Math.max(now, next[1].at);
    next[1].fn();
    await settle();
  }
  now = end;
  await settle();
}
const out = {};
"""

AGAIN = CLOCK + r"""
globalThis.setTimeout = clock.setTimeout;
globalThis.clearTimeout = clock.clearTimeout;
Date.now = clock.Date.now;
let hook;
globalThis.L = { GridLayer: { addInitHook: (fn) => { hook = fn; } } };
const A = require(process.argv[1]);
const start = now, at = () => (now - start) / 1000;

function layer(options = {}) {
  const heard = {};
  const l = { options, _map: {}, on(types, fn) { for (const t of types.split(" ")) (heard[t] ||= []).push(fn); },
    say(type, tile) { for (const fn of heard[type] || []) fn({ tile }); } };
  hook.call(l);
  return l;
}
// A square's picture, which notes when it is asked for and fails (at once) while `bad`.
function picture(l) {
  const t = { tagName: "IMG", isConnected: true, bad: true, asked: [], getAttribute: () => "api/tile/1" };
  Object.defineProperty(t, "src", { set(v) { t.asked.push(at()); setImmediate(() => l.say(t.bad ? "tileerror" : "tileload", t)); } });
  return t;
}
(async () => {
  const l = layer(), a = picture(l), b = picture(l), gone = picture(l);
  for (const t of [a, b, gone]) t.src = "api/tile/1";
  await settle();
  b.bad = false; // comes the next time it is asked for
  gone.isConnected = false; // the map has moved away from it
  await pass(600);
  out.waits = a.asked.splice(0); out.came = b.asked.splice(0); out.gone = gone.asked;
  A.all(); // the app is back, but this square still fails: new tries
  await pass(30);
  out.back = a.asked.splice(0).map((s) => s - 600); out.cameBack = b.asked.length;
  a.bad = false;
  A.all();
  await pass(600);
  A.all();
  await pass(600);
  out.done = a.asked.length;

  // A square that is drawn has its own way; a layer can have its own waits.
  const own = layer({ againMs: [1000, 2000] }), t0 = at(), drawn = { tagName: "CANVAS", isConnected: true, asked: [] };
  drawn._again = () => { drawn.asked.push(at() - t0); setImmediate(() => own.say("tileerror", drawn)); };
  own.say("tileerror", drawn);
  own.say("tileerror", { tagName: "CANVAS", isConnected: true }); // one without: left alone
  await pass(60);
  out.own = drawn.asked;
  own._map = null; // switched off
  A.all();
  await pass(60);
  out.off = drawn.asked.length;

  // A load: run again until it no longer says that it failed.
  const t1 = at(), runs = [];
  let fails = 2;
  const load = async () => { runs.push(at() - t1); await settle(); if (fails-- > 0) A.later(load); };
  await load();
  await pass(600);
  out.load = runs.splice(0);
  A.all();
  await pass(600);
  out.loadDone = runs.length;
  console.log(JSON.stringify(out));
})();
"""

LIVE = CLOCK + r"""
const F = require(process.argv[1]);
const socks = [];
class WebSocket {
  static OPEN = 1;
  constructor(url) { this.url = url; this.readyState = 0; this.sent = []; this.at = now; socks.push(this); }
  open() { this.readyState = 1; this.onopen(); }
  say(msg) { this.onmessage({ data: JSON.stringify(msg) }); }
  send(text) { this.sent.push(text); if (this.answers) setImmediate(() => this.say({ type: "pong" })); }
  close() { this.asked = true; if (!this.dead) this.lose(); } // a dead one never says that it closed
  lose() { this.readyState = 3; this.onclose(); }
}
const document = { hidden: false };
const said = [];
const live = F.start("ws://nas/api/ws", { open: () => said.push("open"), change: () => said.push(live.isOpen ? "live" : "lost"),
  message: (m) => said.push(m.type) }, { ...clock, WebSocket, document });
const last = () => socks[socks.length - 1];
(async () => {
  live.connect();
  last().open();
  last().say({ type: "position" });
  last().answers = true;
  live.check();
  await pass(60);
  out.first = { said: said.splice(0), socks: socks.length, sent: last().sent };

  last().lose(); // the app restarts: a new one every 3 s until it is there
  out.lost = { since: live.lostSince === now, open: live.isOpen };
  await pass(2.9); out.lost.early = socks.length;
  await pass(0.2); out.lost.again = socks.length;
  last().lose(); await pass(3.1); last().open();
  out.lost.back = { socks: socks.length, open: live.isOpen, since: live.lostSince, said: said.splice(0) };

  await pass(5);
  const dead = last(); // the phone changed networks, and nobody said so
  dead.dead = true;
  live.check();
  await pass(7.9); out.dead = { early: socks.length };
  await pass(0.2); out.dead.anew = socks.length; out.dead.since = live.lostSince > 0;
  last().open(); said.splice(0);
  dead.say({ type: "position" }); dead.lose(); // too late: it no longer counts
  await pass(30);
  out.dead.after = { socks: socks.length, open: live.isOpen, said: said.splice(0) };

  document.hidden = true; live.hidden(); // another app for ten seconds: kept
  await pass(10);
  last().answers = true; document.hidden = false; live.shown();
  await pass(10); out.short = { socks: socks.length, open: live.isOpen, said: said.splice(0) };

  document.hidden = true; live.hidden(); // for longer: closed, and not made again meanwhile
  await pass(300); out.long = { open: live.isOpen, paused: live.paused, socks: socks.length, since: live.lostSince };
  document.hidden = false; live.shown();
  out.long.shown = { socks: socks.length, paused: live.paused }; last().open(); said.splice(0);

  document.hidden = true; live.hidden(); // asleep: no timer ran, and the connection is dead
  last().dead = true; timers.clear(); now += 20 * 60e3;
  document.hidden = false; live.shown();
  out.slept = { socks: socks.length, at: last().at === now }; last().open(); out.slept.said = said.splice(0);
  console.log(JSON.stringify(out));
})();
"""


def node(script, name):
    done = subprocess.run([NODE, "-e", script, str(STATIC / name)], capture_output=True, text=True, timeout=60)
    assert done.returncode == 0, done.stderr
    return json.loads(done.stdout)


@needs_node
def test_what_could_not_be_fetched_is_asked_for_again():
    out = node(AGAIN, "again.js")
    assert out["waits"] == [0, 5, 25, 85]  # and no more, until the app is back
    assert out["came"] == [0, 5] and out["gone"] == [0]
    assert out["back"] == [0, 5, 25] and out["cameBack"] == 0
    assert out["done"] == 1
    assert out["own"] == [1, 3] and out["off"] == 2
    assert out["load"] == [0, 5, 25] and out["loadDone"] == 0


@needs_node
def test_the_live_connection_is_made_again_whenever_it_is_lost():
    out = node(LIVE, "live.js")
    assert out["first"] == {"said": ["live", "open", "position"], "socks": 1, "sent": ["ping"]}
    assert out["lost"] == {"since": True, "open": False, "early": 1, "again": 2,
                           "back": {"socks": 3, "open": True, "since": 0, "said": ["lost", "lost", "live", "open"]}}
    assert out["dead"] == {"early": 3, "anew": 4, "since": True, "after": {"socks": 4, "open": True, "said": []}}
    assert out["short"] == {"socks": 4, "open": True, "said": []}
    assert out["long"] == {"open": False, "paused": True, "socks": 4, "since": 0, "shown": {"socks": 5, "paused": False}}
    assert out["slept"] == {"socks": 6, "at": True, "said": ["lost", "live", "open"]}


def ask(fw, body):
    async def main():
        client = TestClient(TestServer(webmod.Web(fw).app))
        await client.start_server()
        try:
            await body(client)
        finally:
            await client.close()
    asyncio.run(main())


def test_the_app_says_that_it_is_still_there():
    opened = []

    async def body(client):
        ws = await client.ws_connect("/api/ws")
        await ws.send_str("ping")
        assert await ws.receive_json(timeout=5) == {"type": "pong"}
        await ws.close()
    ask(SimpleNamespace(panel_opened=lambda: opened.append(1)), body)
    assert opened == [1]


def test_only_a_square_known_to_have_nothing_is_remembered_by_the_browser(tmp_path):
    session = FakeSession({"chart": FakeResponse(200, b"PNG"), "sea": FakeResponse(404), "down": FakeResponse(503)})
    maps = mapsources.MapSources(tmp_path / "maps", session=None,
                                 store=SimpleNamespace(kv_get=lambda k, d=None: d, kv_set=lambda k, v: None))
    photo, espoo = "espoo-ortokartta-1969", (14, 9318, 4739)
    maps.tile = AsyncMock(return_value=None)
    fw = SimpleNamespace(tiles=TileCache(tmp_path / "tiles", session), tile_url=lambda source, z, x, y: source,
                         satellite=None, maps=maps)

    async def body(client):
        async def head(path):
            r = await client.get(path)
            return r.status, r.headers.get("Cache-Control")
        assert await head("/api/tiles/chart/5/1/1") == (200, "max-age=604800")
        assert await head("/api/tiles/sea/5/1/1") == (404, "max-age=86400")
        assert await head("/api/tiles/down/5/1/1") == (404, "no-store")
        square = "/api/maptile/{}/{}/{}/{}.png".format(photo, *espoo)
        assert await head(square) == (404, "no-store")
        diskfiles.write(maps.kept_at(photo, *espoo), b"")
        assert await head(square) == (404, "max-age=86400")
    ask(fw, body)
