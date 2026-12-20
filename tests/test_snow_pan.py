"""0.85.10: the snow layer keeps up with a pan. Its picture reaches past the view (fields.js
frameOf, a stand-in for the map over the larger box), and the field's cells are kept between
drawings, so a pan works out only the cells it brings in (snow.js fieldCells, under Node)."""

import json
import shutil
import subprocess
from pathlib import Path

import pytest

STATIC = Path(__file__).resolve().parents[1] / "ferry_watch" / "app" / "ferrywatch" / "static"
NODE = shutil.which("node")

MERCATOR = r"""
const merc = (zoom) => {
  const size = 256 * 2 ** zoom;
  const project = (ll) => {
    const lat = Array.isArray(ll) ? ll[0] : ll.lat, lon = Array.isArray(ll) ? ll[1] : (ll.lng ?? ll.lon);
    return { x: (lon + 180) / 360 * size, y: (1 - Math.log(Math.tan(Math.PI / 4 + lat * Math.PI / 360)) / Math.PI) / 2 * size };
  };
  const unproject = (q) => {
    const x = Array.isArray(q) ? q[0] : q.x, y = Array.isArray(q) ? q[1] : q.y;
    return { lat: (2 * Math.atan(Math.exp(Math.PI * (1 - 2 * y / size))) - Math.PI / 2) * 180 / Math.PI, lng: x / size * 360 - 180 };
  };
  return { project, unproject };
};
"""

CELLS_SCRIPT = MERCATOR + r"""
globalThis.localStorage = { getItem: () => null, setItem() {} };
globalThis.FerryFields = {};
const S = require(process.argv[1]);
const zoom = 7, { project, unproject } = merc(zoom), C = S.cellPx(zoom);
const stations = [[61, 25, 30], [61.5, 26, 40], [62, 24, 0], [60.5, 27, 10], [63, 27, 55]]
  .map(([lat, lon, cm]) => ({ lat, lon, cm, v: cm }));
const f = S.fieldCells(stations, zoom, project, unproject);
const corner = project([62.2, 23.8]);
const GX0 = Math.floor(corner.x / C), GY0 = Math.floor(corner.y / C), gw = 40, gh = 30;
const a = f.cells(GX0, GY0, gw, gh);
const workedA = f.worked;
// The same blend worked out cell by cell, the long way (Math.exp, no blocks).
const pxKmEq = 256 * 2 ** zoom / 40075.016, R2 = 180 * 180;
let worst = 0, coloured = 0;
for (let gy = 0; gy < gh; gy++) for (let gx = 0; gx < gw; gx++) {
  const X = (GX0 + gx) * C, Y = (GY0 + gy) * C, kmPx = Math.cos(unproject([0, Y]).lat * Math.PI / 180) / pxKmEq;
  let sw = 0, sv = 0;
  for (const s of stations) {
    const q = project([s.lat, s.lon]), k = (kmPx + Math.cos(s.lat * Math.PI / 180) / pxKmEq) / 2;
    const d2 = ((q.x - X) * k) ** 2 + ((q.y - Y) * k) ** 2;
    if (d2 >= R2) continue;
    const w = S.weight(d2);
    sw += w; sv += w * s.v;
  }
  const got = a.v[gy * gw + gx];
  if (!sw) { if (!Number.isNaN(got)) worst = Infinity; continue; }
  coloured++;
  worst = Math.max(worst, Math.abs(got - sv / sw));
}
// A pan of 5 cells: only the 5 new columns are worked out; the rest are the ones kept.
const b = f.cells(GX0 + 5, GY0, gw, gh);
let same = true;
for (let gy = 0; gy < gh; gy++) for (let gx = 0; gx < gw - 5; gx++) {
  const i = gy * gw + gx, j = gy * gw + gx + 5;
  if (!(b.v[i] === a.v[j] || (Number.isNaN(b.v[i]) && Number.isNaN(a.v[j])))) same = false;
}
console.log(JSON.stringify({ cell: C, cellZ9: S.cellPx(9), cellZ12: S.cellPx(12), cellZ5: S.cellPx(5), workedA,
  workedPan: f.worked - workedA, worst, coloured, same, blocks: f.blocks }));
"""

FRAME_SCRIPT = MERCATOR + r"""
class Point {
  constructor(x, y) { this.x = x; this.y = y; }
  add(p) { p = L.point(p); return new Point(this.x + p.x, this.y + p.y); }
  subtract(p) { p = L.point(p); return new Point(this.x - p.x, this.y - p.y); }
}
globalThis.L = {
  point: (x, y) => (x instanceof Point ? x : Array.isArray(x) ? new Point(x[0], x[1]) : typeof x === "object" ? new Point(x.x, x.y) : new Point(x, y)),
  bounds: (min, max) => ({ min, max }),
  latLngBounds: (sw, ne) => ({ sw, ne }),
};
const F = require(process.argv[1]);
const { project, unproject } = merc(7);
let min = L.point(project([62, 24])); // the view's corner, absolute px at zoom 7
const map = {
  getZoom: () => 7,
  getSize: () => L.point(360, 780),
  getPixelBounds: () => L.bounds(min, min.add([360, 780])),
  project: (ll, z) => L.point(project(ll)),
  unproject: (q, z) => unproject(q),
  latLngToContainerPoint: (ll) => L.point(project(ll)).subtract(min),
  containerPointToLatLng: (q) => unproject(L.point(q).add(min)),
  getContainer: () => "the map's own",
};
const f = F.frameOf(map, 300);
const ll = { lat: 61.7, lng: 24.6 };
const onMap = map.latLngToContainerPoint(ll), onFrame = f.latLngToContainerPoint(ll);
const back = f.containerPointToLatLng([300, 300]), corner = map.containerPointToLatLng([0, 0]);
const size = f.getSize(), bounds = f.getBounds();
min = min.add([120, 50]); // the map pans on: the box stays where it was
const after = f.latLngToContainerPoint(ll);
console.log(JSON.stringify({
  size: [size.x, size.y], shift: [onFrame.x - onMap.x, onFrame.y - onMap.y],
  backErr: Math.max(Math.abs(back.lat - corner.lat), Math.abs(back.lng - corner.lng)),
  north: bounds.ne.lat > corner.lat, west: bounds.sw.lng < corner.lng,
  fixed: Math.abs(after.x - onFrame.x) < 1e-9 && Math.abs(after.y - onFrame.y) < 1e-9,
  screen: f.screen, base: f.base === map, zoom: f.getZoom(), container: f.getContainer(),
}));
"""


def _node(script, path):
    return json.loads(subprocess.run([NODE, "-e", script, str(path)], capture_output=True, text=True,
                                     check=True).stdout)


@pytest.mark.skipif(NODE is None, reason="needs Node")
def test_field_cells_are_the_weighted_blend_and_kept_for_a_pan():
    out = _node(CELLS_SCRIPT, STATIC / "snow.js")
    # About 3.4 km a cell: 6 px to zoom 7, coarser in px further in (24 px from zoom 9 on).
    assert (out["cellZ5"], out["cell"], out["cellZ9"], out["cellZ12"]) == (6, 6, 24, 24)
    assert out["workedA"] == 40 * 30
    assert out["coloured"] > 500 and out["worst"] < 0.01  # the looked-up weights: within 0.01 cm
    assert out["workedPan"] == 5 * 30 and out["same"]  # only the new columns worked out
    assert out["blocks"] >= 6


@pytest.mark.skipif(NODE is None, reason="needs Node")
def test_padded_view_counts_from_its_own_corner_and_stays_put():
    out = _node(FRAME_SCRIPT, STATIC / "fields.js")
    assert out["size"] == [960, 1380]
    assert out["shift"] == [300, 300]
    assert out["backErr"] < 1e-9 and out["north"] and out["west"]
    assert out["fixed"]  # drawn where the view was when the drawing started
    assert out["screen"] == {"x": 300, "y": 300, "w": 360, "h": 780}
    assert out["base"] and out["zoom"] == 7 and out["container"] == "the map's own"
