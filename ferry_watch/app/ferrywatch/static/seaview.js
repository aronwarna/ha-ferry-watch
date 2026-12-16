/* Ferry Watch: waves and wind, large (ben, Dec 2026: "when clicking on the waves it opens
   it in a big window, with the option to overlay the wind speed from the closest relevant
   station").

   A tap on a station card's Waves, Sea or Wind box opens this view: the past day, week or
   30 days hour by hour from FMI's open data (FMI keeps the observations for years, so
   nothing has to be stored here). A buoy's waves get the wind of the nearest wind station
   drawn over them (another of the three nearest can be picked), a wind station's wind the
   nearest buoy's waves. Under the graph the wind's direction hour by hour, then the sea
   temperature. A finger or the mouse on the graph reads every value at that hour (the
   same as every graph, chartzoom.js), and ⤢ turns it sideways full screen.

   What it works out from the hours: the highest waves and the wind then, the strongest
   gust, and how many hours the waves here follow the wind (when they clearly do). */
(function () {
  "use strict";

  const esc = (s) => String(s ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
  const store = {
    get(k) { try { return localStorage.getItem(k); } catch { return null; } },
    set(k, v) { try { localStorage.setItem(k, v); } catch { /* private mode */ } },
  };
  const DIRS = ["N", "NE", "E", "SE", "S", "SW", "W", "NW"];
  const compass = (d) => DIRS[Math.round(d / 45) % 8];
  const f1 = (v) => v.toFixed(1);
  const num = (v, d = 1) => (v == null ? "–" : v.toFixed(d).replace("-", "−"));
  const SPANS = { 24: "24 h", 168: "7 days", 720: "30 days" };
  const day = (t, o) => new Date(t * 1000).toLocaleDateString("en-GB", o);
  const clock = (t) => new Date(t * 1000).toLocaleTimeString("en-GB", { hour: "2-digit", minute: "2-digit" });

  // Round values for a scale from 0 to b: about `want` of them, on a 1-2-5 step.
  function ticks(a, b, want = 4) {
    const raw = (b - a) / want, mag = 10 ** Math.floor(Math.log10(raw || 1));
    const step = [1, 2, 2.5, 5, 10].map((m) => m * mag).find((s) => s >= raw) || 10 * mag;
    const out = [];
    for (let v = Math.ceil(a / step - 1e-9) * step; v <= b + 1e-9; v += step) out.push(Math.round(v * 1e6) / 1e6);
    return out;
  }

  const some = (arr) => (arr || []).some((v) => v != null);

  /* How many hours the waves follow the wind: the lag (0-12 h) at which the wind and the
     wave height go together best, with how well (Pearson's r). Only from 36 hours with
     both, and only told when r >= 0.6. */
  function lag(ws, wave) {
    let best = null;
    for (let L = 0; L <= 12; L++) {
      const xs = [], ys = [];
      for (let k = L; k < wave.length; k++) if (wave[k] != null && ws[k - L] != null) { xs.push(ws[k - L]); ys.push(wave[k]); }
      if (xs.length < 36) continue;
      const mx = xs.reduce((s, v) => s + v, 0) / xs.length, my = ys.reduce((s, v) => s + v, 0) / ys.length;
      let sxy = 0, sxx = 0, syy = 0;
      for (let i = 0; i < xs.length; i++) { sxy += (xs[i] - mx) * (ys[i] - my); sxx += (xs[i] - mx) ** 2; syy += (ys[i] - my) ** 2; }
      const r = sxx && syy ? sxy / Math.sqrt(sxx * syy) : 0;
      if (!best || r > best.r + 0.005) best = { h: L, r };
    }
    return best && best.r >= 0.6 ? best : null;
  }

  /* The graph: waves (left scale, m) with the wind and gusts over them (right scale, m/s),
     the wind's direction as small arrows in a strip under them, and the sea temperature
     in a panel of its own below. show: {wave, wind, sea}: which are drawn. */
  function chart(d, W, show) {
    const n = d.n, t0 = d.t0, step = 3600;
    const hasWave = show.wave && some(d.wave), hasWind = show.wind && some(d.ws), hasSea = show.sea && some(d.sea);
    const PAD_L = 34, PAD_R = hasWave && hasWind ? 36 : 14;
    const TOP = 30, MAIN = W < 520 ? 170 : 220, DIR = hasWind ? 22 : 0, GAP = 10, SEA = hasSea ? 70 : 0, AX = 18;
    const H = TOP + MAIN + (DIR ? DIR + 4 : 0) + (SEA ? GAP + SEA : 0) + AX;
    const x = (k) => PAD_L + (k / Math.max(1, n - 1)) * (W - PAD_L - PAD_R);
    const base = TOP + MAIN;
    let grid = "", out = "";
    const path = (arr, y) => {
      let s = "";
      arr.forEach((v, k) => { if (v != null) s += `${s && arr[k - 1] != null ? "L" : "M"}${f1(x(k))},${f1(y(v))}`; });
      return s;
    };
    // the left scale: the waves, or the wind when there are no waves
    const left = hasWave ? "wave" : hasWind ? "wind" : null;
    const top = (vals, min) => Math.max(min, ...vals.filter((v) => v != null));
    const waveTop = hasWave ? top(d.wave, 1) * 1.08 : 1;
    const windTop = hasWind ? top([...d.ws, ...(d.wg || [])], 8) * 1.05 : 10;
    const tkL = left === "wave" ? ticks(0, waveTop) : left === "wind" ? ticks(0, windTop) : [];
    const lTop = tkL.length ? Math.max(left === "wave" ? waveTop : windTop, tkL[tkL.length - 1]) : 1;
    const yL = (v) => base - (v / lTop) * (MAIN - 4);
    tkL.forEach((v, i) => {
      grid += `<line x1="${PAD_L}" x2="${W - PAD_R}" y1="${f1(yL(v))}" y2="${f1(yL(v))}" class="g-grid"/>`
        + `<text x="${PAD_L - 5}" y="${f1(yL(v) + 3.5)}" class="g-ax sv-ax-${left}">${v}${i === tkL.length - 1 ? (left === "wave" ? " m" : "") : ""}</text>`;
    });
    // the wind's own scale at the right when it shares the graph with the waves
    let yW = yL;
    if (hasWind && hasWave) {
      const tkR = ticks(0, windTop);
      const rTop = Math.max(windTop, tkR[tkR.length - 1]);
      yW = (v) => base - (v / rTop) * (MAIN - 4);
      tkR.forEach((v, i) => { out += `<text x="${W - PAD_R + 5}" y="${f1(yW(v) + 3.5)}" class="g-ax sv-ax-wind sv-start">${v}${i === tkR.length - 1 ? " m/s" : ""}</text>`; });
    } else if (left === "wind") {
      grid += `<text x="${PAD_L - 5}" y="${TOP - 4}" class="g-ax sv-ax-wind">m/s</text>`;
    }
    out += `<line x1="${PAD_L}" x2="${W - PAD_R}" y1="${base + 0.5}" y2="${base + 0.5}" class="g-base"/>`;
    // midnights: a faint line, and the day under the graph (every day for a week, fewer for 30 days)
    const every = n <= 48 ? 0 : n <= 200 ? 1 : W < 520 ? 7 : 4;
    let dayN = 0;
    for (let k = 0; k < n; k++) {
      const t = t0 + k * step, dt = new Date(t * 1000);
      if (dt.getHours() !== 0 || k === 0) continue;
      grid += `<line x1="${f1(x(k))}" x2="${f1(x(k))}" y1="${TOP}" y2="${H - AX}" class="sv-midnight"/>`;
      if (every && dayN++ % every === 0 && x(n - 1) - x(k) > (n > 200 ? 66 : 54)) {
        out += `<text x="${f1(x(k))}" y="${H - 5}" class="g-day sv-start">${day(t, { weekday: "short", day: "numeric", month: n > 200 ? "short" : undefined })}</text>`;
      }
    }
    if (!every) { // a day: the hours on the clock every 6 hours
      for (let k = 1; k < n - 1; k++) {
        const t = t0 + k * step, h = new Date(t * 1000).getHours();
        if (h % 6 === 0) out += `<text x="${f1(x(k))}" y="${H - 5}" class="g-day">${String(h).padStart(2, "0")}</text>`;
      }
    }
    out += `<text x="${f1(x(n - 1))}" y="${H - 5}" class="g-day g-last sv-end">Now</text>`;
    // gusts as a shaded band over the wind, then the wind, then the waves on top
    if (hasWind) {
      const g = d.wg || [];
      let band = "", run = [];
      const flush = () => {
        if (run.length > 1) band += `M${run.map((k) => `${f1(x(k))},${f1(yW(g[k]))}`).join("L")}L${run.slice().reverse().map((k) => `${f1(x(k))},${f1(yW(d.ws[k] ?? 0))}`).join("L")}Z`;
        run = [];
      };
      g.forEach((v, k) => { if (v != null && d.ws[k] != null) run.push(k); else flush(); });
      flush();
      if (band) out += `<path d="${band}" class="sv-gust"/>`;
      out += `<path d="${path(d.ws, yW)}" class="sv-wind"/>`;
    }
    if (hasWave) {
      const p = path(d.wave, yL);
      // a soft fill under the waves, a piece for each run of hours with readings
      const idx = d.wave.map((v, k) => (v == null ? -1 : k)).filter((k) => k >= 0);
      let fill = "", run = [];
      const flush = () => {
        if (run.length > 1) fill += `M${f1(x(run[0]))},${base}L${run.map((k) => `${f1(x(k))},${f1(yL(d.wave[k]))}`).join("L")}L${f1(x(run[run.length - 1]))},${base}Z`;
        run = [];
      };
      d.wave.forEach((v, k) => { if (v != null) run.push(k); else flush(); });
      flush();
      if (fill) out += `<path d="${fill}" class="sv-wave-fill"/>`;
      out += `<path d="${p}" class="sv-wave"/>`;
      // the highest waves, marked
      const k = idx.reduce((m, i) => (d.wave[i] > d.wave[m] ? i : m), idx[0]);
      if (k != null) {
        out += `<circle cx="${f1(x(k))}" cy="${f1(yL(d.wave[k]))}" r="3" class="sv-wave-d"/>`
          + `<text x="${f1(Math.min(W - PAD_R - 18, Math.max(PAD_L + 18, x(k))))}" y="${f1(yL(d.wave[k]) - 7)}" class="g-val sv-wave-t">${num(d.wave[k])} m</text>`;
      }
    }
    // the wind's direction: an arrow every few hours, pointing where the wind blows
    if (DIR) {
      const y = base + 4 + DIR / 2, gap = Math.max(1, Math.ceil(n / Math.max(8, (W - PAD_L - PAD_R) / 22)));
      out += `<text x="${PAD_L - 5}" y="${f1(y + 3)}" class="g-ax">from</text>`;
      for (let k = 0; k < n; k += gap) {
        const dir = d.wd?.[k], ws = d.ws?.[k];
        if (dir == null) continue;
        const a = (dir + 180) % 360, s = ws == null ? 5 : Math.min(8, 4 + ws / 3);
        out += `<g transform="translate(${f1(x(k))},${f1(y)}) rotate(${a})"><path d="M0,${-s}L${f1(s * 0.6)},${f1(s * 0.7)}L0,${f1(s * 0.35)}L${f1(-s * 0.6)},${f1(s * 0.7)}Z" class="sv-dir"/></g>`;
      }
    }
    // the sea temperature, in its own panel
    if (SEA) {
      const s0 = base + (DIR ? DIR + 4 : 0) + GAP, s1 = s0 + SEA;
      const vals = d.sea.filter((v) => v != null);
      let lo = Math.min(...vals), hi = Math.max(...vals);
      if (hi - lo < 2) { const m = (hi + lo) / 2; lo = m - 1; hi = m + 1; }
      const y = (v) => s1 - 4 - ((v - lo) / (hi - lo)) * (SEA - 12);
      ticks(lo, hi, 2).forEach((v) => {
        grid += `<line x1="${PAD_L}" x2="${W - PAD_R}" y1="${f1(y(v))}" y2="${f1(y(v))}" class="g-grid"/>`
          + `<text x="${PAD_L - 5}" y="${f1(y(v) + 3.5)}" class="g-ax sv-ax-sea">${num(v, Number.isInteger(v) ? 0 : 1)}°</text>`;
      });
      out += `<text x="${PAD_L + 2}" y="${f1(s0 + 8)}" class="g-ax sv-ax-sea sv-start">Sea temperature</text>`;
      out += `<path d="${path(d.sea, y)}" class="sv-sea"/>`;
    }
    // what a finger or the mouse reads out at each hour (chartzoom.js)
    const scrub = [];
    for (let k = 0; k < n; k++) {
      const t = t0 + k * step, bits = [];
      if (d.wave?.[k] != null) bits.push(`waves ${num(d.wave[k])} m`);
      if (d.ws?.[k] != null) bits.push(`wind ${num(d.ws[k])} m/s${d.wd?.[k] != null ? ` ${compass(d.wd[k])}` : ""}${d.wg?.[k] != null ? `, gusts ${num(d.wg[k])}` : ""}`);
      if (d.sea?.[k] != null) bits.push(`sea ${num(d.sea[k])}°`);
      if (bits.length) scrub.push([+f1(x(k)), `${day(t, { weekday: "short", day: "numeric", month: "short" })} ${clock(t)} · ${bits.join(" · ")}`]);
    }
    return `<svg class="sv-chart" viewBox="0 0 ${W} ${H}" width="${W}" height="${H}" role="img" aria-label="Waves and wind, hour by hour" data-scrub="${esc(JSON.stringify(scrub))}">${grid}${out}</svg>`;
  }

  // The figures over the graph.
  function summary(d) {
    const out = [];
    const idx = (arr) => (arr || []).map((v, k) => (v == null ? -1 : k)).filter((k) => k >= 0);
    const when = (k) => { const t = d.t0 + k * 3600; return `${day(t, { weekday: "short", day: "numeric", month: "short" })} ${clock(t)}`; };
    const w = idx(d.wave);
    if (w.length) {
      const k = w.reduce((m, i) => (d.wave[i] > d.wave[m] ? i : m), w[0]);
      const mean = w.reduce((s, i) => s + d.wave[i], 0) / w.length;
      const then = d.ws?.[k] != null ? `, wind ${num(d.ws[k])} m/s${d.wd?.[k] != null ? ` ${compass(d.wd[k])}` : ""}` : "";
      out.push(stat("k-wave", "Highest waves", `${num(d.wave[k])} m`, `${when(k)}${then}`));
      out.push(stat("k-wave", "Average", `${num(mean)} m`, `over ${w.length} hours`));
    }
    const g = idx(d.wg);
    if (g.length) {
      const k = g.reduce((m, i) => (d.wg[i] > d.wg[m] ? i : m), g[0]);
      out.push(stat("k-wind", "Strongest gust", `${num(d.wg[k])} m/s`, when(k)));
    } else {
      const s = idx(d.ws);
      if (s.length) { const k = s.reduce((m, i) => (d.ws[i] > d.ws[m] ? i : m), s[0]); out.push(stat("k-wind", "Strongest wind", `${num(d.ws[k])} m/s`, when(k))); }
    }
    const sea = idx(d.sea);
    if (sea.length > 1) {
      const a = d.sea[sea[0]], b = d.sea[sea[sea.length - 1]];
      out.push(stat("k-sea", "Sea", `${num(b)}°`, Math.abs(b - a) >= 0.3 ? `${b > a ? "+" : "−"}${num(Math.abs(b - a))}° since ${day(d.t0 + sea[0] * 3600, { day: "numeric", month: "short" })}` : "steady"));
    }
    return out.join("");
  }
  const stat = (key, label, big, sub) => `<div class="sc-stat"><span class="sc-label"><i class="sc-key ${key}"></i>${label}</span><span class="sc-big">${big}</span><span class="sc-sub">${esc(sub)}</span></div>`;

  function create({ api }) {
    let id = null, data = null, hours = Number(store.get("fw-sea-hours")) || 168, wind = null, token = 0;
    const show = { wave: true, wind: store.get("fw-sea-wind") !== "0", sea: true };
    const box = document.createElement("section");
    box.className = "snow-view sea-view";
    box.hidden = true;
    box.setAttribute("aria-label", "Waves and wind");
    box.innerHTML = `
      <div class="snow-head">
        <div class="snow-title">
          <h2><span aria-hidden="true">≈</span> <span class="sv-name">Waves and wind</span></h2>
          <div class="segmented sv-spans" role="group" aria-label="How far back">
            ${Object.entries(SPANS).map(([h, t]) => `<button type="button" data-h="${h}" aria-pressed="false">${t}</button>`).join("")}
          </div>
        </div>
        <button type="button" class="icon-button plain snow-close" aria-label="Close"><svg viewBox="0 0 24 24" aria-hidden="true"><path d="M6 6l12 12M18 6L6 18"/></svg></button>
      </div>
      <div class="snow-body"></div>`;
    document.body.append(box);
    const body = box.querySelector(".snow-body");
    box.querySelector(".snow-close").addEventListener("click", close);
    document.addEventListener("keydown", (e) => { if (e.key === "Escape" && !box.hidden && !document.querySelector(".cz-view")) close(); });
    box.querySelectorAll(".sv-spans button").forEach((b) => b.addEventListener("click", () => {
      hours = Number(b.dataset.h);
      store.set("fw-sea-hours", String(hours));
      load();
    }));
    let resizeT = 0;
    window.addEventListener("resize", () => { clearTimeout(resizeT); resizeT = setTimeout(() => { if (!box.hidden && data) render(); }, 150); });
    body.addEventListener("click", (ev) => {
      const t = ev.target.closest("[data-show]");
      if (t) {
        show[t.dataset.show] = !show[t.dataset.show];
        if (t.dataset.show === "wind") store.set("fw-sea-wind", show.wind ? "1" : "0");
        render();
        return;
      }
      const w = ev.target.closest("[data-wind]");
      if (w) { wind = Number(w.dataset.wind); show.wind = true; load(); }
    });

    async function load() {
      const mine = ++token;
      box.querySelectorAll(".sv-spans button").forEach((b) => b.setAttribute("aria-pressed", String(Number(b.dataset.h) === hours)));
      body.querySelector(".sv-card")?.classList.add("loading");
      if (!data) body.innerHTML = `<p class="snow-wait">Loading the ${SPANS[hours]} from FMI…</p>`;
      try {
        const got = await api(`api/stations/${id}/series?hours=${hours}${wind ? `&wind=${wind}` : ""}`);
        if (mine !== token) return;
        data = got;
      } catch (err) {
        console.error(err);
        if (mine !== token) return;
        body.innerHTML = '<p class="snow-wait">FMI could not be reached just now. Try again in a few minutes.</p>';
        return;
      }
      if (!box.hidden) render();
    }

    function render() {
      const d = data;
      box.querySelector(".sv-name").textContent = d.name;
      const W = Math.max(300, Math.min(912, body.clientWidth - 30));
      const hasWave = some(d.wave), hasWind = some(d.ws), hasSea = some(d.sea);
      const chips = [];
      const chip = (key, cls, label, on, extra = "") => `<button type="button" class="sv-chip" data-show="${key}" aria-pressed="${on}"><i class="sc-key ${cls}"></i>${label}${extra}</button>`;
      if (hasWave) chips.push(chip("wave", "k-wave", d.waves ? `Waves at ${esc(d.waves.name)}, ${num(d.waves.km, 0)} km` : "Waves", show.wave));
      if (hasWind) chips.push(chip("wind", "k-wind", d.wind ? `Wind at ${esc(d.wind.name)}, ${num(d.wind.km, 0)} km` : "Wind and gusts", show.wind));
      if (hasSea) chips.push(chip("sea", "k-sea", "Sea temperature", show.sea));
      // another wind station for a buoy's graph: the three nearest
      const others = (d.winds || []).filter((w) => w.id !== d.wind?.id);
      const pick = others.length && show.wind
        ? `<p class="sv-pick">Wind from ${others.map((w) => `<button type="button" class="snow-joined-k" data-wind="${w.id}">${esc(w.name)}</button> (${num(w.km, 0)} km)`).join(" or ")} instead.</p>` : "";
      // how many hours the waves here follow the wind
      const lg = hasWave && hasWind && d.n >= 48 ? lag(d.ws, d.wave) : null;
      const lagNote = lg ? `<p class="sv-note">Over these ${SPANS[d.n]} the waves here followed the wind${d.wind ? ` at ${esc(d.wind.name)}` : ""}${d.waves ? ` (waves at ${esc(d.waves.name)})` : ""} ${lg.h === 0 ? "within the hour" : `about ${lg.h} hour${lg.h === 1 ? "" : "s"} behind`} (correlation ${lg.r.toFixed(2)}): when the wind picks up, expect the waves to build ${lg.h ? `${lg.h} h later` : "right away"}.</p>` : "";
      const none = !hasWave && !hasWind && !hasSea;
      body.innerHTML = none
        ? `<p class="snow-wait">FMI has no readings from this station for the past ${SPANS[d.n]}${d.n < 720 ? "; try a longer span" : ""}. Wave buoys are taken out of the water before the sea freezes.</p>`
        : `<div class="snow-card sv-card">
            <div class="sc-stats sv-stats">${summary(d)}</div>
            <div class="sv-chips">${chips.join("")}</div>
            ${chart(d, W, show)}
            ${pick}
          </div>${lagNote}
          <p class="sv-credit">Hourly readings from the Finnish Meteorological Institute's open data (CC BY 4.0). Times are this device's.</p>`;
    }

    function open(fmisid, name = "") {
      if (id !== fmisid) { data = null; wind = null; }
      id = fmisid;
      box.hidden = false;
      document.body.classList.add("snow-open");
      if (name) box.querySelector(".sv-name").textContent = name;
      load();
    }

    function close() {
      box.hidden = true;
      if (!document.querySelector(".snow-view:not(.sea-view):not([hidden])")) document.body.classList.remove("snow-open");
    }

    return { open, close };
  }

  globalThis.FerrySeaView = { create, chart, lag };
})();
