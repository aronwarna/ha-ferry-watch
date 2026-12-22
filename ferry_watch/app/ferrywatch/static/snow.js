/* Snow history (snow.py): the snow depth at the FMI, SMHI and MET Norway stations since 1959.

   - The map layer "Snow depth" (overlays.js renderer "snow"): a soft field of today's snow
     over the land, blended from the stations like Windy's colours, with each station's
     depth on a small tag; the shared player plays the last three weeks, or any winter or
     the years back to 1959 (with the other layers that are on). When another layer
     colours the land it is drawn as depth lines instead (the snow edge bold). A tap on a
     station opens its history.
   - The Snow view: one station's winters. This winter against the usual (the middle half
     and 8 winters in 10 of 1991-2020), with up to three other winters to compare; every
     winter since the records began as one stripe each, coloured by the depth on each day;
     snow days per winter with the trend; the station's records; and today's snow at every
     station.

   The depth colours run from the dark of bare ground to white for deep snow, the same on
   the map and in the charts. */
(function (root, factory) {
  const api = factory();
  if (typeof module === "object" && module.exports) module.exports = api;
  else root.FerrySnow = api;
})(typeof self !== "undefined" ? self : this, () => {
  "use strict";

  // --- colours and days ---------------------------------------------------------------

  // [cm, r, g, b]: deeper is lighter, white past a metre.
  const DEPTH = [[0, 30, 41, 66], [1, 37, 64, 112], [5, 45, 92, 156], [10, 59, 124, 196], [25, 102, 163, 224],
    [50, 160, 202, 242], [80, 214, 233, 252], [120, 255, 255, 255]];
  const COMPARE = ["#e76624", "#00a888", "#9887ef"]; // checked for colour blindness on the dark view

  function depthRgb(cm) {
    const v = Math.max(0, Math.min(DEPTH[DEPTH.length - 1][0], cm));
    let i = 1;
    while (i < DEPTH.length - 1 && DEPTH[i][0] < v) i++;
    const a = DEPTH[i - 1], b = DEPTH[i];
    const t = b[0] > a[0] ? Math.max(0, Math.min(1, (v - a[0]) / (b[0] - a[0]))) : 0;
    return [1, 2, 3].map((k) => Math.round(a[k] + (b[k] - a[k]) * t));
  }
  const depthColour = (cm) => `rgb(${depthRgb(cm).join(",")})`;
  // On the map (light or dark under it) deeper snow is stronger instead: pale ice blue for
  // a dusting to deep blue and violet for a metre, as on Windy.
  // Lavender to indigo rather than sky blue, so even a dusting doesn't read as water.
  const MAP_DEPTH = [[0, 205, 212, 255], [5, 156, 172, 252], [15, 112, 132, 242], [30, 76, 96, 228],
    [60, 78, 62, 208], [100, 116, 46, 190], [150, 150, 36, 165]];
  function mapRgb(cm) {
    const v = Math.max(0, Math.min(150, cm));
    let i = 1;
    while (i < MAP_DEPTH.length - 1 && MAP_DEPTH[i][0] < v) i++;
    const a = MAP_DEPTH[i - 1], b = MAP_DEPTH[i];
    const t = Math.max(0, Math.min(1, (v - a[0]) / (b[0] - a[0])));
    return [1, 2, 3].map((k) => Math.round(a[k] + (b[k] - a[k]) * t));
  }
  const mapColour = (cm) => `rgb(${mapRgb(cm).join(",")})`;
  const MAP_GRADIENT = `linear-gradient(90deg, ${[0, 5, 15, 30, 60, 100, 150].map((cm, i, all) => `${mapColour(cm)} ${(i / (all.length - 1) * 100).toFixed(0)}%`).join(", ")})`;
  const GRADIENT = `linear-gradient(90deg, ${[0, 1, 5, 10, 25, 50, 80, 120].map((cm, i, all) => `${depthColour(cm)} ${(i / (all.length - 1) * 100).toFixed(0)}%`).join(", ")})`;

  const MONTHS = ["Jul", "Aug", "Sep", "Oct", "Nov", "Dec", "Jan", "Feb", "Mar", "Apr", "May", "Jun"];
  const MONTH_DOS = [0, 31, 62, 92, 123, 153, 184, 215, 243, 274, 304, 335];
  function dosDate(dos) {
    let m = 0;
    while (m < 11 && MONTH_DOS[m + 1] <= dos) m++;
    return { day: dos - MONTH_DOS[m] + 1, month: MONTHS[m], m };
  }
  const dosLabel = (dos) => { const d = dosDate(dos); return `${d.day} ${d.month}`; };
  // The calendar year of a day of season y.
  const yearOf = (y, dos) => (dos >= 184 ? y + 1 : y);
  const seasonLabel = (y) => `${y}–${String((y + 1) % 100).padStart(2, "0")}`;
  const MISSING = -1;
  const SRC = { fmi: ["FMI", "Finland", "Finnish Meteorological Institute"],
    smhi: ["SMHI", "Sweden", "SMHI, joined with closed stations nearby where they reach further back"],
    met: ["MET Norway", "Norway", "MET Norway (Frost)"] };
  const src = (k) => SRC[k] || SRC.fmi;

  // A rounded top for an axis: 10, 20, 25, 40, 50, 80, 100, 150, 200…
  function niceMax(v) {
    const steps = [10, 20, 25, 40, 50, 60, 80, 100, 120, 150, 200, 250, 300, 400];
    return steps.find((s) => s >= v) || Math.ceil(v / 100) * 100;
  }

  const esc = (s) => String(s).replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" })[c]);
  const store = {
    get(k) { try { return localStorage.getItem(k); } catch { return null; } },
    set(k, v) { try { localStorage.setItem(k, v); } catch { /* private mode */ } },
  };
  function km(a, b) {
    const k = Math.cos(((a.lat + b.lat) / 2) * Math.PI / 180);
    return 111.2 * Math.hypot(a.lat - b.lat, (a.lon - b.lon) * k);
  }
  const kmText = (d) => (d < 10 ? `${d.toFixed(1)} km` : `${Math.round(d)} km`);
  // The stations nearest a place, nearest first, with their distance (d, km).
  const nearestTo = (list, at, n, skip) => list.filter((s) => s.k !== skip)
    .map((s) => ({ ...s, d: km(at, s) })).sort((a, b) => a.d - b.d).slice(0, n);
  // A station still measuring: it has a winter this season or last (seasons start in July).
  const thisSeason = () => { const d = new Date(); return d.getFullYear() - (d.getMonth() < 6 ? 1 : 0); };
  const isActive = (s) => s.y1 >= thisSeason() - 1;
  // "since 1966", or "1967–1979" for a station that has stopped (its last winter's spring).
  const spanText = (s) => (isActive(s) ? `since ${s.y0}` : `${s.y0}–${s.y1 + 1}`);

  // --- the map layer ---------------------------------------------------------------------

  // The field between stations: a smooth weighted mean (Gaussian, SIGMA_KM wide) of the
  // stations within REACH_KM, fully coloured up to FULL_KM from the nearest station and
  // fading out by REACH_KM; then cut to land (Finland, Sweden and Norway's side of the sea).
  const SIGMA_KM = 55, FULL_KM = 100, REACH_KM = 180, MAP_CORE = 30;
  const PIC_SIGMA = 170, PIC_CORE = 35, PIC_FULL = 170, PIC_REACH = 320; // Decades pictures (km)
  const CELL = 6; // CSS px per field cell

  // The blend at each cell of the field, kept between drawings: it depends only on where the
  // cell is (on a grid fixed to the map, cellPx apart at the zoom), so a pan works out only
  // the cells it brings in. In blocks of BLOCK x BLOCK cells, each with the stations that can
  // reach it, until the readings, the zoom or the mode change. stations: [{lat, lon, v, cm}];
  // project/unproject: the map's, between lat/lon and px at the zoom.
  const BLOCK = 16, KEEP_BLOCKS = 900;
  // The weight of a station d km off (d2 = d * d): Gaussian, sharpened near a station so its
  // own reading wins there (a bare station isn't tinted by the snow 100 km away). Looked up
  // (by d2, between WEIGHTS steps): twice as quick as working it out each time.
  const WEIGHTS = 4096;
  const weight = (d2) => Math.exp(-d2 / (2 * SIGMA_KM * SIGMA_KM)) / (d2 + MAP_CORE * MAP_CORE);
  let weights = null;
  // CSS px a side of a cell at a zoom: CELL px to zoom 7 (about 3.4 km there), about 3.4 km
  // on to zoom 9 (24 px), then 24 px: the field is a spread between stations tens of km
  // apart, which finer cells don't make any sharper, only slower to work out.
  const cellPx = (zoom) => CELL * 2 ** Math.max(0, Math.min(2, zoom - 7));
  function fieldCells(stations, zoom, project, unproject) {
    const pxKmEq = 256 * 2 ** zoom / 40075.016, CPX = cellPx(zoom);
    const R2 = REACH_KM * REACH_KM, perD2 = WEIGHTS / R2;
    if (!weights) {
      weights = new Float64Array(WEIGHTS + 2);
      for (let i = 0; i < weights.length; i++) weights[i] = weight(i / perD2);
    }
    const lut = weights;
    const kmPxAt = (lat) => Math.cos(lat * Math.PI / 180) / pxKmEq; // km per px
    const st = stations.map((p) => {
      const q = project([p.lat, p.lon]);
      return { X: q.x, Y: q.y, kmPx: kmPxAt(p.lat), v: p.v, snow: p.cm >= 1 };
    });
    const blocks = new Map();
    let worked = 0; // cells worked out (for the tests)
    function block(bx, by, keep) {
      const key = `${bx},${by}`;
      let b = blocks.get(key);
      if (b) { blocks.delete(key); blocks.set(key, b); return b; } // the latest used last
      if (blocks.size >= keep) for (const k of [...blocks.keys()].slice(0, Math.ceil(keep / 4))) blocks.delete(k);
      const n = BLOCK * BLOCK, kmPx = new Float64Array(BLOCK);
      for (let r = 0; r < BLOCK; r++) kmPx[r] = kmPxAt(unproject([0, (by * BLOCK + r) * CPX]).lat);
      // The stations within reach of any of its cells (in px, at the scale that makes the
      // most of a km on either side).
      const X0 = bx * BLOCK * CPX, Y0 = by * BLOCK * CPX, X1 = X0 + (BLOCK - 1) * CPX, Y1 = Y0 + (BLOCK - 1) * CPX;
      const kmin = Math.min(kmPx[0], kmPx[BLOCK - 1]);
      const cand = st.filter((p) => {
        const reach = REACH_KM / Math.min(kmin, p.kmPx);
        const dx = p.X < X0 ? X0 - p.X : p.X > X1 ? p.X - X1 : 0, dy = p.Y < Y0 ? Y0 - p.Y : p.Y > Y1 ? p.Y - Y1 : 0;
        return dx * dx + dy * dy < reach * reach;
      });
      b = { v: new Float32Array(n), share: new Float32Array(n), km: new Float32Array(n), done: new Uint8Array(n), left: n, kmPx, cand };
      blocks.set(key, b);
      return b;
    }
    function work(b, i, X, Y, row) {
      const kmPx = b.kmPx[row];
      let sw = 0, sv = 0, sb = 0, best = Infinity;
      for (const p of b.cand) {
        // km between the cell and the station, at the latitude between them
        const k = (kmPx + p.kmPx) / 2, kx = (p.X - X) * k, ky = (p.Y - Y) * k;
        const d2 = kx * kx + ky * ky;
        if (d2 >= R2) continue;
        if (d2 < best) best = d2;
        const t = d2 * perD2, j = t | 0, wgt = lut[j] + (lut[j + 1] - lut[j]) * (t - j);
        sw += wgt;
        sv += wgt * p.v;
        if (p.snow) sb += wgt;
      }
      b.v[i] = sw ? sv / sw : NaN;
      b.share[i] = sw ? sb / sw : 0;
      b.km[i] = Math.sqrt(best);
      b.done[i] = 1;
      worked++;
      if (--b.left === 0) b.cand = null; // all worked out: the stations aren't needed again
    }
    // The cells GX0.. x GY0.. (gw x gh, a cell's centre at px GX * cellPx, GY * cellPx):
    // their value (NaN: no station within reach), the share of it from stations with snow,
    // and the km to the nearest station.
    function cells(GX0, GY0, gw, gh) {
      const v = new Float32Array(gw * gh), share = new Float32Array(gw * gh), km = new Float32Array(gw * gh);
      const bx0 = Math.floor(GX0 / BLOCK), bx1 = Math.floor((GX0 + gw - 1) / BLOCK);
      const by0 = Math.floor(GY0 / BLOCK), by1 = Math.floor((GY0 + gh - 1) / BLOCK);
      const keep = Math.max(KEEP_BLOCKS, 2 * (bx1 - bx0 + 1) * (by1 - by0 + 1)); // a big screen's too
      for (let by = by0; by <= by1; by++) {
        for (let bx = bx0; bx <= bx1; bx++) {
          const b = block(bx, by, keep);
          const x0 = Math.max(GX0, bx * BLOCK), x1 = Math.min(GX0 + gw - 1, bx * BLOCK + BLOCK - 1);
          const y0 = Math.max(GY0, by * BLOCK), y1 = Math.min(GY0 + gh - 1, by * BLOCK + BLOCK - 1);
          for (let GY = y0; GY <= y1; GY++) {
            const row = GY - by * BLOCK;
            for (let GX = x0; GX <= x1; GX++) {
              const i = row * BLOCK + GX - bx * BLOCK;
              if (!b.done[i]) work(b, i, GX * CPX, GY * CPX, row);
              const o = (GY - GY0) * gw + GX - GX0;
              v[o] = b.v[i];
              share[o] = b.share[i];
              km[o] = b.km[i];
            }
          }
        }
      }
      return { v, share, km };
    }
    return { cells, get blocks() { return blocks.size; }, get worked() { return worked; } };
  }

  // Russia, east of the Finnish and Norwegian border: the border line from Natural Earth's
  // 1:10m land boundaries (public domain), Gulf of Finland to the Barents Sea, ~330 points.
  const RUSSIA = [
    [58.5, 27.6], [59.45, 28.0], [60.553, 27.808], [60.604, 27.893], [60.649, 27.981], [60.664, 28.004], [60.758, 28.148], [60.792, 28.244],
    [60.859, 28.336], [60.933, 28.481], [60.95, 28.526], [60.962, 28.615], [60.992, 28.654], [61.012, 28.671], [61.027, 28.689], [61.061, 28.75],
    [61.087, 28.781], [61.097, 28.798], [61.113, 28.855], [61.148, 28.926], [61.168, 28.981], [61.213, 29.13], [61.246, 29.203], [61.291, 29.262],
    [61.305, 29.277], [61.316, 29.289], [61.338, 29.318], [61.414, 29.463], [61.435, 29.481], [61.459, 29.499], [61.475, 29.517], [61.485, 29.54],
    [61.499, 29.604], [61.511, 29.635], [61.593, 29.779], [61.61, 29.798], [61.645, 29.822], [61.66, 29.842], [61.728, 29.978], [61.85, 30.146],
    [61.992, 30.34], [62.068, 30.481], [62.151, 30.607], [62.184, 30.635], [62.193, 30.648], [62.2, 30.665], [62.21, 30.704], [62.253, 30.794],
    [62.293, 30.908], [62.302, 30.926], [62.315, 30.942], [62.348, 30.967], [62.359, 30.981], [62.435, 31.123], [62.457, 31.142], [62.467, 31.153],
    [62.476, 31.169], [62.492, 31.222], [62.503, 31.244], [62.525, 31.26], [62.573, 31.284], [62.596, 31.303], [62.629, 31.347], [62.652, 31.363],
    [62.747, 31.411], [62.789, 31.441], [62.826, 31.481], [62.906, 31.57], [62.92, 31.536], [62.943, 31.519], [62.968, 31.505], [62.986, 31.481],
    [62.992, 31.468], [63.002, 31.444], [63.048, 31.38], [63.062, 31.352], [63.085, 31.289], [63.101, 31.263], [63.115, 31.251], [63.136, 31.241],
    [63.157, 31.234], [63.176, 31.233], [63.196, 31.226], [63.213, 31.204], [63.225, 31.178], [63.289, 30.975], [63.376, 30.821], [63.462, 30.489],
    [63.473, 30.461], [63.492, 30.441], [63.532, 30.38], [63.582, 30.242], [63.715, 30.001], [63.742, 29.981], [63.747, 29.998], [63.764, 30.051],
    [63.793, 30.202], [63.831, 30.266], [63.896, 30.329], [63.991, 30.509], [64.022, 30.552], [64.051, 30.58], [64.085, 30.586], [64.127, 30.562],
    [64.146, 30.545], [64.163, 30.533], [64.179, 30.532], [64.199, 30.55], [64.22, 30.558], [64.235, 30.536], [64.244, 30.503], [64.251, 30.446],
    [64.265, 30.422], [64.283, 30.399], [64.301, 30.37], [64.318, 30.321], [64.342, 30.164], [64.361, 30.093], [64.378, 30.053], [64.397, 30.032],
    [64.423, 30.041], [64.448, 30.063], [64.472, 30.07], [64.491, 30.036], [64.504, 29.991], [64.511, 29.993], [64.513, 29.992], [64.516, 29.981],
    [64.518, 29.979], [64.521, 29.978], [64.524, 29.979], [64.527, 29.981], [64.536, 29.974], [64.545, 29.97], [64.563, 29.968], [64.564, 29.965],
    [64.566, 29.959], [64.569, 29.955], [64.575, 29.959], [64.579, 29.966], [64.615, 30.136], [64.626, 30.16], [64.643, 30.181], [64.662, 30.188],
    [64.682, 30.171], [64.701, 30.131], [64.709, 30.121], [64.72, 30.109], [64.726, 30.107], [64.732, 30.109], [64.744, 30.111], [64.754, 30.115],
    [64.762, 30.12], [64.768, 30.119], [64.775, 30.102], [64.784, 30.063], [64.785, 29.878], [64.796, 29.78], [64.839, 29.698], [64.907, 29.634],
    [64.991, 29.588], [65.034, 29.598], [65.062, 29.627], [65.078, 29.668], [65.094, 29.82], [65.108, 29.846], [65.122, 29.85], [65.125, 29.838],
    [65.127, 29.82], [65.135, 29.808], [65.145, 29.809], [65.152, 29.818], [65.159, 29.83], [65.167, 29.839], [65.205, 29.833], [65.217, 29.767],
    [65.215, 29.627], [65.235, 29.58], [65.269, 29.615], [65.329, 29.72], [65.365, 29.731], [65.454, 29.718], [65.491, 29.726], [65.492, 29.726],
    [65.497, 29.732], [65.511, 29.745], [65.552, 29.826], [65.565, 29.839], [65.585, 29.807], [65.609, 29.732], [65.629, 29.703], [65.648, 29.764],
    [65.678, 30.003], [65.662, 30.065], [65.656, 30.099], [65.666, 30.114], [65.687, 30.116], [65.712, 30.112], [65.805, 30.084], [65.823, 30.075],
    [65.865, 30.039], [65.916, 30.01], [65.932, 29.998], [65.974, 29.958], [65.991, 29.949], [66.069, 29.921], [66.108, 29.9], [66.134, 29.875],
    [66.181, 29.792], [66.288, 29.651], [66.346, 29.593], [66.378, 29.57], [66.413, 29.552], [66.432, 29.546], [66.474, 29.534], [66.491, 29.524],
    [66.568, 29.409], [66.576, 29.401], [66.587, 29.396], [66.596, 29.395], [66.605, 29.392], [66.625, 29.364], [66.627, 29.362], [66.68, 29.322],
    [66.838, 29.089], [66.908, 29.052], [66.991, 29.1], [67.233, 29.429], [67.257, 29.481], [67.263, 29.491], [67.27, 29.497], [67.288, 29.508],
    [67.298, 29.52], [67.508, 29.916], [67.526, 29.933], [67.572, 29.96], [67.585, 29.965], [67.649, 29.973], [67.662, 29.978], [67.672, 29.988],
    [67.686, 30.009], [67.793, 29.714], [67.824, 29.651], [67.96, 29.481], [67.991, 29.443], [68.057, 29.36], [68.073, 29.331], [68.082, 29.299],
    [68.127, 29.013], [68.173, 28.727], [68.183, 28.69], [68.204, 28.664], [68.463, 28.481], [68.491, 28.461], [68.515, 28.447], [68.53, 28.448],
    [68.542, 28.46], [68.728, 28.716], [68.76, 28.747], [68.835, 28.801], [68.865, 28.728], [68.872, 28.646], [68.866, 28.444], [68.871, 28.427],
    [68.88, 28.413], [68.899, 28.41], [68.9, 28.456], [68.968, 28.713], [68.984, 28.833], [69.027, 28.954], [69.034, 28.974], [69.037, 29.008],
    [69.035, 29.065], [69.047, 29.12], [69.069, 29.173], [69.098, 29.221], [69.115, 29.24], [69.131, 29.251], [69.167, 29.269], [69.176, 29.276],
    [69.192, 29.294], [69.201, 29.302], [69.21, 29.305], [69.218, 29.305], [69.226, 29.307], [69.235, 29.316], [69.263, 29.327], [69.277, 29.335],
    [69.302, 29.377], [69.312, 29.435], [69.315, 29.604], [69.325, 29.662], [69.352, 29.728], [69.357, 29.751], [69.358, 29.901], [69.366, 29.948],
    [69.373, 29.967], [69.395, 30.002], [69.442, 30.123], [69.453, 30.137], [69.464, 30.141], [69.477, 30.141], [69.491, 30.145], [69.506, 30.155],
    [69.512, 30.164], [69.519, 30.192], [69.528, 30.211], [69.541, 30.225], [69.558, 30.232], [69.582, 30.229], [69.6, 30.22], [69.609, 30.209],
    [69.618, 30.149], [69.626, 30.127], [69.635, 30.119], [69.64, 30.141], [69.641, 30.186], [69.637, 30.231], [69.62, 30.294], [69.544, 30.481],
    [69.536, 30.512], [69.521, 30.755], [69.527, 30.853], [69.544, 30.898], [69.578, 30.927], [69.595, 30.931], [69.672, 30.928], [69.689, 30.901],
    [69.702, 30.884], [69.711, 30.881], [69.72, 30.882], [69.738, 30.877], [69.749, 30.868], [69.766, 30.844], [69.806, 30.841], [72, 30.841],
    [72, 50], [58.5, 50]];

  // Natural Earth's land from the NAS, once: [{bbox: [w, s, e, n], rings: [Float32Array]}].
  const landP = {};
  function landPolys(api, everywhere = false) {
    const k = everywhere ? "all" : "near";
    if (!landP[k]) {
      landP[k] = api(everywhere ? "api/snow/land?all=1" : "api/snow/land").then((polys) => polys.map((rings) => {
        const r = rings.map((flat) => Float32Array.from(flat));
        let w = 180, so = 90, e = -180, n = -90;
        const o = r[0];
        for (let i = 0; i < o.length; i += 2) {
          if (o[i] < w) w = o[i]; if (o[i] > e) e = o[i];
          if (o[i + 1] < so) so = o[i + 1]; if (o[i + 1] > n) n = o[i + 1];
        }
        return { bbox: [w, so, e, n], rings: r };
      })).catch((err) => { console.error(err); landP[k] = null; return null; });
    }
    return landP[k];
  }
  // No stations of ours in Russia: everything east of the border is cut away.
  function cutRussia(c, mp) {
    const east = new Path2D();
    RUSSIA.forEach(([lat, lon], i) => {
      const q = mp.latLngToContainerPoint([lat, lon]);
      if (i) east.lineTo(q.x, q.y); else east.moveTo(q.x, q.y);
    });
    east.closePath();
    c.globalCompositeOperation = "destination-out";
    c.fill(east);
    c.globalCompositeOperation = "source-over";
  }

  const SHARP_Z = 9;
  // Inside the chart tiles that have data, land = not water (exactly); outside, as it was.
  function sharpen(land, water, mp, w, h, russia = false) {
    const c = land.getContext("2d");
    const exact = document.createElement("canvas");
    exact.width = w; exact.height = h;
    const e = exact.getContext("2d");
    e.fillStyle = "#000";
    for (const [x, y, s] of water.cover) e.fillRect(Math.floor(x), Math.floor(y), Math.ceil(s) + 1, Math.ceil(s) + 1);
    c.globalCompositeOperation = "destination-out";
    c.drawImage(exact, 0, 0); // forget Natural Earth there
    e.globalCompositeOperation = "destination-out";
    e.drawImage(water.canvas, 0, 0, w, h); // the tiles less their water: the land
    c.globalCompositeOperation = "source-over";
    c.drawImage(exact, 0, 0);
    if (!russia) cutRussia(c, mp);
  }

  // The land as a canvas the size of the map (black where land): Natural Earth's (about
  // 1 km sharp) at every zoom. The drawn chart's water isn't used for it: zoomed out it has
  // holes where its blocks aren't fetched yet. Zoomed in on Finnish waters, the coast comes
  // from the drawn chart's own water (the skerries and all) where its data is already on
  // the NAS. The climate layer cuts its colours with it too, and a weather layer sharing
  // the map with the snow or the ice (everywhere: Estonia's and Russia's land kept too).
  async function landMask(api, mp, w, h, { everywhere = false } = {}) {
    const polys = await landPolys(api, everywhere);
    const land = polys ? landCanvas(polys, mp, w, h, everywhere) : null;
    const F = globalThis.FerryFields;
    if (land && mp.getZoom() >= SHARP_Z && F?.waterMask) {
      const water = await F.waterMask(mp, w, h, [59.3, 19, 66, 30]).catch(() => null);
      if (water?.cover?.length) sharpen(land, water, mp, w, h, everywhere);
    }
    return land;
  }

  function landCanvas(polys, mp, w, h, russia = false) {
    const b = mp.getBounds().pad(0.05);
    const cv = document.createElement("canvas");
    cv.width = w; cv.height = h;
    const c = cv.getContext("2d");
    const path = new Path2D();
    for (const p of polys) {
      const [pw, ps, pe, pn] = p.bbox;
      if (pe < b.getWest() || pw > b.getEast() || pn < b.getSouth() || ps > b.getNorth()) continue;
      for (const ring of p.rings) {
        for (let i = 0; i < ring.length; i += 2) {
          const q = mp.latLngToContainerPoint([ring[i + 1], ring[i]]);
          if (i) path.lineTo(q.x, q.y); else path.moveTo(q.x, q.y);
        }
        path.closePath();
      }
    }
    c.fillStyle = "#000";
    // Natural Earth's coast is only good to a few hundred metres: zoomed in, its edge is
    // softened so it doesn't pretend to be sharper than it is.
    const soft = Math.min(8, Math.max(0, (mp.getZoom() - 7) * 1.5));
    if (soft) c.filter = `blur(${soft}px)`;
    c.fill(path);
    // The land comes cut on a grid: a hairline round each piece closes the seams.
    c.strokeStyle = "#000";
    c.lineWidth = 1;
    c.stroke(path);
    c.filter = "none";
    if (!russia) cutRussia(c, mp);
    return cv;
  }

  // --- still maps of the whole area (the Over the decades pictures) ---
  // A plain projection of 4.5-31.6° E, 55-71.3° N squeezed by cos 63°, so Norway to Karelia
  // reads at its true shape; h follows from w.
  const PIC = { w: 4.5, e: 31.6, s: 55.0, n: 71.3, k: Math.cos(63 * Math.PI / 180) };
  const picHeight = (w) => Math.round(w * (PIC.n - PIC.s) / ((PIC.e - PIC.w) * PIC.k));
  const picXY = (lat, lon, w, h) => [(lon - PIC.w) / (PIC.e - PIC.w) * w, (PIC.n - lat) / (PIC.n - PIC.s) * h];
  function picLand(polys, w, h) {
    const path = new Path2D();
    for (const p of polys) for (const ring of p.rings) {
      for (let i = 0; i < ring.length; i += 2) {
        const [x, y] = picXY(ring[i + 1], ring[i], w, h);
        if (i) path.lineTo(x, y); else path.moveTo(x, y);
      }
      path.closePath();
    }
    // Our side of the Russian border: everything west of it (and the whole south-west).
    const ours = new Path2D();
    const border = RUSSIA.slice(0, RUSSIA.findIndex(([lat, lon]) => lat === 72 && lon > 40));
    [[50, -10], [50, 27.6], ...border, [80, -10]].forEach(([lat, lon], i) => {
      const [x, y] = picXY(lat, lon, w, h);
      if (i) ours.lineTo(x, y); else ours.moveTo(x, y);
    });
    ours.closePath();
    return { path, ours };
  }
  // pts: [{lat, lon, v}]; colour(v) -> [r, g, b], alpha(v) -> 0..1. Same blend as the map layer.
  function paintPicture(cv, w, h, pts, colour, alpha, land) {
    const dpr = Math.min(2, window.devicePixelRatio || 1);
    cv.width = Math.round(w * dpr); cv.height = Math.round(h * dpr);
    cv.style.width = `${w}px`; cv.style.height = `${h}px`;
    const ctx = cv.getContext("2d");
    ctx.scale(dpr, dpr);
    if (land) { // the land, dim, under everything (Russia left out, as on the map)
      ctx.save();
      ctx.clip(land.ours);
      ctx.fillStyle = "rgba(148, 163, 184, 0.16)";
      ctx.fill(land.path);
      ctx.restore();
    }
    const cell = Math.max(2, Math.round(w / 140));
    const gw = Math.ceil(w / cell) + 1, gh = Math.ceil(h / cell) + 1;
    const img = new ImageData(gw, gh);
    // A whole-country picture: a much wider, softer blend than the map's, so the stations
    // melt into one spread instead of a blob each. Inverse-distance weights (no flat top
    // round a station) under a wide Gaussian (far stations count little); land more than
    // PIC_FULL km from every station fades out by PIC_REACH km.
    const inv2s2 = 1 / (2 * PIC_SIGMA * PIC_SIGMA), R2 = PIC_REACH * PIC_REACH;
    const near = pts.map((p) => ({ ...p, c: Math.cos(p.lat * Math.PI / 180) }));
    for (let gy = 0; gy < gh; gy++) {
      const lat = PIC.n - (gy * cell) / h * (PIC.n - PIC.s);
      const band = near.filter((p) => Math.abs(p.lat - lat) * 110.6 < PIC_REACH);
      if (!band.length) continue;
      const cl = Math.cos(lat * Math.PI / 180);
      for (let gx = 0; gx < gw; gx++) {
        const lon = PIC.w + (gx * cell) / w * (PIC.e - PIC.w);
        let sw = 0, sv = 0, best = Infinity;
        for (const p of band) {
          const kx = (p.lon - lon) * 111.32 * (cl + p.c) / 2, ky = (p.lat - lat) * 110.6;
          const d2 = kx * kx + ky * ky;
          if (d2 >= R2) continue;
          if (d2 < best) best = d2;
          const wgt = Math.exp(-d2 * inv2s2) / (d2 + PIC_CORE * PIC_CORE);
          sw += wgt; sv += wgt * p.v;
        }
        if (!sw) continue;
        const v = sv / sw, dist = Math.sqrt(best);
        const f = Math.max(0, Math.min(1, (dist - PIC_FULL) / (PIC_REACH - PIC_FULL)));
        const cover = 1 - f * f * (3 - 2 * f); // smoothstep: a soft edge, no ring
        const [r, g, b] = colour(v);
        const j = 4 * (gy * gw + gx);
        img.data[j] = r; img.data[j + 1] = g; img.data[j + 2] = b;
        img.data[j + 3] = Math.round(255 * alpha(v) * cover);
      }
    }
    const small = document.createElement("canvas");
    small.width = gw; small.height = gh;
    small.getContext("2d").putImageData(img, 0, 0);
    const field = document.createElement("canvas");
    field.width = cv.width; field.height = cv.height;
    const fc = field.getContext("2d");
    fc.scale(dpr, dpr);
    fc.imageSmoothingEnabled = true;
    fc.imageSmoothingQuality = "high";
    fc.drawImage(small, -cell / 2, -cell / 2, gw * cell, gh * cell);
    if (land) {
      fc.globalCompositeOperation = "destination-in";
      fc.fill(land.path);
    }
    ctx.save();
    if (land) ctx.clip(land.ours);
    ctx.drawImage(field, 0, 0, w, h);
    ctx.restore();
  }

  // Against the usual: more snow blue, less snow orange, about the usual see-through grey.
  const DIFF_MAX = 40;
  function diffRgb(diff) {
    const t = Math.max(-1, Math.min(1, diff / DIFF_MAX));
    const mid = [203, 213, 225], more = [29, 78, 216], less = [194, 65, 12];
    const to = t >= 0 ? more : less, k = Math.abs(t);
    return mid.map((c, i) => Math.round(c + (to[i] - c) * Math.sqrt(k)));
  }
  const diffColour = (d) => `rgb(${diffRgb(d).join(",")})`;
  const DIFF_GRADIENT = `linear-gradient(90deg, ${[-40, -20, -5, 0, 5, 20, 40].map((d, i, all) => `${diffColour(d)} ${(i / (all.length - 1) * 100).toFixed(0)}%`).join(", ")})`;

  // The snow as lines (when another layer has the land's colours): the snow edge bold.
  const DEPTH_LINES = [{ v: 1, label: "snow edge", width: 2.6, color: "#e0e7ff" }, { v: 10, label: "10 cm", width: 1.3, color: "#c7d2fe" },
    { v: 25, label: "25 cm", width: 1.3, color: "#c7d2fe" }, { v: 50, label: "50 cm", width: 1.6, color: "#ddd6fe" },
    { v: 100, label: "1 m", width: 1.9, color: "#f5f3ff" }];
  const DIFF_LINES = [{ v: -20, label: "−20", width: 1.6, color: "#fdba74", dash: [5, 4] }, { v: -5, label: "−5", width: 1.2, color: "#fed7aa", dash: [5, 4] },
    { v: 5, label: "+5", width: 1.2, color: "#bfdbfe" }, { v: 20, label: "+20", width: 1.6, color: "#93c5fd" }];
  const isoDay = (ts) => new Date(ts * 1000).toISOString().slice(0, 10);
  const longDay = (ts) => new Date(ts * 1000).toLocaleDateString("en-GB", { day: "numeric", month: "short", year: "numeric", timeZone: "UTC" });

  // shared: where a weather station's marker already stands (app.js), so a snow station at
  // the same spot isn't a second badge under it (ben, Dec 2026: "keep the wind icon but add
  // something ... to show that there is snow data also"). shared.at(lat, lon, map) gives that
  // marker's key or null; shared.set(Map key -> {cm, v, rgb, ink, age, diff}) hands the snow
  // over to those markers to draw as a small tag on their own corner.
  function mapRenderer(onStation, api, shared = null) {
    let layer = null, data = null, mapRef = null, style = { mode: "colour" }, ctl = null, drawn = null;
    let mode = store.get("fw-snow-map-mode") === "diff" ? "diff" : "depth";
    let summaryEl = null, box = null;
    const at = (name) => 2 + data.fields.indexOf(name);
    const todayIso = () => new Date().toISOString().slice(0, 10);
    // The day shown, when it isn't today's readings (a day picked, or the player in the past).
    const pastDay = () => (data?.time != null && isoDay(data.time) < todayIso() ? data.time : null);

    // The field's cells worked out so far (fieldCells): for these readings, zoom and mode.
    let kept = null;
    // The coloured field cut to land, as last drawn, and what for: drawn again on the same
    // box (the map settled inside it), only the badges are placed afresh.
    let pic = null, picCanvas = null, cellCanvas = null;

    // The field between the stations (worked out in km, on a grid fixed to the map, so
    // panning doesn't change it), coloured and cut to land, onto picCanvas: at the canvas's
    // own pixel ratio as lines, else at 1 px a CSS px (a smooth spread, stretched over cells
    // cellPx wide anyway, cut by a land mask that size: the same look for a quarter of the
    // pixels, which a padded picture has a lot of).
    function paintField(w, h, mp, masks, { zoom, corner, pts, diff, lines, dpr }) {
      if (!kept || kept.data !== data || kept.zoom !== zoom || kept.mode !== mode) {
        kept = { data, zoom, mode, field: fieldCells(pts, zoom, (ll) => mp.project(ll, zoom), (q) => mp.unproject(q, zoom)) };
      }
      const C = cellPx(zoom);
      const GX0 = Math.floor(corner.x / C + 1e-9), GY0 = Math.floor(corner.y / C + 1e-9);
      const offX = corner.x - GX0 * C, offY = corner.y - GY0 * C;
      const gw = Math.ceil(w / C) + 2, gh = Math.ceil(h / C) + 2;
      const { v: V, share: SH, km: KM } = kept.field.cells(GX0, GY0, gw, gh);
      const img = lines ? null : new ImageData(gw, gh);
      const vals = lines ? new Float32Array(gw * gh).fill(NaN) : null;
      const rgbOf = diff ? diffRgb : mapRgb, tint = new Map(); // colours by 0.1 cm
      for (let o = 0; o < gw * gh; o++) {
        const v = V[o];
        if (Number.isNaN(v)) continue;
        // How much of the blend comes from stations with snow: where the nearby stations
        // read 0, the snow 30-50 km away doesn't tint the ground around them.
        const share = SH[o];
        const f = Math.max(0, Math.min(1, (KM[o] - FULL_KM) / (REACH_KM - FULL_KM)));
        const cover = 1 - f * f * (3 - 2 * f); // smoothstep: a soft edge, no ring
        if (lines) { if (cover >= 0.35) vals[o] = v; continue; }
        let alpha;
        if (diff) {
          if (Math.abs(v) < 1) continue;
          alpha = Math.min(0.85, 0.3 + Math.abs(v) / 25);
        } else {
          if (v < 1) continue; // under 1 cm counts as bare: no colour
          const g = Math.max(0, Math.min(1, (share - 0.25) / 0.5));
          alpha = Math.min(1, (v - 0.5) / 3) * (0.52 + 0.36 * Math.min(1, v / 40)) * g * g * (3 - 2 * g);
          if (alpha < 0.03) continue;
        }
        const t = Math.round(v * 10);
        let rgb = tint.get(t);
        if (!rgb) tint.set(t, (rgb = rgbOf(t / 10)));
        const j = 4 * o;
        img.data[j] = rgb[0]; img.data[j + 1] = rgb[1]; img.data[j + 2] = rgb[2];
        img.data[j + 3] = Math.round(255 * alpha * cover);
      }
      // On a canvas of its own, so cutting it to land leaves the station marks alone.
      const k = lines ? dpr : 1;
      picCanvas ||= document.createElement("canvas");
      picCanvas.width = Math.round(w * k); // (also clears it)
      picCanvas.height = Math.round(h * k);
      const fc = picCanvas.getContext("2d");
      fc.setTransform(k, 0, 0, k, 0, 0);
      if (lines) {
        globalThis.FerryFields?.isolines(fc, { vals, nx: gw, ny: gh, x0: -offX, y0: -offY, step: C },
          diff ? DIFF_LINES : DEPTH_LINES, { w, h });
      } else {
        cellCanvas ||= document.createElement("canvas");
        cellCanvas.width = gw;
        cellCanvas.height = gh;
        cellCanvas.getContext("2d").putImageData(img, 0, 0);
        fc.imageSmoothingEnabled = true;
        fc.imageSmoothingQuality = "high";
        fc.drawImage(cellCanvas, -offX - C / 2, -offY - C / 2, gw * C, gh * C);
      }
      if (masks?.land) { // snow lies on land: Natural Earth's land is kept
        fc.globalCompositeOperation = "destination-in";
        fc.drawImage(masks.land, 0, 0, w, h);
        fc.globalCompositeOperation = "source-over";
      }
    }

    function draw(ctx, w, h, mp, masks) {
      hits = [];
      const zoom = mp.getZoom();
      // The canvas's corner in px at the zoom: where the badges and the land are, whatever
      // the map does after.
      const corner = mp.project(mp.containerPointToLatLng([0, 0]), zoom);
      hitZoom = zoom;
      drawn = masks?.land ? { land: masks.land, zoom, x: corner.x, y: corner.y } : null;
      if (!data) return;
      const ic = at("cm"), keys = data.info?.keys || [], names = data.info?.names || [];
      const ia = data.fields.includes("age") ? at("age") : -1; // days old: today's not in yet
      const diff = mode === "diff";
      const pts = [];
      data.points.forEach((p, i) => {
        if (p[ic] == null) return;
        if (diff && p[ic + 1] == null) return;
        const s = mp.latLngToContainerPoint([p[0], p[1]]);
        pts.push({ x: s.x, y: s.y, lat: p[0], lon: p[1],
          cm: p[ic], normal: p[ic + 1], key: keys[i], name: names[i], age: ia >= 0 ? p[ia] || 0 : 0,
          v: diff ? p[ic] - p[ic + 1] : p[ic] });
      });
      if (!pts.length) return;
      const pxKmEq = 256 * 2 ** zoom / 40075.016;
      const lines = style.mode === "lines";
      if (REACH_KM * pxKmEq * 2 > CELL * 1.5) {
        const dpr = ctx.getTransform().a || 1;
        const key = [data, zoom, mode, style.mode, corner.x, corner.y, w, h, masks?.land || null, dpr];
        if (!pic || pic.some((k, i) => k !== key[i])) {
          paintField(w, h, mp, masks, { zoom, corner, pts, diff, lines, dpr });
          pic = key;
        }
        ctx.drawImage(picCanvas, 0, 0, w, h);
      }
      // The stations: one badge with the depth right on the station where there's room
      // (deepest first), ringed in its colour; a small dot for those crowded out.
      // Zoomed out, a few badges well apart (wider apart on a phone) and nothing else: the
      // colour field already shows the spread. The stations crowded out get a small dot
      // only from zoom 7, and bare ones only from zoom 8.
      // A padded picture (fields.js) reaches past the view (`screen` in it): the view's
      // stations are placed first, as without the margin, then the margin's, so a pan brings
      // in badges already drawn.
      const scr = mp.screen || { x: 0, y: 0, w, h };
      const near = (p, m) => p.x > scr.x - m && p.y > scr.y - m && p.x < scr.x + scr.w + m && p.y < scr.y + scr.h + m;
      const phone = scr.w < 600;
      const gapX = zoom <= 5 ? (phone ? 64 : 48) : zoom <= 6 ? (phone ? 52 : 40) : 30;
      const gapY = zoom <= 5 ? (phone ? 40 : 30) : zoom <= 6 ? (phone ? 32 : 24) : 18;
      const placed = [], dots = [];
      pts.sort((p, q) => q.cm - p.cm);
      const inView = [], around = [];
      for (const p of pts) {
        if (p.x < -20 || p.y < -20 || p.x > w + 20 || p.y > h + 20) continue;
        (near(p, 20) ? inView : around).push(p);
      }
      const onMarks = new Map();
      for (const p of inView.concat(around)) {
        const under = shared?.at(p.lat, p.lon, mp);
        if (under != null) { // its tag goes on the weather station's marker instead
          if (!onMarks.has(under)) onMarks.set(under, p);
          continue;
        }
        // No half badges at the view's edge, nor under the button column on a phone; in the
        // margin, none at the picture's edge nor peeking into the view.
        const inside = near(p, 20)
          ? p.x > scr.x + 18 && p.x < scr.x + scr.w - (phone ? 72 : 18) && p.y > scr.y + 12 && p.y < scr.y + scr.h - 12
          : p.x > 18 && p.x < w - 18 && p.y > 12 && p.y < h - 12 && !near(p, 40);
        const free = inside && placed.every((q) => Math.abs(q.x - p.x) > gapX || Math.abs(q.y - p.y) > gapY);
        // As lines over another layer's colours, the numbers only zoomed in.
        if (free && (lines ? zoom >= 7 : zoom >= 7 || p.cm > 0 || (diff && Math.abs(p.v) >= 1))) placed.push(p);
        else if (zoom >= 8 || (zoom >= 7 && (p.cm > 0 || diff))) dots.push(p);
      }
      const ring = (p) => (diff ? diffColour(p.v) : p.cm > 0 ? mapColour(p.cm) : "#cbd5e1");
      for (const p of dots) {
        ctx.beginPath();
        ctx.arc(p.x, p.y, 2.6, 0, 2 * Math.PI);
        ctx.fillStyle = ring(p);
        ctx.fill();
        ctx.lineWidth = 1;
        ctx.strokeStyle = "rgba(255, 255, 255, 0.85)";
        ctx.stroke();
      }
      ctx.font = "600 11px system-ui, -apple-system, Segoe UI, Roboto, sans-serif";
      ctx.textAlign = "center";
      ctx.textBaseline = "middle";
      const badge = store.get("fw-snow-badge") || "c";
      const fillOf = (p) => (diff ? diffRgb(p.v) : p.cm > 0 ? mapRgb(p.cm) : [226, 232, 240]);
      const inkOn = (c) => (0.2126 * c[0] + 0.7152 * c[1] + 0.0722 * c[2] > 150 ? "#0b1220" : "#ffffff");
      for (const p of placed) {
        const dv = Math.round(p.v);
        const text = diff ? (dv > 0 ? `+${dv}` : dv < 0 ? `−${-dv}` : "±0") : `${p.cm}`;
        let tw = Math.max(20, ctx.measureText(text).width + 11);
        if (badge === "d") { // the number alone, with a dark halo
          ctx.font = "800 13px system-ui, -apple-system, Segoe UI, Roboto, sans-serif";
          ctx.lineWidth = 4;
          ctx.strokeStyle = "rgba(8, 13, 26, 0.9)";
          ctx.strokeText(text, p.x, p.y + 0.5);
          ctx.fillStyle = "#ffffff";
          ctx.fillText(text, p.x, p.y + 0.5);
          tw = ctx.measureText(text).width + 4;
          ctx.font = "600 11px system-ui, -apple-system, Segoe UI, Roboto, sans-serif";
        } else {
          const col = fillOf(p);
          ctx.beginPath();
          if (badge === "c") { tw = Math.max(26, tw); ctx.roundRect(p.x - tw / 2, p.y - 9, tw, 18, 9); } // always an oval (ben's pick)
          else ctx.roundRect(p.x - tw / 2, p.y - 8.5, tw, 17, 8.5);
          ctx.fillStyle = badge === "a" ? "rgba(8, 13, 26, 0.86)" : `rgb(${col.join(",")})`;
          ctx.fill();
          ctx.lineWidth = badge === "c" ? 2 : 1.6;
          ctx.strokeStyle = badge === "a" ? ring(p) : badge === "b" ? "rgba(8, 13, 26, 0.9)" : "#ffffff";
          if (p.age) ctx.setLineDash([3, 2.5]); // an earlier day's reading (today's not in yet)
          ctx.stroke();
          ctx.setLineDash([]);
          ctx.fillStyle = badge === "a"
            ? (diff ? (dv >= 1 ? "#93c5fd" : dv <= -1 ? "#fdba74" : "#cbd5e1") : p.cm > 0 ? "#ffffff" : "#94a3b8")
            : inkOn(col);
          ctx.fillText(text, p.x, p.y + 0.5);
        }
        // A small mark: above or below the usual for the day.
        if (!diff && p.normal != null && Math.abs(p.cm - p.normal) >= Math.max(3, 0.25 * p.normal)) {
          ctx.fillStyle = p.cm > p.normal ? "#7dd3fc" : "#fca5a5";
          ctx.beginPath();
          const up = p.cm > p.normal, ax = p.x + tw / 2 + 5, y = p.y;
          ctx.moveTo(ax - 3, y + (up ? 2 : -2)); ctx.lineTo(ax + 3, y + (up ? 2 : -2)); ctx.lineTo(ax, y + (up ? -3 : 3));
          ctx.fill();
        }
        if (p.key) hits.push({ x: corner.x + p.x, y: corner.y + p.y, hw: tw / 2 + 3, key: p.key, lat: p.lat, lon: p.lon, name: p.name });
      }
      if (shared) {
        const tags = new Map();
        for (const [k, p] of onMarks) {
          const col = fillOf(p);
          tags.set(k, { cm: p.cm, v: p.v, diff, age: Boolean(p.age), rgb: col, ink: inkOn(col) });
          // A tap on that marker still opens the snow station's winters (as the badge did).
          if (p.key) hits.push({ x: corner.x + p.x, y: corner.y + p.y, hw: 13, key: p.key, lat: p.lat, lon: p.lon, name: p.name });
        }
        shared.set(tags);
      }
    }

    // A tap on a badge opens that station's winters, even where a weather station's or a
    // ship's marker sits on the same spot (they would take the tap otherwise: the
    // FMI stations measure snow and weather at the same place).
    // hits: where the badges are, in px at the zoom they were drawn at (hitZoom), so they
    // still hold after a pan that didn't draw the picture again.
    let hits = [], hitMap = null, hitZoom = null;
    function badgeAt(ev) {
      if (!layer || !mapRef || !hits.length || mapRef.getZoom() !== hitZoom) return null;
      const r = mapRef.getContainer().getBoundingClientRect(), o = mapRef.getPixelBounds().min;
      const x = o.x + ev.clientX - r.left, y = o.y + ev.clientY - r.top;
      return hits.find((b) => Math.abs(b.x - x) <= b.hw && Math.abs(b.y - y) <= 11) || null;
    }
    function listenForBadges(map) {
      if (hitMap === map) return;
      hitMap = map;
      const box = map.getContainer();
      box.addEventListener("click", (ev) => {
        if (ev.target.closest?.(".leaflet-control, .leaflet-popup")) return;
        const b = badgeAt(ev);
        if (!b) return;
        ev.stopPropagation();
        ev.preventDefault();
        onStation(b.key, [b.lat, b.lon], b.name);
      }, true);
      // A hand over a badge, so it reads as something to tap (the badges are drawn on a
      // canvas, which has no cursor of its own).
      let over = false;
      box.addEventListener("mousemove", (ev) => {
        const on = Boolean(!ev.buttons && !ev.target.closest?.(".leaflet-control, .leaflet-popup") && badgeAt(ev));
        if (on !== over) { over = on; box.style.cursor = on ? "pointer" : ""; }
      }, { passive: true });
    }

    // The land for the box drawn, kept for the next drawing of the same box (a day stepped
    // through, the weather stations moved); zoomed in, where the chart's water sharpens the
    // coast as it comes in, made afresh each time.
    let landKept = null;
    const prepare = async (mp, w, h) => {
      if (!data) return null;
      const zoom = mp.getZoom(), c = mp.project(mp.containerPointToLatLng([0, 0]), zoom);
      const key = `${zoom}|${c.x}|${c.y}|${w}|${h}`;
      if (zoom < SHARP_Z && landKept?.key === key) return { land: landKept.land };
      const land = await landMask(api, mp, w, h);
      landKept = zoom < SHARP_Z && land ? { key, land } : null;
      return { land };
    };

    function nearest(latlng, mp) {
      if (!data) return null;
      const s = mp.latLngToContainerPoint(latlng), ic = at("cm");
      let best = null, bd = 16 * 16;
      data.points.forEach((p, i) => {
        if (p[ic] == null) return;
        const q = mp.latLngToContainerPoint([p[0], p[1]]);
        const d = (q.x - s.x) ** 2 + (q.y - s.y) ** 2;
        if (d < bd) { bd = d; best = i; }
      });
      return best;
    }

    // Whether a spot is land on the picture last drawn (the snow is cut to it): null when
    // the map has zoomed since, the spot is off it, or there's no mask to ask.
    function onLand(latlng, mp) {
      if (!drawn || mp.getZoom() !== drawn.zoom) return null;
      const q = mp.project(latlng, drawn.zoom), x = Math.round(q.x - drawn.x), y = Math.round(q.y - drawn.y);
      if (x < 0 || y < 0 || x >= drawn.land.width || y >= drawn.land.height) return null;
      try { return drawn.land.getContext("2d").getImageData(x, y, 1, 1).data[3] > 96; } catch { return null; }
    }

    // The field at a spot, worked out as the picture is (the same weights, in km), and the
    // nearest station with a reading, for a tap away from the stations.
    function fieldAt(lat, lon) {
      const ic = at("cm"), diff = mode === "diff";
      const kmY = 111.2, kmX = 111.2 * Math.cos(lat * Math.PI / 180);
      const R2 = REACH_KM * REACH_KM;
      let sw = 0, sv = 0, sb = 0, best = Infinity, near = -1;
      data.points.forEach((p, i) => {
        if (p[ic] == null || (diff && p[ic + 1] == null)) return;
        const kx = (p[1] - lon) * kmX, ky = (p[0] - lat) * kmY, d2 = kx * kx + ky * ky;
        if (d2 < best) { best = d2; near = i; }
        if (d2 >= R2) return;
        const wgt = weight(d2);
        sw += wgt;
        sv += wgt * (diff ? p[ic] - p[ic + 1] : p[ic]);
        if (p[ic] >= 1) sb += wgt;
      });
      if (near < 0) return null;
      const km = Math.sqrt(best);
      const f = Math.max(0, Math.min(1, (km - FULL_KM) / (REACH_KM - FULL_KM)));
      const cover = 1 - f * f * (3 - 2 * f);
      return { v: sw ? sv / sw : null, share: sw ? sb / sw : 0, cover, near, km };
    }

    function tapLines(latlng, mp) {
      const land = onLand(latlng, mp);
      if (land === false) return null; // the sea: the snow is drawn on land only
      const got = fieldAt(latlng.lat, latlng.lng);
      if (!got) return null;
      const ic = at("cm"), ia = data.fields.includes("age") ? at("age") : -1;
      const p = data.points[got.near], name = data.info?.names?.[got.near] || "the nearest station";
      const key = data.info?.keys?.[got.near];
      const km = got.km < 10 ? got.km.toFixed(1) : Math.round(got.km);
      const age = ia >= 0 ? p[ia] || 0 : 0;
      const old = age === 1 ? " yesterday" : age > 1 ? ` ${age} days ago` : "";
      const past = pastDay();
      const on = past != null ? ` on ${longDay(past)}` : "";
      let main;
      if (got.v == null || got.cover < 0.35) {
        main = "Snow: no station near enough to tell";
      } else if (mode === "diff") {
        const d = Math.round(got.v);
        main = Math.abs(got.v) < 1 ? `About the usual snow${on}` : `About ${Math.abs(d)} cm ${d > 0 ? "more" : "less"} snow than usual${on}`;
      } else {
        const g = Math.max(0, Math.min(1, (got.share - 0.25) / 0.5));
        const bare = got.v < 1 || g * g * (3 - 2 * g) < 0.15;
        main = bare ? `No snow here${on}` : `Snow about ${Math.round(got.v)} cm${on}`;
      }
      const usual = mode === "diff" && p[ic + 1] != null ? ` (usually ${p[ic + 1]})` : "";
      const lines = [main, got.v != null && got.cover >= 0.35 ? "worked out from the stations around" : null,
        `Nearest: ${name}, ${p[ic]} cm${old}${usual} · ${km} km`];
      if (key) lines.go = { label: `Open ${name} ›`, run: () => onStation(key, [p[0], p[1]], name) };
      return lines;
    }

    function redraw() { layer?.redraw(); summaryEl && (summaryEl.textContent = summaryText()); }

    function summaryText() {
      if (!data) return "";
      const ic = at("cm"), names = data.info?.names || [];
      const past = pastDay();
      const when = past != null ? longDay(past) : null;
      const rows = data.points.map((p, i) => [p[ic], names[i], p[ic + 1]]).filter((p) => p[0] != null);
      if (!rows.length) return when ? `No measurements on ${when}` : "No snow measurements for this day yet";
      if (mode === "diff") {
        const withU = rows.filter((p) => p[2] != null);
        const more = withU.filter((p) => p[0] - p[2] >= 1).length, less = withU.filter((p) => p[2] - p[0] >= 1).length;
        return `${when ? `${when}: ` : ""}more snow than usual at ${more}, less at ${less} of ${withU.length} stations`;
      }
      const snowy = rows.filter((p) => p[0] >= 1);
      if (!snowy.length) return `${when ? `${when}: ` : ""}no snow at any of the ${rows.length} stations`;
      const top = snowy.reduce((a, b) => (b[0] > a[0] ? b : a));
      return `${when ? `${when}: ` : ""}snow at ${snowy.length} of ${rows.length} stations, deepest ${top[0]} cm at ${top[1]}`;
    }

    // Under the layer's switch: depth or against the usual, and any day since 1959, which
    // moves the shared player there (into that winter, with the other layers that are on).
    function controls(c) {
      ctl = c || ctl;
      box = document.createElement("div");
      box.className = "snow-map-controls";
      const day = ctl?.time ? isoDay(ctl.time) : todayIso();
      box.innerHTML = `<div class="segmented" role="group" aria-label="Colour by">
          <button type="button" data-m="depth" aria-pressed="${mode === "depth"}">Depth</button>
          <button type="button" data-m="diff" aria-pressed="${mode === "diff"}">Against the usual</button></div>
        <div class="snow-map-day"><button type="button" data-step="-1" aria-label="Day before">‹</button>
          <input type="date" min="1959-07-01" max="${todayIso()}" value="${day}" aria-label="Day to show">
          <button type="button" data-step="1" aria-label="Day after">›</button>
          <button type="button" class="snow-map-now" ${ctl?.period ? "" : "hidden"}>Back to now</button></div>
        <div class="small muted snow-map-sum"></div>`;
      summaryEl = box.querySelector(".snow-map-sum");
      summaryEl.textContent = summaryText();
      const input = box.querySelector("input"), now = box.querySelector(".snow-map-now");
      const tsOf = (iso) => Date.parse(`${iso}T00:00:00Z`) / 1000;
      box.querySelectorAll("[data-m]").forEach((b) => b.addEventListener("click", () => {
        mode = b.dataset.m;
        store.set("fw-snow-map-mode", mode);
        box.querySelectorAll("[data-m]").forEach((x) => x.setAttribute("aria-pressed", String(x === b)));
        redraw();
        ctl?.redraw();
      }));
      input.addEventListener("change", () => {
        if (!input.value || !ctl) return;
        if (input.value >= todayIso() && !ctl.period) return;
        ctl.goTo(tsOf(input.value));
      });
      box.querySelectorAll("[data-step]").forEach((b) => b.addEventListener("click", () => {
        if (!ctl) return;
        const by = Number(b.dataset.step), before = ctl.time;
        ctl.step(by);
        // At the end of the latest three weeks: on into that winter.
        if (ctl.time === before && before != null) {
          const ts = before + by * 86400;
          if (isoDay(ts) >= "1959-07-01" && isoDay(ts) <= todayIso()) ctl.goTo(ts);
        }
      }));
      now.addEventListener("click", () => ctl?.live());
      return box;
    }

    // The player moved: the day field and "Back to now" follow it.
    function sync(c) {
      ctl = c || ctl;
      if (!box || !box.isConnected || !ctl) return;
      const input = box.querySelector("input");
      if (ctl.time != null && document.activeElement !== input) input.value = isoDay(ctl.time);
      box.querySelector(".snow-map-now").hidden = !ctl.period;
    }

    return {
      extra: controls,
      sync,
      draw(group, d, { opacity, map, style: st }) {
        data = d;
        mapRef = map;
        listenForBadges(map);
        style = st || { mode: "colour" };
        if (!layer) {
          const F = globalThis.FerryFields;
          layer = F.canvasLayer(function (ctx, w, h, mp, ready) { draw(ctx, w, h, mp, ready); }, prepare, { pad: true });
          layer.setOpacity(opacity);
          layer.addTo(map);
        } else {
          layer.setOpacity(opacity);
          layer.redraw();
        }
      },
      hide() { layer?.remove(); layer = null; data = null; hits = []; hitZoom = null; drawn = null; kept = null; pic = null; picCanvas = null; cellCanvas = null; landKept = null; shared?.set(new Map()); },
      refresh() { if (layer && data) layer.redraw(); }, // the weather stations moved or changed
      valueAt(latlng, map) {
        if (!data) return null;
        const i = nearest(latlng, map);
        if (i == null) return tapLines(latlng, map); // the field there, and the nearest reading
        const key = data.info?.keys?.[i];
        const p = data.points[i];
        if (key) setTimeout(() => onStation(key, [p[0], p[1]], data.info?.names?.[i]), 0);
        return null; // the history opens instead of a popup
      },
      linesKey() { return mode === "diff" ? "cm against the usual, dashed where less" : "depth lines, the snow edge bold"; },
      legend() {
        const past = pastDay();
        const note = past != null ? `on ${longDay(past)}` : "tap a station for its winters";
        const hint = past == null; // just a tip: phones leave it out to keep the legend small
        // How fresh each country's readings are, on the newest day (FMI's come in a day later).
        let fresh = "";
        const latest = data?.info?.latest;
        if (latest && data.time != null) {
          const day = isoDay(data.time), order = [["fmi", "Finland"], ["smhi", "Sweden"], ["met", "Norway"]];
          const got = order.filter(([k]) => latest[k]);
          if (got.length && got.every(([k]) => latest[k] <= day) && got.some(([k]) => latest[k] === day || latest[k] >= todayIso())) {
            const label = (iso) => (iso === todayIso() ? "today" : new Date(`${iso}T12:00:00Z`).toLocaleDateString("en-GB", { day: "numeric", month: "short", timeZone: "UTC" }));
            fresh = got.every(([k]) => latest[k] === todayIso())
              ? "All readings from today"
              : `Readings: ${got.map(([k, name]) => `${name} ${label(latest[k])}`).join(" · ")}`;
            if (got.some(([k]) => latest[k] < day)) fresh += " · dashed: an earlier day";
          }
        }
        if (mode === "diff") {
          return { unit: "cm against the usual", gradient: DIFF_GRADIENT, note, hint, fresh,
            ticks: [[0, "−40"], [33.3, "−5"], [50, "0"], [66.7, "+5"], [100, "+40"]] };
        }
        return { unit: "cm", gradient: MAP_GRADIENT, note, hint, fresh,
          ticks: [[0, 0], [33.3, 15], [50, 30], [66.7, 60], [100, "150+"]] };
      },
      summary() { return data ? summaryText() : null; },
      get map() { return mapRef; },
    };
  }

  // --- the view ---------------------------------------------------------------------------

  function create({ api, center, locate, tap = null, shared = null }) {
    let stations = null, progress = null, report = null, key = store.get("fw-snow-station");
    let compare = [], metric = store.get("fw-snow-metric") || "days", tab = "station", loading = 0;

    const box = document.createElement("section");
    box.className = "snow-view";
    box.hidden = true;
    box.setAttribute("aria-label", "Snow history");
    box.innerHTML = `
      <div class="snow-head">
        <div class="snow-title">
          <h2><span aria-hidden="true">❄</span> Snow</h2>
          <div class="segmented snow-tabs" role="group" aria-label="Show">
            <button type="button" data-tab="station" aria-pressed="true">One station</button>
            <button type="button" data-tab="today" aria-pressed="false">Today everywhere</button>
            <button type="button" data-tab="decades" aria-pressed="false">Decades</button>
          </div>
        </div>
        <button type="button" class="icon-button plain snow-close" aria-label="Close"><svg viewBox="0 0 24 24" aria-hidden="true"><path d="M6 6l12 12M18 6L6 18"/></svg></button>
      </div>
      <div class="snow-body"></div>
      <div class="snow-tip" hidden></div>`;
    document.body.append(box);
    const body = box.querySelector(".snow-body");
    const tip = box.querySelector(".snow-tip");
    box.querySelector(".snow-close").addEventListener("click", close);
    box.querySelectorAll(".snow-tabs button").forEach((b) => b.addEventListener("click", () => {
      tab = b.dataset.tab;
      box.querySelectorAll(".snow-tabs button").forEach((x) => x.setAttribute("aria-pressed", String(x === b)));
      render();
    }));
    document.addEventListener("keydown", (e) => { if (e.key === "Escape" && !box.hidden) close(); });
    let resizeT = 0;
    window.addEventListener("resize", () => { clearTimeout(resizeT); resizeT = setTimeout(() => { if (!box.hidden) render(); }, 150); });

    async function loadStations() {
      try {
        const got = await api("api/snow");
        stations = got.stations;
        progress = got.progress;
      } catch (err) {
        console.error(err);
        stations = stations || [];
        FerryAgain.later(reload);
      }
    }
    // What couldn't be fetched, again, while this window is open (again.js).
    let wanted = null; // the station asked for
    async function reload() {
      if (box.hidden) return;
      if (!stations?.length) await loadStations();
      const k = wanted || defaultKey();
      if (k && !report) await loadReport(k);
      else render();
    }

    function defaultKey() {
      if (!stations?.length) return null;
      // The last station looked at, unless it has stopped measuring (an earlier version could
      // pick one of those by itself while the history was still downloading).
      if (key && stations.some((s) => s.k === key && isActive(s))) return key;
      const c = center();
      const active = stations.filter(isActive);
      const long = active.filter((s) => s.y0 <= 1990);
      const pool = long.length ? long : active.length ? active : stations;
      return pool.reduce((a, b) => (km(c, b) < km(c, a) ? b : a)).k;
    }

    async function loadReport(k) {
      const token = ++loading;
      wanted = k;
      body.querySelector(".snow-station-body")?.classList.add("loading");
      try {
        const got = await api(`api/snow/${encodeURIComponent(k)}`);
        if (token !== loading) return;
        report = got;
        key = k;
        store.set("fw-snow-station", k);
        compare = defaultCompare();
      } catch (err) {
        console.error(err);
        if (token === loading) { report = null; FerryAgain.later(reload); }
      }
      if (token === loading && !box.hidden) render();
    }

    // Last winter, to start with.
    function defaultCompare() {
      const ys = report.seasons.filter((s) => s.ok && s.y < report.season).map((s) => s.y);
      return ys.length ? [ys[ys.length - 1]] : [];
    }

    async function open(k) {
      box.hidden = false;
      document.body.classList.add("snow-open");
      if (k) { tab = "station"; syncTabs(); }
      if (!stations || !report) body.innerHTML = '<p class="snow-wait">Loading the snow records…</p>';
      // Ask where this device is; wait a moment for it (the first station is the nearest),
      // and redraw the nearest-first lists if it comes later.
      const before = center().label;
      const fix = locate ? locate() : Promise.resolve(null);
      fix.then((got) => { if (got && !box.hidden && center().label !== before && tab === "today") render(); });
      await Promise.all([loadStations(), Promise.race([fix, new Promise((r) => setTimeout(r, 2500))])]);
      const want = k || defaultKey();
      if (!want) { render(); return; }
      if (!report || report.station.k !== want) await loadReport(want);
      else render();
    }

    function syncTabs() {
      box.querySelectorAll(".snow-tabs button").forEach((x) => x.setAttribute("aria-pressed", String(x.dataset.tab === tab)));
    }

    function close() {
      box.hidden = true;
      tip.hidden = true;
      document.body.classList.remove("snow-open");
    }

    // --- pieces ---

    function progressNote() {
      if (!progress) return "";
      const parts = [];
      if (progress.fmi < 1) parts.push(`Finland back to ${progress.fmi_from ? progress.fmi_from.slice(0, 4) : "this autumn"}`);
      if (progress.smhi < 1 && progress.smhi_stations) parts.push(`Sweden ${Math.round(progress.smhi * progress.smhi_stations)} of ${progress.smhi_stations} stations`);
      if (progress.met != null && progress.met < 1 && progress.met_stations) parts.push(`Norway ${Math.round(progress.met * progress.met_stations)} of ${progress.met_stations} stations`);
      const err = progress.error ? ` Last try failed (${esc(progress.error)}); it tries again shortly.` : "";
      return (parts.length || err ? `<p class="snow-progress">Still collecting the records (${parts.join(", ") || "paused"}). They fill in over the next hours.${err}</p>` : "") + norwayBox();
    }

    // Norway's snow needs MET Norway's free client ID (an email address is all it takes).
    function norwayBox() {
      if (!progress || progress.met_key === true) return "";
      const refused = progress.met_key === "refused";
      return `<form class="snow-norway">
          <strong>${refused ? "MET Norway didn't accept that client ID" : "Add Norway"}</strong>
          <span>Norway's snow comes from MET Norway's Frost service, which asks for a free client ID. Get one with your email address at <a href="https://frost.met.no/auth/requestCredentials.html" target="_blank" rel="noopener">frost.met.no</a> and paste the <em>client ID</em> here (not the secret).</span>
          <span class="snow-norway-row"><input name="id" autocomplete="off" spellcheck="false" placeholder="Client ID" aria-label="MET Norway client ID"><button type="submit">Save</button></span>
        </form>`;
    }

    function wireNorway() {
      const f = body.querySelector(".snow-norway");
      if (!f) return;
      f.addEventListener("submit", async (e) => {
        e.preventDefault();
        const id = f.elements.id.value.trim();
        if (!id) return;
        f.querySelector("button").disabled = true;
        try {
          const got = await api("api/snow/frost", { method: "POST", body: { client_id: id } });
          progress = got.progress;
          f.outerHTML = '<p class="snow-progress">Saved. Norway\'s stations are being listed; their history fills in over the next hours.</p>';
        } catch (err) {
          f.querySelector("button").disabled = false;
          f.querySelector("strong").textContent = "Couldn't save it";
        }
      });
    }

    function render() {
      renderBody();
      wireNorway();
      body.querySelectorAll(".snow-today li[data-k]").forEach((li) => li.addEventListener("click", () => {
        tab = "station"; syncTabs(); loadReport(li.dataset.k);
        box.scrollTo({ top: 0 });
      }));
    }

    function renderBody() {
      tip.hidden = true;
      if (!stations || !stations.length) {
        body.innerHTML = `<p class="snow-wait">Collecting the snow records from FMI, SMHI and MET Norway. This winter's numbers come first, within a few minutes; the history back to 1959 fills in over the next hours.</p>${progressNote()}`;
        return;
      }
      if (tab === "today") { renderToday(); return; }
      if (tab === "decades") { renderDecades(); return; }
      if (!report) { body.innerHTML = '<p class="snow-wait">Loading…</p>'; return; }
      renderStation();
    }

    function picker() {
      const st = report.station;
      // "since 1970" while it still measures (not "1970–2027": the winter 2026–27 is this one)
      const ys = report.seasons, lastY = ys.length ? ys[ys.length - 1].y : null;
      const years = !ys.length ? "" : lastY >= thisSeason() - 1 ? `since ${ys[0].y}` : `${ys[0].y}–${lastY + 1}`;
      return `<div class="snow-pick">
          <button type="button" class="snow-pick-button" aria-haspopup="listbox"><strong>${esc(st.n)}</strong><span>${src(st.src)[0]} · ${years}</span><svg viewBox="0 0 24 24" aria-hidden="true"><path d="M6 9l6 6 6-6"/></svg></button>
          ${st.joined?.length ? `<p class="snow-joined">Its own readings from ${st.own0}; before that ${st.joined.map((j) => `<button type="button" class="snow-joined-k" data-k="${esc(j.k)}">${esc(j.n)}</button> (${j.km} km away, ${j.y0}–${j.y1 + 1})`).join(", then ")}, a station that has since closed.</p>` : ""}
          <div class="snow-pick-list" hidden>
            <input type="search" placeholder="Find a station" aria-label="Find a station">
            <ul role="listbox"></ul>
          </div>
        </div>`;
    }

    function fillPicker(listEl, query = "") {
      const c = center();
      const q = query.trim().toLowerCase();
      const found = stations.filter((s) => !q || s.n.toLowerCase().includes(q));
      // Stations still measuring first, nearest first; the stopped ones after them, greyed.
      const open = nearestTo(found.filter(isActive), c, 80);
      const shut = nearestTo(found.filter((s) => !isActive(s)), c, q ? 80 : 30);
      const row = (s) => `<li role="option" data-k="${esc(s.k)}" aria-selected="${s.k === key}"${isActive(s) ? "" : ' class="closed"'}>
          <span class="snow-swatch" style="background:${s.cm != null ? depthColour(s.cm) : "transparent"}"></span>
          <span><strong>${esc(s.n)}</strong><small>${src(s.src)[1]} · ${spanText(s)} · ${kmText(s.d)}</small></span>
          <span class="snow-pick-cm">${s.cm != null ? `${s.cm} cm` : ""}</span></li>`;
      const head = open.length && !q ? `<li class="snow-pick-from">Nearest to ${esc(c.label || "the map's centre")} first</li>` : "";
      const shutHead = shut.length ? `<li class="snow-pick-from">Stopped measuring (history only)</li>` : "";
      listEl.querySelector("ul").innerHTML = (open.length || shut.length)
        ? head + open.map(row).join("") + shutHead + shut.map(row).join("")
        : '<li class="muted">No station by that name</li>';
    }

    function wirePicker() {
      const wrap = body.querySelector(".snow-pick");
      if (!wrap) return;
      const list = wrap.querySelector(".snow-pick-list"), input = list.querySelector("input");
      wrap.querySelector(".snow-pick-button").addEventListener("click", () => {
        list.hidden = !list.hidden;
        if (!list.hidden) { fillPicker(list); input.value = ""; input.focus({ preventScroll: true }); }
      });
      input.addEventListener("input", () => fillPicker(list, input.value));
      list.querySelector("ul").addEventListener("click", (e) => {
        const li = e.target.closest("li[data-k]");
        if (!li) return;
        list.hidden = true;
        loadReport(li.dataset.k);
      });
      wrap.querySelectorAll(".snow-joined-k").forEach((b) => b.addEventListener("click", () => loadReport(b.dataset.k)));
    }

    function hero() {
      const t = report.today, now = report.seasons[report.seasons.length - 1];
      const deep = report.records.deepest;
      const tiles = [];
      if (t) {
        const vs = t.normal == null ? "" : t.cm > t.normal + 0.5 ? `${Math.round(t.cm - t.normal)} cm more than usual` : t.cm < t.normal - 0.5 ? `${Math.round(t.normal - t.cm)} cm less than usual` : "about the usual";
        const rank = t.below != null && t.cm > 0 ? `Deeper than ${t.below}% of winters on this date`
          : t.cm === 0 ? (t.normal > 0 ? "Bare ground, though there's usually snow by now" : "No snow, as usual for the date") : "";
        tiles.push(`<div class="snow-hero-main"><span class="snow-big" style="--c:${depthColour(Math.max(t.cm, 10))}">${t.cm}<small> cm</small></span>
          <span class="snow-hero-text"><strong>${t.d === report.dos ? "Today" : dosLabel(t.d)}${vs ? ` · ${vs}` : ""}</strong>${rank ? `<span>${rank}</span>` : ""}</span></div>`);
      } else {
        tiles.push('<div class="snow-hero-main"><span class="snow-hero-text"><strong>No measurement in the last week</strong><span>The station may be closed or late with its numbers.</span></span></div>');
      }
      const small = [];
      if (t && t.days != null) small.push(["Snow days so far", `${t.days}`, t.days_normal != null ? `usual by now ${t.days_normal}` : ""]);
      if (now && now.y === report.season && now.max != null) small.push(["Deepest this winter", `${now.max} cm`, now.max_d != null && now.max > 0 ? dosLabel(now.max_d) : ""]);
      if (deep) small.push(["Deepest on record", `${deep.cm} cm`, `${dosLabel(deep.d)} ${yearOf(deep.y, deep.d)}`]);
      const tr = report.trend;
      if (tr.days != null) small.push(["Snow days trend", `${tr.days > 0 ? "+" : ""}${tr.days}`, "days a decade"]);
      return `<div class="snow-hero">${tiles.join("")}<div class="snow-tiles">${small.map(([a, b, c]) => `<div class="snow-tile"><span>${esc(a)}</span><strong>${esc(b)}</strong><small>${esc(c)}</small></div>`).join("")}</div></div>`;
    }

    // This winter (and the compared ones) against the usual.
    function seasonChart(width) {
      const n = report.normal, depth = new Map(report.depth);
      const cur = depth.get(report.season) || [];
      const lines = [{ y: report.season, vals: cur.slice(0, report.dos + 1), colour: "#ffffff", width: 2.6, label: "This winter" },
        ...compare.map((y, i) => ({ y, vals: depth.get(y) || [], colour: COMPARE[i], width: 1.8, label: seasonLabel(y) }))];
      // The days to show: October to May, wider when snow came earlier or stayed later.
      let x0 = 92, x1 = 334;
      const any = (arr) => arr.forEach((v, d) => { if (v > 0) { x0 = Math.min(x0, d - 4); x1 = Math.max(x1, d + 4); } });
      lines.forEach((l) => any(l.vals));
      (n.p90 || []).forEach((v, d) => { if (v > 0.5) { x0 = Math.min(x0, d - 4); x1 = Math.max(x1, d + 4); } });
      x0 = Math.max(0, x0); x1 = Math.min(364, x1);
      let top = 5;
      for (let d = x0; d <= x1; d++) {
        top = Math.max(top, n.p90[d] ?? 0, n.rec[d] ?? 0);
        for (const l of lines) if (l.vals[d] > top) top = l.vals[d];
      }
      const ymax = niceMax(top * 1.05);
      const H = width < 560 ? 230 : 300, L = 34, R = 10, T = 12, B = 24;
      const X = (d) => L + ((d - x0) / (x1 - x0)) * (width - L - R);
      const Y = (v) => T + (1 - v / ymax) * (H - T - B);
      // skip: days left out of this path (filled-in days for the solid line); only: the
      // filled-in days plus the readings either side (for the dashed line).
      const path = (arr, skip = null, only = null) => {
        let s = "", pen = false;
        for (let d = x0; d <= x1; d++) {
          const v = arr[d];
          const out = v == null || v === MISSING || (skip && skip[d])
            || (only && !(only[d] || only[d - 1] || only[d + 1]));
          if (out) { pen = false; continue; }
          s += `${pen ? "L" : "M"}${X(d).toFixed(1)},${Y(v).toFixed(1)}`;
          pen = true;
        }
        return s;
      };
      lines.forEach((l) => { l.est = estMask(l.y); });
      const stroke = (l, colour, width) => `<path d="${path(l.vals, l.est)}" fill="none" stroke="${colour}" stroke-width="${width}" stroke-linejoin="round" stroke-linecap="round"/>`
        + (l.est ? `<path d="${path(l.vals, null, l.est)}" fill="none" stroke="${colour}" stroke-width="${Math.max(1.2, width - 0.8)}" stroke-dasharray="2 4" stroke-linecap="round" opacity="0.85"/>` : "");
      const band = (lo, hi) => {
        let up = "", down = "";
        for (let d = x0; d <= x1; d++) {
          if (lo[d] == null || hi[d] == null) continue;
          up += `${up ? "L" : "M"}${X(d).toFixed(1)},${Y(hi[d]).toFixed(1)}`;
        }
        for (let d = x1; d >= x0; d--) {
          if (lo[d] == null || hi[d] == null) continue;
          down += `L${X(d).toFixed(1)},${Y(lo[d]).toFixed(1)}`;
        }
        return up ? `${up}${down}Z` : "";
      };
      const ticks = [];
      for (let v = 0; v <= ymax; v += ymax / 4) ticks.push(v);
      const grid = ticks.map((v) => `<line x1="${L}" x2="${width - R}" y1="${Y(v)}" y2="${Y(v)}" class="grid"/><text x="${L - 6}" y="${Y(v) + 4}" class="ytick">${Math.round(v)}</text>`).join("");
      const months = MONTH_DOS.map((d, m) => (d >= x0 && d <= x1 ? `<line x1="${X(d)}" x2="${X(d)}" y1="${T}" y2="${H - B}" class="mgrid"/><text x="${X(d) + 3}" y="${H - 8}" class="xtick">${MONTHS[m]}</text>` : "")).join("");
      // This winter's area, fading down.
      const curPath = path(lines[0].vals);
      let area = "";
      if (curPath) {
        const last = lines[0].vals.length - 1;
        const first = lines[0].vals.findIndex((v, d) => d >= x0 && v !== MISSING);
        area = `<path d="${curPath}L${X(Math.min(last, x1)).toFixed(1)},${Y(0)}L${X(Math.max(first, x0)).toFixed(1)},${Y(0)}Z" fill="url(#snow-fill)"/>`;
      }
      const todayX = report.dos >= x0 && report.dos <= x1 ? `<line x1="${X(report.dos)}" x2="${X(report.dos)}" y1="${T}" y2="${H - B}" class="today"/>` : "";
      const endLabel = (() => {
        const v = lines[0].vals;
        for (let d = Math.min(v.length - 1, x1); d >= x0; d--) if (v[d] !== MISSING && v[d] != null) {
          return `<circle cx="${X(d)}" cy="${Y(v[d])}" r="4" fill="#fff" stroke="#0b1220" stroke-width="2"/>`;
        }
        return "";
      })();
      const svg = `<svg class="snow-chart" viewBox="0 0 ${width} ${H}" width="${width}" height="${H}" role="img" aria-label="Snow depth through this winter against the usual">
        <defs><linearGradient id="snow-fill" x1="0" x2="0" y1="0" y2="1"><stop offset="0" stop-color="#e0f2fe" stop-opacity="0.45"/><stop offset="1" stop-color="#e0f2fe" stop-opacity="0.02"/></linearGradient></defs>
        ${grid}${months}
        <path d="${band(n.p10, n.p90)}" class="band90"/>
        <path d="${band(n.p25, n.p75)}" class="band50"/>
        <path d="${path(n.rec)}" class="record"/>
        <path d="${path(n.p50)}" class="median"/>
        ${todayX}
        ${lines.slice(1).map((l) => stroke(l, l.colour, l.width)).join("")}
        ${area}${stroke(lines[0], "#fff", 2.6)}${endLabel}
        <line class="cross" x1="0" x2="0" y1="${T}" y2="${H - B}" visibility="hidden"/>
        <rect class="hit" x="${L}" y="${T}" width="${width - L - R}" height="${H - T - B}" fill="transparent"/>
      </svg>`;
      const period = n.period ? `${n.period[0]}–${n.period[1]}` : "";
      const legend = `<div class="snow-legend">
          <span><i class="sw line" style="background:#fff"></i>${seasonLabel(report.season)}</span>
          ${lines.slice(1).map((l, i) => `<span><i class="sw line" style="background:${COMPARE[i]}"></i>${l.label}<button type="button" class="snow-x" data-y="${l.y}" aria-label="Stop comparing ${l.label}">×</button></span>`).join("")}
          <span><i class="sw dash"></i>Usual</span><span><i class="sw band"></i>Middle half</span><span><i class="sw band90"></i>8 winters in 10</span><span><i class="sw dot"></i>Record</span>
          ${lines.some((l) => l.est) ? '<span><i class="sw est"></i>Filled in between readings</span>' : ""}
        </div>
        ${n.filled ? `<p class="snow-note muted small">${n.filled} of the ${n.winters} winters behind the usual were partly filled in between readings. The record is from readings only.</p>` : ""}`;
      const quick = quickCompare();
      return { html: `<section class="snow-card"><div class="snow-card-head"><h3>This winter against the usual</h3><small>Usual = ${period || "all winters"}${n.winters ? `, ${n.winters} winters` : ""}</small></div>${legend}<div class="snow-chart-wrap">${svg}</div>${quick}</section>`,
        wire(el) {
          const svgEl = el.querySelector(".snow-chart"), cross = svgEl.querySelector(".cross");
          const show = (ev) => {
            const r = svgEl.getBoundingClientRect();
            const x = ((ev.clientX - r.left) / r.width) * width;
            const d = Math.round(x0 + ((x - L) / (width - L - R)) * (x1 - x0));
            if (d < x0 || d > x1) return;
            cross.setAttribute("x1", X(d)); cross.setAttribute("x2", X(d)); cross.setAttribute("visibility", "visible");
            const rows = lines.map((l, i) => {
              const v = l.vals[d];
              return v == null || v === MISSING ? "" : `<div><i style="background:${i ? COMPARE[i - 1] : "#fff"}"></i>${esc(i ? l.label : seasonLabel(l.y))}<b>${l.est?.[d] ? `≈${v} cm <span class="muted">filled in</span>` : `${v} cm`}</b></div>`;
            }).join("");
            const usual = n.p50[d] != null ? `<div class="muted"><i class="dash"></i>Usual<b>${Math.round(n.p50[d])} cm</b></div><div class="muted">8 in 10: ${Math.round(n.p10[d])}–${Math.round(n.p90[d])} cm</div>` : "";
            const rec = n.rec[d] != null ? `<div class="muted">Record ${n.rec[d]} cm (${yearOf(n.rec_y[d], d)})</div>` : "";
            showTip(ev, `<strong>${dosLabel(d)}</strong>${rows}${usual}${rec}`);
          };
          svgEl.addEventListener("pointermove", show);
          svgEl.addEventListener("pointerdown", show);
          svgEl.addEventListener("pointerleave", () => { cross.setAttribute("visibility", "hidden"); tip.hidden = true; });
          el.querySelectorAll(".snow-x").forEach((b) => b.addEventListener("click", () => { compare = compare.filter((y) => y !== Number(b.dataset.y)); render(); }));
          el.querySelectorAll(".snow-quick button").forEach((b) => b.addEventListener("click", () => toggleCompare(Number(b.dataset.y))));
          el.querySelector(".snow-year")?.addEventListener("change", (e) => { if (e.target.value) toggleCompare(Number(e.target.value)); });
        } };
    }

    function quickCompare() {
      const done = report.seasons.filter((s) => s.ok && s.y < report.season && s.max != null);
      if (!done.length) return "";
      const pick = [];
      const add = (label, s) => { if (s && !pick.some((p) => p[1] === s.y)) pick.push([label, s.y]); };
      add("Last winter", done[done.length - 1]);
      add("Snowiest", done.reduce((a, b) => (b.days > a.days ? b : a)));
      add("Least snow", done.reduce((a, b) => (b.days < a.days ? b : a)));
      add("Deepest", done.reduce((a, b) => (b.max > a.max ? b : a)));
      const options = done.slice().reverse().map((s) => `<option value="${s.y}">${seasonLabel(s.y)} · ${s.days} days, max ${s.max} cm</option>`).join("");
      return `<div class="snow-quick"><span class="muted small">Compare</span>${pick.map(([l, y]) => `<button type="button" data-y="${y}" aria-pressed="${compare.includes(y)}">${l} <small>${seasonLabel(y)}</small></button>`).join("")}
        <select class="snow-year" aria-label="Compare a winter"><option value="">Any winter…</option>${options}</select></div>`;
    }

    function toggleCompare(y) {
      if (y === report.season) return;
      if (compare.includes(y)) compare = compare.filter((v) => v !== y);
      else compare = [...compare, y].slice(-COMPARE.length);
      render();
    }

    // Days filled in between two readings (not measured themselves), per winter.
    function estMask(y) {
      const r = (report.est || []).find((e) => e[0] === y);
      if (!r) return null;
      const m = new Uint8Array(365);
      for (const [a, b] of r[1]) m.fill(1, a, b + 1);
      return m;
    }
    function estimated(y, d) {
      return !!estMask(y)?.[d];
    }

    // Every winter as one stripe, newest on top.
    function stripes(width) {
      const rows = report.depth.slice().reverse();
      const x0 = 92, x1 = 334; // 1 Oct - 31 May
      const L = 40, R = 8, T = 18;
      const rowH = rows.length > 50 ? (width < 560 ? 4 : 5) : 7;
      const H = T + rows.length * rowH + 4;
      return { html: `<section class="snow-card"><div class="snow-card-head"><h3>Every winter since ${report.depth[0]?.[0] ?? ""}</h3><small>One line a winter, October to May, coloured by the depth. A thin line marks days filled in between two readings, not measured. Tap a winter to compare it.</small></div>
          <div class="snow-stripes-wrap"><canvas class="snow-stripes" style="width:${width}px;height:${H}px"></canvas></div>
          <div class="snow-scale"><span>Bare</span><i style="background:${GRADIENT}"></i><span>1 m+</span></div></section>`,
        wire(el) {
          const cv = el.querySelector(".snow-stripes"), dpr = Math.min(3, window.devicePixelRatio || 1);
          cv.width = Math.round(width * dpr); cv.height = Math.round(H * dpr);
          const ctx = cv.getContext("2d");
          ctx.scale(dpr, dpr);
          const cw = (width - L - R) / (x1 - x0 + 1);
          ctx.font = "10px system-ui, -apple-system, Segoe UI, Roboto, sans-serif";
          ctx.fillStyle = "#94a3b8";
          ctx.textBaseline = "middle";
          MONTH_DOS.forEach((d, m) => { if (d >= x0 && d <= x1) ctx.fillText(MONTHS[m], L + (d - x0) * cw + 2, 8); });
          rows.forEach(([y, vals], r) => {
            const top = T + r * rowH, full = rowH - (rowH > 4 ? 1 : 0.5);
            const em = estMask(y);
            for (let d = x0; d <= x1; d++) {
              const v = vals[d];
              ctx.fillStyle = v === MISSING || v == null ? "rgba(148,163,184,0.10)" : depthColour(v);
              if (em?.[d] && v !== MISSING) {
                // Filled in, not measured: a thin line through the middle of the row.
                ctx.fillStyle = "rgba(148,163,184,0.10)";
                ctx.fillRect(L + (d - x0) * cw, top, cw + 0.6, full);
                ctx.fillStyle = depthColour(v);
                const th = Math.max(1, Math.round(full * 0.34));
                ctx.fillRect(L + (d - x0) * cw, top + (full - th) / 2, cw + 0.6, th);
              } else ctx.fillRect(L + (d - x0) * cw, top, cw + 0.6, full);
            }
            const ci = compare.indexOf(y);
            if (y === report.season || ci >= 0) {
              ctx.fillStyle = y === report.season ? "#ffffff" : COMPARE[ci];
              ctx.fillRect(L - 6, top, 3, rowH - 0.5);
            }
            if (y % 10 === 0 || r === 0) {
              ctx.fillStyle = "#94a3b8";
              ctx.textAlign = "right";
              ctx.fillText(String(y), L - 9, top + rowH / 2);
              ctx.textAlign = "left";
            }
          });
          // A thin outline round this winter and the compared ones, drawn over the rows so
          // the neighbours don't cover it.
          ctx.lineWidth = 1;
          rows.forEach(([y], r) => {
            const ci = compare.indexOf(y);
            if (y !== report.season && ci < 0) return;
            const top = T + r * rowH, h = rowH - (rowH > 4 ? 1 : 0.5);
            ctx.strokeStyle = y === report.season ? "rgba(255,255,255,0.9)" : COMPARE[ci];
            ctx.strokeRect(L - 0.5, top - 1, (x1 - x0 + 1) * cw + 1, h + 2);
          });
          const pick = (ev) => {
            const rc = cv.getBoundingClientRect();
            const x = ev.clientX - rc.left, yy = ev.clientY - rc.top;
            const r = Math.floor((yy - T) / rowH), d = Math.floor((x - L) / cw) + x0;
            if (r < 0 || r >= rows.length || d < x0 || d > x1) return null;
            return { y: rows[r][0], d, v: rows[r][1][d] };
          };
          cv.addEventListener("pointermove", (ev) => {
            const p = pick(ev);
            if (!p) { tip.hidden = true; return; }
            const s = report.seasons.find((q) => q.y === p.y);
            const est = estimated(p.y, p.d);
            const often = s?.sparse ? `<div class="muted">Measured about every ${Math.round(s.sparse)} days that winter</div>` : "";
            showTip(ev, `<strong>${dosLabel(p.d)} ${yearOf(p.y, p.d)}</strong><div>${p.v === MISSING || p.v == null ? "Not measured" : est ? `≈${p.v} cm <span class="muted">filled in between readings, not measured</span>` : `${p.v} cm`}</div>${s?.days != null ? `<div class="muted">${seasonLabel(p.y)}: ${s.days} snow days, max ${s.max} cm</div>` : ""}${often}`);
          });
          cv.addEventListener("pointerleave", () => { tip.hidden = true; });
          cv.addEventListener("click", (ev) => { const p = pick(ev); if (p) toggleCompare(p.y); });
        } };
    }

    const METRICS = {
      days: { label: "Snow days", unit: "days", get: (s) => s.days, note: "Days with at least 1 cm on the ground" },
      max: { label: "Deepest", unit: "cm", get: (s) => s.max, note: "The deepest snow of each winter" },
      d25: { label: "25 cm+", unit: "days", get: (s) => s.d25, note: "Days with at least 25 cm, good for skiing" },
      djf: { label: "Midwinter", unit: "cm", get: (s) => s.djf, note: "The average depth from December to February" },
    };

    // One bar a winter, with the trend over them.
    function bars(width) {
      const m = METRICS[metric] || METRICS.days;
      const all = report.seasons.filter((s) => s.ok && s.y < report.season && m.get(s) != null);
      const cur = report.seasons.find((s) => s.y === report.season);
      if (all.length < 3) return { html: "", wire() {} };
      const ys = all.map((s) => s.y);
      const y0 = Math.min(...ys), y1 = report.season;
      const ymax = niceMax(Math.max(...all.map(m.get), cur && m.get(cur) != null ? m.get(cur) : 0) * 1.05 || 10);
      const H = width < 560 ? 170 : 200, L = 34, R = 10, T = 10, B = 22;
      const bw = (width - L - R) / (y1 - y0 + 1);
      const X = (y) => L + (y - y0) * bw;
      const Y = (v) => T + (1 - v / ymax) * (H - T - B);
      const normal = report.normal.ref || [];
      const refVals = all.filter((s) => normal.includes(s.y)).map(m.get);
      const refMean = refVals.length ? refVals.reduce((a, b) => a + b, 0) / refVals.length : null;
      // Trend line by least squares.
      const n = all.length, mx = ys.reduce((a, b) => a + b, 0) / n, my = all.map(m.get).reduce((a, b) => a + b, 0) / n;
      const sxx = ys.reduce((a, y) => a + (y - mx) ** 2, 0);
      const slope = sxx ? all.reduce((a, s) => a + (s.y - mx) * (m.get(s) - my), 0) / sxx : 0;
      const trendAt = (y) => Math.max(0, my + slope * (y - mx));
      const maxV = Math.max(...all.map(m.get)) || 1;
      const colour = (v) => (metric === "max" || metric === "djf" ? depthColour(v) : depthColour((v / maxV) * 100));
      // Winters partly filled in between readings: striped, outlined, not solid.
      const defs = [];
      const rects = all.map((s) => {
        const v = m.get(s);
        const h = Math.max(1, Y(0) - Y(v));
        const at = `x="${(X(s.y) + 0.5).toFixed(1)}" y="${(Y(0) - h).toFixed(1)}" width="${Math.max(1, bw - 1.2).toFixed(1)}" height="${h.toFixed(1)}" rx="${Math.min(2, bw / 3).toFixed(1)}" data-y="${s.y}"`;
        if (!s.sparse) return `<rect ${at} fill="${colour(v)}"/>`;
        const id = `snow-hatch-${s.y}`;
        defs.push(`<pattern id="${id}" width="4" height="4" patternUnits="userSpaceOnUse" patternTransform="rotate(45)"><rect width="4" height="4" fill="rgba(11,18,32,0.6)"/><rect width="1.6" height="4" fill="${colour(v)}"/></pattern>`);
        return `<rect ${at} fill="url(#${id})" stroke="${colour(v)}" stroke-width="0.8"/>`;
      }).join("");
      const anySparse = all.some((s) => s.sparse);
      const curBar = cur && m.get(cur) != null ? `<rect x="${X(cur.y) + 0.5}" y="${Y(m.get(cur))}" width="${Math.max(1, bw - 1.2)}" height="${Math.max(1, Y(0) - Y(m.get(cur)))}" fill="none" stroke="#fff" stroke-dasharray="2 2" data-y="${cur.y}"/>` : "";
      const ticks = [0, ymax / 2, ymax].map((v) => `<line x1="${L}" x2="${width - R}" y1="${Y(v)}" y2="${Y(v)}" class="grid"/><text x="${L - 6}" y="${Y(v) + 4}" class="ytick">${Math.round(v)}</text>`).join("");
      const decades = [];
      for (let y = Math.ceil(y0 / 10) * 10; y <= y1; y += 10) decades.push(`<text x="${X(y) + bw / 2}" y="${H - 6}" class="xtick mid">${y}</text>`);
      const ref = refMean != null ? `<line x1="${X(normal[0] ?? y0)}" x2="${X((normal[normal.length - 1] ?? y1) + 1)}" y1="${Y(refMean)}" y2="${Y(refMean)}" class="refline"/>` : "";
      const per = slope * 10;
      const sentence = Math.abs(per) < 0.02 * (my || 1) ? "No clear trend." : `${per > 0 ? "Up" : "Down"} about ${Math.abs(per).toFixed(per < 10 && per > -10 ? 1 : 0)} ${m.unit} a decade.`;
      const tr = report.trend;
      const then = metric === "days" && tr.then != null ? ` 1961–89 the average was ${tr.then} days; the last ten winters ${tr.recent}.` : "";
      const seg = Object.entries(METRICS).map(([k, v]) => `<button type="button" data-m="${k}" aria-pressed="${k === metric}">${v.label}</button>`).join("");
      const svg = `<svg class="snow-bars" viewBox="0 0 ${width} ${H}" width="${width}" height="${H}" role="img" aria-label="${esc(m.label)} each winter"><defs>${defs.join("")}</defs>${ticks}${ref}${rects}${curBar}
        <line x1="${X(y0) + bw / 2}" x2="${X(y1 - 1) + bw / 2}" y1="${Y(trendAt(y0))}" y2="${Y(trendAt(y1 - 1))}" class="trend"/>${decades.join("")}</svg>`;
      return { html: `<section class="snow-card"><div class="snow-card-head"><h3>Winter by winter</h3><div class="segmented snow-metric" role="group" aria-label="Measure">${seg}</div></div>
          <p class="snow-sentence"><strong>${sentence}</strong>${then} <span class="muted">${esc(m.note)}. Dashed: the trend; thin line: the 1991–2020 average.${anySparse ? " Striped: winters partly filled in between readings (the station measured only now and then)." : ""}</span></p>${svg}</section>`,
        wire(el) {
          el.querySelectorAll(".snow-metric button").forEach((b) => b.addEventListener("click", () => { metric = b.dataset.m; store.set("fw-snow-metric", metric); render(); }));
          const svgEl = el.querySelector(".snow-bars");
          const show = (ev) => {
            const r = svgEl.getBoundingClientRect();
            const x = ((ev.clientX - r.left) / r.width) * width;
            const y = Math.floor((x - L) / bw) + y0;
            const s = report.seasons.find((q) => q.y === y);
            if (!s || m.get(s) == null) { tip.hidden = true; return; }
            const extra = [s.first != null ? `First snow ${dosLabel(s.first)}` : null, s.last != null ? `last ${dosLabel(s.last)}` : null].filter(Boolean).join(", ");
            showTip(ev, `<strong>${seasonLabel(y)}${y === report.season ? " (so far)" : ""}</strong><div>${esc(m.label)}<b>${Math.round(m.get(s))} ${m.unit}</b></div>${extra ? `<div class="muted">${extra}</div>` : ""}${s.ok ? "" : '<div class="muted">Some days not measured</div>'}${s.sparse ? `<div class="muted">Partly filled in: measured about every ${Math.round(s.sparse)} days</div>` : ""}`);
          };
          svgEl.addEventListener("pointermove", show);
          svgEl.addEventListener("pointerleave", () => { tip.hidden = true; });
          svgEl.addEventListener("click", (ev) => {
            const r = svgEl.getBoundingClientRect();
            const y = Math.floor((((ev.clientX - r.left) / r.width) * width - L) / bw) + y0;
            if (report.seasons.some((q) => q.y === y)) toggleCompare(y);
          });
        } };
    }

    // The stations around this one, to see whether their snow agrees.
    function nearby() {
      const st = report.station;
      const rows = nearestTo(stations, st, 6, st.k);
      if (!rows.length) return "";
      return `<section class="snow-card"><div class="snow-card-head"><h3>Nearby stations</h3><small>Nearest to ${esc(st.n)} · tap one to open it</small></div>
        ${todayList(rows, true)}</section>`;
    }

    function records() {
      const r = report.records;
      const cells = [];
      if (r.deepest) cells.push(["Deepest snow", `${r.deepest.cm} cm`, `${dosLabel(r.deepest.d)} ${yearOf(r.deepest.y, r.deepest.d)}`, r.deepest.y]);
      if (r.most_days) cells.push(["Most snow days", `${r.most_days.days}`, seasonLabel(r.most_days.y), r.most_days.y]);
      if (r.fewest_days) cells.push(["Fewest snow days", `${r.fewest_days.days}`, seasonLabel(r.fewest_days.y), r.fewest_days.y]);
      if (r.earliest) cells.push(["Earliest snow", dosLabel(r.earliest.d), String(yearOf(r.earliest.y, r.earliest.d)), r.earliest.y]);
      if (r.latest) cells.push(["Latest snow", dosLabel(r.latest.d), String(yearOf(r.latest.y, r.latest.d)), r.latest.y]);
      if (r.longest) cells.push(["Longest lasting snow", `${r.longest.days} days`, seasonLabel(r.longest.y), r.longest.y]);
      if (r.snowless) cells.push(["Winters under a week of snow", `${r.snowless.length}`, r.snowless.length ? r.snowless.slice(-3).map(seasonLabel).join(", ") : "none yet", r.snowless[r.snowless.length - 1]]);
      if (!cells.length) return "";
      return `<section class="snow-card"><div class="snow-card-head"><h3>Records</h3><small>Tap one to compare that winter</small></div><div class="snow-records">${cells.map(([a, b, c, y]) => `<button type="button" class="snow-record" ${y != null ? `data-y="${y}"` : "disabled"}><span>${esc(a)}</span><strong>${esc(b)}</strong><small>${esc(c)}</small></button>`).join("")}</div></section>`;
    }

    function renderStation() {
      const width = Math.max(280, Math.min(920, body.clientWidth - 2) - 28);
      const parts = [seasonChart(width), stripes(width), bars(width)];
      const st = report.station;
      body.innerHTML = `<div class="snow-station-body">${picker()}${hero()}${parts.map((p) => p.html).join("")}${nearby()}${records()}
        <p class="snow-credit small muted">${src(st.src)[2]} · daily snow depth, open data (CC BY 4.0). A snow day has at least 1 cm on the ground; a winter runs from July to June.</p>${progressNote()}</div>`;
      parts.forEach((p) => p.wire(body));
      wirePicker();
      body.querySelectorAll(".snow-record[data-y]").forEach((b) => b.addEventListener("click", () => toggleCompare(Number(b.dataset.y))));
    }

    // Today's snow at every station, by country, north at the top.
    // --- Over the decades: snow days a winter, decade by decade, and then against now ---
    let change = null, changeAt = 0, land = null;
    // Snow days on the view's dark-to-white ramp, evenly: 0 to DAYS_MAX across its stops.
    const DAYS_MAX = 210, RAMP = [0, 1, 5, 10, 25, 50, 80, 120];
    const daysRgb = (d) => {
      const t = Math.max(0, Math.min(1, d / DAYS_MAX)) * (RAMP.length - 1), i = Math.min(RAMP.length - 2, Math.floor(t));
      return depthRgb(RAMP[i] + (RAMP[i + 1] - RAMP[i]) * (t - i));
    };
    // What the Decades maps show: snow days, midwinter depth (Dec-Feb mean) or the deepest.
    const cmText = (v) => `${Math.round(v)} cm`;
    const DEC_METRICS = {
      days: { label: "Snow days", title: "Snow days a winter", note: "Average snow days a winter (1 cm or more on the ground)",
        amount: (v) => `${Math.round(v)} snow days`, num: (v) => `${Math.round(v)}`, what: "snow days", less: "fewer snow days a winter", more: "more snow days a winter",
        Less: "Fewer", unit: "days", lessShort: "fewer", moreShort: "more days", rgb: daysRgb, top: `${DAYS_MAX} days` },
      djf: { label: "Midwinter depth", title: "Midwinter snow depth (Dec–Feb average)", note: "Average snow depth through December to February, in cm",
        amount: cmText, num: cmText, what: "midwinter depth", less: "less snow in midwinter", more: "more snow in midwinter",
        Less: "Less", unit: "cm", lessShort: "cm less", moreShort: "cm more", rgb: depthRgb, top: "1 m+" },
      max: { label: "Deepest", title: "Deepest snow of the winter", note: "Average of each winter's deepest snow, in cm",
        amount: cmText, num: cmText, what: "deepest snow", less: "less snow at its deepest", more: "more snow at its deepest",
        Less: "Less", unit: "cm", lessShort: "cm less", moreShort: "cm more", rgb: depthRgb, top: "1 m+" },
    };
    let decMetric = store.get("fw-snow-dec-metric") || "days";
    async function loadChange() {
      try {
        const [got, polys] = await Promise.all([api("api/snow/change"), landPolys(api)]);
        change = got; changeAt = Date.now(); land = polys;
      } catch (err) { console.error(err); }
      if (tab === "decades" && !box.hidden) render();
    }
    function renderDecades() {
      if (!change || Date.now() - changeAt > 3600e3) {
        if (!change) body.innerHTML = '<p class="snow-wait">Adding up every winter…</p>';
        if (!loadChange.busy) { loadChange.busy = true; loadChange().finally(() => { loadChange.busy = false; }); }
        if (!change) return;
      }
      const W = Math.max(280, Math.min(920, body.clientWidth - 2) - 28);
      const rows = change.stations, F = change.fields;
      const DM = DEC_METRICS[decMetric] ? decMetric : "days", M = DEC_METRICS[DM];
      const sfx = DM === "days" ? "" : `_${DM}`;
      const at = (k) => F.indexOf(["decades", "then", "now"].includes(k) && F.includes(k + sfx) ? k + sfx : k);
      const both = rows.filter((r) => r[at("then")] != null && r[at("now")] != null);
      const sum = change.summary?.[DM] || (DM === "days" ? change : {});
      const m = sum.median_change;
      const [n0, n1] = change.now, [t0, t1] = change.then;
      const lead = m == null ? "Not enough long records yet: the history is still downloading."
        : Math.abs(m) < 0.5 ? `about the same ${M.what}` : `${M.num(Math.abs(m))} ${m < 0 ? M.less : M.more}`;
      const sentence = m == null ? `<span class="muted">${lead}</span>` : `In the winters ${n0}–${n1 + 1} the middle station had <strong>${lead}</strong> than in ${t0}–${t1}. ${M.Less} at ${sum.fewer} of ${sum.compared} stations, ${M.more.split(" ")[0]} at ${sum.more} (by 5 ${M.unit} or more).`;
      const seg = Object.entries(DEC_METRICS).map(([k, v]) => `<button type="button" data-m="${k}" aria-pressed="${k === DM}">${v.label}</button>`).join("");
      const bigW = Math.min(W, 560), bigH = picHeight(bigW);
      const cols = W >= 700 ? 4 : W >= 460 ? 3 : 2;
      const smallW = Math.floor((W - (cols - 1) * 10) / cols), smallH = picHeight(smallW);
      const decs = change.decades;
      body.innerHTML = `<div class="snow-decades-body">
        <div class="segmented snow-dec-metric" role="group" aria-label="Show">${seg}</div>
        <section class="snow-card"><div class="snow-card-head"><h3>Then and now</h3><small>${M.title}, ${n0}–${n1 + 1} against ${t0}–${t1}</small></div>
          ${sentence ? `<p class="snow-sentence">${sentence}</p>` : ""}
          <div class="snow-pic-wrap"><canvas class="snow-pic snow-pic-change" data-w="${bigW}" data-h="${bigH}"></canvas></div>
          <div class="snow-scale"><span>40 ${M.lessShort}</span><i style="background:${DIFF_GRADIENT}"></i><span>40 ${M.moreShort}</span></div></section>
        <section class="snow-card"><div class="snow-card-head"><h3>Decade by decade</h3><small>${M.note}</small></div>
          <div class="snow-decades" style="grid-template-columns:repeat(${cols}, 1fr)">
            ${decs.map((d, i) => `<figure><canvas class="snow-pic" data-i="${i}" data-w="${smallW}" data-h="${smallH}"></canvas><figcaption>${d}s${d + 9 >= n1 + 1 ? " so far" : ""}</figcaption></figure>`).join("")}
          </div>
          <div class="snow-scale"><span>0</span><i style="background:${GRADIENT}"></i><span>${M.top}</span></div></section>
        <p class="snow-credit small muted">Each picture blends the stations that measured all through those winters (at least 4 winters of a decade, 15 of ${t0}–${t1}, 10 of the last 15); land more than about 200 km from any of them fades out. With few stations it shows the broad picture, not local detail. FMI, SMHI and MET Norway open data (CC BY 4.0).</p>${progressNote()}</div>`;
      const shape = land ? picLand(land, bigW, bigH) : null;
      const big = body.querySelector(".snow-pic-change");
      paintPicture(big, bigW, bigH, both.map((r) => ({ lat: r[0], lon: r[1], v: r[at("now")] - r[at("then")] })),
        diffRgb, () => 0.9, shape);
      const smallShape = land ? picLand(land, smallW, smallH) : null;
      body.querySelectorAll(".snow-decades canvas").forEach((cv) => {
        const i = Number(cv.dataset.i);
        const pts = rows.filter((r) => r[at("decades")][i] != null).map((r) => ({ lat: r[0], lon: r[1], v: r[at("decades")][i] }));
        paintPicture(cv, smallW, smallH, pts, M.rgb, () => 0.92, smallShape);
      });
      body.querySelectorAll(".snow-dec-metric button").forEach((b) => b.addEventListener("click", () => {
        decMetric = b.dataset.m; store.set("fw-snow-dec-metric", decMetric); renderDecades();
      }));
      // Hover or tap the big map: the nearest station's numbers.
      const pick = (ev) => {
        const rc = big.getBoundingClientRect(), x = ev.clientX - rc.left, y = ev.clientY - rc.top;
        let best = null, bd = 18 * 18;
        for (const r of both) {
          const [px, py] = picXY(r[0], r[1], bigW, bigH);
          const d = (px - x) ** 2 + (py - y) ** 2;
          if (d < bd) { bd = d; best = r; }
        }
        return best;
      };
      const show = (ev) => {
        const r = pick(ev);
        if (!r) { tip.hidden = true; return; }
        const d = r[at("now")] - r[at("then")];
        showTip(ev, `<strong>${esc(r[3])}</strong><div>${t0}–${t1}: ${M.amount(r[at("then")])}</div><div>${n0}–${n1 + 1}: ${M.amount(r[at("now")])}</div><div class="muted">${d <= -0.5 ? `${M.amount(-d)} ${M.less.split(" ")[0]}` : d >= 0.5 ? `${M.amount(d)} ${M.more.split(" ")[0]}` : "about the same"}</div>`);
      };
      big.addEventListener("pointermove", show);
      big.addEventListener("pointerleave", () => { tip.hidden = true; });
      big.addEventListener("click", (ev) => { const r = pick(ev); if (r) { tab = "station"; syncTabs(); loadReport(r[2]); box.scrollTo({ top: 0 }); } });
    }

    function renderToday() {
      const rows = stations.filter((s) => s.cm != null);
      if (!rows.length) { body.innerHTML = `<p class="snow-wait">No measurements from the last week yet.</p>${progressNote()}`; return; }
      const group = (src, title) => {
        const list = rows.filter((s) => s.src === src).sort((a, b) => b.lat - a.lat);
        if (!list.length) return "";
        const snowy = list.filter((s) => s.cm >= 1).length;
        return `<section class="snow-card"><div class="snow-card-head"><h3>${title}</h3><small>Snow at ${snowy} of ${list.length} stations · north at the top</small></div>
          ${todayList(list)}</section>`;
      };
      const c = center();
      const close = nearestTo(rows, c, 8);
      const closest = close.length ? `<section class="snow-card"><div class="snow-card-head"><h3>Closest to ${esc(c.label || "the map's centre")}</h3><small>Nearest first</small></div>${todayList(close, true)}</section>` : "";
      body.innerHTML = `<div class="snow-today-body"><p class="snow-sentence muted">The latest depth at each station; the small mark is the usual depth for the date (1991–2020). Tap a station for its history.</p>
        ${closest}${group("fmi", "Finland")}${group("smhi", "Sweden")}${group("met", "Norway")}${progressNote()}</div>`;
    }

    // Station rows with today's depth as a bar against the usual; with distances (d) when
    // `far` is set. A tap opens the station.
    function todayList(list, far = false) {
      const max = niceMax(Math.max(10, ...stations.filter((s) => s.cm != null).map((s) => Math.max(s.cm, s.u ?? 0))));
      return `<ul class="snow-today${far ? " far" : ""}">${list.map((s) => {
        const has = s.cm != null;
        const w = has ? (100 * s.cm) / max : 0, u = s.u != null ? (100 * s.u) / max : null;
        const diff = !has || s.u == null ? "" : s.cm - s.u >= 1 ? `<span class="up">+${s.cm - s.u}</span>` : s.u - s.cm >= 1 ? `<span class="down">−${s.u - s.cm}</span>` : "";
        const sub = far ? `<small>${kmText(s.d)} · ${src(s.src)[1]} · ${spanText(s)}</small>` : "";
        return `<li data-k="${esc(s.k)}"><span class="name">${esc(s.n)}${sub}</span><span class="bar"><i style="width:${w.toFixed(1)}%;background:${depthColour(Math.max(s.cm ?? 0, 6))}"></i>${u != null ? `<b style="left:${u.toFixed(1)}%" title="Usual ${s.u} cm"></b>` : ""}</span><span class="cm">${has ? `${s.cm}<small> cm</small>${diff}` : '<small>no reading</small>'}</span></li>`;
      }).join("")}</ul>`;
    }

    function showTip(ev, html) {
      tip.innerHTML = html;
      tip.hidden = false;
      const r = tip.getBoundingClientRect();
      let x = ev.clientX + 14, y = ev.clientY - r.height - 12;
      if (x + r.width > window.innerWidth - 8) x = ev.clientX - r.width - 14;
      if (y < 8) y = ev.clientY + 16;
      tip.style.left = `${Math.max(8, x)}px`;
      tip.style.top = `${y}px`;
    }

    // The weather sheet's way in.
    function button(onClick) {
      const b = document.createElement("button");
      b.type = "button";
      b.className = "snow-open-button";
      b.innerHTML = `<span aria-hidden="true">❄</span><span><strong>Snow history</strong><small>Every winter since 1959 in Finland, Sweden and Norway</small></span><span aria-hidden="true">›</span>`;
      b.addEventListener("click", () => { onClick?.(); open(); });
      return b;
    }

    // A tap on a station opens its small card on the map (stationcard.js) when the app
    // gives one, else this view.
    const renderer = mapRenderer((k, ll, name) => (tap ? tap(k, ll, name) : open(k)), api, shared);
    if (globalThis.FerryOverlays) globalThis.FerryOverlays.renderers.snow = renderer;
    return { open, close, isOpen: () => !box.hidden, button, renderer };
  }

  return { create, depthColour, depthRgb, dosLabel, seasonLabel, niceMax, mapRenderer, landMask, fieldCells, cellPx, weight };
});
