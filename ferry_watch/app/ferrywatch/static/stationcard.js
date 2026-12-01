/* Ferry Watch: the small card a tap on a snow or climate station opens on the map.

   A week at a glance before the big views: snow depth against the usual, the day's low to
   high temperature, the rain (and melted snow), and what an FMI weather station at the same
   spot measures now. Each row opens its own view (snow -> Snow history, temperature and
   rain -> Climate history). The week ends on the day the time bar shows. */
(function () {
  "use strict";

  const W = 132, H = 34; // the little charts, in CSS px
  const esc = (s) => String(s ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
  const SRC = { fmi: "FMI", smhi: "SMHI", met: "MET Norway" };
  const DIRS = ["N", "NE", "E", "SE", "S", "SW", "W", "NW"];
  const num = (v, d = 0) => (v == null ? "–" : (Math.round(v * 10 ** d) / 10 ** d).toFixed(d).replace("-", "−"));
  const signed = (v, d = 0) => `${v > 0 ? "+" : ""}${num(v, d)}`;

  function dayName(iso, last) {
    if (iso === last) return "today";
    const d = new Date(`${iso}T12:00:00Z`);
    const prev = new Date(`${last}T12:00:00Z`);
    if ((prev - d) / 86400000 === 1) return "yesterday";
    return d.toLocaleDateString("en-GB", { weekday: "short", day: "numeric", month: "short", timeZone: "UTC" });
  }

  // The latest day with a value: [index, value], or null.
  function latest(vals) {
    for (let i = (vals?.length || 0) - 1; i >= 0; i--) if (vals[i] != null) return [i, vals[i]];
    return null;
  }

  // Snow: a bar a day, the usual as a dashed step line.
  function snowChart(cm, usual) {
    const n = cm.length, bw = W / n;
    const top = Math.max(5, ...cm.filter((v) => v != null), ...usual.filter((v) => v != null));
    const y = (v) => H - 2 - (v / top) * (H - 6);
    let bars = "", line = "";
    cm.forEach((v, i) => {
      if (v == null) return;
      const h = Math.max(v > 0 ? 2 : 0.8, H - 2 - y(v));
      bars += `<rect x="${(i * bw + 1.5).toFixed(1)}" y="${(H - 2 - h).toFixed(1)}" width="${(bw - 3).toFixed(1)}" height="${h.toFixed(1)}" rx="1.5" class="sc-snow"/>`;
    });
    usual.forEach((v, i) => {
      if (v == null) return;
      line += `${line && usual[i - 1] != null ? "L" : "M"}${(i * bw).toFixed(1)},${y(v).toFixed(1)}H${((i + 1) * bw).toFixed(1)}`;
    });
    return svg(bars + (line ? `<path d="${line}" class="sc-usual"/>` : ""));
  }

  // Temperature: the day's low to high as a bar (blue below 0, red above), the day's mean
  // as a dot, the usual mean dashed and 0 °C as a faint line.
  function tempChart(t) {
    const n = (t.tx || t.tn || t.t).length, bw = W / n;
    const all = [...(t.tn || []), ...(t.tx || []), ...(t.t || []), ...(t.tu || [])].filter((v) => v != null);
    if (!all.length) return "";
    let lo = Math.min(...all, 0), hi = Math.max(...all, 0);
    if (hi - lo < 6) { const mid = (hi + lo) / 2; lo = mid - 3; hi = mid + 3; }
    const y = (v) => 2 + ((hi - v) / (hi - lo)) * (H - 4);
    let out = `<line x1="0" x2="${W}" y1="${y(0).toFixed(1)}" y2="${y(0).toFixed(1)}" class="sc-zero"/>`;
    for (let i = 0; i < n; i++) {
      const a = t.tn?.[i], b = t.tx?.[i], m = t.t?.[i];
      const x = i * bw + bw / 2;
      if (a != null && b != null) {
        const cls = (m ?? (a + b) / 2) < 0 ? "sc-cold" : "sc-warm";
        out += `<line x1="${x.toFixed(1)}" x2="${x.toFixed(1)}" y1="${y(b).toFixed(1)}" y2="${Math.max(y(a), y(b) + 2).toFixed(1)}" class="sc-range ${cls}"/>`;
      }
      if (m != null) out += `<circle cx="${x.toFixed(1)}" cy="${y(m).toFixed(1)}" r="1.9" class="sc-mean"/>`;
    }
    let line = "";
    (t.tu || []).forEach((v, i) => {
      if (v == null) return;
      line += `${line && t.tu[i - 1] != null ? "L" : "M"}${(i * bw).toFixed(1)},${y(v).toFixed(1)}H${((i + 1) * bw).toFixed(1)}`;
    });
    return svg(out + (line ? `<path d="${line}" class="sc-usual"/>` : ""));
  }

  function rainChart(r) {
    const n = r.length, bw = W / n, top = Math.max(5, ...r.filter((v) => v != null));
    let out = `<line x1="0" x2="${W}" y1="${H - 1.5}" y2="${H - 1.5}" class="sc-zero"/>`;
    r.forEach((v, i) => {
      if (v == null) return;
      const h = v > 0 ? Math.max(2, (v / top) * (H - 6)) : 0;
      if (h) out += `<rect x="${(i * bw + 2).toFixed(1)}" y="${(H - 2 - h).toFixed(1)}" width="${(bw - 4).toFixed(1)}" height="${h.toFixed(1)}" rx="1.5" class="sc-rain"/>`;
    });
    return svg(out);
  }

  const svg = (body) => `<svg class="sc-chart" viewBox="0 0 ${W} ${H}" width="${W}" height="${H}" aria-hidden="true">${body}</svg>`;

  function html(d) {
    const days = d.snow?.days || [];
    const last = days[days.length - 1];
    const today = Boolean(d.live); // the week up to today (else a past week from the time bar)
    const rows = [];
    if (d.snow) {
      const got = latest(d.snow.cm);
      let big = "No reading", sub = "this week";
      if (got) {
        const [i, v] = got, u = d.snow.usual[i];
        big = v > 0 ? `${v} cm` : "No snow";
        sub = u == null ? dayName(days[i], last) : v === u ? `as usual · ${dayName(days[i], last)}`
          : `${signed(v - u)} cm vs usual · ${dayName(days[i], last)}`;
      }
      rows.push(row("snow", "Snow depth", big, sub, snowChart(d.snow.cm, d.snow.usual), "Open the snow history"));
    }
    const t = d.temp;
    if (t && (t.tx || t.tn || t.t)) {
      const lo = latest(t.tn || []), hi = latest(t.tx || []), mean = latest(t.t || []);
      const i = Math.max(lo?.[0] ?? -1, hi?.[0] ?? -1, mean?.[0] ?? -1);
      let big = "–", sub = "";
      if (i >= 0) {
        const a = t.tn?.[i], b = t.tx?.[i];
        big = a != null && b != null ? `${num(a)} … ${num(b)} °C` : `${num(t.t?.[i], 1)} °C`;
        // the week's mean against the usual, over the days measured
        const pairs = (t.t || []).map((v, k) => [v, t.tu?.[k]]).filter(([v, u]) => v != null && u != null);
        const diff = pairs.length >= 3 ? pairs.reduce((s, [v, u]) => s + v - u, 0) / pairs.length : null;
        sub = dayName(days[i] || last, last);
        if (diff != null && Math.abs(diff) >= 0.5) sub += ` · week ${num(Math.abs(diff), 1)}° ${diff > 0 ? "warmer" : "colder"} than usual`;
        else if (diff != null) sub += " · week as usual";
      }
      if (t.km > 0) sub += ` · at ${esc(t.n)}, ${num(t.km)} km away`;
      rows.push(row("temp", "Temperature", big, sub, tempChart(t), "Open the climate history"));
      if (t.r) {
        const week = t.r.slice(1), got = week.filter((v) => v != null);
        const total = got.reduce((s, v) => s + v, 0);
        const big2 = got.length ? `${num(total, total < 10 ? 1 : 0)} mm` : "–";
        let sub2 = got.length < week.length ? `${got.length} of 7 days measured` : "last 7 days";
        if (got.length === week.length && t.ru != null) sub2 += ` · usual ${num(t.ru, t.ru < 10 ? 1 : 0)} mm`;
        rows.push(row("rain", "Rain and snowfall", big2, sub2, rainChart(t.r), "Open the climate history"));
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
      ? `${new Date(`${first}T12:00:00Z`).toLocaleDateString("en-GB", { day: "numeric", month: "short", timeZone: "UTC" })} – ${new Date(`${last}T12:00:00Z`).toLocaleDateString("en-GB", { day: "numeric", month: "short", year: today ? undefined : "numeric", timeZone: "UTC" })}`
      : "";
    const src = SRC[d.src] || d.src || "";
    return `<div class="sc">
      <div class="sc-head"><strong>${esc(d.n)}</strong><small>${esc(src)}${span ? ` · ${span}` : ""}</small></div>
      ${rows.join("")}${now}
      ${!d.temp && d.snow ? `<p class="sc-note">This station measures snow only.</p>` : ""}
    </div>`;
  }

  function row(go, label, big, sub, chart, title) {
    return `<button type="button" class="sc-row" data-go="${go}" title="${title}">
      <span class="sc-text"><span class="sc-label">${label}</span><span class="sc-big">${big}</span><span class="sc-sub">${sub}</span></span>
      ${chart}<span class="sc-more" aria-hidden="true">›</span></button>`;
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

  globalThis.FerryStationCard = { create, html };
})();
