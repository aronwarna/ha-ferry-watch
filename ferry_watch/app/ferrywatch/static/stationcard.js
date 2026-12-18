/* Ferry Watch: the small card a tap on a snow or climate station opens on the map.

   A week at a glance before the big views: snow depth against the usual, the day's low to
   high temperature, the rain (and melted snow), and what an FMI weather station at the same
   spot measures now. Each row opens its own view (snow -> Snow history, temperature and
   rain -> Climate history). The week ends on the day the time bar shows. */
(function () {
  "use strict";

  const W = 268, H = 100; // the week's graph, in CSS px
  // left: the scale's values; right: the last day's high and low; bottom: day names
  const PAD_L = 30, PAD_R = 26, BASE = H - 13, TOP = 8;
  const esc = (s) => String(s ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
  const SRC = { fmi: "FMI", smhi: "SMHI", met: "MET Norway" };
  const DIRS = ["N", "NE", "E", "SE", "S", "SW", "W", "NW"];
  const num = (v, d = 0) => (v == null ? "–" : (Math.round(v * 10 ** d) / 10 ** d).toFixed(d).replace("-", "−"));
  const f1 = (v) => v.toFixed(1);
  const utc = (iso) => new Date(`${iso}T12:00:00Z`);

  // The latest day with a value: [index, value], or null.
  function latest(vals) {
    for (let i = (vals?.length || 0) - 1; i >= 0; i--) if (vals[i] != null) return [i, vals[i]];
    return null;
  }

  // Round values for a scale from a to b: about three, on a 1-2-5 step.
  function ticks(a, b, want = 3) {
    const raw = (b - a) / want, mag = 10 ** Math.floor(Math.log10(raw || 1));
    const step = [1, 2, 5, 10].map((m) => m * mag).find((s) => s >= raw) || 10 * mag;
    const out = [];
    for (let v = Math.ceil(a / step) * step; v <= b + 1e-9; v += step) out.push(Math.round(v * 1e6) / 1e6);
    return out;
  }

  /* One graph for the week, with its scale written on it (ben, Dec 2026: "no markings on
     the graph"): the day's low to high temperature as a shaded band (warm above 0 °C, cold
     below, 0 °C dotted), its scale in degrees at the left with faint lines across, the last
     low and high at the right; rain (and snowfall as water) as bars with their mm on top;
     snow depth as a line, its cm at the first and last day and at its deepest (and as the
     scale at the left when the station measures nothing else). */
  let clipN = 0;
  function graph(days, snow, t, today) {
    const n = days.length, cw = (W - PAD_L - PAD_R) / n, xc = (i) => PAD_L + i * cw + cw / 2;
    const room = BASE - TOP;
    let grid = "", out = `<line x1="${PAD_L}" x2="${W - PAD_R}" y1="${BASE + 0.5}" y2="${BASE + 0.5}" class="g-base"/>`;
    const cm = snow?.cm || [], rain = t?.r || [];
    const hi = t?.tx || [], lo = t?.tn || [];
    // FMI's hourly temperatures where the card has them (ben, Dec 2026: the week as a line,
    // so today runs up to now); else the daily low-to-high band
    const hours = t?.h?.length ? t.h : null;
    const all = (hours ? hours : [...hi, ...lo]).filter((v) => v != null);
    const snowVals = cm.filter((v) => v != null);
    const axis = (v, y, text, zero = false) => {
      grid += `<line x1="${PAD_L}" x2="${W - PAD_R}" y1="${f1(y)}" y2="${f1(y)}" class="g-grid${zero && v === 0 ? " g-grid0" : ""}"/>`
        + `<text x="${PAD_L - 4}" y="${f1(y + 3.2)}" class="g-ax">${text}</text>`;
    };
    // rain: bars from the bottom, their mm written over them (not under the snow's own label)
    const snowLast = latest(cm)?.[0] ?? -1;
    let rainText = ""; // drawn last, over the band and the snow line
    const rainTop = Math.max(8, ...rain.filter((v) => v != null));
    rain.forEach((r, i) => {
      if (r == null || r <= 0) return;
      const h = Math.max(1.5, (r / rainTop) * room * 0.42), w = Math.max(4, cw * 0.34);
      out += `<rect x="${f1(xc(i) - w / 2)}" y="${f1(BASE - h)}" width="${f1(w)}" height="${f1(h)}" rx="1.5" class="g-rain"/>`;
      if (r >= 0.5 && i !== snowLast) rainText += `<text x="${f1(xc(i))}" y="${f1(BASE - h - 2.5)}" class="g-val g-rain-t">${num(r, r < 10 ? 1 : 0)}</text>`;
    });
    if (all.length) {
      let a = Math.min(...all), b = Math.max(...all);
      if (b - a < 6) { const m = (a + b) / 2; a = m - 3; b = m + 3; }
      const y = (v) => TOP + ((b - v) / (b - a)) * (room - 4);
      const tk = ticks(a, b);
      tk.forEach((v) => axis(v, y(v), `${num(v)}°`, true));
      if (hours) {
        const z = Math.min(BASE, Math.max(TOP, y(0))), id = `scg${++clipN}`;
        let d = "";
        hours.forEach((v, k) => {
          if (v == null) return;
          d += `${d && hours[k - 1] != null ? "L" : "M"}${f1(PAD_L + (k / 24) * cw)},${f1(y(v))}`;
        });
        out += `<defs><clipPath id="${id}w"><rect x="0" y="0" width="${W}" height="${f1(z)}"/></clipPath>` +
          `<clipPath id="${id}c"><rect x="0" y="${f1(z)}" width="${W}" height="${f1(H - z)}"/></clipPath></defs>`;
        out += `<g clip-path="url(#${id}w)"><path d="${d}" class="g-edge g-hour g-warm-e"/></g>`
          + `<g clip-path="url(#${id}c)"><path d="${d}" class="g-edge g-hour g-cold-e"/></g>`;
        if (a < 0 && b > 0 && !tk.includes(0)) out += `<line x1="${PAD_L}" x2="${W - PAD_R}" y1="${f1(y(0))}" y2="${f1(y(0))}" class="g-zero"/>`;
        const lv = latest(hours);
        if (lv) {
          const [k, v] = lv, x = PAD_L + (k / 24) * cw, cls = v < 0 ? "g-cold" : "g-warm";
          out += `<circle cx="${f1(x)}" cy="${f1(y(v))}" r="2.4" class="g-hour-d ${cls}-t"/>`
            + `<text x="${W - PAD_R + 4}" y="${f1(y(v) + 3.5)}" class="g-lbl ${cls}-t">${num(v)}°</text>`;
        }
      } else {
      // the band, in pieces where a day has both its low and its high
      let band = "", edgeHi = "", edgeLo = "", run = [];
      const flush = () => {
        if (!run.length) return;
        const pts = run.length === 1 ? [[run[0][0] - cw * 0.3, ...run[0].slice(1)], [run[0][0] + cw * 0.3, ...run[0].slice(1)]] : run;
        band += `M${pts.map(([x, h]) => `${f1(x)},${f1(y(h))}`).join("L")}L${pts.slice().reverse().map(([x, , l]) => `${f1(x)},${f1(y(l))}`).join("L")}Z`;
        edgeHi += `M${pts.map(([x, h]) => `${f1(x)},${f1(y(h))}`).join("L")}`;
        edgeLo += `M${pts.map(([x, , l]) => `${f1(x)},${f1(y(l))}`).join("L")}`;
        run = [];
      };
      for (let i = 0; i < n; i++) {
        if (hi[i] != null && lo[i] != null) run.push([xc(i), hi[i], lo[i]]);
        else flush();
      }
      flush();
      const z = Math.min(BASE, Math.max(TOP, y(0))), id = `scg${++clipN}`;
      out += `<defs><clipPath id="${id}w"><rect x="0" y="0" width="${W}" height="${f1(z)}"/></clipPath>` +
        `<clipPath id="${id}c"><rect x="0" y="${f1(z)}" width="${W}" height="${f1(H - z)}"/></clipPath></defs>`;
      out += `<g clip-path="url(#${id}w)"><path d="${band}" class="g-band g-warm"/><path d="${edgeHi}" class="g-edge g-warm-e"/><path d="${edgeLo}" class="g-edge g-warm-e"/></g>`;
      out += `<g clip-path="url(#${id}c)"><path d="${band}" class="g-band g-cold"/><path d="${edgeHi}" class="g-edge g-cold-e"/><path d="${edgeLo}" class="g-edge g-cold-e"/></g>`;
      if (a < 0 && b > 0 && !tk.includes(0)) out += `<line x1="${PAD_L}" x2="${W - PAD_R}" y1="${f1(y(0))}" y2="${f1(y(0))}" class="g-zero"/>`;
      // the last measured high and low at the right edge
      const lh = latest(hi), ll = latest(lo);
      let yh = lh ? y(lh[1]) : null, yl = ll ? y(ll[1]) : null;
      if (yh != null && yl != null && yl - yh < 11) { const m = (yh + yl) / 2; yh = m - 5.5; yl = m + 5.5; }
      const cls = (v) => (v < 0 ? "g-cold-t" : "g-warm-t");
      if (lh) out += `<text x="${W - PAD_R + 4}" y="${f1(yh + 3.5)}" class="g-lbl ${cls(lh[1])}">${num(lh[1])}°</text>`;
      if (ll) out += `<text x="${W - PAD_R + 4}" y="${f1(yl + 3.5)}" class="g-lbl ${cls(ll[1])}">${num(ll[1])}°</text>`;
      }
    }
    if (snowVals.length) {
      const alone = !all.length; // nothing else measured: the snow has the scale at the left
      const snowTop = Math.max(10, ...snowVals);
      const share = alone ? 0.85 : 0.72;
      const ys = (v) => BASE - 1 - (v / snowTop) * room * share;
      if (alone) {
        const tk = ticks(0, snowTop / share, 4);
        tk.filter((v) => ys(v) >= TOP - 1).forEach((v, k, list) => axis(v, ys(v), `${num(v)}${k === list.length - 1 ? " cm" : ""}`));
      }
      let d = "", dots = "", labels = "";
      cm.forEach((v, i) => {
        if (v == null) return;
        d += `${d && cm[i - 1] != null ? "L" : "M"}${f1(xc(i))},${f1(ys(v))}`;
        dots += `<circle cx="${f1(xc(i))}" cy="${f1(ys(v))}" r="2.1" class="g-snow-d"/>`;
      });
      // its cm at the first and last day and at its deepest (each once, kept apart); with
      // the temperature and rain on the graph too, at the last day only (less to read)
      const idx = cm.map((v, i) => (v == null ? -1 : i)).filter((i) => i >= 0);
      const deepest = idx.reduce((m, i) => (cm[i] > cm[m] ? i : m), idx[0]);
      const marks = alone ? [...new Set([idx[0], deepest, idx[idx.length - 1]])].sort((p, q) => p - q) : [idx[idx.length - 1]];
      let lastX = -99;
      for (const i of marks) {
        const x = xc(i);
        if (x - lastX < 22 || (!alone && !cm[i])) continue; // (no snow under the band: nothing to say)
        lastX = x;
        const anchor = i === idx[idx.length - 1] && (marks.length > 1 || !alone) ? "end" : i === idx[0] && marks.length > 1 ? "start" : "middle";
        const dx = anchor === "end" ? 4 : anchor === "start" ? -4 : 0;
        labels += `<text x="${f1(x + dx)}" y="${f1(ys(cm[i]) - 5)}" class="g-val g-snow-t" text-anchor="${anchor}">${num(cm[i])}${alone ? "" : " cm"}</text>`;
      }
      out += `<path d="${d}" class="g-snow"/>${dots}${labels}`;
    } else if (!all.length && rain.some((v) => v != null)) {
      // rain alone: its scale at the left
      ticks(0, rainTop * 0.42 / 0.42).forEach((v, k, list) => axis(v, BASE - (v / rainTop) * room * 0.42, `${num(v)}${k === list.length - 1 ? " mm" : ""}`));
    }
    out += rainText;
    // day names under the graph; the last day (today) in bold
    days.forEach((iso, i) => {
      const last = i === n - 1;
      const label = last && today ? "Today" : utc(iso).toLocaleDateString("en-GB", { weekday: "short", timeZone: "UTC" }).slice(0, 2);
      out += `<text x="${f1(xc(i))}" y="${H - 2}" class="g-day${last ? " g-last" : ""}">${label}</text>`;
    });
    // What a finger or the mouse over the graph reads out (chartzoom.js): each hour of the
    // line where there are hours, else each day, with that day's snow and rain.
    const dayName = (i) => utc(days[i]).toLocaleDateString("en-GB", { weekday: "short", day: "numeric", month: "short", timeZone: "UTC" });
    const extras = (i) => [cm[i] != null ? `snow ${num(cm[i])} cm` : "", rain[i] != null ? `rain ${num(rain[i], rain[i] < 10 ? 1 : 0)} mm` : ""].filter(Boolean);
    const scrub = [];
    if (hours) {
      const h0 = t.h0;
      hours.forEach((v, k) => {
        if (v == null) return;
        const i = Math.min(n - 1, Math.floor(k / 24));
        const clock = h0 ? new Date((h0 + k * 3600) * 1000).toLocaleTimeString("en-GB", { hour: "2-digit", minute: "2-digit" }) : "";
        scrub.push([+(PAD_L + (k / 24) * cw).toFixed(1), [`${dayName(i)} ${clock}`, `${num(v, 1)}°`, ...extras(i)].join(" · ")]);
      });
    } else {
      for (let i = 0; i < n; i++) {
        const temp = hi[i] != null && lo[i] != null ? `${num(lo[i])}…${num(hi[i])}°` : t?.t?.[i] != null ? `${num(t.t[i], 1)}°` : "";
        const bits = [temp, ...extras(i)].filter(Boolean);
        if (bits.length) scrub.push([+xc(i).toFixed(1), [dayName(i), ...bits].join(" · ")]);
      }
    }
    const data = scrub.length ? ` data-scrub="${esc(JSON.stringify(scrub))}"` : "";
    return `<svg class="sc-graph" viewBox="0 0 ${W} ${H}" width="${W}" height="${H}" aria-hidden="true"${data}>${grid}${out}</svg>`;
  }

  // What a station measures right now (the card's "live" side): the wind, the waves, the sea.
  const liveKind = (n) => (n?.ws != null ? "wind" : n?.wave != null || n?.sea != null ? "sea" : null);

  /* One card for every station on the map (ben, Dec 2026: the same boxes, graphs and links
     everywhere): the boxes first, the wind, waves, temperature, snow and rain where there
     are any; under them the past 24 hours of the wind (or waves) and the week of temperature,
     snow and rain, a tab each. A box that has a big view of its own opens it (marked ›);
     the wind's, waves' and sea's boxes open them large, up to 30 days back, with the
     nearest station's wind over a buoy's waves (seaview.js). tab: "live" or "week". */
  function html(d, tab = "week") {
    const days = d.snow?.days || d.temp?.days || [];
    const last = days[days.length - 1];
    const today = Boolean(d.live); // the week up to today (else a past week from the time bar)
    const stats = [];
    const n = today ? d.now : null, live = liveKind(n);
    if (n?.ws != null) {
      stats.push(stat("sea", "k-wind", n.wd != null ? `Wind, ${DIRS[Math.round(n.wd / 45) % 8]}` : "Wind", `${num(n.ws, 1)} m/s`,
        n.wg != null ? `gusts ${num(n.wg, 1)}` : "", "waves and wind"));
    }
    if (n?.wave != null) stats.push(stat("sea", "k-wave", "Waves", `${num(n.wave, 1)} m`, "wave height", "waves and wind"));
    if (d.snow) {
      const got = latest(d.snow.cm);
      let big = "–", sub = "no reading", label = "Snow";
      if (got) {
        const [i, v] = got, u = d.snow.usual[i];
        big = v > 0 ? `${v} cm` : "No snow";
        sub = u == null ? "" : v === u ? "as usual" : `${v > u ? "+" : "−"}${Math.abs(v - u)} vs usual`;
        // an earlier day's reading (FMI's come the next day): the day goes in the label,
        // where there is room, so the comparison below still fits
        if (i < days.length - 1) label = `Snow, ${utc(days[i]).toLocaleDateString("en-GB", { weekday: "short", timeZone: "UTC" })}`;
      }
      stats.push(stat("snow", "k-snow", label, big, sub, "snow history"));
    }
    const t = d.temp;
    let from = "";
    if (t && (t.tx || t.tn || t.t)) {
      const i = Math.max(latest(t.tn || [])?.[0] ?? -1, latest(t.tx || [])?.[0] ?? -1, latest(t.t || [])?.[0] ?? -1);
      let big = "–", sub = "";
      if (i >= 0) {
        const a = t.tn?.[i], b = t.tx?.[i];
        big = a != null && b != null ? `${num(a)}…${num(b)}°` : `${num(t.t?.[i], 1)}°`;
        // the week's mean against the usual, over the days measured
        const pairs = (t.t || []).map((v, k) => [v, t.tu?.[k]]).filter(([v, u]) => v != null && u != null);
        const diff = pairs.length >= 3 ? pairs.reduce((s, [v, u]) => s + v - u, 0) / pairs.length : null;
        // (the week's mean, so "2° warmer" says how the whole week compared)
        if (diff != null) sub = Math.abs(diff) >= 0.5 ? `${num(Math.abs(diff))}° ${diff > 0 ? "warmer" : "colder"}` : "as usual";
      }
      if (t.km > 0) from = `Temperature and rain from ${esc(t.n)}, ${num(t.km)} km away.`;
      let label = "Low…high";
      if (t.h?.length && today) { // the hourly line: the temperature now and today's low so far
        const todays = t.h.slice((days.length - 1) * 24).filter((v) => v != null);
        const nowT = d.now?.t ?? latest(t.h)?.[1];
        if (nowT != null) {
          label = "Now";
          big = `${num(nowT, 1)}°`;
          if (todays.length) sub = `low ${num(Math.min(...todays))}° today`;
        }
      }
      stats.push(stat("temp", "k-temp", label, big, sub, "climate history", "The latest day's low and high; below, how the week's mean compared with the usual"));
      if (t.r) {
        const week = t.r.slice(1), got = week.filter((v) => v != null);
        const total = got.reduce((s, v) => s + v, 0);
        const big2 = got.length ? `${num(total, total < 10 ? 1 : 0)} mm` : "–";
        const sub2 = got.length < week.length ? `${got.length} of 7 days`
          : t.ru != null ? `usual ${num(t.ru, t.ru < 10 ? 1 : 0)}` : "7 days";
        stats.push(stat("rain", "k-rain", "Rain, 7 d", big2, sub2, "climate history"));
      }
    } else if (n?.t != null) {
      // No thermometer with a history near: the temperature now, still opening the climate view
      stats.push(stat("temp", "k-temp", "Air", `${num(n.t, 1)}°`, "now", "climate history"));
    }
    if (n?.sea != null && stats.length < 4) stats.push(stat("sea", "k-sea", "Sea", `${num(n.sea, 1)}°`, "water", "waves and wind"));
    const notes = [];
    if (n && n.name && n.name !== d.n && n.m > 0) notes.push(`Now from ${esc(n.name)}, ${num(n.m / 1000, 1)} km away.`);
    if (n?.sea_from && n.sea_from !== (n.name || d.n)) notes.push(`Sea from ${esc(n.sea_from)}.`);
    const first = days[0], span = first && last
      ? `${utc(first).toLocaleDateString("en-GB", { day: "numeric", month: "short", timeZone: "UTC" })} – ${utc(last).toLocaleDateString("en-GB", { day: "numeric", month: "short", year: today ? undefined : "numeric", timeZone: "UTC" })}`
      : "";
    const src = SRC[d.src] || d.src || "";
    const go = d.snow ? "snow" : "temp";
    if (from) notes.push(from);
    if (!d.temp && d.snow && !n) notes.push("This station measures snow only.");
    const when = n?.ts ? `updated ${new Date(n.ts * 1000).toLocaleTimeString("en-GB", { hour: "2-digit", minute: "2-digit" })}` : span;
    const week = days.length
      ? `<button type="button" class="sc-row sc-graphbtn" data-go="${go}" title="Open the ${go === "snow" ? "snow" : "climate"} history">${graph(days, d.snow, t, today)}</button>` : "";
    const both = live && week;
    const shown = !live ? "week" : !week ? "live" : tab;
    const tabs = both ? `<div class="sc-tabs" role="tablist">
        <button type="button" class="sc-tab" data-tab="live" aria-selected="${shown === "live"}">${live === "wind" ? "Wind" : n.wave != null ? "Waves" : "Sea"}, 24 h</button>
        <button type="button" class="sc-tab" data-tab="week" aria-selected="${shown === "week"}">Week</button></div>` : "";
    return `<div class="sc" data-tab="${shown}">
      <div class="sc-head"><strong>${esc(d.n)}</strong><small>${esc(src)}${when ? ` · ${when}` : ""}</small></div>
      <div class="sc-stats" style="--n:${stats.length === 4 ? 2 : Math.max(1, stats.length)}">${stats.join("")}</div>
      ${tabs}
      ${live ? `<div class="sc-pane sc-live"><span class="sc-loading sc-sub"><i></i>Loading the past 24 hours…</span></div>` : ""}
      ${week ? `<div class="sc-pane sc-week">${week}</div>` : ""}
      ${notes.length ? `<p class="sc-note">${notes.join(" ")}</p>` : ""}
    </div>`;
  }

  // A key figure over the graph; its swatch is the graph's colour for it.
  // opens: the big view it opens ("" for the wind's, waves' and sea's: their 24 hours).
  function stat(go, key, label, big, sub, opens, hint = "") {
    const title = opens ? `${hint ? `${hint}. ` : ""}Open the ${opens}` : "Show the past 24 hours";
    return `<button type="button" class="sc-row sc-stat" data-go="${go}" title="${title}">
      <span class="sc-label"><i class="sc-key ${key}"></i>${label}${opens ? '<span class="sc-more" aria-hidden="true">›</span>' : ""}</span><span class="sc-big">${big}</span>${sub ? `<span class="sc-sub">${sub}</span>` : ""}</button>`;
  }

  /* api(path): fetch JSON; map: the Leaflet map; day(): the time bar's day as an ISO date,
     or null for today; openSnow(key) / openClimate(key): the big views. */
  function create({ api, map, day = () => null, openSnow, openClimate, openSea = null, openForecast = null, liveGraph = null }) {
    let popup = null, asked = 0;
    const liveKept = new Map(); // station id -> [ms, points]
    let lastTab = "live"; // the tab chosen last, for the next card (wherever it was opened from)
    // Cards seen in the last few minutes open at once when tapped again.
    const kept = new Map(); // "key|date" -> [ms, card]
    const KEEP_MS = 5 * 60 * 1000;

    // The past 24 hours of the wind (or waves, or sea) into the card's live tab.
    async function fillLive(content, n) {
      const box = content.querySelector(".sc-live");
      if (!box || box.dataset.done) return;
      box.dataset.done = "1";
      let pts = liveKept.get(n.id);
      if (!pts || Date.now() - pts[0] > 10 * 60000) {
        try {
          pts = [Date.now(), (await api(`api/stations/${n.id}/history`)).points];
          liveKept.set(n.id, pts);
          if (liveKept.size > 20) liveKept.delete(liveKept.keys().next().value);
        } catch {
          box.innerHTML = '<span class="sc-sub">The past 24 hours are not available just now.</span>';
          return;
        }
      }
      box.innerHTML = liveGraph ? liveGraph(pts[1], liveKind(n)) : "";
      if (popup && map.hasLayer(popup)) popup.update();
    }

    async function show(key, latlng = null, name = "", { tab = lastTab } = {}) {
      const mine = ++asked;
      const date = day();
      const ck = `${key}|${date || ""}`;
      const hit = kept.get(ck);
      if (latlng && !(hit && Date.now() - hit[0] < KEEP_MS)) {
        popup?.remove();
        popup = L.popup({ className: "wx-popup station-card", maxWidth: 320, minWidth: 260, autoPanPaddingTopLeft: [12, 100], autoPanPaddingBottomRight: [76, 150] })
          .setLatLng(latlng).setContent(`<div class="sc sc-wait">${name ? `<strong>${esc(name)}</strong>` : ""}<span class="sc-loading"><i></i>Loading the week…</span></div>`).openOn(map);
      }
      let d;
      try {
        if (hit && Date.now() - hit[0] < KEEP_MS) d = structuredClone(hit[1]);
        else {
          d = await api(`api/card/${encodeURIComponent(key)}${date ? `?date=${date}` : ""}`);
          kept.set(ck, [Date.now(), structuredClone(d)]);
          if (kept.size > 40) kept.delete(kept.keys().next().value);
        }
      } catch {
        if (mine !== asked) return;
        if (popup) popup.setContent(`<div class="sc sc-wait">Could not load this station.</div>`);
        else openSnow(key);
        return;
      }
      if (mine !== asked) return;
      d.date = date;
      const content = document.createElement("div");
      content.innerHTML = html(d, tab);
      const card = content.firstElementChild;
      // the weather model's next 48 hours here, with this station's last 24 (forecastview.js)
      if (openForecast && d.lat != null && d.lon != null) {
        card.insertAdjacentHTML("beforeend", '<button type="button" class="sc-row sc-fc" data-go="forecast">48-hour forecast here<span class="sc-more" aria-hidden="true">›</span></button>');
      }
      const setTab = (t) => {
        if (!content.querySelector(`.sc-${t}`)) return;
        card.dataset.tab = t;
        lastTab = t;
        for (const b of content.querySelectorAll(".sc-tab")) b.setAttribute("aria-selected", String(b.dataset.tab === t));
        if (t === "live") fillLive(content, d.now);
        popup?.update();
      };
      content.addEventListener("click", (ev) => {
        const tb = ev.target.closest(".sc-tab");
        if (tb) { setTab(tb.dataset.tab); return; }
        const b = ev.target.closest(".sc-row");
        if (!b) return;
        if (b.dataset.go === "live" || (b.dataset.go === "sea" && !openSea)) { setTab("live"); return; }
        map.closePopup(popup);
        // the wind, waves and sea: days to weeks of them, large (seaview.js)
        if (b.dataset.go === "sea") { openSea(d.now.id, d.now.name || d.n); return; }
        if (b.dataset.go === "forecast") { openForecast(d.lat, d.lon, d.n); return; }
        if (b.dataset.go === "snow") openSnow(d.snow?.k || key);
        else openClimate(d.temp?.k || key);
      });
      if (card.dataset.tab === "live") fillLive(content, d.now);
      if (!popup || !map.hasLayer(popup)) {
        popup = L.popup({ className: "wx-popup station-card", maxWidth: 320, minWidth: 260, autoPanPaddingTopLeft: [12, 100], autoPanPaddingBottomRight: [76, 150] })
          .setLatLng([d.lat, d.lon]).openOn(map);
      }
      popup.setLatLng([d.lat, d.lon]).setContent(content);
      popup.update();
    }

    return { show, close: () => popup && map.closePopup(popup) };
  }

  globalThis.FerryStationCard = { create, html, graph };
})();
