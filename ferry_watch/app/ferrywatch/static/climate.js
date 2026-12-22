/* Climate history (climate.py): temperature, rain, frost, heat, the growing season, wind and
   sunshine at the FMI and SMHI stations, as far back as each station's records go.

   - The Climate view: one station's climate. This year so far against the usual; warming
     stripes (one bar a year since the records began, coloured by how warm it was against
     1991-2020); this year day by day inside the usual range and the records of each date;
     every month since the start as a grid; year-by-year charts of each measure with their
     trend; records; nearby stations. A second tab ranks every station by last month.
   - The map layer "Climate history" (overlays.js renderer "climate"): a soft field over the
     land of how much warmer or wetter than usual a day, week, month or year was (or how warm
     and wet it was), with the stations' numbers on small tags. The shared player plays the
     last 13 months, or any period back to the start of the records with the other layers
     that are on: day by day with the sea ice, say. When another layer colours the land it
     is drawn as lines instead (isotherms, the freezing line bold).

   Warm is red and cool is blue, as in Ed Hawkins' warming stripes; wet is teal and dry is
   brown. The view uses the snow view's dark look (its classes), so both feel like one. */
(function (root, factory) {
  const api = factory();
  if (typeof module === "object" && module.exports) module.exports = api;
  else root.FerryClimate = api;
})(typeof self !== "undefined" ? self : this, () => {
  "use strict";

  // --- colours ----------------------------------------------------------------------------

  // Temperature against the usual, °C: the warming stripes' blues and reds.
  const WARM = [[-3, 8, 48, 107], [-2, 33, 102, 172], [-1.2, 67, 147, 195], [-0.5, 146, 197, 222], [0, 240, 240, 240],
    [0.5, 253, 219, 199], [1.2, 244, 165, 130], [2, 214, 96, 77], [3, 178, 24, 43], [4, 103, 0, 13]];
  // Rain against the usual, % of it: brown (dry) to teal (wet).
  const WET = [[50, 140, 81, 10], [70, 191, 129, 45], [85, 223, 194, 125], [100, 240, 240, 240], [115, 128, 205, 193],
    [135, 53, 151, 143], [160, 1, 102, 94], [200, 0, 60, 48]];
  // Plain temperature for the day-by-day chart and month grid in "actual" colours.
  function ramp(stops, v) {
    if (v == null || Number.isNaN(v)) return null;
    const x = Math.max(stops[0][0], Math.min(stops[stops.length - 1][0], v));
    let i = 1;
    while (i < stops.length - 1 && stops[i][0] < x) i++;
    const a = stops[i - 1], b = stops[i];
    const t = b[0] > a[0] ? Math.max(0, Math.min(1, (x - a[0]) / (b[0] - a[0]))) : 0;
    return [1, 2, 3].map((k) => Math.round(a[k] + (b[k] - a[k]) * t));
  }
  const rgb = (c) => (c ? `rgb(${c.join(",")})` : "rgba(148,163,184,0.12)");
  const warmRgb = (d) => ramp(WARM, d);
  const wetRgb = (pct) => ramp(WET, pct);
  const warmColour = (d) => rgb(warmRgb(d));
  const wetColour = (pct) => rgb(wetRgb(pct));
  const gradient = (stops, colour) => `linear-gradient(90deg, ${stops.map((s, i) => `${colour(s[0])} ${(i / (stops.length - 1) * 100).toFixed(0)}%`).join(", ")})`;
  const WARM_GRADIENT = gradient(WARM, warmColour);
  const WET_GRADIENT = gradient(WET, wetColour);
  // The map's actual temperatures: the forecast temperature layer's colours (fields.js).
  const TEMP = [[-30, 125, 70, 160], [-20, 80, 80, 190], [-10, 50, 130, 210], [-5, 80, 180, 225], [0, 160, 225, 230],
    [3, 130, 210, 170], [7, 120, 200, 110], [11, 190, 210, 90], [15, 240, 205, 70], [20, 245, 150, 50], [25, 230, 90, 50], [30, 190, 40, 60]];
  // Actual rain as mm a day (a month's total over its days): pale to deep blue.
  const RAIN = [[0, 236, 240, 245], [0.5, 199, 222, 247], [1.5, 147, 197, 253], [3, 96, 165, 250], [6, 37, 99, 235], [12, 30, 64, 175], [25, 76, 29, 149]];
  const tempRgb = (v) => ramp(TEMP, v);
  const rainRgb = (perDay) => ramp(RAIN, perDay);
  const TEMP_GRADIENT = gradient(TEMP.filter((st) => st[0] >= -20 && st[0] <= 25), (v) => rgb(tempRgb(v)));
  const RAIN_GRADIENT = gradient(RAIN, (v) => rgb(rainRgb(v)));
  const STEP_DAYS = { day: 1, week: 7, month: 30.4, year: 365.25 };

  const MONTHS = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"];
  const MONTHS_LONG = ["January", "February", "March", "April", "May", "June", "July", "August", "September", "October", "November", "December"];
  const MONTH_DOY = [0, 31, 59, 90, 120, 151, 181, 212, 243, 273, 304, 334];
  function doyLabel(d) {
    let m = 0;
    while (m < 11 && MONTH_DOY[m + 1] <= d) m++;
    return `${d - MONTH_DOY[m] + 1} ${MONTHS[m]}`;
  }
  const SRC = { fmi: ["FMI", "Finland", "Finnish Meteorological Institute"], smhi: ["SMHI", "Sweden", "SMHI, joined with closed stations nearby where they reach further back"] };
  const src = (k) => SRC[k] || SRC.fmi;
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
  const nearestTo = (list, at, n, skip) => list.filter((s) => s.k !== skip)
    .map((s) => ({ ...s, d: km(at, s) })).sort((a, b) => a.d - b.d).slice(0, n);
  const sign = (v, digits = 1) => (v == null ? "–" : `${v > 0 ? "+" : v < 0 ? "−" : "±"}${Math.abs(v).toFixed(digits)}`);
  const deg = (v, digits = 1) => (v == null ? "–" : `${v < 0 ? "−" : ""}${Math.abs(v).toFixed(digits)} °C`);
  const FONT = "10px system-ui, -apple-system, Segoe UI, Roboto, sans-serif";

  // --- the map layer ---------------------------------------------------------------------

  const FIELD_KM = 110;
  const CELL = 6;

  // The climate as lines (when another layer has the land's colours).
  const signTxt = (v) => `${v > 0 ? "+" : v < 0 ? "−" : "±"}${Math.abs(v)}`;
  const WARM_LINES = [-3, -2, -1, 1, 2, 3].map((v) => ({ v, label: `${signTxt(v)}°`, width: Math.abs(v) >= 2 ? 1.7 : 1.2,
    color: v < 0 ? "#93c5fd" : "#fca5a5", dash: v < 0 ? [5, 4] : null }));
  const WET_LINES = [50, 75, 125, 150, 200].map((v) => ({ v, label: `${v}%`, width: v === 50 || v === 200 ? 1.7 : 1.2,
    color: v < 100 ? "#fcd34d" : "#5eead4", dash: v < 100 ? [5, 4] : null }));
  const RAIN_LINES = [1, 2, 5, 10].map((v) => ({ v, label: `${v} mm/d`, width: 1.2, color: "#bfdbfe" }));
  const isoDay = (ts) => new Date(ts * 1000).toISOString().slice(0, 10);
  const tsOf = (iso) => Date.parse(`${iso.length === 7 ? `${iso}-01` : iso.length === 4 ? `${iso}-01-01` : iso}T00:00:00Z`) / 1000;

  function mapRenderer(onStation, api) {
    let layer = null, data = null, mapRef = null, style = { mode: "colour" }, ctl = null;
    let mode = store.get("fw-climate-map-mode") === "rain" ? "rain" : "temp";
    let show = store.get("fw-climate-map-show") === "actual" ? "actual" : "diff";
    let summaryEl = null, box = null;
    const now = new Date();
    const lastMonth = () => { const d = new Date(Date.UTC(now.getUTCFullYear(), now.getUTCMonth() - 1, 1)); return d.toISOString().slice(0, 7); };
    // The step of the frame shown: the player's in the past, else the latest months'.
    const stepNow = () => data?.step || "month";
    const days = () => STEP_DAYS[stepNow()] || 30.4;

    // [lat, lon, t, t usual, rain, rain usual] per station.
    function rows() {
      if (!data) return [];
      return data.points.map((p, i) => ({ lat: p[0], lon: p[1], t: p[2], tn: p[3], r: p[4], rn: p[5],
        key: data.info?.keys?.[i], name: data.info?.names?.[i] }));
    }
    function valueOf(p) {
      if (show === "actual") return mode === "rain" ? (p.r != null ? p.r / days() : null) : p.t;
      return mode === "rain" ? (p.r != null && p.rn ? (100 * p.r) / p.rn : null) : (p.t != null && p.tn != null ? p.t - p.tn : null);
    }
    const colourOf = (v) => (show === "actual" ? (mode === "rain" ? rainRgb(v) : tempRgb(v)) : mode === "rain" ? wetRgb(v) : warmRgb(v));
    const offOf = (v) => (show === "actual" ? 1 : mode === "rain" ? Math.abs(v - 100) / 40 : Math.abs(v) / 2);
    function levels(lo, hi) {
      if (show === "actual") return mode === "rain" ? RAIN_LINES : (globalThis.FerryFields?.tempLevels(lo, hi, stepNow() === "day" ? 2 : 1) || []);
      return mode === "rain" ? WET_LINES : WARM_LINES;
    }
    function tagText(p) {
      if (show === "actual") return mode === "rain" ? `${Math.round(p.r)}` : `${p.t < 0 ? "−" : ""}${Math.abs(p.t).toFixed(stepNow() === "year" ? 1 : Math.abs(p.t) < 10 ? 1 : 0)}°`;
      return mode === "rain" ? `${Math.round(p.v)}%` : sign(p.v);
    }

    function draw(ctx, w, h, mp, mask) {
      hits = [];
      const pts = [];
      for (const p of rows()) {
        const v = valueOf(p);
        if (v == null) continue;
        const s = mp.latLngToContainerPoint([p.lat, p.lon]);
        pts.push({ ...p, x: s.x, y: s.y, v });
      }
      if (!pts.length) return;
      const c = mp.getCenter();
      const a = mp.latLngToContainerPoint(c), b = mp.latLngToContainerPoint([c.lat + 1, c.lng]);
      const pxKm = Math.abs(a.y - b.y) / 111.2;
      const R = FIELD_KM * pxKm, R2 = R * R;
      const lines = style.mode === "lines";
      if (R > CELL * 1.5) {
        const gw = Math.ceil(w / CELL) + 1, gh = Math.ceil(h / CELL) + 1;
        const img = new ImageData(gw, gh);
        const vals = lines ? new Float32Array(gw * gh).fill(NaN) : null;
        const near = pts.filter((p) => p.x > -R && p.y > -R && p.x < w + R && p.y < h + R);
        for (let gy = 0; gy < gh; gy++) {
          for (let gx = 0; gx < gw; gx++) {
            const x = gx * CELL, y = gy * CELL;
            let sw = 0, sv = 0, best = Infinity;
            for (const p of near) {
              const d2 = (p.x - x) ** 2 + (p.y - y) ** 2;
              if (d2 >= R2) continue;
              if (d2 < best) best = d2;
              const wgt = 1 / (d2 + 25);
              sw += wgt;
              sv += wgt * p.v;
            }
            if (!sw) continue;
            const v = sv / sw;
            const fade = Math.max(0, Math.min(1, (1 - Math.sqrt(best) / R) / 0.45));
            if (lines) { if (fade >= 0.35) vals[gy * gw + gx] = v; continue; }
            const [r, g, bl] = colourOf(v);
            const j = 4 * (gy * gw + gx);
            img.data[j] = r; img.data[j + 1] = g; img.data[j + 2] = bl;
            img.data[j + 3] = Math.round(255 * 0.72 * fade * Math.min(1, 0.3 + offOf(v)));
          }
        }
        // Lines and colours on a canvas of their own, so the cut leaves the tags alone.
        const field = document.createElement("canvas");
        field.width = ctx.canvas.width; field.height = ctx.canvas.height;
        const fc = field.getContext("2d");
        fc.setTransform(ctx.getTransform());
        if (lines) {
          let lo = Infinity, hi = -Infinity;
          for (const v of vals) if (!Number.isNaN(v)) { if (v < lo) lo = v; if (v > hi) hi = v; }
          if (Number.isFinite(lo)) globalThis.FerryFields?.isolines(fc, { vals, nx: gw, ny: gh, x0: 0, y0: 0, step: CELL }, levels(lo, hi), { w, h });
        } else {
          const small = document.createElement("canvas");
          small.width = gw; small.height = gh;
          small.getContext("2d").putImageData(img, 0, 0);
          fc.imageSmoothingEnabled = true;
          fc.drawImage(small, -CELL / 2, -CELL / 2, gw * CELL, gh * CELL);
        }
        if (mask?.land) { // climate on land: only the land is kept
          fc.globalCompositeOperation = "destination-in";
          fc.drawImage(mask.land, 0, 0, w, h);
        }
        ctx.save();
        ctx.setTransform(1, 0, 0, 1, 0, 0);
        ctx.drawImage(field, 0, 0);
        ctx.restore();
      }
      const zoom = mp.getZoom();
      const placed = [];
      pts.sort((p, q) => offOf(q.v) - offOf(p.v));
      ctx.font = "600 11px system-ui, -apple-system, Segoe UI, Roboto, sans-serif";
      ctx.textAlign = "center";
      ctx.textBaseline = "middle";
      for (const p of pts) {
        if (p.x < -20 || p.y < -20 || p.x > w + 20 || p.y > h + 20) continue;
        const free = placed.every((q) => Math.abs(q.x - p.x) > 34 || Math.abs(q.y - p.y) > 18);
        // As lines over another layer's colours, the numbers only zoomed in.
        if (free && zoom >= (lines ? 7 : 4)) {
          placed.push(p);
          const text = tagText(p);
          const tw = Math.max(20, ctx.measureText(text).width + 10);
          const y = p.y - 13;
          ctx.fillStyle = "rgba(8, 13, 26, 0.82)";
          ctx.beginPath();
          ctx.roundRect(p.x - tw / 2, y - 8, tw, 16, 8);
          ctx.fill();
          // a light rim, so the tag reads as something to tap (ben: they didn't look it)
          ctx.lineWidth = 1;
          ctx.strokeStyle = "rgba(255, 255, 255, 0.32)";
          ctx.stroke();
          if (p.key) hits.push({ x: p.x, y, hw: tw / 2 + 3, hh: 11, key: p.key, lat: p.lat, lon: p.lon, name: p.name });
          if (show === "actual") ctx.fillStyle = rgb(colourOf(p.v));
          else {
            const hot = mode === "rain" ? p.v >= 110 : p.v >= 0.3, cold = mode === "rain" ? p.v <= 90 : p.v <= -0.3;
            ctx.fillStyle = mode === "rain" ? (hot ? "#5eead4" : cold ? "#fcd34d" : "#e2e8f0") : (hot ? "#fca5a5" : cold ? "#93c5fd" : "#e2e8f0");
          }
          ctx.fillText(text, p.x, y + 0.5);
        }
        ctx.beginPath();
        ctx.arc(p.x, p.y, 3.6, 0, 2 * Math.PI);
        ctx.fillStyle = rgb(colourOf(p.v));
        ctx.fill();
        ctx.lineWidth = 1.5;
        ctx.strokeStyle = "rgba(8, 13, 26, 0.85)";
        ctx.stroke();
        if (p.key) hits.push({ x: p.x, y: p.y, hw: 10, hh: 10, key: p.key, lat: p.lat, lon: p.lon, name: p.name });
      }
    }

    // A tap on a station's tag or dot opens its card, even where another marker sits on the
    // same spot; a hand over it, as the tags are drawn on a canvas, which has no cursor of
    // its own (the snow layer's badges do the same).
    let hits = [], hitMap = null;
    function stationAt(ev) {
      if (!layer || !mapRef || !hits.length) return null;
      const r = mapRef.getContainer().getBoundingClientRect();
      const x = ev.clientX - r.left, y = ev.clientY - r.top;
      let best = null, bd = Infinity;
      for (const b of hits) {
        const dx = Math.abs(b.x - x), dy = Math.abs(b.y - y);
        if (dx > b.hw || dy > b.hh) continue;
        const d = dx * dx + dy * dy;
        if (d < bd) { bd = d; best = b; }
      }
      return best;
    }
    function listenForStations(map) {
      if (hitMap === map) return;
      hitMap = map;
      const box = map.getContainer();
      box.addEventListener("click", (ev) => {
        if (ev.target.closest?.(".leaflet-control, .leaflet-popup")) return;
        const b = stationAt(ev);
        if (!b) return;
        ev.stopPropagation();
        ev.preventDefault();
        onStation(b.key, [b.lat, b.lon], b.name);
      }, true);
      let over = false;
      box.addEventListener("mousemove", (ev) => {
        const on = Boolean(!ev.buttons && !ev.target.closest?.(".leaflet-control, .leaflet-popup") && stationAt(ev));
        if (on !== over) { over = on; box.style.cursor = on ? "pointer" : ""; }
      }, { passive: true });
    }

    // The land to keep (snow.js's: Natural Earth, the drawn chart's coast zoomed in).
    const prepare = async (mp, w, h) => {
      const S = globalThis.FerrySnow;
      if (!data || !S?.landMask) return null;
      const land = await S.landMask(api, mp, w, h).catch(() => null);
      return land ? { land } : null;
    };

    function nearest(latlng, mp) {
      const s = mp.latLngToContainerPoint(latlng);
      let best = null, bd = 16 * 16;
      rows().forEach((p) => {
        if (valueOf(p) == null) return;
        const q = mp.latLngToContainerPoint([p.lat, p.lon]);
        const d = (q.x - s.x) ** 2 + (q.y - s.y) ** 2;
        if (d < bd) { bd = d; best = p; }
      });
      return best;
    }

    let relegend = null; // set by the app: draws the map's legend again
    function redraw() { layer?.redraw(); if (summaryEl) summaryEl.textContent = summaryText(); relegend?.(); }

    // The day, week, month or year shown.
    function periodLabel() {
      const ts = data?.time;
      if (ts == null) return "";
      const d = new Date(ts * 1000);
      const step = stepNow();
      if (step === "year") return String(d.getUTCFullYear());
      if (step === "month") return `${MONTHS_LONG[d.getUTCMonth()]} ${d.getUTCFullYear()}`;
      const day = (x) => new Date(x * 1000).toLocaleDateString("en-GB", { day: "numeric", month: "short", timeZone: "UTC" });
      if (step === "week") return `${day(ts)} – ${day(ts + 6 * 86400)} ${new Date((ts + 6 * 86400) * 1000).getUTCFullYear()}`;
      return `${day(ts)} ${d.getUTCFullYear()}`;
    }
    const stepWord = () => ({ day: "day", week: "week", month: "month", year: "year" })[stepNow()];

    function summaryText() {
      const list = rows().map((p) => ({ ...p, v: valueOf(p) })).filter((p) => p.v != null);
      const when = periodLabel();
      if (!list.length) return `${when ? `${when}: ` : ""}no complete records for this ${stepWord()} yet`;
      const mean = list.reduce((a, p) => a + p.v, 0) / list.length;
      if (show === "actual") {
        if (mode === "rain") {
          const top = list.reduce((a, b) => (b.r > a.r ? b : a));
          return `${when}: ${Math.round(mean * days())} mm on average, the most ${Math.round(top.r)} mm at ${top.name}`;
        }
        const cold = list.reduce((a, b) => (b.t < a.t ? b : a)), warm = list.reduce((a, b) => (b.t > a.t ? b : a));
        const frost = list.filter((p) => p.t < 0).length;
        return `${when}: ${deg(mean)} on average; below freezing at ${frost} of ${list.length} stations (coldest ${deg(cold.t)} at ${cold.name}, warmest ${deg(warm.t)})`;
      }
      if (mode === "rain") {
        const wet = list.filter((p) => p.v >= 100).length;
        return `${when}: ${Math.round(mean)}% of the usual rain on average; wetter than usual at ${wet} of ${list.length} stations`;
      }
      const warm = list.filter((p) => p.v > 0).length;
      const top = list.reduce((a, b) => (b.v > a.v ? b : a));
      return `${when}: ${sign(mean)} °C against the usual on average, warmer at ${warm} of ${list.length} stations (most at ${top.name}, ${sign(top.v)} °C)`;
    }

    // Under the layer's switch: temperature or rain, against the usual or as it was, and a
    // day, month or year to go to, which moves the shared player there (with the other
    // layers that are on).
    function controls(c) {
      ctl = c || ctl;
      box = document.createElement("div");
      box.className = "snow-map-controls climate-map-controls";
      const ts = ctl?.time ?? tsOf(lastMonth());
      box.innerHTML = `<div class="segmented" role="group" aria-label="Colour by">
          <button type="button" data-m="temp" aria-pressed="${mode === "temp"}">Temperature</button>
          <button type="button" data-m="rain" aria-pressed="${mode === "rain"}">Rain</button></div>
        <div class="segmented" role="group" aria-label="Show">
          <button type="button" data-s="diff" aria-pressed="${show === "diff"}">Against the usual</button>
          <button type="button" data-s="actual" aria-pressed="${show === "actual"}">As it was</button></div>
        <div class="segmented" role="group" aria-label="Step">
          <button type="button" data-p="day">Day</button><button type="button" data-p="month">Month</button><button type="button" data-p="year">Year</button></div>
        <div class="snow-map-day"><button type="button" data-step="-1" aria-label="Before">‹</button>
          <input type="date" min="1959-01-01" max="${isoDay(Date.now() / 1000 - 86400)}" value="${isoDay(ts)}" aria-label="Day to show" data-in="day">
          <input type="month" min="1756-01" max="${lastMonth()}" value="${isoDay(ts).slice(0, 7)}" aria-label="Month to show" data-in="month">
          <input type="number" min="1756" max="${now.getUTCFullYear() - 1}" value="${isoDay(ts).slice(0, 4)}" aria-label="Year to show" class="climate-year" data-in="year">
          <button type="button" data-step="1" aria-label="After">›</button>
          <button type="button" class="snow-map-now" hidden>Back to now</button></div>
        <div class="small muted snow-map-sum"></div>`;
      summaryEl = box.querySelector(".snow-map-sum");
      summaryEl.textContent = summaryText();
      box.querySelectorAll("[data-m]").forEach((b) => b.addEventListener("click", () => {
        mode = b.dataset.m;
        store.set("fw-climate-map-mode", mode);
        box.querySelectorAll("[data-m]").forEach((x) => x.setAttribute("aria-pressed", String(x === b)));
        redraw();
      }));
      box.querySelectorAll("[data-s]").forEach((b) => b.addEventListener("click", () => {
        show = b.dataset.s;
        store.set("fw-climate-map-show", show);
        box.querySelectorAll("[data-s]").forEach((x) => x.setAttribute("aria-pressed", String(x === b)));
        redraw();
      }));
      box.querySelectorAll("[data-p]").forEach((b) => b.addEventListener("click", () => {
        if (!ctl) return;
        const want = b.dataset.p;
        let at = ctl.time ?? tsOf(lastMonth());
        // A month or year not over yet has no numbers: the last complete one.
        if (want === "month" && isoDay(at).slice(0, 7) > lastMonth()) at = tsOf(lastMonth());
        if (want === "year" && Number(isoDay(at).slice(0, 4)) >= now.getUTCFullYear()) at = tsOf(String(now.getUTCFullYear() - 1));
        ctl.goTo(at, { step: want });
      }));
      box.querySelectorAll("[data-in]").forEach((input) => input.addEventListener("change", () => {
        if (!ctl || !input.value) return;
        const want = input.dataset.in;
        ctl.goTo(tsOf(input.value), { step: want === "day" ? null : want });
      }));
      box.querySelectorAll("[data-step]").forEach((b) => b.addEventListener("click", () => {
        if (!ctl) return;
        const by = Number(b.dataset.step), before = ctl.time;
        ctl.step(by);
        if (ctl.time === before && before != null) { // the end of the latest months: on into the past
          const d = new Date(before * 1000);
          ctl.goTo(Date.UTC(d.getUTCFullYear(), d.getUTCMonth() + by, 1) / 1000, { step: "month" });
        }
      }));
      box.querySelector(".snow-map-now").addEventListener("click", () => ctl?.live());
      sync(ctl);
      return box;
    }

    // The player moved: the step, the fields and "Back to now" follow it.
    function sync(c) {
      ctl = c || ctl;
      // (also before the box is in the sheet: with all three date fields showing, the row
      // was wider than the sheet)
      if (!box) return;
      const step = ctl?.period ? ctl.stepOf() : "month";
      const kind = step === "year" ? "year" : step === "month" ? "month" : "day";
      box.querySelectorAll("[data-p]").forEach((b) => b.setAttribute("aria-pressed", String(b.dataset.p === kind)));
      box.querySelectorAll("[data-in]").forEach((input) => {
        input.hidden = input.dataset.in !== kind;
        if (ctl?.time != null && document.activeElement !== input) {
          const iso = isoDay(ctl.time);
          input.value = kind === "year" ? iso.slice(0, 4) : kind === "month" ? iso.slice(0, 7) : iso;
        }
      });
      box.querySelector(".snow-map-now").hidden = !ctl?.period;
      if (summaryEl) summaryEl.textContent = summaryText();
    }

    return {
      extra: controls,
      sync,
      set relegend(fn) { relegend = fn; },
      draw(group, d, { opacity, map, style: st }) {
        // One frame: { time, step?, points: [[lat, lon, t, t usual, rain, rain usual]] }.
        data = d;
        mapRef = map;
        style = st || { mode: "colour" };
        if (!layer) {
          const F = globalThis.FerryFields;
          layer = F.canvasLayer(function (ctx, w, h, mp, ready) { draw(ctx, w, h, mp, ready); }, prepare);
          layer.setOpacity(opacity);
          layer.addTo(map);
          listenForStations(map);
        } else {
          layer.setOpacity(opacity);
          layer.redraw();
        }
        if (summaryEl) summaryEl.textContent = summaryText();
      },
      hide() { layer?.remove(); layer = null; data = null; hits = []; },
      valueAt(latlng, map) {
        const p = nearest(latlng, map);
        if (p?.key) setTimeout(() => onStation(p.key, [p.lat, p.lon], p.name), 0);
        return null; // the station's climate opens instead of a popup
      },
      linesKey() {
        if (show === "actual") return mode === "rain" ? "rain, mm a day" : "isotherms, 0 °C bold";
        return mode === "rain" ? "% of the usual rain" : "°C against the usual, dashed where colder";
      },
      legend() {
        const usual = stepNow() === "day" || stepNow() === "week" ? "against 1991–2020 (eased from its months)" : "against 1991–2020";
        const note = `${periodLabel() || "last month"} · ${show === "actual" ? "as it was" : usual}`;
        if (show === "actual") {
          if (mode === "rain") {
            return { unit: "mm a day", gradient: RAIN_GRADIENT, note, ticks: [[0, "0"], [33.3, "1.5"], [50, "3"], [66.7, "6"], [100, "25"]] };
          }
          return { unit: "°C", gradient: TEMP_GRADIENT, note, ticks: [[0, "−20"], [22, "−5"], [40, "3"], [62, "11"], [80, "20"], [100, "25"]] };
        }
        if (mode === "rain") {
          return { unit: "% of the usual rain", gradient: WET_GRADIENT, note,
            ticks: [[0, "50"], [42.9, "100"], [71.4, "160"], [100, "200+"]] };
        }
        return { unit: "°C against the usual", gradient: WARM_GRADIENT, note,
          ticks: [[0, "−3"], [44.4, "0"], [77.8, "+2"], [100, "+4"]] };
      },
      summary() { return data ? summaryText() : null; },
      get map() { return mapRef; },
    };
  }

  // --- the view ---------------------------------------------------------------------------

  const METRICS = {
    t: { label: "Year's temperature", short: "Temperature", unit: "°C", digits: 1, note: "The mean of every day of the year", colour: "warm" },
    r: { label: "Rain and snow", short: "Rain", unit: "mm", digits: 0, note: "Everything that fell in the year, as water", colour: "wet" },
    hot: { label: "Hot days", short: "Hot days", unit: "days", digits: 0, note: "Days reaching 25 °C (hellepäivät)", colour: "#f97316" },
    trop: { label: "Tropical nights", short: "Tropical nights", unit: "nights", digits: 0, note: "Nights that stayed at 20 °C or warmer", colour: "#e11d48" },
    frost: { label: "Frost days", short: "Frost days", unit: "days", digits: 0, note: "Days when it froze at some point", colour: "#60a5fa" },
    icy: { label: "Ice days", short: "Ice days", unit: "days", digits: 0, note: "Days that stayed below 0 °C all day", colour: "#a5b4fc" },
    grow: { label: "Growing season", short: "Growing season", unit: "days", digits: 0, note: "From six days in a row above 5 °C in spring to six below it after midsummer", colour: "#4ade80" },
    frostfree: { label: "Frost-free days", short: "Frost-free", unit: "days", digits: 0, note: "From the last frost of spring to the first of autumn", colour: "#86efac" },
    djf: { label: "Winter temperature", short: "Winter", unit: "°C", digits: 1, note: "December to February (the December before)", colour: "#93c5fd" },
    jja: { label: "Summer temperature", short: "Summer", unit: "°C", digits: 1, note: "June to August", colour: "#fdba74" },
    tx: { label: "Warmest day", short: "Warmest day", unit: "°C", digits: 1, note: "The highest temperature of each year", colour: "#ef4444" },
    tn: { label: "Coldest night", short: "Coldest night", unit: "°C", digits: 1, note: "The lowest temperature of each year", colour: "#3b82f6" },
    heavy: { label: "Heavy rain days", short: "Heavy rain", unit: "days", digits: 0, note: "Days with 10 mm or more", colour: "#14b8a6" },
    rx: { label: "Wettest day", short: "Wettest day", unit: "mm", digits: 0, note: "The most rain in one day each year", colour: "#0d9488" },
    gale: { label: "Gale gust days", short: "Gale gusts", unit: "days", digits: 0, note: "Days with gusts of 20 m/s or more (ERA5 reanalysis, a model of the past)", colour: "#c084fc", era: true },
    wmean: { label: "Wind", short: "Wind", unit: "m/s", digits: 1, note: "The average of each day's strongest wind (ERA5)", colour: "#a78bfa", era: true },
    sun: { label: "Sunshine", short: "Sunshine", unit: "h", digits: 0, note: "Hours of sunshine in the year (ERA5)", colour: "#facc15", era: true },
  };

  function create({ api, center, locate, onShowMap, tap = null }) {
    let stations = null, progress = null, report = null, key = store.get("fw-climate-station");
    let tab = "station", loading = 0;
    let metric = store.get("fw-climate-metric") || "t";
    let stripeMode = store.get("fw-climate-stripes") === "rain" ? "rain" : "temp";
    let gridMode = store.get("fw-climate-grid") === "rain" ? "rain" : "temp";
    let dayMode = store.get("fw-climate-day") === "rain" ? "rain" : "temp";
    let eraPoll = 0;

    const box = document.createElement("section");
    box.className = "snow-view climate-view";
    box.hidden = true;
    box.setAttribute("aria-label", "Climate history");
    box.innerHTML = `
      <div class="snow-head">
        <div class="snow-title">
          <h2><span aria-hidden="true" class="climate-mark"></span> Climate</h2>
          <div class="segmented snow-tabs" role="group" aria-label="Show">
            <button type="button" data-tab="station" aria-pressed="true">One station</button>
            <button type="button" data-tab="all" aria-pressed="false">Last month everywhere</button>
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
      syncTabs();
      render();
    }));
    document.addEventListener("keydown", (e) => { if (e.key === "Escape" && !box.hidden) close(); });
    let resizeT = 0;
    window.addEventListener("resize", () => { clearTimeout(resizeT); resizeT = setTimeout(() => { if (!box.hidden) render(); }, 150); });

    async function loadStations() {
      try {
        const got = await api("api/climate");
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
      if (key && stations.some((s) => s.k === key)) return key;
      const c = center();
      const long = stations.filter((s) => s.y0 <= 1980 && s.y1 >= new Date().getFullYear() - 1);
      const pool = long.length ? long : stations;
      return pool.reduce((a, b) => (km(c, b) < km(c, a) ? b : a)).k;
    }

    async function loadReport(k) {
      const token = ++loading;
      wanted = k;
      body.querySelector(".snow-station-body")?.classList.add("loading");
      try {
        const got = await api(`api/climate/${encodeURIComponent(k)}`);
        if (token !== loading) return;
        report = got;
        key = k;
        store.set("fw-climate-station", k);
      } catch (err) {
        console.error(err);
        if (token === loading) { report = null; FerryAgain.later(reload); }
      }
      if (token === loading && !box.hidden) render();
      // Wind and sunshine come from ERA5 when a station is first opened: look again soon.
      clearTimeout(eraPoll);
      if (report?.era_pending) eraPoll = setTimeout(() => { if (!box.hidden && report?.station.k === k) loadReport(k); }, 40000);
    }

    async function open(k) {
      box.hidden = false;
      document.body.classList.add("snow-open", "climate-open");
      if (k) { tab = "station"; syncTabs(); }
      if (!stations || !report) body.innerHTML = '<p class="snow-wait">Loading the climate records…</p>';
      // Where this device is, for the nearest station (waited for a moment at most).
      const fix = locate ? Promise.resolve(locate()).catch(() => null) : Promise.resolve(null);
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
      clearTimeout(eraPoll);
      document.body.classList.remove("climate-open");
      if (!document.querySelector(".snow-view:not(.climate-view):not([hidden])")) document.body.classList.remove("snow-open");
    }

    function progressNote() {
      if (!progress) return "";
      const parts = [];
      if (progress.fmi < 1) parts.push(`Finland's daily records back to ${progress.fmi_from ? progress.fmi_from.slice(0, 4) : "this autumn"}`);
      if (progress.smhi < 1 && progress.smhi_stations) parts.push(`Sweden ${Math.round(progress.smhi * progress.smhi_stations)} of ${progress.smhi_stations} stations`);
      const err = progress.error ? ` Last try failed (${esc(progress.error)}); it tries again shortly.` : "";
      return parts.length || err ? `<p class="snow-progress">Still collecting the records (${parts.join(", ") || "paused"}). They fill in over the next day; the oldest monthly records come last.${err}</p>` : "";
    }

    function render() {
      tip.hidden = true;
      if (!stations || !stations.length) {
        body.innerHTML = `<p class="snow-wait">Collecting the climate records from FMI and SMHI. This year's numbers come first, within minutes; the history fills in over the next day, back to 1959 for every station and to the 1800s or 1700s for the oldest ones.</p>${progressNote()}`;
        return;
      }
      if (tab === "all") { renderAll(); return; }
      if (!report) { body.innerHTML = '<p class="snow-wait">Loading…</p>'; return; }
      renderStation();
    }

    // --- pieces ---

    function picker() {
      const st = report.station;
      const ys = report.years;
      const span = ys.length ? `${ys[0].y}–${report.year}` : "";
      return `<div class="snow-pick">
          <button type="button" class="snow-pick-button" aria-haspopup="listbox"><strong>${esc(st.n)}</strong><span>${src(st.src)[0]} · ${span}</span><svg viewBox="0 0 24 24" aria-hidden="true"><path d="M6 9l6 6 6-6"/></svg></button>
          <div class="snow-pick-list" hidden>
            <input type="search" placeholder="Find a station" aria-label="Find a station">
            <ul role="listbox"></ul>
          </div>
        </div>`;
    }

    function fillPicker(listEl, query = "") {
      const c = center();
      const q = query.trim().toLowerCase();
      let rows = stations.filter((s) => !q || s.n.toLowerCase().includes(q));
      const longest = q ? [] : stations.filter((s) => s.y0 < 1900).sort((a, b) => a.y0 - b.y0).slice(0, 4);
      rows = nearestTo(rows, c, 80);
      const li = (s) => `<li role="option" data-k="${esc(s.k)}" aria-selected="${s.k === key}">
          <span class="snow-swatch" style="background:${s.a != null ? warmColour(s.a) : "transparent"}"></span>
          <span><strong>${esc(s.n)}</strong><small>${src(s.src)[1]} · since ${s.y0}${s.d != null ? ` · ${kmText(s.d)}` : ""}</small></span>
          <span class="snow-pick-cm">${s.a != null ? `${sign(s.a)}°` : ""}</span></li>`;
      const head = rows.length && !q ? `<li class="snow-pick-from">Nearest to ${esc(c.label || "the map's centre")} first · the number is last month against the usual</li>` : "";
      const old = longest.length ? `<li class="snow-pick-from">The longest records</li>${longest.map(li).join("")}<li class="snow-pick-from">Nearest</li>` : "";
      listEl.querySelector("ul").innerHTML = head + old + (rows.map(li).join("") || '<li class="muted">No station by that name</li>');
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
    }

    function hero() {
      const sf = report.so_far || {}, hl = report.headline, tr = report.trend, rec = report.records;
      const main = [];
      const diff = sf.t != null ? sf.t - sf.t_usual : sf.t_diff;
      if (diff != null) {
        const word = diff >= 0.3 ? "warmer" : diff <= -0.3 ? "colder" : null;
        const r = sf.r != null && sf.r_usual ? Math.round((100 * sf.r) / sf.r_usual) : null;
        main.push(`<div class="snow-hero-main"><span class="snow-big climate-big" style="--c:${warmColour(diff * 1.5)}">${sign(diff)}<small> °C</small></span>
          <span class="snow-hero-text"><strong>${report.year} so far${word ? `: ${Math.abs(diff).toFixed(1)} °C ${word} than usual` : ": about the usual"}</strong>
          <span>${sf.t != null ? `Average ${deg(sf.t)} against the usual ${deg(sf.t_usual)} for these dates` : `${sf.t_months} months against their 1991–2020 average`}${r != null ? ` · rain ${r}% of the usual (${sf.r} mm)` : ""}</span></span></div>`);
      } else if (report.latest) {
        const l = report.latest;
        main.push(`<div class="snow-hero-main"><span class="snow-hero-text"><strong>Latest day ${esc(l.date)}</strong><span>${l.t != null ? `mean ${deg(l.t)}` : ""}${l.tx != null ? `, high ${deg(l.tx)}` : ""}${l.tn != null ? `, low ${deg(l.tn)}` : ""}</span></span></div>`);
      } else {
        main.push('<div class="snow-hero-main"><span class="snow-hero-text"><strong>No measurements this year</strong><span>The station may have closed; its history is below.</span></span></div>');
      }
      const tiles = [];
      if (hl) tiles.push(["The last 10 years", `${sign(hl.diff)} °C`, `warmer than ${report.periods.old[0]}–${String(report.periods.old[1]).slice(2)} (${deg(hl.then)} → ${deg(hl.recent)})`]);
      if (tr.t != null) tiles.push(["Warming since 1961", `${sign(tr.t, 2)} °C`, "a decade"]);
      if (rec.t_hi) tiles.push(["Warmest year", String(rec.t_hi.y), deg(rec.t_hi.v)]);
      if (rec.tx_hi) tiles.push(["Hottest day", deg(rec.tx_hi.v), `${doyLabel(rec.tx_hi.d)} ${rec.tx_hi.y}`]);
      if (rec.tn_lo) tiles.push(["Coldest night", deg(rec.tn_lo.v), `${doyLabel(rec.tn_lo.d)} ${rec.tn_lo.y}`]);
      if (tr.t_all != null && report.years[0]?.y < 1930) tiles.push([`Since ${report.years.find((r) => r.t != null)?.y ?? report.years[0].y}`, `${sign(tr.t_all, 2)} °C`, "a decade, the whole record"]);
      return `<div class="snow-hero">${main.join("")}<div class="snow-tiles">${tiles.slice(0, 6).map(([a, b, c]) => `<div class="snow-tile"><span>${esc(a)}</span><strong>${esc(b)}</strong><small>${esc(c)}</small></div>`).join("")}</div></div>`;
    }

    // One bar a year since the records began, coloured against the usual.
    function stripes(width) {
      const rows = report.years.filter((r) => (stripeMode === "rain" ? r.r != null : r.t != null));
      const n = report.normal;
      if (rows.length < 5 || (stripeMode === "rain" ? !n.r : n.t == null)) return { html: "", wire() {} };
      const y0 = rows[0].y, y1 = report.year - 1;
      const H = width < 560 ? 120 : 150, B = 18;
      const bw = width / (y1 - y0 + 1);
      const val = (r) => (stripeMode === "rain" ? (100 * r.r) / n.r : r.t - n.t);
      const seg = `<div class="segmented climate-seg" data-for="stripes" role="group" aria-label="Colour by"><button type="button" data-v="temp" aria-pressed="${stripeMode === "temp"}">Temperature</button><button type="button" data-v="rain" aria-pressed="${stripeMode === "rain"}">Rain</button></div>`;
      const sentence = stripeMode === "temp"
        ? `Each stripe is one year from ${y0} to ${y1}: blue colder, red warmer than the 1991–2020 average (${deg(n.t)}).`
        : `Each stripe is one year from ${y0} to ${y1}: brown drier, teal wetter than the 1991–2020 average (${Math.round(n.r)} mm).`;
      return { html: `<section class="snow-card climate-stripes-card"><div class="snow-card-head"><h3>${y1 - y0 + 1} years of ${stripeMode === "temp" ? "warming" : "rain"} stripes</h3>${seg}</div>
          <p class="snow-sentence muted">${sentence} Tap a stripe for its year.</p>
          <div class="snow-stripes-wrap"><canvas class="climate-stripes" style="width:${width}px;height:${H}px"></canvas></div>
          <div class="snow-scale"><span>${stripeMode === "temp" ? "−3 °C" : "50%"}</span><i style="background:${stripeMode === "temp" ? WARM_GRADIENT : WET_GRADIENT}"></i><span>${stripeMode === "temp" ? "+4 °C" : "200%"}</span></div></section>`,
        wire(el) {
          const cv = el.querySelector(".climate-stripes"), dpr = Math.min(3, window.devicePixelRatio || 1);
          cv.width = Math.round(width * dpr); cv.height = Math.round(H * dpr);
          const ctx = cv.getContext("2d");
          ctx.scale(dpr, dpr);
          const byY = new Map(rows.map((r) => [r.y, r]));
          for (let y = y0; y <= y1; y++) {
            const r = byY.get(y);
            ctx.fillStyle = r ? (stripeMode === "temp" ? warmColour(val(r)) : wetColour(val(r))) : "rgba(148,163,184,0.08)";
            ctx.fillRect((y - y0) * bw, 0, bw + 0.6, H - B);
          }
          ctx.font = FONT;
          ctx.fillStyle = "#94a3b8";
          ctx.textAlign = "center";
          ctx.textBaseline = "alphabetic";
          const span = y1 - y0, step = span > 200 ? 50 : span > 90 ? 25 : span > 40 ? 10 : 5;
          for (let y = Math.ceil(y0 / step) * step; y <= y1; y += step) {
            const x = (y - y0 + 0.5) * bw;
            if (x > 14 && x < width - 14) ctx.fillText(String(y), x, H - 4);
          }
          const pick = (ev) => {
            const rc = cv.getBoundingClientRect();
            const y = Math.floor(((ev.clientX - rc.left) / rc.width) * width / bw) + y0;
            return byY.get(y) || null;
          };
          cv.addEventListener("pointermove", (ev) => {
            const r = pick(ev);
            if (!r) { tip.hidden = true; return; }
            const v = val(r);
            showTip(ev, `<strong>${r.y}</strong><div>${deg(r.t)}${r.t != null && n.t != null ? ` <span class="muted">(${sign(r.t - n.t)} against usual)</span>` : ""}</div>${r.r != null ? `<div>${r.r} mm rain${n.r ? ` <span class="muted">(${Math.round((100 * r.r) / n.r)}%)</span>` : ""}</div>` : ""}${r.hot != null ? `<div class="muted">${r.hot} hot days, ${r.frost ?? "–"} frost days</div>` : ""}`);
            void v;
          });
          cv.addEventListener("pointerleave", () => { tip.hidden = true; });
        } };
    }

    // This year day by day: the day's mean against the usual range and each date's records,
    // or the rain so far against the usual.
    function dayChart(width) {
      const dn = report.days || {}, th = report.this || {}, dr = report.drec || {};
      const seg = `<div class="segmented climate-seg" data-for="day" role="group" aria-label="Show"><button type="button" data-v="temp" aria-pressed="${dayMode === "temp"}">Temperature</button><button type="button" data-v="rain" aria-pressed="${dayMode === "rain"}">Rain so far</button></div>`;
      const H = width < 560 ? 220 : 260, L = 34, R = 10, T = 12, B = 22;
      const X = (d) => L + (d / 364) * (width - L - R);
      const monthTicks = MONTH_DOY.map((d, m) => `<line x1="${X(d)}" x2="${X(d)}" y1="${T}" y2="${H - B}" class="mgrid"/><text x="${X(d) + 3}" y="${H - 7}" class="xtick">${MONTHS[m]}</text>`).join("");
      if (dayMode === "rain") {
        const cum = dn.rcum, rr = th.r || [];
        if (!cum) return { html: "", wire() {} };
        let acc = 0;
        const mine = rr.map((v) => (acc += v ?? 0));
        const ymax = Math.max(cum[364], ...(mine.length ? mine : [0])) * 1.08 || 100;
        const Y = (v) => T + (1 - v / ymax) * (H - T - B);
        const line = (arr) => arr.map((v, d) => `${d ? "L" : "M"}${X(d).toFixed(1)},${Y(v).toFixed(1)}`).join("");
        const ticks = [0, ymax / 2, ymax].map((v) => `<line x1="${L}" x2="${width - R}" y1="${Y(v)}" y2="${Y(v)}" class="grid"/><text x="${L - 6}" y="${Y(v) + 4}" class="ytick">${Math.round(v)}</text>`).join("");
        const last = mine.length ? mine[mine.length - 1] : null, usual = mine.length ? cum[mine.length - 1] : null;
        const sentence = last != null ? `<strong>${Math.round(last)} mm so far this year</strong>, ${usual ? `${Math.round((100 * last) / usual)}% of the usual ${Math.round(usual)} mm by this date` : ""}.` : "";
        return { html: `<section class="snow-card"><div class="snow-card-head"><h3>${report.year}, day by day</h3>${seg}</div><p class="snow-sentence">${sentence} <span class="muted">Dashed: the usual (1991–2020).</span></p>
          <svg class="snow-chart climate-day" viewBox="0 0 ${width} ${H}" width="${width}" height="${H}" role="img" aria-label="Rain so far this year">${ticks}${monthTicks}
          <path d="${line(cum)}" class="median"/>${mine.length ? `<path d="${line(mine)}" fill="none" stroke="#2dd4bf" stroke-width="2.4" stroke-linejoin="round"/>` : ""}</svg></section>`,
          wire(el) { hoverDays(el.querySelector(".climate-day"), width, L, R, (d) => `<strong>${doyLabel(d)}</strong>${mine[d] != null ? `<div>${Math.round(mine[d])} mm this year</div>` : ""}<div class="muted">Usual by now ${cum[d]} mm</div>`); } };
      }
      const mean = dn.t, p10 = dn.t10, p90 = dn.t90, hi = dr.hi || [], lo = dr.lo || [], tt = th.t || [];
      if (!mean) return { html: "", wire() {} };
      const vals = [...hi, ...lo, ...tt].filter((v) => v != null);
      const ymin = Math.floor(Math.min(...vals, ...p10.filter((v) => v != null)) / 5) * 5;
      const ymax = Math.ceil(Math.max(...vals, ...p90.filter((v) => v != null)) / 5) * 5;
      const Y = (v) => T + (1 - (v - ymin) / (ymax - ymin)) * (H - T - B);
      const path = (arr) => {
        let s = "", on = false;
        arr.forEach((v, d) => { if (v == null) { on = false; return; } s += `${on ? "L" : "M"}${X(d).toFixed(1)},${Y(v).toFixed(1)}`; on = true; });
        return s;
      };
      const band = (() => {
        const up = [], dn2 = [];
        for (let d = 0; d < 365; d++) if (p10[d] != null && p90[d] != null) { up.push(`${X(d).toFixed(1)},${Y(p90[d]).toFixed(1)}`); dn2.unshift(`${X(d).toFixed(1)},${Y(p10[d]).toFixed(1)}`); }
        return up.length ? `<polygon points="${up.join(" ")} ${dn2.join(" ")}" class="band90"/>` : "";
      })();
      // This year's mean as bars from the usual: red above, blue below.
      const bars = tt.map((v, d) => {
        if (v == null || mean[d] == null) return "";
        const a = Y(mean[d]), b = Y(v), diff = v - mean[d];
        return `<rect x="${(X(d) - 0.6).toFixed(1)}" y="${Math.min(a, b).toFixed(1)}" width="${Math.max(1.2, (width - L - R) / 365).toFixed(2)}" height="${Math.max(0.8, Math.abs(a - b)).toFixed(1)}" fill="${warmColour(diff / 2.2)}"/>`;
      }).join("");
      const step = ymax - ymin > 50 ? 10 : 5;
      const ticks = [];
      for (let v = ymin; v <= ymax; v += step) ticks.push(`<line x1="${L}" x2="${width - R}" y1="${Y(v)}" y2="${Y(v)}" class="grid${v === 0 ? " zero" : ""}"/><text x="${L - 6}" y="${Y(v) + 4}" class="ytick">${v}</text>`);
      const today = tt.length - 1;
      const l = report.latest;
      const sentence = l && l.t != null && mean[l.doy] != null
        ? `<strong>Latest, ${doyLabel(l.doy)}: ${deg(l.t)}</strong>, ${Math.abs(l.t - mean[l.doy]) < 0.5 ? "about the usual" : `${Math.abs(l.t - mean[l.doy]).toFixed(1)} °C ${l.t > mean[l.doy] ? "warmer" : "colder"} than usual`} (${deg(mean[l.doy])}).${hi[l.doy] != null ? ` The record for the date is ${deg(hi[l.doy])} (${dr.hi_y[l.doy]}) and ${deg(lo[l.doy])} (${dr.lo_y[l.doy]}).` : ""}`
        : "";
      return { html: `<section class="snow-card"><div class="snow-card-head"><h3>${report.year}, day by day</h3>${seg}</div>
          <p class="snow-sentence">${sentence}</p>
          <div class="snow-legend"><span><i class="sw band90"></i>8 days in 10 (1991–2020)</span><span><i class="sw dash"></i>Usual</span><span><i class="sw climate-sw-warm"></i>Warmer</span><span><i class="sw climate-sw-cold"></i>Colder</span><span><i class="sw dot"></i>Records of the date</span></div>
          <svg class="snow-chart climate-day" viewBox="0 0 ${width} ${H}" width="${width}" height="${H}" role="img" aria-label="This year's daily temperature against the usual">${ticks.join("")}${monthTicks}${band}
          <path d="${path(hi)}" class="record"/><path d="${path(lo)}" class="record"/><path d="${path(mean)}" class="median"/>${bars}
          ${today >= 0 ? `<line x1="${X(today)}" x2="${X(today)}" y1="${T}" y2="${H - B}" class="today"/>` : ""}</svg></section>`,
        wire(el) {
          hoverDays(el.querySelector(".climate-day"), width, L, R, (d) => {
            const v = tt[d];
            return `<strong>${doyLabel(d)}</strong>${v != null ? `<div>${report.year}: ${deg(v)}${th.tx?.[d] != null ? ` <span class="muted">(${deg(th.tn?.[d])} to ${deg(th.tx[d])})</span>` : ""}</div>` : ""}
              <div class="muted">Usual ${deg(mean[d])}${dn.tn?.[d] != null ? `, ${deg(dn.tn[d])} to ${deg(dn.tx[d])}` : ""}</div>
              ${hi[d] != null ? `<div class="muted">Record high ${deg(hi[d])} (${dr.hi_y[d]}), low ${deg(lo[d])} (${dr.lo_y[d]})</div>` : ""}`;
          });
        } };
    }

    function hoverDays(svgEl, width, L, R, html) {
      if (!svgEl) return;
      const show = (ev) => {
        const r = svgEl.getBoundingClientRect();
        const x = ((ev.clientX - r.left) / r.width) * width;
        const d = Math.round(((x - L) / (width - L - R)) * 364);
        if (d < 0 || d > 364) { tip.hidden = true; return; }
        showTip(ev, html(d));
      };
      svgEl.addEventListener("pointermove", show);
      svgEl.addEventListener("pointerleave", () => { tip.hidden = true; });
    }

    // Every month since the start: twelve rows, one column a year.
    function monthGrid(width) {
      const g = report.grid, mn = report.mnormal;
      if (!g || g.length < 3) return { html: "", wire() {} };
      const y0 = g[0][0], y1 = g[g.length - 1][0];
      const L = 30, T = 4, B = 18;
      const cw = Math.max(1, (width - L) / (y1 - y0 + 1));
      const rowH = width < 560 ? 11 : 14;
      const H = T + 12 * rowH + B;
      const W = Math.min(width, L + cw * (y1 - y0 + 1));
      const byY = new Map(g.map((r) => [r[0], r]));
      const val = (y, m) => {
        const r = byY.get(y);
        if (!r) return null;
        if (gridMode === "rain") return r[2][m] != null && mn.r[m] ? (100 * r[2][m]) / mn.r[m] : null;
        return r[1][m] != null && mn.t[m] != null ? r[1][m] - mn.t[m] : null;
      };
      const seg = `<div class="segmented climate-seg" data-for="grid" role="group" aria-label="Colour by"><button type="button" data-v="temp" aria-pressed="${gridMode === "temp"}">Temperature</button><button type="button" data-v="rain" aria-pressed="${gridMode === "rain"}">Rain</button></div>`;
      return { html: `<section class="snow-card"><div class="snow-card-head"><h3>Every month since ${y0}</h3>${seg}</div>
          <p class="snow-sentence muted">One square a month, against that month's 1991–2020 average. Mild winters and hot summers stand out as red in their rows.</p>
          <div class="snow-stripes-wrap"><canvas class="climate-grid" style="width:${W}px;height:${H}px"></canvas></div>
          <div class="snow-scale"><span>${gridMode === "temp" ? "−3 °C" : "50%"}</span><i style="background:${gridMode === "temp" ? WARM_GRADIENT : WET_GRADIENT}"></i><span>${gridMode === "temp" ? "+4 °C" : "200%"}</span></div></section>`,
        wire(el) {
          const cv = el.querySelector(".climate-grid"), dpr = Math.min(3, window.devicePixelRatio || 1);
          cv.width = Math.round(W * dpr); cv.height = Math.round(H * dpr);
          const ctx = cv.getContext("2d");
          ctx.scale(dpr, dpr);
          ctx.font = FONT;
          ctx.textBaseline = "middle";
          ctx.fillStyle = "#94a3b8";
          for (let m = 0; m < 12; m++) ctx.fillText(MONTHS[m], 0, T + m * rowH + rowH / 2);
          // For a month grid scale twice as wide as the year's: a single month swings more.
          const colourOf = (v) => (gridMode === "temp" ? warmColour(v / 2) : wetColour(100 + (v - 100) / 1.6));
          for (let y = y0; y <= y1; y++) {
            for (let m = 0; m < 12; m++) {
              const v = val(y, m);
              ctx.fillStyle = v == null ? "rgba(148,163,184,0.06)" : colourOf(v);
              ctx.fillRect(L + (y - y0) * cw, T + m * rowH, cw + (cw > 3 ? -0.5 : 0.4), rowH - 1);
            }
          }
          ctx.fillStyle = "#94a3b8";
          ctx.textAlign = "center";
          const span = y1 - y0, step = span > 200 ? 50 : span > 90 ? 25 : span > 40 ? 10 : 5;
          for (let y = Math.ceil(y0 / step) * step; y <= y1; y += step) ctx.fillText(String(y), L + (y - y0 + 0.5) * cw, H - 7);
          const pick = (ev) => {
            const rc = cv.getBoundingClientRect();
            const x = ((ev.clientX - rc.left) / rc.width) * W, yy = ((ev.clientY - rc.top) / rc.height) * H;
            const y = Math.floor((x - L) / cw) + y0, m = Math.floor((yy - T) / rowH);
            return y >= y0 && y <= y1 && m >= 0 && m < 12 ? { y, m } : null;
          };
          cv.addEventListener("pointermove", (ev) => {
            const p = pick(ev);
            const r = p && byY.get(p.y);
            if (!r || (r[1][p.m] == null && r[2][p.m] == null)) { tip.hidden = true; return; }
            const t = r[1][p.m], rn = r[2][p.m];
            showTip(ev, `<strong>${MONTHS_LONG[p.m]} ${p.y}</strong>${t != null ? `<div>${deg(t)} <span class="muted">(${sign(t - mn.t[p.m])} against usual)</span></div>` : ""}${rn != null ? `<div>${rn} mm <span class="muted">(${mn.r[p.m] ? Math.round((100 * rn) / mn.r[p.m]) : "–"}% of usual)</span></div>` : ""}`);
          });
          cv.addEventListener("pointerleave", () => { tip.hidden = true; });
        } };
    }

    // One measure year by year, chosen from small cards that each show its own sparkline.
    function yearly(width) {
      const ys = report.years;
      const avail = Object.entries(METRICS).filter(([k]) => ys.filter((r) => r[k] != null).length >= 5);
      if (!avail.length) return { html: "", wire() {} };
      if (!avail.some(([k]) => k === metric)) metric = avail[0][0];
      const m = METRICS[metric];
      const pts = ys.filter((r) => r[metric] != null);
      const cur = report.current?.[metric];
      const y0 = pts[0].y, y1 = report.year;
      const H = width < 560 ? 180 : 210, L = 38, R = 10, T = 10, B = 22;
      const bw = (width - L - R) / (y1 - y0 + 1);
      const X = (y) => L + (y - y0) * bw;
      const vals = pts.map((r) => r[metric]);
      const negative = Math.min(...vals) < 0;
      const lo = negative ? Math.floor(Math.min(...vals) - 1) : metric === "t" || metric === "jja" ? Math.floor(Math.min(...vals) - 1) : 0;
      const hi = Math.max(...vals, cur ?? -Infinity) * 1.04 + (negative ? 1 : 0);
      const Y = (v) => T + (1 - (v - lo) / (hi - lo || 1)) * (H - T - B);
      const base = negative ? Math.min(Y(0), H - B) : H - B;
      const normal = report.normal[metric];
      const colour = (v) => (m.colour === "warm" ? warmColour(normal != null ? v - normal : 0) : m.colour === "wet" ? wetColour(normal ? (100 * v) / normal : 100) : m.colour);
      const rects = pts.map((r) => {
        const v = r[metric];
        const top = Math.min(Y(v), base), h = Math.max(1, Math.abs(base - Y(v)));
        return `<rect x="${(X(r.y) + 0.3).toFixed(1)}" y="${top.toFixed(1)}" width="${Math.max(0.8, bw - (bw > 3 ? 1 : 0.2)).toFixed(2)}" height="${h.toFixed(1)}" rx="${Math.min(2, bw / 3).toFixed(1)}" fill="${colour(v)}" opacity="${m.colour === "warm" || m.colour === "wet" ? 1 : 0.85}"/>`;
      }).join("");
      const curBar = cur != null && !["t", "r", "grow", "frostfree", "tx", "tn", "rx", "jja"].includes(metric)
        ? `<rect x="${X(y1) + 0.3}" y="${Math.min(Y(cur), base)}" width="${Math.max(1, bw - 1)}" height="${Math.max(1, Math.abs(base - Y(cur)))}" fill="none" stroke="#fff" stroke-dasharray="2 2"/>` : "";
      // Trend since 1961 (or the whole record when shorter).
      const tp = pts.filter((r) => r.y >= 1961);
      let trendLine = "";
      if (tp.length >= 15) {
        const n = tp.length, mx = tp.reduce((a, r) => a + r.y, 0) / n, my = tp.reduce((a, r) => a + r[metric], 0) / n;
        const sxx = tp.reduce((a, r) => a + (r.y - mx) ** 2, 0);
        const sl = sxx ? tp.reduce((a, r) => a + (r.y - mx) * (r[metric] - my), 0) / sxx : 0;
        const ya = tp[0].y, yb = tp[n - 1].y;
        trendLine = `<line x1="${X(ya) + bw / 2}" x2="${X(yb) + bw / 2}" y1="${Y(my + sl * (ya - mx))}" y2="${Y(my + sl * (yb - mx))}" class="trend"/>`;
      }
      const ticks = [lo, (lo + hi) / 2, hi].map((v) => `<line x1="${L}" x2="${width - R}" y1="${Y(v)}" y2="${Y(v)}" class="grid"/><text x="${L - 6}" y="${Y(v) + 4}" class="ytick">${Math.abs(v) < 10 && m.digits ? v.toFixed(1) : Math.round(v)}</text>`).join("");
      const span = y1 - y0, step = span > 200 ? 50 : span > 90 ? 25 : span > 40 ? 10 : 5;
      const decades = [];
      for (let y = Math.ceil(y0 / step) * step; y <= y1; y += step) decades.push(`<text x="${X(y) + bw / 2}" y="${H - 6}" class="xtick mid">${y}</text>`);
      const ref = normal != null ? `<line x1="${X(1991)}" x2="${X(2021)}" y1="${Y(normal)}" y2="${Y(normal)}" class="refline"/>` : "";
      const tr = report.trend[metric], old = report.old[metric];
      const fmt = (v) => (v == null ? "–" : `${v.toFixed(m.digits)} ${m.unit}`);
      const trendText = tr == null ? "" : Math.abs(tr) < (m.digits ? 0.05 : 0.5) ? "No clear trend since 1961." : `${tr > 0 ? "Up" : "Down"} ${Math.abs(tr).toFixed(m.digits ? 2 : 1)} ${m.unit} a decade since 1961.`;
      const thenNow = old != null && normal != null ? ` ${report.periods.old[0]}–${String(report.periods.old[1]).slice(2)} averaged ${fmt(old)}, 1991–2020 ${fmt(normal)}.` : normal != null ? ` 1991–2020 averaged ${fmt(normal)}.` : "";
      const card = ([k, mm]) => {
        const list = ys.filter((r) => r[k] != null);
        const last = list[list.length - 1];
        const vs = list.map((r) => r[k]);
        const a = Math.min(...vs), b = Math.max(...vs);
        const sw = 84, sh = 22;
        const sx = (y) => ((y - list[0].y) / Math.max(1, last.y - list[0].y)) * sw;
        const sy = (v) => sh - 2 - ((v - a) / (b - a || 1)) * (sh - 4);
        const spark = list.map((r, i) => `${i ? "L" : "M"}${sx(r.y).toFixed(1)},${sy(r[k]).toFixed(1)}`).join("");
        const trk = report.trend[k];
        return `<button type="button" class="climate-metric" data-m="${k}" aria-pressed="${k === metric}"><span>${esc(mm.short)}</span>
          <strong>${last[k].toFixed(mm.digits)}<small> ${mm.unit}</small></strong><small>${last.y}${trk != null ? ` · ${sign(trk, mm.digits ? 2 : 1)}/decade` : ""}</small>
          <svg viewBox="0 0 ${sw} ${sh}" width="${sw}" height="${sh}" aria-hidden="true"><path d="${spark}" fill="none" stroke="${mm.colour === "warm" ? "#f87171" : mm.colour === "wet" ? "#2dd4bf" : mm.colour}" stroke-width="1.3"/></svg></button>`;
      };
      const eraNote = report.era_pending && Object.values(METRICS).some((x) => x.era) && !report.has.era
        ? '<p class="snow-progress">Wind and sunshine for this station are on their way from the ERA5 archive (a minute or two).</p>' : "";
      return { html: `<section class="snow-card"><div class="snow-card-head"><h3>Year by year</h3><small>Tap a measure</small></div>
          <div class="climate-metrics">${avail.map(card).join("")}</div>${eraNote}
          <p class="snow-sentence"><strong>${esc(m.label)}. ${trendText}</strong>${thenNow} <span class="muted">${esc(m.note)}. Dashed: the trend; thin line: the 1991–2020 average.</span></p>
          <svg class="snow-bars climate-bars" viewBox="0 0 ${width} ${H}" width="${width}" height="${H}" role="img" aria-label="${esc(m.label)} each year">${ticks}${ref}${rects}${curBar}${trendLine}${decades.join("")}</svg></section>`,
        wire(el) {
          el.querySelectorAll(".climate-metric").forEach((b) => b.addEventListener("click", () => { metric = b.dataset.m; store.set("fw-climate-metric", metric); render(); }));
          const svgEl = el.querySelector(".climate-bars");
          svgEl.addEventListener("pointermove", (ev) => {
            const r = svgEl.getBoundingClientRect();
            const x = ((ev.clientX - r.left) / r.width) * width;
            const y = Math.floor((x - L) / bw) + y0;
            const row = y === report.year ? report.current : ys.find((q) => q.y === y);
            if (!row || row[metric] == null) { tip.hidden = true; return; }
            const when = metric === "tx" && row.tx_d != null ? ` on ${doyLabel(row.tx_d)}` : metric === "tn" && row.tn_d != null ? ` on ${doyLabel(row.tn_d)}` : metric === "rx" && row.rx_d != null ? ` on ${doyLabel(row.rx_d)}` : "";
            showTip(ev, `<strong>${y}${y === report.year ? " (so far)" : ""}</strong><div>${esc(m.short)} <b>${row[metric].toFixed(m.digits)} ${m.unit}</b>${when}</div>`);
          });
          svgEl.addEventListener("pointerleave", () => { tip.hidden = true; });
        } };
    }

    function records() {
      const r = report.records;
      const cells = [];
      const at = (x) => (x?.d != null ? `${doyLabel(x.d)} ${x.y}` : String(x?.y ?? ""));
      if (r.tx_hi) cells.push(["Hottest day", deg(r.tx_hi.v), at(r.tx_hi)]);
      if (r.tn_lo) cells.push(["Coldest night", deg(r.tn_lo.v), at(r.tn_lo)]);
      if (r.t_hi) cells.push(["Warmest year", deg(r.t_hi.v), String(r.t_hi.y)]);
      if (r.t_lo) cells.push(["Coldest year", deg(r.t_lo.v), String(r.t_lo.y)]);
      if (r.month_hi) cells.push(["Warmest month", deg(r.month_hi.v), `${MONTHS_LONG[r.month_hi.m - 1]} ${r.month_hi.y}`]);
      if (r.month_lo) cells.push(["Coldest month", deg(r.month_lo.v), `${MONTHS_LONG[r.month_lo.m - 1]} ${r.month_lo.y}`]);
      if (r.djf_hi) cells.push(["Mildest winter", deg(r.djf_hi.v), `${r.djf_hi.y - 1}–${String(r.djf_hi.y).slice(2)}`]);
      if (r.jja_hi) cells.push(["Hottest summer", deg(r.jja_hi.v), String(r.jja_hi.y)]);
      if (r.rx_hi) cells.push(["Wettest day", `${Math.round(r.rx_hi.v)} mm`, at(r.rx_hi)]);
      if (r.r_hi) cells.push(["Wettest year", `${r.r_hi.v} mm`, String(r.r_hi.y)]);
      if (r.r_lo) cells.push(["Driest year", `${r.r_lo.v} mm`, String(r.r_lo.y)]);
      if (r.hot_hi) cells.push(["Most hot days", `${r.hot_hi.v}`, String(r.hot_hi.y)]);
      if (r.gx_hi) cells.push(["Strongest gust (ERA5)", `${r.gx_hi.v.toFixed(0)} m/s`, at(r.gx_hi)]);
      if (r.sun_hi) cells.push(["Sunniest year (ERA5)", `${r.sun_hi.v} h`, String(r.sun_hi.y)]);
      if (!cells.length) return "";
      return `<section class="snow-card"><div class="snow-card-head"><h3>Records</h3><small>Since ${report.years[0]?.y ?? ""}</small></div><div class="snow-records">${cells.map(([a, b, c]) => `<div class="snow-record climate-record"><span>${esc(a)}</span><strong>${esc(b)}</strong><small>${esc(c)}</small></div>`).join("")}</div></section>`;
    }

    function more() {
      const st = report.station;
      const near = nearestTo(stations, st, 6, st.k);
      const list = near.length ? `<section class="snow-card"><div class="snow-card-head"><h3>Nearby stations</h3><small>Last month against the usual · tap one to open it</small></div>${stationList(near, true)}</section>` : "";
      const links = `<div class="climate-links">
          ${globalThis.ferrySnow ? '<button type="button" class="snow-open-button" data-go="snow"><span aria-hidden="true">❄</span><span><strong>Snow at this station</strong><small>Every winter since 1959, from the snow history</small></span><span aria-hidden="true">›</span></button>' : ""}
          ${onShowMap ? '<button type="button" class="snow-open-button" data-go="map"><span aria-hidden="true" class="climate-mark"></span><span><strong>See it on the map</strong><small>Any month or year, coloured against the usual</small></span><span aria-hidden="true">›</span></button>' : ""}
        </div>`;
      return links + list;
    }

    function stationList(list, far = false) {
      return `<ul class="snow-today climate-list${far ? " far" : ""}">${list.map((s) => {
        const a = s.a;
        const w = a == null ? 0 : Math.min(50, (Math.abs(a) / 4) * 50);
        const sub = far ? `<small>${kmText(s.d)} · ${src(s.src)[1]} · since ${s.y0}</small>` : `<small>${src(s.src)[1]} · since ${s.y0}</small>`;
        return `<li data-k="${esc(s.k)}"><span class="name">${esc(s.n)}${sub}</span><span class="bar climate-bar"><i style="${a >= 0 ? "left:50%" : `left:${50 - w}%`};width:${w.toFixed(1)}%;background:${warmColour(a ?? 0)}"></i><b style="left:50%"></b></span><span class="cm">${a != null ? `${sign(a)}<small> °C</small>` : '<small>no month yet</small>'}</span></li>`;
      }).join("")}</ul>`;
    }

    function renderStation() {
      const width = Math.max(280, Math.min(920, body.clientWidth - 2) - 28);
      const parts = [stripes(width), dayChart(width), monthGrid(width), yearly(width)];
      const st = report.station;
      body.innerHTML = `<div class="snow-station-body">${picker()}${hero()}${parts.map((p) => p.html).join("")}${records()}${more()}
        <p class="snow-credit small muted">${src(st.src)[2]} · daily and monthly temperature and rain, open data (CC BY 4.0). Wind and sunshine: ERA5 reanalysis (Copernicus/ECMWF) through Open-Meteo, a weather model of the past at this place, not this station's own measurements. The usual is the 1991–2020 average.</p>${progressNote()}</div>`;
      parts.forEach((p) => p.wire(body));
      wirePicker();
      body.querySelectorAll(".climate-seg button").forEach((b) => b.addEventListener("click", () => {
        const which = b.closest(".climate-seg").dataset.for, v = b.dataset.v;
        if (which === "stripes") { stripeMode = v; store.set("fw-climate-stripes", v); }
        if (which === "grid") { gridMode = v; store.set("fw-climate-grid", v); }
        if (which === "day") { dayMode = v; store.set("fw-climate-day", v); }
        render();
      }));
      body.querySelectorAll(".climate-list li[data-k]").forEach((li) => li.addEventListener("click", () => { loadReport(li.dataset.k); box.scrollTo({ top: 0 }); }));
      body.querySelector('[data-go="snow"]')?.addEventListener("click", () => openSnow(st));
      body.querySelector('[data-go="map"]')?.addEventListener("click", () => { close(); onShowMap?.(); });
    }

    // The snow history's station nearest this one.
    async function openSnow(st) {
      try {
        const got = await api("api/snow");
        const near = nearestTo(got.stations || [], st, 1)[0];
        close();
        globalThis.ferrySnow.open(near && near.d < 30 ? near.k : undefined);
      } catch (err) { console.error(err); close(); globalThis.ferrySnow.open(); }
    }

    // Every station by last month, by country, warmest first.
    function renderAll() {
      const rows = stations.filter((s) => s.a != null);
      if (!rows.length) { body.innerHTML = `<p class="snow-wait">No complete month yet.</p>${progressNote()}`; return; }
      const d = new Date();
      const lm = new Date(Date.UTC(d.getUTCFullYear(), d.getUTCMonth() - 1, 1));
      const mname = `${MONTHS_LONG[lm.getUTCMonth()]} ${lm.getUTCFullYear()}`;
      const mean = rows.reduce((a, s) => a + s.a, 0) / rows.length;
      const group = (srcKey, title) => {
        const list = rows.filter((s) => s.src === srcKey).sort((a, b) => b.a - a.a);
        if (!list.length) return "";
        const warm = list.filter((s) => s.a > 0).length;
        return `<section class="snow-card"><div class="snow-card-head"><h3>${title}</h3><small>Warmer than usual at ${warm} of ${list.length} · warmest first</small></div>${stationList(list)}</section>`;
      };
      const c = center();
      const close2 = nearestTo(rows, c, 6);
      body.innerHTML = `<div class="snow-today-body"><div class="snow-hero-main"><span class="snow-big climate-big" style="--c:${warmColour(mean * 1.5)}">${sign(mean)}<small> °C</small></span>
          <span class="snow-hero-text"><strong>${mname} across ${rows.length} stations</strong><span>against each station's 1991–2020 average for the month</span></span></div>
        ${close2.length ? `<section class="snow-card"><div class="snow-card-head"><h3>Closest to ${esc(c.label || "the map's centre")}</h3><small>Nearest first</small></div>${stationList(close2, true)}</section>` : ""}
        ${group("fmi", "Finland")}${group("smhi", "Sweden")}${progressNote()}</div>`;
      body.querySelectorAll(".climate-list li[data-k]").forEach((li) => li.addEventListener("click", () => {
        tab = "station"; syncTabs(); loadReport(li.dataset.k); box.scrollTo({ top: 0 });
      }));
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

    function button(onClick) {
      const b = document.createElement("button");
      b.type = "button";
      b.className = "snow-open-button climate-open-button";
      b.innerHTML = `<span aria-hidden="true" class="climate-mark"></span><span><strong>Climate history</strong><small>Temperature, rain, frost, heat and wind since the records began</small></span><span aria-hidden="true">›</span>`;
      b.addEventListener("click", () => { onClick?.(); open(); });
      return b;
    }

    // A tap on a station opens its small card on the map (stationcard.js) when the app
    // gives one, else this view.
    const renderer = mapRenderer((k, ll, name) => (tap ? tap(k, ll, name) : open(k)), api);
    if (globalThis.FerryOverlays) globalThis.FerryOverlays.renderers.climate = renderer;
    return { open, close, isOpen: () => !box.hidden, button, renderer };
  }

  return { create, warmColour, wetColour, warmRgb, wetRgb, doyLabel, mapRenderer, METRICS };
});
