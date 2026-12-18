"""0.85.9: a tap on the snow field away from the stations says how much snow there is
about there and which station is nearest (static/snow.js, under Node), and the panel's
canvas tiles meet without a hairline."""

import json
import shutil
import subprocess
from pathlib import Path

import pytest

STATIC = Path(__file__).resolve().parents[1] / "ferry_watch" / "app" / "ferrywatch" / "static"
NODE = shutil.which("node")

SCRIPT = r"""
const mode = process.argv[2];
globalThis.localStorage = { getItem: (k) => (k === "fw-snow-map-mode" ? mode : null), setItem() {} };
globalThis.FerryFields = { canvasLayer: () => ({ setOpacity() {}, addTo() { return this; }, redraw() {}, remove() {} }) };
const S = require(process.argv[1]);
// A plain map: 100 px a degree north, 50 px a degree east.
const pt = (ll) => (Array.isArray(ll) ? { lat: ll[0], lng: ll[1] } : { lat: ll.lat, lng: ll.lng ?? ll.lon });
const map = {
  getZoom: () => 7,
  latLngToContainerPoint: (ll) => { const p = pt(ll); return { x: (p.lng - 20) * 50, y: (65 - p.lat) * 100 }; },
  containerPointToLatLng: (q) => { const x = Array.isArray(q) ? q[0] : q.x, y = Array.isArray(q) ? q[1] : q.y; return { lat: 65 - y / 100, lng: 20 + x / 50, equals: () => true }; },
  getContainer: () => ({ addEventListener() {}, style: {} }),
};
const opened = [];
const r = S.mapRenderer((key, ll, name) => opened.push([key, name || null]));
r.draw(null, {
  fields: ["cm", "normal", "age"], time: null,
  points: [[61.0, 25.0, 30, 20, 0], [61.5, 25.5, 40, 35, 1], [64.0, 26.0, 0, 5, 0]],
  info: { keys: ["fmi:1", "fmi:2", "fmi:3"], names: ["Station A", "Station B", "Station C"] },
}, { opacity: 1, map });
const tap = (lat, lng) => {
  const lines = r.valueAt({ lat, lng }, map);
  return lines && { lines: [...lines], go: lines.go ? lines.go.label : null, run: lines.go };
};
const near = tap(61.18, 25.0), yesterday = tap(61.72, 25.5), bare = tap(64.2, 26.0), far = tap(68.5, 20.5);
near.run.run();
const onIt = tap(61.0, 25.02);
setTimeout(() => console.log(JSON.stringify({ near: { ...near, run: undefined }, yesterday: yesterday.lines, bare: bare.lines,
  far: far.lines, onIt, opened })), 5);
"""


def _run(mode):
    out = subprocess.run([NODE, "-e", SCRIPT, str(STATIC / "snow.js"), mode], capture_output=True, text=True,
                         check=True).stdout
    return json.loads(out)


@pytest.mark.skipif(NODE is None, reason="needs Node")
def test_a_tap_on_the_snow_field_tells_the_depth_and_the_nearest_reading():
    out = _run("depth")
    main, how, nearest = out["near"]["lines"]
    assert main.startswith("Snow about ") and main.endswith(" cm")
    assert 30 <= int(main.split()[2]) <= 40  # between its two snowy neighbours, nearer A's
    assert how == "worked out from the stations around"
    assert nearest == "Nearest: Station A, 30 cm · 20 km"
    assert out["near"]["go"] == "Open Station A ›"
    # Yesterday's reading says so; next to a bare station, no snow; too far off, it says it can't tell.
    assert out["yesterday"][2] == "Nearest: Station B, 40 cm yesterday · 24 km"
    assert out["bare"][0] == "No snow here"
    assert out["far"][0] == "Snow: no station near enough to tell" and out["far"][1] is None
    # Right on a station its winters open instead of a box; the box's link opens the nearest.
    assert out["onIt"] is None
    assert ["fmi:1", "Station A"] in out["opened"] and out["opened"].count(["fmi:1", "Station A"]) == 2


@pytest.mark.skipif(NODE is None, reason="needs Node")
def test_against_the_usual_the_tap_gives_more_or_less_than_usual():
    out = _run("diff")
    main, _, nearest = out["near"]["lines"]
    assert main.startswith("About ") and main.endswith(" cm more snow than usual")
    assert nearest == "Nearest: Station A, 30 cm (usually 20) · 20 km"


def test_canvas_tiles_meet_without_a_hairline():
    css = (STATIC / "extra.css").read_text()
    assert ".leaflet-container canvas.leaflet-tile { mix-blend-mode: plus-lighter; }" in css
