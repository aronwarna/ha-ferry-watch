/* Ferry Watch: the forecast for one place, large ("Forecast here", Dec 2026).

   Opened from a long press's "What's here" (48 h forecast), from a tap on the map with a
   weather layer on, or from a weather station's card: the weather model's next 48 hours at
   that place, hour by hour, from FMI's own point forecast (its 2.5 km grid; the colour
   layers use points 33 km apart, too coarse for an island's wind or a bay's frost), with
   the nearest weather station's last 24 hours before "Now", so the measured past runs
   straight into the forecast and shows how the model is doing.

   Panels: temperature, wind with gusts and direction, rain or snow, cloud at three heights
   and, on or by the sea, the waves. The night is shaded. A finger or the mouse on the
   graph reads every value at that hour (chartzoom.js), and ⤢ turns it sideways full screen. */
(function () {
  "use strict";

  const esc = (s) => String(s ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
  const DIRS = ["N", "NE", "E", "SE", "S", "SW", "W", "NW"];
  const compass = (d) => DIRS[Math.round(d / 45) % 8];
  const f1 = (v) => v.toFixed(1);
  const num = (v, d = 1) => (v == null ? "–" : (Math.abs(v) < 0.5 * 10 ** -d ? 0 : v).toFixed(d).replace("-", "−"));
  const day = (t, o) => new Date(t * 1000).toLocaleDateString("en-GB", o);
  const clock = (t) => new Date(t * 1000).toLocaleTimeString("en-GB", { hour: "2-digit", minute: "2-digit" });
  const when = (t) => `${day(t, { weekday: "short" })} ${clock(t)}`;
  const HOUR = 3600;
  const RAD = Math.PI / 180;

  // Round values for a scale from a to b: about `want` of them, on a 1-2-5 step.
  function ticks(a, b, want = 4) {
    const raw = (b - a) / want, mag = 10 ** Math.floor(Math.log10(raw || 1));
    const step = [1, 2, 2.5, 5, 10].map((m) => m * mag).find((s) => s >= raw) || 10 * mag;
    const out = [];
    for (let v = Math.ceil(a / step - 1e-9) * step; v <= b + 1e-9; v += step) out.push(Math.round(v * 1e6) / 1e6);
    return out;
  }

  // The sun's height above the horizon in degrees (the usual low-precision formulas: a
  // minute or two out, plenty to shade the night).
  function sunAlt(t, lat, lon) {
    const d = t / 86400 - 10957.5; // days since 2000-01-01 12:00 UTC
    const g = (357.529 + 0.98560028 * d) * RAD;
    const q = 280.459 + 0.98564736 * d;
    const L = (q + 1.915 * Math.sin(g) + 0.02 * Math.sin(2 * g)) * RAD;
    const e = (23.439 - 0.00000036 * d) * RAD;
    const ra = Math.atan2(Math.cos(e) * Math.sin(L), Math.cos(L));
    const dec = Math.asin(Math.sin(e) * Math.sin(L));
    const gmst = ((18.697374558 + 24.06570982441908 * d) % 24 + 24) % 24;
    const ha = (gmst * 15 + lon) * RAD - ra;
    return Math.asin(Math.sin(lat * RAD) * Math.sin(dec) + Math.cos(lat * RAD) * Math.cos(dec) * Math.cos(ha)) / RAD;
  }

  const some = (arr) => (arr || []).some((v) => v != null);

  /* The hours on one line: the station's past (obs) then the forecast, as arrays over the
     whole span. d is the answer of api/forecast-here. */
  function hours(d) {
    const t1 = d.times[d.times.length - 1];
    const obs = d.obs && (some(d.obs.t) || some(d.obs.ws)) ? d.obs : null;
    const t0 = obs ? Math.min(obs.t0, d.times[0]) : d.times[0];
    const n = Math.round((t1 - t0) / HOUR) + 1;
    const blank = () => new Array(n).fill(null);
    const h = { t0, n, obs, now: d.times[0], t: blank(), ms: blank(), gust: blank(), dir: blank(), rain: blank(),
      cloud: blank(), low: blank(), mid: blank(), high: blank(), wave: blank(), period: blank(), sst: blank(),
      ot: blank(), ows: blank(), owg: blank(), owd: blank() };
    d.times.forEach((t, i) => {
      const k = Math.round((t - t0) / HOUR);
      for (const f of ["t", "ms", "gust", "dir", "rain", "cloud", "low", "mid", "high"]) h[f][k] = d[f]?.[i] ?? null;
    });
    (d.sea?.times || []).forEach((t, i) => {
      const k = Math.round((t - t0) / HOUR);
      if (k < 0 || k >= n) return;
      h.wave[k] = d.sea.wave?.[i] ?? null;
      h.period[k] = d.sea.period?.[i] ?? null;
      h.sst[k] = d.sea.sst?.[i] ?? null;
    });
    if (obs) {
      for (let j = 0; j < obs.n; j++) {
        const k = Math.round((obs.t0 + j * HOUR - t0) / HOUR);
        if (k < 0 || k >= n) continue;
        h.ot[k] = obs.t?.[j] ?? null;
        h.ows[k] = obs.ws?.[j] ?? null;
        h.owg[k] = obs.wg?.[j] ?? null;
        h.owd[k] = obs.wd?.[j] ?? null;
      }
    }
    return h;
  }

  /* The graph, as an SVG string W wide. */
  function chart(d, W) {
    const h = hours(d), n = h.n;
    const hasRain = h.rain.some((v) => v != null && v >= 0.1);
    const hasCloud = some(h.cloud) || some(h.low);
    const hasWave = some(h.wave);
    const small = W < 520;
    const PAD_L = 34, PAD_R = 12, TOP = 30, GAP = 14, LBL = 12;
    const TH = small ? 92 : 116, WH = small ? 104 : 132, DIR = 18, RH = hasRain ? 44 : 0, CH = hasCloud ? 30 : 0;
    const SH = hasWave ? (small ? 50 : 60) : 0, AX = 18;
    const x = (k) => PAD_L + (k / Math.max(1, n - 1)) * (W - PAD_L - PAD_R);
    const xt = (t) => x((t - h.t0) / HOUR);
    // an hour's bar, w wide, kept inside the plot at its two ends
    const span = (k, w) => [Math.max(PAD_L, x(k) - w / 2), Math.min(W - PAD_R, x(k) + w / 2)];
    // the panels top to bottom
    let y = TOP;
    const panel = (height) => { if (!height) return null; const p = { top: y + LBL, bottom: y + LBL + height }; y = p.bottom + GAP; return p; };
    const pT = panel(TH), pW = panel(WH + DIR), pR = panel(RH), pC = panel(CH), pS = panel(SH);
    const H = y - GAP + AX;
    let back = "", grid = "", out = "";
    const label = (p, text, cls) => { out += `<text x="${PAD_L}" y="${f1(p.top - 3)}" class="g-ax fc-lbl ${cls} sv-start">${text}</text>`; };
    const path = (arr, yf) => {
      let s = "";
      arr.forEach((v, k) => { if (v != null) s += `${s && arr[k - 1] != null ? "L" : "M"}${f1(x(k))},${f1(yf(v))}`; });
      return s;
    };

    // night: shaded behind everything, an hour at a time joined into stretches
    const lat = d.lat, lon = d.lon;
    let from = null;
    for (let k = 0; k <= n; k++) {
      const dark = k < n && sunAlt(h.t0 + k * HOUR, lat, lon) < -0.833;
      if (dark && from == null) from = k;
      if (!dark && from != null) {
        const a = Math.max(PAD_L, x(from - 0.5)), b = Math.min(W - PAD_R, x(k - 0.5));
        if (b > a) back += `<rect x="${f1(a)}" y="${TOP}" width="${f1(b - a)}" height="${f1(H - AX - TOP)}" class="fc-night"/>`;
        from = null;
      }
    }
    // midnights and the days under the graph
    for (let k = 1; k < n; k++) {
      const t = h.t0 + k * HOUR;
      if (new Date(t * 1000).getHours() !== 0) continue;
      grid += `<line x1="${f1(x(k))}" x2="${f1(x(k))}" y1="${TOP}" y2="${f1(H - AX)}" class="sv-midnight"/>`;
      if (x(n - 1) - x(k) > 40) out += `<text x="${f1(x(k) + 3)}" y="${H - 5}" class="g-day sv-start">${day(t, { weekday: "short", day: "numeric" })}</text>`;
    }
    // the hours every 6 (every 12 on a phone) between the days
    for (let k = 1; k < n - 1; k++) {
      const hr = new Date((h.t0 + k * HOUR) * 1000).getHours();
      if (hr !== 0 && hr % (small ? 12 : 6) === 0) out += `<text x="${f1(x(k))}" y="${H - 5}" class="g-day fc-hour">${String(hr).padStart(2, "0")}</text>`;
    }
    // now
    const xNow = xt(Date.now() / 1000);
    out += `<line x1="${f1(xNow)}" x2="${f1(xNow)}" y1="${TOP - 16}" y2="${f1(H - AX)}" class="fc-now"/>`
      + `<text x="${f1(xNow + 4)}" y="${TOP - 8}" class="g-day fc-now-t sv-start">Now · forecast ›</text>`;
    if (h.obs && xNow - PAD_L > 70) out += `<text x="${f1(xNow - 4)}" y="${TOP - 8}" class="g-day fc-past-t sv-end">‹ measured</text>`;

    // temperature
    {
      const vals = [...h.t, ...h.ot].filter((v) => v != null);
      let lo = Math.min(...vals), hi = Math.max(...vals);
      if (hi - lo < 4) { const m = (hi + lo) / 2; lo = m - 2; hi = m + 2; }
      const tk = ticks(lo - 0.5, hi + 0.5, small ? 3 : 4);
      lo = Math.min(lo - 0.5, tk[0]); hi = Math.max(hi + 0.5, tk[tk.length - 1]);
      const yT = (v) => pT.bottom - ((v - lo) / (hi - lo)) * (TH - 6) - 3;
      tk.forEach((v) => {
        grid += `<line x1="${PAD_L}" x2="${W - PAD_R}" y1="${f1(yT(v))}" y2="${f1(yT(v))}" class="${v === 0 ? "fc-zero" : "g-grid"}"/>`
          + `<text x="${PAD_L - 5}" y="${f1(yT(v) + 3.5)}" class="g-ax fc-ax-t">${num(v, 0)}°</text>`;
      });
      label(pT, "Temperature", "fc-ax-t");
      if (some(h.ot)) out += `<path d="${path(h.ot, yT)}" class="fc-t-obs"/>`;
      out += `<path d="${path(h.t, yT)}" class="fc-t"/>`;
      // the warmest and coldest forecast hours, marked
      const idx = h.t.map((v, k) => (v == null ? -1 : k)).filter((k) => k >= 0);
      if (idx.length) {
        const kMax = idx.reduce((m, k) => (h.t[k] > h.t[m] ? k : m), idx[0]);
        const kMin = idx.reduce((m, k) => (h.t[k] < h.t[m] ? k : m), idx[0]);
        const mark = (k, above) => `<circle cx="${f1(x(k))}" cy="${f1(yT(h.t[k]))}" r="2.6" class="fc-t-d"/>`
          + `<text x="${f1(Math.min(W - PAD_R - 14, Math.max(PAD_L + 14, x(k))))}" y="${f1(yT(h.t[k]) + (above ? -6 : 13))}" class="g-val fc-t-v">${num(h.t[k], 0)}°</text>`;
        if (h.t[kMax] - h.t[kMin] >= 1) out += mark(kMax, true) + mark(kMin, false);
      }
    }

    // wind: gusts as a band over the wind, the measured wind dashed, the direction in a strip
    {
      const top = Math.max(8, ...[...h.gust, ...h.ms, ...h.owg, ...h.ows].filter((v) => v != null)) * 1.05;
      const tk = ticks(0, top, small ? 3 : 4);
      const wTop = Math.max(top, tk[tk.length - 1]);
      const base = pW.top + WH;
      const yW = (v) => base - (v / wTop) * (WH - 4);
      tk.forEach((v) => {
        grid += `<line x1="${PAD_L}" x2="${W - PAD_R}" y1="${f1(yW(v))}" y2="${f1(yW(v))}" class="g-grid"/>`
          + `<text x="${PAD_L - 5}" y="${f1(yW(v) + 3.5)}" class="g-ax sv-ax-wind">${v}</text>`;
      });
      label(pW, "Wind and gusts, m/s", "sv-ax-wind");
      out += `<line x1="${PAD_L}" x2="${W - PAD_R}" y1="${base + 0.5}" y2="${base + 0.5}" class="g-base"/>`;
      let band = "", run = [];
      const flush = () => {
        if (run.length > 1) band += `M${run.map((k) => `${f1(x(k))},${f1(yW(h.gust[k]))}`).join("L")}L${run.slice().reverse().map((k) => `${f1(x(k))},${f1(yW(h.ms[k]))}`).join("L")}Z`;
        run = [];
      };
      h.gust.forEach((v, k) => { if (v != null && h.ms[k] != null) run.push(k); else flush(); });
      flush();
      if (band) out += `<path d="${band}" class="sv-gust"/>`;
      if (some(h.owg)) h.owg.forEach((v, k) => { if (v != null) out += `<circle cx="${f1(x(k))}" cy="${f1(yW(v))}" r="1.6" class="fc-gust-obs"/>`; });
      if (some(h.ows)) out += `<path d="${path(h.ows, yW)}" class="fc-wind-obs"/>`;
      out += `<path d="${path(h.ms, yW)}" class="sv-wind"/>`;
      // the strongest forecast gust
      const idx = h.gust.map((v, k) => (v == null ? -1 : k)).filter((k) => k >= 0);
      if (idx.length) {
        const k = idx.reduce((m, i) => (h.gust[i] > h.gust[m] ? i : m), idx[0]);
        out += `<text x="${f1(Math.min(W - PAD_R - 16, Math.max(PAD_L + 16, x(k))))}" y="${f1(yW(h.gust[k]) - 5)}" class="g-val fc-gust-v">${num(h.gust[k], 0)}</text>`;
      }
      const yd = base + 4 + DIR / 2, gap = Math.max(1, Math.ceil(n / Math.max(8, (W - PAD_L - PAD_R) / 22)));
      for (let k = 0; k < n; k += gap) {
        const past = h.dir[k] == null;
        const dir = past ? h.owd[k] : h.dir[k], ws = past ? h.ows[k] : h.ms[k];
        if (dir == null) continue;
        const a = (dir + 180) % 360, s = ws == null ? 5 : Math.min(8, 4 + ws / 3);
        out += `<g transform="translate(${f1(x(k))},${f1(yd)}) rotate(${Math.round(a)})"><path d="M0,${f1(-s)}L${f1(s * 0.6)},${f1(s * 0.7)}L0,${f1(s * 0.35)}L${f1(-s * 0.6)},${f1(s * 0.7)}Z" class="sv-dir${past ? " fc-past" : ""}"/></g>`;
      }
    }

    // rain (snow where it's freezing): a bar an hour
    if (pR) {
      const top = Math.max(2, ...h.rain.filter((v) => v != null)) * 1.05;
      const yR = (v) => pR.bottom - (v / top) * (RH - 2);
      const bw = Math.max(1, (W - PAD_L - PAD_R) / Math.max(1, n - 1) - 1);
      grid += `<text x="${PAD_L - 5}" y="${f1(yR(Math.floor(top)) + 3.5)}" class="g-ax fc-ax-r">${Math.floor(top)}</text>`;
      label(pR, "Rain or snow, mm an hour", "fc-ax-r");
      h.rain.forEach((v, k) => {
        if (v == null || v < 0.05) return;
        const snow = h.t[k] != null && h.t[k] <= 0.5;
        const [a, b] = span(k, bw);
        out += `<rect x="${f1(a)}" y="${f1(yR(v))}" width="${f1(b - a)}" height="${f1(pR.bottom - yR(v))}" class="${snow ? "fc-snow" : "fc-rain"}"/>`;
      });
      out += `<line x1="${PAD_L}" x2="${W - PAD_R}" y1="${pR.bottom + 0.5}" y2="${pR.bottom + 0.5}" class="g-base"/>`;
    }

    // cloud: high, middle and low, darker the more of the sky they cover
    if (pC) {
      label(pC, "Cloud: high, middle, low", "fc-ax-c");
      const rows = [["high", 0], ["mid", 1], ["low", 2]], rh = CH / 3;
      const bw = (W - PAD_L - PAD_R) / Math.max(1, n - 1);
      for (const [f, r] of rows) {
        const arr = some(h[f]) ? h[f] : f === "low" ? h.cloud : null;
        if (!arr) continue;
        arr.forEach((v, k) => {
          if (v == null || v < 5) return;
          const [a, b] = span(k, bw + 0.4);
          out += `<rect x="${f1(a)}" y="${f1(pC.top + r * rh)}" width="${f1(b - a)}" height="${f1(rh - 1)}" class="fc-cloud" opacity="${(0.12 + 0.88 * Math.min(1, v / 100)).toFixed(2)}"/>`;
        });
      }
      grid += `<text x="${PAD_L - 5}" y="${f1(pC.top + 8)}" class="g-ax fc-ax-c">hi</text><text x="${PAD_L - 5}" y="${f1(pC.top + CH - 2)}" class="g-ax fc-ax-c">low</text>`;
    }

    // waves
    if (pS) {
      const top = Math.max(0.5, ...h.wave.filter((v) => v != null)) * 1.1;
      const tk = ticks(0, top, 2);
      const sTop = Math.max(top, tk[tk.length - 1]);
      const yS = (v) => pS.bottom - (v / sTop) * (SH - 4);
      tk.forEach((v) => {
        grid += `<line x1="${PAD_L}" x2="${W - PAD_R}" y1="${f1(yS(v))}" y2="${f1(yS(v))}" class="g-grid"/>`
          + `<text x="${PAD_L - 5}" y="${f1(yS(v) + 3.5)}" class="g-ax sv-ax-wave">${v}</text>`;
      });
      label(pS, "Waves, m", "sv-ax-wave");
      let fill = "", run = [];
      const flush = () => {
        if (run.length > 1) fill += `M${f1(x(run[0]))},${pS.bottom}L${run.map((k) => `${f1(x(k))},${f1(yS(h.wave[k]))}`).join("L")}L${f1(x(run[run.length - 1]))},${pS.bottom}Z`;
        run = [];
      };
      h.wave.forEach((v, k) => { if (v != null) run.push(k); else flush(); });
      flush();
      if (fill) out += `<path d="${fill}" class="sv-wave-fill"/>`;
      out += `<path d="${path(h.wave, yS)}" class="sv-wave"/>`;
    }

    // what a finger or the mouse reads at each hour (chartzoom.js)
    const scrub = [];
    for (let k = 0; k < n; k++) {
      const t = h.t0 + k * HOUR, bits = [];
      const head = `${day(t, { weekday: "short", day: "numeric", month: "short" })} ${clock(t)}`;
      if (h.t[k] != null || h.ms[k] != null) {
        if (h.t[k] != null) bits.push(`${num(h.t[k])}°`);
        if (h.ms[k] != null) bits.push(`wind ${num(h.ms[k])} m/s${h.dir[k] != null ? ` ${compass(h.dir[k])}` : ""}${h.gust[k] != null ? `, gusts ${num(h.gust[k])}` : ""}`);
        if (h.rain[k] != null && h.rain[k] >= 0.05) bits.push(`${h.t[k] != null && h.t[k] <= 0.5 ? "snow" : "rain"} ${num(h.rain[k])} mm`);
        if (h.cloud[k] != null) bits.push(`cloud ${Math.round(h.cloud[k])}%`);
        if (h.wave[k] != null) bits.push(`waves ${num(h.wave[k])} m`);
      } else if (h.ot[k] != null || h.ows[k] != null) {
        bits.push(`measured at ${h.obs.name}:`);
        if (h.ot[k] != null) bits.push(`${num(h.ot[k])}°`);
        if (h.ows[k] != null) bits.push(`wind ${num(h.ows[k])} m/s${h.owd[k] != null ? ` ${compass(h.owd[k])}` : ""}${h.owg[k] != null ? `, gusts ${num(h.owg[k])}` : ""}`);
      }
      if (bits.length) scrub.push([+f1(x(k)), `${head} · ${bits.join(" · ").replace(": · ", ": ")}`]);
    }
    return `<svg class="fc-chart" viewBox="0 0 ${W} ${H}" width="${W}" height="${H}" role="img" aria-label="The forecast here, hour by hour" data-scrub="${esc(JSON.stringify(scrub))}">${back}${grid}${out}</svg>`;
  }

  // The figures over the graph.
  function summary(d) {
    const out = [];
    const stat = (key, label, big, sub) => `<div class="sc-stat"><span class="sc-label"><i class="sc-key ${key}"></i>${label}</span><span class="sc-big">${big}</span><span class="sc-sub">${esc(sub)}</span></div>`;
    const T = d.times, nowK = 0;
    if (d.t?.[nowK] != null || d.ms?.[nowK] != null) {
      const wind = d.ms?.[nowK] != null ? `wind ${num(d.ms[nowK])} m/s${d.dir?.[nowK] != null ? ` ${compass(d.dir[nowK])}` : ""}${d.gust?.[nowK] != null ? `, gusts ${num(d.gust[nowK])}` : ""}` : "";
      out.push(stat("k-temp", "This hour", d.t?.[nowK] != null ? `${num(d.t[nowK])}°` : "–", wind));
    }
    const day1 = T.map((t, i) => (t - T[0] < 24 * HOUR && d.t?.[i] != null ? i : -1)).filter((i) => i >= 0);
    if (day1.length > 1) {
      const lo = day1.reduce((m, i) => (d.t[i] < d.t[m] ? i : m), day1[0]);
      const hi = day1.reduce((m, i) => (d.t[i] > d.t[m] ? i : m), day1[0]);
      out.push(stat("k-temp", "Next 24 hours", `${num(d.t[lo], 0)}° to ${num(d.t[hi], 0)}°`, `coldest ${when(T[lo])}`));
    }
    const g = T.map((_, i) => (d.gust?.[i] != null ? i : -1)).filter((i) => i >= 0);
    if (g.length) {
      const k = g.reduce((m, i) => (d.gust[i] > d.gust[m] ? i : m), g[0]);
      out.push(stat("k-wind", "Strongest gust", `${num(d.gust[k])} m/s`, `${when(T[k])}${d.dir?.[k] != null ? `, from ${compass(d.dir[k])}` : ""}`));
    }
    const wet = T.map((_, i) => (d.rain?.[i] != null && d.rain[i] >= 0.1 ? i : -1)).filter((i) => i >= 0);
    if (wet.length) {
      const total = wet.reduce((s, i) => s + d.rain[i], 0);
      const snow = wet.filter((i) => d.t?.[i] != null && d.t[i] <= 0.5).length > wet.length / 2;
      out.push(stat("k-rain", snow ? "Snow (as water)" : "Rain", `${num(total)} mm`, `${wet.length} h with some, from ${when(T[wet[0]])}`));
    } else if (some(d.rain)) {
      out.push(stat("k-rain", "Rain", "Dry", "the next 48 hours"));
    }
    const s = d.sea;
    if (s && some(s.wave)) {
      const idx = s.wave.map((v, i) => (v == null ? -1 : i)).filter((i) => i >= 0);
      const k = idx.reduce((m, i) => (s.wave[i] > s.wave[m] ? i : m), idx[0]);
      out.push(stat("k-wave", "Highest waves", `${num(s.wave[k])} m`, `${when(s.times[k])}${s.sst?.[0] != null ? ` · sea ${num(s.sst[0])}°` : ""}`));
    }
    return out.join("");
  }

  function create({ api }) {
    let place = null, data = null, token = 0;
    const box = document.createElement("section");
    box.className = "snow-view sea-view fc-view";
    box.hidden = true;
    box.setAttribute("aria-label", "Forecast here");
    box.innerHTML = `
      <div class="snow-head">
        <div class="snow-title">
          <h2><span aria-hidden="true">☁</span> <span class="fc-name">Forecast here</span></h2>
          <span class="fc-where small muted"></span>
        </div>
        <button type="button" class="icon-button plain snow-close" aria-label="Close"><svg viewBox="0 0 24 24" aria-hidden="true"><path d="M6 6l12 12M18 6L6 18"/></svg></button>
      </div>
      <div class="snow-body"></div>`;
    document.body.append(box);
    const body = box.querySelector(".snow-body");
    box.querySelector(".snow-close").addEventListener("click", close);
    document.addEventListener("keydown", (e) => { if (e.key === "Escape" && !box.hidden && !document.querySelector(".cz-view")) close(); });
    let resizeT = 0;
    window.addEventListener("resize", () => { clearTimeout(resizeT); resizeT = setTimeout(() => { if (!box.hidden && data) render(); }, 150); });

    async function load() {
      const mine = ++token;
      body.innerHTML = '<p class="snow-wait">Asking FMI for the forecast here…</p>';
      try {
        const got = await api(`api/forecast-here?lat=${place.lat.toFixed(4)}&lon=${place.lon.toFixed(4)}`);
        if (mine !== token) return;
        data = got;
      } catch (err) {
        console.error(err);
        if (mine !== token) return;
        body.innerHTML = '<p class="snow-wait">The forecast could not be fetched just now. Try again in a few minutes.</p>';
        return;
      }
      if (!box.hidden) render();
    }

    function render() {
      const d = data;
      const W = Math.max(300, Math.min(912, body.clientWidth - 30));
      const src = d.source === "fmi" ? "FMI's HARMONIE forecast for this spot" : "Open-Meteo's forecast (FMI didn't answer)";
      const obs = d.obs && (some(d.obs.t) || some(d.obs.ws))
        ? `Before now: what ${esc(d.obs.name)} measured, ${num(d.obs.km, 0)} km away (thin and dashed).` : "No weather station within 40 km for the hours before now.";
      body.innerHTML = `<div class="snow-card sv-card fc-card">
          <div class="sc-stats sv-stats">${summary(d)}</div>
          ${chart(d, W)}
          <p class="sv-pick">${obs} Shaded: night.</p>
        </div>
        <p class="sv-credit">${src} (CC BY 4.0)${d.sea ? ", waves from Open-Meteo's marine forecast" : ""}; readings from FMI's open data. Times are this device's.</p>`;
    }

    // lat, lon: the place; name: what to call it (a station's or harbour's name), if anything.
    function open(lat, lon, name = "") {
      place = { lat, lon };
      data = null;
      box.querySelector(".fc-name").textContent = name ? `Forecast: ${name}` : "Forecast here";
      box.querySelector(".fc-where").textContent = `${Math.abs(lat).toFixed(3)}° ${lat >= 0 ? "N" : "S"}, ${Math.abs(lon).toFixed(3)}° ${lon >= 0 ? "E" : "W"}`;
      box.hidden = false;
      document.body.classList.add("snow-open");
      load();
    }

    function close() {
      box.hidden = true;
      token++;
      if (!document.querySelector(".snow-view:not(.fc-view):not([hidden])")) document.body.classList.remove("snow-open");
    }

    return { open, close, get isOpen() { return !box.hidden; } };
  }

  globalThis.FerryForecastView = { create, chart, hours, sunAlt };
})();
