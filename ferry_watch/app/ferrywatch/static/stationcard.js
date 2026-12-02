/* Ferry Watch: the small card a tap on a snow or climate station opens on the map.

   A week at a glance before the big views: snow depth against the usual, the day's low to
   high temperature, the rain (and melted snow), and what an FMI weather station at the same
   spot measures now. Each row opens its own view (snow -> Snow history, temperature and
   rain -> Climate history). The week ends on the day the time bar shows. */
(function () {
  "use strict";

  const W = 268, H = 78; // the week's graph, in CSS px
  const PAD_L = 2, PAD_R = 24, BASE = H - 13; // right: the last day's high and low; bottom: day letters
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

  /* One graph for the week: the day's low to high temperature as a shaded band (warm
     above 0 °C, cold below, 0 °C dotted, the last low and high written at the right), rain
     (and snowfall as water) as bars, and snow depth as a line, the bars and the line each
     on their own scale from the bottom. */
  let clipN = 0;
  function graph(days, snow, t, today) {
    const n = days.length, cw = (W - PAD_L - PAD_R) / n, xc = (i) => PAD_L + i * cw + cw / 2;
    const top = 5, room = BASE - top;
    let out = `<line x1="${PAD_L}" x2="${W - PAD_R}" y1="${BASE + 0.5}" y2="${BASE + 0.5}" class="g-base"/>`;
    const cm = snow?.cm || [], rain = t?.r || [];
    const rainTop = Math.max(8, ...rain.filter((v) => v != null));
    rain.forEach((r, i) => {
      if (r == null || r <= 0) return;
      const h = Math.max(1.5, (r / rainTop) * room * 0.42), w = Math.max(4, cw * 0.34);
      out += `<rect x="${f1(xc(i) - w / 2)}" y="${f1(BASE - h)}" width="${f1(w)}" height="${f1(h)}" rx="1.5" class="g-rain"/>`;
    });
    const hi = t?.tx || [], lo = t?.tn || [];
    const all = [...hi, ...lo].filter((v) => v != null);
    if (all.length) {
      let a = Math.min(...all), b = Math.max(...all);
      if (b - a < 6) { const m = (a + b) / 2; a = m - 3; b = m + 3; }
      const y = (v) => top + ((b - v) / (b - a)) * (room - 4);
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
      const z = Math.min(BASE, Math.max(top, y(0))), id = `scg${++clipN}`;
      out += `<defs><clipPath id="${id}w"><rect x="0" y="0" width="${W}" height="${f1(z)}"/></clipPath>` +
        `<clipPath id="${id}c"><rect x="0" y="${f1(z)}" width="${W}" height="${f1(H - z)}"/></clipPath></defs>`;
      out += `<g clip-path="url(#${id}w)"><path d="${band}" class="g-band g-warm"/><path d="${edgeHi}" class="g-edge g-warm-e"/><path d="${edgeLo}" class="g-edge g-warm-e"/></g>`;
      out += `<g clip-path="url(#${id}c)"><path d="${band}" class="g-band g-cold"/><path d="${edgeHi}" class="g-edge g-cold-e"/><path d="${edgeLo}" class="g-edge g-cold-e"/></g>`;
      if (a < 0 && b > 0) out += `<line x1="${PAD_L}" x2="${W - PAD_R}" y1="${f1(y(0))}" y2="${f1(y(0))}" class="g-zero"/>`;
      // the last measured high and low at the right edge
      const lh = latest(hi), ll = latest(lo);
      let yh = lh ? y(lh[1]) : null, yl = ll ? y(ll[1]) : null;
      if (yh != null && yl != null && yl - yh < 11) { const m = (yh + yl) / 2; yh = m - 5.5; yl = m + 5.5; }
      const cls = (v) => (v < 0 ? "g-cold-t" : "g-warm-t");
      if (lh) out += `<text x="${W - PAD_R + 4}" y="${f1(yh + 3.5)}" class="g-lbl ${cls(lh[1])}">${num(lh[1])}°</text>`;
      if (ll) out += `<text x="${W - PAD_R + 4}" y="${f1(yl + 3.5)}" class="g-lbl ${cls(ll[1])}">${num(ll[1])}°</text>`;
    }
    if (cm.some((v) => v != null)) {
      const snowTop = Math.max(10, ...cm.filter((v) => v != null));
      const ys = (v) => BASE - 1 - (v / snowTop) * room * (all.length ? 0.72 : 0.85);
      let d = "", dots = "";
      cm.forEach((v, i) => {
        if (v == null) return;
        d += `${d && cm[i - 1] != null ? "L" : "M"}${f1(xc(i))},${f1(ys(v))}`;
        dots += `<circle cx="${f1(xc(i))}" cy="${f1(ys(v))}" r="2.1" class="g-snow-d"/>`;
      });
      out += `<path d="${d}" class="g-snow"/>${dots}`;
    }
    // day letters under the graph; the last day (today) in bold
    days.forEach((iso, i) => {
      const last = i === n - 1;
      const label = last && today ? "Today" : utc(iso).toLocaleDateString("en-GB", { weekday: "short", timeZone: "UTC" }).slice(0, 2);
      out += `<text x="${f1(xc(i))}" y="${H - 2}" class="g-day${last ? " g-last" : ""}">${label}</text>`;
    });
    return `<svg class="sc-graph" viewBox="0 0 ${W} ${H}" width="${W}" height="${H}" aria-hidden="true">${out}</svg>`;
  }

  function html(d) {
    const days = d.snow?.days || d.temp?.days || [];
    const last = days[days.length - 1];
    const today = Boolean(d.live); // the week up to today (else a past week from the time bar)
    const stats = [];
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
      stats.push(stat("snow", "k-snow", label, big, sub, "Snow history"));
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
      stats.push(stat("temp", "k-temp", "Low…high", big, sub, "Climate history", "The latest day's low and high; below, how the week's mean compared with the usual"));
      if (t.r) {
        const week = t.r.slice(1), got = week.filter((v) => v != null);
        const total = got.reduce((s, v) => s + v, 0);
        const big2 = got.length ? `${num(total, total < 10 ? 1 : 0)} mm` : "–";
        const sub2 = got.length < week.length ? `${got.length} of 7 days`
          : t.ru != null ? `usual ${num(t.ru, t.ru < 10 ? 1 : 0)}` : "7 days";
        stats.push(stat("rain", "k-rain", "Rain, 7 d", big2, sub2, "Climate history"));
      }
    }
    let now = "";
    if (d.now && today) {
      const n = d.now, bits = [];
      if (n.t != null) bits.push(`<strong>${num(n.t, 1)} °C</strong>`);
      if (n.ws != null) bits.push(`wind ${num(n.ws)}${n.wg != null ? ` (${num(n.wg)})` : ""} m/s${n.wd != null ? ` ${DIRS[Math.round(n.wd / 45) % 8]}` : ""}`);
      if (n.sea != null) bits.push(`sea ${num(n.sea, 1)} °C`);
      const at = new Date(n.ts * 1000).toLocaleTimeString("en-GB", { hour: "2-digit", minute: "2-digit" });
      if (bits.length) now = `<div class="sc-now"><span>Now</span> ${bits.join(" · ")} <small>${at}</small></div>`;
    }
    const first = days[0], span = first && last
      ? `${utc(first).toLocaleDateString("en-GB", { day: "numeric", month: "short", timeZone: "UTC" })} – ${utc(last).toLocaleDateString("en-GB", { day: "numeric", month: "short", year: today ? undefined : "numeric", timeZone: "UTC" })}`
      : "";
    const src = SRC[d.src] || d.src || "";
    const go = d.snow ? "snow" : "temp";
    const note = from || (!d.temp && d.snow ? "This station measures snow only." : "");
    return `<div class="sc">
      <div class="sc-head"><strong>${esc(d.n)}</strong><small>${esc(src)}${span ? ` · ${span}` : ""}</small></div>
      <div class="sc-stats" style="--n:${stats.length}">${stats.join("")}</div>
      ${days.length ? `<button type="button" class="sc-row sc-graphbtn" data-go="${go}" title="Open the ${go === "snow" ? "snow" : "climate"} history">${graph(days, d.snow, t, today)}</button>` : ""}
      ${now}${note ? `<p class="sc-note">${note}</p>` : ""}
    </div>`;
  }

  // A key figure over the graph; its swatch is the graph's colour for it.
  function stat(go, key, label, big, sub, opens, hint = "") {
    return `<button type="button" class="sc-row sc-stat" data-go="${go}" title="${hint ? `${hint}. ` : ""}Open the ${opens}">
      <span class="sc-label"><i class="sc-key ${key}"></i>${label}</span><span class="sc-big">${big}</span>${sub ? `<span class="sc-sub">${sub}</span>` : ""}</button>`;
  }

  /* api(path): fetch JSON; map: the Leaflet map; day(): the time bar's day as an ISO date,
     or null for today; openSnow(key) / openClimate(key): the big views. */
  function create({ api, map, day = () => null, openSnow, openClimate }) {
    let popup = null, asked = 0;

    async function show(key, latlng = null) {
      const mine = ++asked;
      const date = day();
      if (latlng) {
        popup?.remove();
        popup = L.popup({ className: "wx-popup station-card", maxWidth: 320, minWidth: 260, autoPanPadding: [16, 60] })
          .setLatLng(latlng).setContent(`<div class="sc sc-wait">Loading…</div>`).openOn(map);
      }
      let d;
      try {
        d = await api(`api/card/${encodeURIComponent(key)}${date ? `?date=${date}` : ""}`);
      } catch {
        if (mine !== asked) return;
        if (popup) popup.setContent(`<div class="sc sc-wait">Could not load this station.</div>`);
        else openSnow(key);
        return;
      }
      if (mine !== asked) return;
      d.date = date;
      const content = document.createElement("div");
      content.innerHTML = html(d);
      content.addEventListener("click", (ev) => {
        const b = ev.target.closest(".sc-row");
        if (!b) return;
        map.closePopup(popup);
        if (b.dataset.go === "snow") openSnow(d.snow?.k || key);
        else openClimate(d.temp?.k || key);
      });
      if (!popup || !map.hasLayer(popup)) {
        popup = L.popup({ className: "wx-popup station-card", maxWidth: 320, minWidth: 260, autoPanPadding: [16, 60] })
          .setLatLng([d.lat, d.lon]).openOn(map);
      }
      popup.setLatLng([d.lat, d.lon]).setContent(content);
      popup.update();
    }

    return { show, close: () => popup && map.closePopup(popup) };
  }

  globalThis.FerryStationCard = { create, html, graph };
})();
