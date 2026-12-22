/* Weather layers over the map (sea ice, rain radar, wind, snow, climate…): a switch row each
   under Menu › On the map with an opacity slider, and one player along the bottom of the map
   shared by all of them.

   The player plays every layer that is on together, on one timeline:
   - "Latest": the times the layers list now (the radar's last hour, the forecast hours, this
     winter's ice charts, the last three weeks of snow), as before.
   - Any period (a winter, a year, years, from-to): the layers with a history (snow, climate)
     are asked for those days on demand, the ice chart shows its charts, and the steps are
     days, weeks, months or years (Auto picks the finest the layers have).
   Each layer shows its own frame for the moment on the bar. One without a frame then shows
   its last one for a while (the ice chart, drawn twice a week early in the winter), marked
   as held: greyed on the map and named under the bar, where a thin lane per layer shows
   where each has its own frames, held ones, or none.

   Land and sea each show one layer's colours at a time: a layer that would colour the same
   ground as another steps back to labelled lines (isotherms, snow depth lines) where it
   can, else waits hidden until the other is off. Which are on, how see-through and how
   drawn is remembered in this browser only. The time maths is kept apart from the map code
   so the tests can run it under Node. */
(function (root, factory) {
  const api = factory();
  if (typeof module === "object" && module.exports) module.exports = api;
  else root.FerryOverlays = api;
})(typeof self !== "undefined" ? self : this, () => {
  "use strict";
  const fwFormat = globalThis.fwFormat || ((locale, opts) => new Intl.DateTimeFormat(locale || undefined, opts));

  // --- time maths --------------------------------------------------------------------

  // All the times of the overlays that are on, sorted, each once: the time bar's steps.
  function union(lists) {
    return [...new Set(lists.flat())].sort((a, b) => a - b);
  }

  // The frame an overlay shows at time t: its newest at or before t, as long as that is
  // under validFor old (a radar frame isn't shown for tomorrow); just before its first
  // time, that first one. null when it has nothing for t.
  function frameAt(times, t, validFor) {
    let best = null;
    for (const ft of times) {
      if (ft <= t) best = ft;
      else break;
    }
    if (best == null) return times.length && times[0] - t <= validFor ? times[0] : null;
    return t - best < validFor ? best : null;
  }

  // Index of the bar step for time t: the newest at or before it, else the first.
  function indexAt(times, t) {
    let i = 0;
    while (i + 1 < times.length && times[i + 1] <= t) i++;
    return i;
  }

  // Where the bar starts: the newest time that has happened (the latest radar frame),
  // or the first one if they are all still to come (a forecast).
  function startTime(times, now) {
    if (!times.length) return null;
    return times[0] > now ? times[0] : times[indexAt(times, now)];
  }

  function relative(seconds) {
    const a = Math.abs(seconds);
    if (a < 150) return "now";
    const text = a < 90 * 60 ? `${Math.round(a / 60)} min` : a < 48 * 3600 ? `${Math.round(a / 3600)} h`
      : `${Math.round(a / 86400)} days`;
    return seconds < 0 ? `${text} ago` : `in ${text}`;
  }

  // "14:35" today, "Sun 14:35" on another day; and how far that is from now. Daily
  // layers only (the algae map): the date, "Fri 1 Aug".
  function timeLabel(ts, now, daily = false) {
    const d = new Date(ts * 1000);
    if (daily) {
      const sameYear = new Date(now * 1000).getFullYear() === d.getFullYear();
      return { clock: fwFormat("en-GB", { weekday: "short", day: "numeric", month: "short", ...(sameYear ? {} : { year: "numeric" }), timeZone: "UTC" }).format(d),
        rel: Math.abs(ts - now) < 86400 ? "today" : relative(ts - now) };
    }
    const clock = fwFormat("en-GB", { hour: "2-digit", minute: "2-digit", hour12: false }).format(d);
    const today = new Date(now * 1000).toDateString() === d.toDateString();
    return {
      clock: today ? clock : `${fwFormat("en-GB", { weekday: "short" }).format(d)} ${clock}`,
      rel: relative(ts - now),
    };
  }

  // --- periods and steps (the player through the past) ---------------------------------

  const DAY = 86400;
  const STEPS = ["day", "week", "month", "year"];
  const STEP_S = { day: DAY, week: 7 * DAY, month: 30.44 * DAY, year: 365.25 * DAY };
  const MAX_STEPS = 800; // positions on the slider: a finer step is coarsened past this

  const dayStart = (ts) => Math.floor(ts / DAY) * DAY;
  const utc = (y, m, d = 1) => Date.UTC(y, m, d) / 1000;
  const parts = (ts) => { const d = new Date(ts * 1000); return [d.getUTCFullYear(), d.getUTCMonth(), d.getUTCDate()]; };

  // The k-th step after `from`: months and years keep its day of the month (the 31st is
  // the month's last day in shorter months).
  function stepAfter(from, step, k) {
    if (step === "day") return from + k * DAY;
    if (step === "week") return from + 7 * k * DAY;
    const [y, m, d] = parts(from);
    const ny = step === "year" ? y + k : y, nm = step === "month" ? m + k : m;
    const last = new Date(Date.UTC(ny, nm + 1, 0)).getUTCDate();
    return Date.UTC(ny, nm, Math.min(d, last)) / 1000;
  }

  function calendarTimes(from, to, step) {
    const out = [];
    const start = dayStart(from);
    for (let k = 0; out.length <= MAX_STEPS * 2; k++) {
      const ts = stepAfter(start, step, k);
      if (ts > to) break;
      out.push(ts);
    }
    return out;
  }

  const countSteps = (from, to, step) => Math.floor((to - from) / STEP_S[step]) + 1;

  // The finest step the layers want that keeps the slider usable.
  function autoStep(prefs, from, to) {
    let i = Math.min(...prefs.map((p) => Math.max(0, STEPS.indexOf(p))));
    while (i < STEPS.length - 1 && countSteps(from, to, STEPS[i]) > MAX_STEPS) i++;
    return STEPS[i];
  }

  // The frame a layer shows at t, and how: "own" (its frame for t, or the first one just
  // before it starts), "near" (on a coarse step, the nearest within half the step), "held"
  // (an earlier one standing in for up to `hold` s), else none.
  function frameState(times, t, { cover = DAY, hold = 0, near = 0 } = {}) {
    let lo = 0, hi = times.length;
    while (lo < hi) { const mid = (lo + hi) >> 1; if (times[mid] <= t) lo = mid + 1; else hi = mid; }
    const best = lo > 0 ? times[lo - 1] : null, after = lo < times.length ? times[lo] : null;
    if (best != null && t - best < cover) return { ft: best, state: "own" };
    if (near) {
      const db = best == null ? Infinity : t - best, da = after == null ? Infinity : after - t;
      if (Math.min(db, da) <= near) return { ft: db <= da ? best : after, state: "near" };
      return { ft: null, state: "none" };
    }
    if (best != null && t - best <= hold) return { ft: best, state: "held" };
    if (best == null && after != null && after - t <= cover) return { ft: after, state: "own" };
    return { ft: null, state: "none" };
  }

  // A winter: 1 October to 31 May (the snow and the ice); summer days give their year.
  function winterPeriod(ts) {
    const [y, m] = parts(ts);
    if (m >= 5 && m <= 8) return yearPeriod(y);
    const y0 = m >= 9 ? y : y - 1;
    return { kind: "winter", year: y0, from: utc(y0, 9, 1), to: utc(y0 + 1, 4, 31), step: "auto" };
  }
  function yearPeriod(y, step = "auto") {
    return { kind: "year", year: y, from: utc(y, 0, 1), to: utc(y, 11, 31), step };
  }
  // Every year from y0 to y1 on one day of the year (the day on the bar: snow on 15 February
  // each winter, or the year's means for the climate).
  function yearsPeriod(y0, y1, month = 0, day = 1) {
    return { kind: "years", from: utc(y0, month, day), to: utc(y1, month, day), step: "year", month, day };
  }

  const MONTHS = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"];
  const MONTHS_LONG = ["January", "February", "March", "April", "May", "June", "July", "August", "September",
    "October", "November", "December"];
  const WEEKDAYS = ["Sun", "Mon", "Tue", "Wed", "Thu", "Fri", "Sat"];

  function dayLabel(ts, { weekday = true, year = true } = {}) {
    const d = new Date(ts * 1000);
    return `${weekday ? `${WEEKDAYS[d.getUTCDay()]} ` : ""}${d.getUTCDate()} ${MONTHS[d.getUTCMonth()]}${year ? ` ${d.getUTCFullYear()}` : ""}`;
  }

  function periodLabel(p) {
    if (!p) return "Latest";
    if (p.kind === "winter") return `Winter ${p.year}–${String(p.year + 1).slice(2)}`;
    if (p.kind === "year") return String(p.year);
    const [y0] = parts(p.from), [y1] = parts(p.to);
    if (p.kind === "years") return `Every ${dayLabel(p.from, { weekday: false, year: false })}, ${y0}–${y1}`;
    return y0 === y1 ? `${dayLabel(p.from, { weekday: false, year: false })} – ${dayLabel(p.to, { weekday: false })}`
      : `${dayLabel(p.from, { weekday: false })} – ${dayLabel(p.to, { weekday: false })}`;
  }

  // What the bar says for one step through the past.
  function stepLabel(ts, step, snapshot = false, short = false) {
    const [y, m] = parts(ts);
    if (step === "week") return `${dayLabel(ts, { weekday: false, year: false })} – ${dayLabel(ts + 6 * DAY, { weekday: false })}`;
    if (step === "month") return snapshot ? dayLabel(ts, { weekday: false }) : `${MONTHS_LONG[m]} ${y}`;
    if (step === "year") return snapshot ? dayLabel(ts, { weekday: false }) : String(y);
    return dayLabel(ts, { weekday: !short });
  }

  /* The bar's steps through a period, given the layers that are on: { kind: "cal", from:
     {step: ts}, to, prefer } for those with a history (any day), { kind: "list", times,
     cover, hold } for those with a list of days (the ice chart), { kind: "live" } for the
     rest (the radar, the forecast: nothing back then). With only list layers and days, the
     steps are their own days (no held frames); otherwise every day (week, month, year) the
     period has, without the stretch at either end where no layer has anything. */
  function historyTimes(period, layers, now) {
    const from = period.from, to = Math.min(period.to, now);
    const cal = layers.filter((l) => l.kind === "cal"), list = layers.filter((l) => l.kind === "list");
    let step = period.step;
    if (step === "auto") {
      step = autoStep([...cal.map((l) => l.prefer || "day"), ...list.map(() => "day")].concat(cal.length || list.length ? [] : ["day"]), from, to);
      if (!cal.length && list.length && step === "day") {
        const own = union(list.map((l) => l.times.filter((ts) => ts >= from && ts <= to)));
        if (own.length) return { times: own, step, empty: false };
      }
    } else if (countSteps(from, to, step) > MAX_STEPS) {
      step = autoStep([step], from, to);
    }
    const all = calendarTimes(from, to, step);
    const near = step === "day" ? 0 : STEP_S[step] / 2;
    const has = (ts) => cal.some((l) => ts >= (l.from?.[step] ?? l.from?.day ?? -Infinity) && ts <= l.to)
      || list.some((l) => frameState(l.times, ts, { cover: l.cover, hold: near ? 0 : l.hold, near }).ft != null);
    let a = 0, b = all.length;
    while (a < b && !has(all[a])) a++;
    while (b > a && !has(all[b - 1])) b--;
    return { times: a < b ? all.slice(a, b) : all, step, empty: a >= b };
  }

  /* Land and sea each show one layer's colours. layers: [{ id, surface: "land" | "sea" |
     "all" | "", lines: bool, want: "colour" | "lines" | null, order }] (order: when it was
     switched on, newer higher). Those asked to draw lines do; then colours go first to
     those asked for colours, then to those that can't step back to lines, the narrower
     (land or sea) before the whole map, the newest first. One that finds its ground taken
     draws lines if it can, else waits hidden; a whole-map layer that finds only land or
     only sea taken colours the rest and draws lines over all. -> { id: { mode: "colour" |
     "lines" | "both" | "hidden", cut: null | "land" | "sea", by } } (cut: the part it
     colours; by: the layer that has the rest). */
  function shareGround(layers) {
    const out = {};
    const owner = { land: null, sea: null };
    const rank = (l) => [l.want === "colour" ? 0 : 1, l.lines ? 1 : 0, l.surface === "all" ? 1 : 0, -(l.order || 0)];
    const cmp = (a, b) => { const x = rank(a), y = rank(b); for (let i = 0; i < x.length; i++) if (x[i] !== y[i]) return x[i] - y[i]; return 0; };
    for (const l of layers) {
      if (!l.surface) out[l.id] = { mode: "colour", cut: null };
      else if (l.want === "lines" && l.lines) out[l.id] = { mode: "lines", cut: null };
    }
    for (const l of layers.filter((x) => !out[x.id]).sort(cmp)) {
      const ground = l.surface === "all" ? ["land", "sea"] : [l.surface];
      const free = ground.filter((g) => !owner[g]);
      const by = ground.map((g) => owner[g]).find(Boolean) || null;
      if (free.length === ground.length) {
        out[l.id] = { mode: "colour", cut: null };
      } else if (free.length) {
        out[l.id] = { mode: l.lines ? "both" : "colour", cut: free[0], by };
      } else {
        out[l.id] = { mode: l.lines ? "lines" : "hidden", cut: null, by };
        continue;
      }
      for (const g of free) owner[g] = l.id;
    }
    return out;
  }

  // --- drawing a points overlay -------------------------------------------------------

  // An overlay can bring its own drawing (the wind layer draws arrows and moving lines):
  // FerryOverlays.renderers[id] = { draw(group, data, { opacity, canvas, map }), hide(),
  // extra() }, where data is { time, fields, points: [[lat, lon, ...values]] }; hide()
  // (optional) takes away what draw() put outside the group, and extra() (optional) gives
  // controls for under the switch. Without one, each point is a dot coloured by its first
  // value.
  const renderers = {};
  const SCALE = ["#60a5fa", "#22c55e", "#eab308", "#f97316", "#dc2626"];
  const defaultRenderer = {
    draw(group, data, { opacity, canvas }) {
      const values = data.points.map((p) => p[2]).filter((v) => v != null);
      const lo = Math.min(...values), hi = Math.max(...values);
      for (const p of data.points) {
        if (p[2] == null) continue;
        const k = hi > lo ? (p[2] - lo) / (hi - lo) : 0.5;
        L.circleMarker([p[0], p[1]], {
          renderer: canvas(), radius: 5, stroke: false, interactive: false,
          fillColor: SCALE[Math.min(SCALE.length - 1, Math.floor(k * SCALE.length))], fillOpacity: opacity,
        }).addTo(group);
      }
    },
  };

  // --- the overlays on the map --------------------------------------------------------

  const esc = (text) => String(text).replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" })[c]);

  const icon = (d) => `<svg viewBox="0 0 24 24" aria-hidden="true">${d}</svg>`;
  const ICONS = {
    play: icon('<path class="fill" d="M8 5.5v13l10.5-6.5z"/>'),
    pause: icon('<path class="fill" d="M7 5.5h3.5v13H7zM13.5 5.5H17v13h-3.5z"/>'),
    back: icon('<path d="M15 6l-6 6 6 6"/>'),
    next: icon('<path d="M9 6l6 6-6 6"/>'),
    down: icon('<path d="M6 9l6 6 6-6"/>'),
    up: icon('<path d="M6 15l6-6 6 6"/>'),
  };
  // Layer icons for the Windy-style chips (24 x 24, stroked).
  const LAYER_ICONS = {
    wind: '<path d="M3 8h11a3 3 0 1 0-3-3M3 12h15a3 3 0 1 1-3 3M3 16h8"/>',
    gust: '<path d="M3 7h9a2.5 2.5 0 1 0-2.5-2.5M3 11h14a3 3 0 1 1-3 3M3 15h6M14 19l3-5h-4l3-5"/>',
    temp: '<path d="M10 14.5V5a2 2 0 1 1 4 0v9.5a4 4 0 1 1-4 0z"/><path d="M12 9v8"/>',
    cloud: '<path d="M7 18h10a4 4 0 0 0 .4-8 5.5 5.5 0 0 0-10.6 1.2A3.4 3.4 0 0 0 7 18z"/>',
    rain: '<path d="M7 14h10a4 4 0 0 0 .4-8 5.5 5.5 0 0 0-10.6 1.2A3.4 3.4 0 0 0 7 14z"/><path d="M8 17l-1 3M12 17l-1 3M16 17l-1 3"/>',
    fog: '<path d="M4 9h16M3 13h18M5 17h14M8 5h8"/>',
    pressure: '<path d="M3 15c3-6 6-6 9 0s6 6 9 0"/><path d="M3 9c3-6 6-6 9 0s6 6 9 0" opacity=".5"/>',
    waves: '<path d="M2 15c2.5-2 4.5-2 7 0s4.5 2 7 0 4.5-2 6 0M2 19c2.5-2 4.5-2 7 0s4.5 2 7 0 4.5-2 6 0M6 11c1-4 4-6 8-5-2 1-3 3-2 5"/>',
    seatemp: '<path d="M8 12.5V4a2 2 0 1 1 4 0v8.5a3.5 3.5 0 1 1-4 0z"/><path d="M14 17c2-1.5 3.5-1.5 5 0s3 1.5 3.5 0M14 21c2-1.5 3.5-1.5 5 0"/>',
    sealevel: '<path d="M3 15c2.5-2 4.5-2 7 0s4.5 2 7 0 3-1.5 4 0M12 3v8M9 6l3-3 3 3"/>',
    aurora: '<path d="M3 20c2-8 4-12 6-14M8 20c1-6 3-10 6-13M13 20c1-5 3-8 7-11"/><circle class="fill" cx="18" cy="4" r="1"/>',
    lightpollution: '<path d="M12 3v2M5.6 5.6 7 7M3 12h2M19 12h2M17 7l1.4-1.4"/><path d="M9 14a3 3 0 1 1 6 0c0 1.5-1 2-1 3.5h-4C10 16 9 15.5 9 14z"/><path d="M10 20h4"/>',
    sunset: '<path d="M3 17h18M6 21h12M7 17a5 5 0 0 1 10 0M12 4v4M4.9 9.9l1.5 1.5M19.1 9.9l-1.5 1.5"/>',
    bolt: '<path d="M13 2 5 13h6l-1 9 8-11h-6z"/>',
    ice: '<path d="M12 2v20M3.3 7l17.4 10M3.3 17 20.7 7M9 3l3 3 3-3M9 21l3-3 3 3"/>',
    radar: '<circle cx="12" cy="12" r="9"/><circle cx="12" cy="12" r="5"/><path d="M12 12l6-6"/>',
    snow: '<path d="M12 2v20M4 6.5l16 11M4 17.5l16-11M9.5 3.5 12 6l2.5-2.5M9.5 20.5 12 18l2.5 2.5M3 10l3.5.5L5 7.5M21 14l-3.5-.5 1.5 3"/>',
    climate: '<path d="M4 20V10M8 20V7M12 20v-6M16 20V5M20 20V9"/>',
  };
  const layerIcon = (name) => `<svg viewBox="0 0 24 24" aria-hidden="true">${LAYER_ICONS[name] || LAYER_ICONS.cloud}</svg>`;
  const ICON_OF = { "rain-radar": "radar", "sea-ice": "ice", "ice-chart": "ice", wind: "wind" };

  const LOAD_WAIT = 4000; // ms playing waits at most for the next frame's tiles
  const AHEAD_FRAMES = 3; // frames loading out of sight while playing (a day drawn on the NAS: 1)
  // Quick frames (the radar, 5 minutes apart and shown half a second each) load further
  // ahead, so the tiles coming through the NAS keep up with the play.
  const AHEAD_QUICK = 8;
  const aheadFor = (e) => ((e.ov.frame_ms || 500) <= 600 ? AHEAD_QUICK : AHEAD_FRAMES);
  const DAY_WAIT = 15000; // the same for a day layer drawn on the NAS
  const LAST_HOLD = 1200; // ms the last frame stays up before playing starts over
  const MIN_REFRESH = 60; // s between time list refreshes while an overlay is on

  /* map: the Leaflet map; store: { get, set } for this browser; switchRow: the menu's row
     builder; canvas(): the shared canvas for points; onChange(): the list or its errors
     changed (re-render the menu); strip: the ship chips, which the bar sits above and
     gives way with (a card, a replay or the area editor has the bottom then). */
  function create({ map, store, switchRow, canvas, onChange = () => {}, strip = null, canTap = () => true, openForecast = null }) {
    const pane = map.createPane("weather");
    pane.style.zIndex = 350; // over the chart tiles, under tracks and ships
    pane.style.pointerEvents = "none";

    const entries = new Map(); // id -> { ov, on, opacity, frames, current, ... }
    let loading = null, refreshTimer = 0, infoTimer = 0, slowTimer = 0, menuShows = "";
    let skew = 0; // the add-on's clock minus this browser's, in seconds
    let t = null; // the time bar's time
    let playing = false, playTimer = 0;
    const now = () => Date.now() / 1000 + skew;
    // The period played through: null for "Latest" (the times the layers list now), else
    // a winter, a year, years or from-to (see winterPeriod), with its step.
    let period = null;
    let barInfo = { times: [], step: null };
    const SPEEDS = [1, 2, 4, 0.5];
    let speed = SPEEDS.includes(Number(store.get("fw-ov-speed"))) ? Number(store.get("fw-ov-speed")) : 1;
    let onOrder = 0; // when each layer was switched on, for which one colours the ground
    let styles = {}; // id -> { mode, cut, by }: how each layer is drawn (see shareGround)

    const bar = document.createElement("div");
    bar.className = "timebar panel player";
    bar.hidden = true;
    bar.setAttribute("role", "group");
    bar.setAttribute("aria-label", "Weather layer time");
    bar.innerHTML = `<button type="button" class="player-btn player-toggle" aria-label="Play">${ICONS.play}</button>
      <button type="button" class="player-btn tb-step" data-step="-1" aria-label="Earlier">${ICONS.back}</button>
      <div class="player-main">
        <div class="player-time"><strong class="player-clock"></strong><span class="player-info"></span>
          <button type="button" class="tb-period" aria-haspopup="dialog" aria-expanded="false" hidden></button>
          <button type="button" class="tb-speed" aria-label="Playing speed"></button></div>
        <input class="player-range" type="range" min="0" max="0" step="1" value="0" aria-label="Time">
        <canvas class="tb-lanes" aria-hidden="true" hidden></canvas>
        <div class="tb-days" aria-hidden="true"></div>
        <div class="tb-status" hidden></div>
      </div>
      <button type="button" class="player-btn tb-step" data-step="1" aria-label="Later">${ICONS.next}</button>
      <div class="tb-periods" role="dialog" aria-label="Play through" hidden></div>
      <button type="button" class="bottom-tab tb-tuck" aria-label="Hide the player and ship cards" title="Hide">${ICONS.down}</button>`;
    document.body.append(bar);
    // The player and the ship chips slide down out of the way on a tap and come back from
    // a small pill at the bottom (which keeps showing the time while something plays).
    const stripTuck = document.createElement("button");
    stripTuck.type = "button";
    stripTuck.className = "bottom-tab strip-tuck";
    stripTuck.setAttribute("aria-label", "Hide the ship cards");
    stripTuck.title = "Hide";
    stripTuck.innerHTML = ICONS.down;
    const peek = document.createElement("button");
    peek.type = "button";
    peek.className = "bottom-peek panel";
    peek.hidden = true;
    peek.innerHTML = `${ICONS.up}<span></span>`;
    document.body.append(stripTuck, peek);
    const peekText = peek.querySelector("span");
    let tucked = store.get("fw-tucked") === "1";
    function renderTuck() {
      document.body.classList.toggle("bottom-tucked", tucked);
      const barOn = !bar.hidden, stripOn = Boolean(strip && !strip.hidden && !document.body.classList.contains("no-strip"));
      stripTuck.hidden = tucked || barOn || !stripOn;
      peek.hidden = !tucked || !(barOn || stripOn);
      const label = barOn ? clockEl.textContent : "Ships";
      peekText.textContent = label;
      peek.setAttribute("aria-label", barOn ? `Show the player (${label})` : "Show the ship cards");
    }
    function setTucked(on) {
      tucked = on;
      store.set("fw-tucked", on ? "1" : "0");
      if (on) closePeriods();
      renderTuck();
      (on ? peek : (bar.hidden ? null : bar.querySelector(".tb-tuck")))?.focus({ preventScroll: true });
    }
    bar.querySelector(".tb-tuck").addEventListener("click", () => setTucked(true));
    stripTuck.addEventListener("click", () => setTucked(true));
    peek.addEventListener("click", () => setTucked(false));
    window.addEventListener("fw-strip", renderTuck);  // the ferry cards switched on or off
    renderTuck();
    const toggle = bar.querySelector(".player-toggle");
    const range = bar.querySelector(".player-range");
    const clockEl = bar.querySelector(".player-clock");
    const relEl = bar.querySelector(".player-info");
    const daysEl = bar.querySelector(".tb-days");
    const periodBtn = bar.querySelector(".tb-period");
    const speedBtn = bar.querySelector(".tb-speed");
    const lanesEl = bar.querySelector(".tb-lanes");
    const statusEl = bar.querySelector(".tb-status");
    const periodsEl = bar.querySelector(".tb-periods");

    // The colour scale of the layer on the map, bottom left like Windy's.
    const legendEl = document.createElement("div");
    legendEl.className = "wx-legend";
    legendEl.hidden = true;
    document.body.append(legendEl);
    // The scale sits above the bar, which grows with the lanes and notes under its slider.
    if (typeof ResizeObserver === "function") {
      new ResizeObserver(() => {
        if (bar.offsetHeight) document.documentElement.style.setProperty("--tb-h", `${bar.offsetHeight}px`);
      }).observe(bar);
    }

    // --- the list from the add-on ---

    const key = (id, what = "") => `fw-ov-${id}${what}`;
    const FOLDED_INTO = { "ice-chart": "sea-ice" }; // layer -> an older one it replaces

    function entryFor(ov) {
      let e = entries.get(ov.id);
      if (!e) {
        const saved = Number(store.get(key(ov.id, "-opacity")));
        // The old "Sea ice" switch (one layer with the ice chart since 0.73.0) turns this one on.
        const was = store.get(key(ov.id)) ?? (FOLDED_INTO[ov.id] && store.get(key(FOLDED_INTO[ov.id])));
        e = {
          ov, on: was === "1", opacity: saved > 0 && saved <= 1 ? saved : ov.opacity,
          frames: new Map(), current: null, visible: null, group: null, data: new Map(), loaded: new Set(),
          order: was === "1" ? ++onOrder : 0, want: store.get(key(ov.id, "-draw")) || null, state: "none", hist: null,
        };
        e.again = () => valuesAgain(e);
        entries.set(ov.id, e);
      }
      // A new forecast run (the NAS showed the old one while it fetched this): the frames
      // asked for come again, and are drawn again on the next render.
      if (ov.run && e.ov.run !== ov.run && e.data.size) { e.data.clear(); e.loaded.clear(); }
      e.ov = ov;
      return e;
    }

    // Times are only asked for for the overlays that are on: an overlay that is off
    // costs the NAS nothing.
    let asked = new Set(), askAgain = false; // what the list on its way asks times for
    function load(first = true) {
      if (loading) {
        // Switched on while a list is on its way that doesn't ask for it: asked again after.
        if ([...entries.values()].some((e) => e.on && !asked.has(e.ov.id))) askAgain = true;
        return loading;
      }
      const on = [...entries.values()].filter((e) => e.on).map((e) => e.ov.id);
      asked = new Set(on);
      loading = fetch(`api/overlays?times=${encodeURIComponent(on.join(","))}`)
        .then((res) => (res.ok ? res.json() : Promise.reject(new Error(res.statusText))))
        .then((data) => {
          const live = !period && t != null && t === startAt(barTimes()); // showing the latest
          skew = data.now - Date.now() / 1000;
          const ids = new Set(data.overlays.map((ov) => ov.id));
          for (const [id, e] of entries) {
            if (!ids.has(id)) { hide(e); entries.delete(id); } // out of season, or gone
          }
          for (const ov of data.overlays) entryFor(ov);
          const times = barTimes();
          if (times.length && !period && (t == null || live || !times.includes(t))) {
            // Showing the latest keeps showing the latest as new frames come in. The ice
            // chart's picked day leads only while nothing plays by the hour (radar, forecast).
            const hourly = active().some((e) => !isCal(e));
            const picker = t == null && !hourly && active().find((e) => e.ov.pickable);
            const outside = t != null && (t < times[0] || t > times[times.length - 1]);
            t = picker ? pickFor(picker) : t == null || live || outside ? startAt(times) : times[indexAt(times, t)];
          }
          for (const e of active()) {
            if (e.ov.pickable && e.dayBox) dayStatus(e);
          }
          render();
          // The menu is drawn again only when what it shows changed (not under a dragged slider).
          const shown = JSON.stringify(data.overlays.map((ov) => [ov.id, ov.title, ov.note, ov.error, ov.check, ov.info,
            Boolean(ov.loading), Boolean(ov.times?.length)]));
          if (shown !== menuShows) { menuShows = shown; onChange(); }
          // A day picker whose newest day is still being read on the NAS: asked again soon.
          // So is one whose picked day hasn't been read yet (it says how much ice it has once read).
          if (data.overlays.some((ov) => ov.info && entries.get(ov.id)?.on
              && (ov.info.latest_ice === null || dayPending(entries.get(ov.id))))) {
            clearTimeout(infoTimer);
            infoTimer = setTimeout(() => load(), 8000);
          }
          // A slow source (a summer of algae reports) is still being fetched on the NAS: the
          // list came without it, so the switch never waits; asked again until it is there.
          clearTimeout(slowTimer);
          if (data.overlays.some((ov) => ov.loading && entries.get(ov.id)?.on)) {
            slowTimer = setTimeout(() => { if (!document.hidden) load(); }, 3000);
          }
          // The first list shows which switches this browser had on; their times come next.
          return [...entries.values()].some((e) => e.on && !e.ov.times);
        })
        .catch((err) => { console.error("Overlays:", err); FerryAgain.later(load); return false; })
        .then((again) => {
          loading = null;
          const more = askAgain && [...entries.values()].some((e) => e.on && !asked.has(e.ov.id));
          askAgain = false;
          if ((again && first) || more) return load(false);
          scheduleRefresh();
          return undefined;
        });
      return loading;
    }

    function scheduleRefresh() {
      clearTimeout(refreshTimer);
      const on = [...entries.values()].filter((e) => e.on);
      if (!on.length) return;
      const every = Math.max(MIN_REFRESH, Math.min(...on.map((e) => e.ov.refresh || 600)));
      refreshTimer = setTimeout(() => { if (!document.hidden) load(); else scheduleRefresh(); }, every * 1000);
    }

    const shown = () => [...entries.values()].filter((e) => e.on && e.ov.times?.length);
    // Static layers (light pollution, the latest lightning) show their one picture whatever the time.
    const active = () => shown().filter((e) => !e.ov.static);
    const barTimes = () => (barInfo = computeBar()).times;

    // A day layer that also has a day picker (the sea ice chart, years of days) puts one
    // winter on the bar: the one of the day picked (or the add-on's suggestion, or the newest).
    const WINTER_FROM = 10; // November, as Date.getUTCMonth()
    function winterOf(ts) {
      const d = new Date(ts * 1000);
      const y = d.getUTCMonth() >= WINTER_FROM ? d.getUTCFullYear() : d.getUTCFullYear() - 1;
      return [Date.UTC(y, WINTER_FROM, 1) / 1000, Date.UTC(y + 1, 5, 1) / 1000];
    }
    function timesOf(e) {
      const times = e.ov.times || [];
      if (!e.ov.pickable || e.ov.static || !times.length) return times;
      const [a, b] = winterOf(pickFor(e));
      // Days the NAS couldn't read are skipped, so playing doesn't flash empty frames.
      const failed = e.ov.info?.failed || {};
      const win = times.filter((ts) => ts >= a && ts < b && !(String(ts) in failed && ts !== e.pick));
      return win.length ? win : times;
    }

    // Layers with days, months or years of their own (the ice chart, snow, climate, the algae
    // summer) go back in time with the player; the rest (radar, forecast) only have now.
    const isCal = (e) => !e.ov.static && (Boolean(e.ov.history) || e.ov.pickable || (e.ov.valid_for || 0) >= DAY);
    // Asked for any day of the period (snow, climate), not from the list of times.
    const histMode = (e) => Boolean(period && e.ov.history && e.ov.kind === "points");
    // A list layer's days, less those the NAS couldn't read.
    function listTimes(e) {
      const failed = e.ov.info?.failed || {};
      const times = e.ov.times || [];
      return Object.keys(failed).length ? times.filter((ts) => !(String(ts) in failed)) : times;
    }
    function layerTimeInfo(e) {
      if (e.ov.history && e.ov.kind === "points") {
        return { kind: "cal", from: e.ov.history.from, to: e.ov.history.to, prefer: e.ov.history.prefer || "day" };
      }
      if (isCal(e)) return { kind: "list", times: listTimes(e), cover: e.ov.valid_for || DAY, hold: e.ov.hold || 0 };
      return { kind: "live" };
    }
    function computeBar() {
      const act = active();
      if (!period) {
        const live = act.filter((e) => !isCal(e));
        return { times: union((live.length ? live : act).map(timesOf)), step: null };
      }
      return historyTimes(period, act.map(layerTimeInfo), now());
    }
    // Does a layer with a history have this step of the period? (Its records may start later.)
    function inHistory(e, ts, step = barInfo.step) {
      const h = e.ov.history;
      if (!h) return false;
      return ts >= (h.from?.[step] ?? h.from?.day ?? -Infinity) && ts <= h.to;
    }

    // The frame a layer shows at time tt, and how (see frameState): its own, held (an
    // earlier one standing in), near (a coarse step's nearest), latest (the newest readings
    // while the bar plays the radar or the forecast), or none.
    function frameOf(e, tt = t) {
      if (e.ov.static) return { ft: pickFor(e), state: "own" };
      if (tt == null) return { ft: null, state: "none" };
      if (period) {
        const step = barInfo.step || "day";
        if (histMode(e)) {
          if (!inHistory(e, tt, step) || e.hist?.empty.has(tt)) return { ft: null, state: "none" };
          return { ft: tt, state: e.hist?.failed.has(tt) ? "none" : "own" };
        }
        if (!isCal(e)) return frameState(e.ov.times || [], tt, { cover: e.ov.valid_for || 3600 });
        const near = step === "day" ? 0 : STEP_S[step] / 2;
        return frameState(listTimes(e), tt, { cover: e.ov.valid_for || DAY, hold: near ? 0 : e.ov.hold || 0, near });
      }
      const own = timesOf(e);
      // Playing the radar or the forecast, the snow or the ice shows its newest.
      const latestHold = isCal(e) && active().some((x) => !isCal(x));
      const r = frameState(own, tt, { cover: e.ov.valid_for || 3600, hold: latestHold ? Infinity : e.ov.hold || 0 });
      if (r.state === "held" && latestHold && r.ft === own[own.length - 1]) r.state = "latest";
      return r;
    }

    // --- frames ---

    function frameLayer(e, ft) {
      let layer = e.frames.get(ft);
      if (!layer) {
        const ov = e.ov;
        const b = ov.bounds;
        const opts = {
          pane: "weather", opacity: 0, tileSize: ov.tile_size, minZoom: ov.min_zoom, maxZoom: 19,
          maxNativeZoom: ov.max_zoom, keepBuffer: 1, className: "overlay-frame", attribution: ov.attribution,
          ...(b ? { bounds: L.latLngBounds([b[0], b[1]], [b[2], b[3]]) } : {}),
          // A tile drawn here may wait for something (the ice chart for the chart's water):
          // asked for again a few times, a little later each time (again.js).
          ...(ov.kind === "local" ? { againMs: [3000, 6000, 9000, 12000, 15000, 18000] } : {}),
        };
        // A new way of drawing (rev) gets new tile addresses, so the browser's cache is skipped.
        const url = `api/overlay/${ov.id}/${ft}/{z}/{x}/{y}.png${ov.rev ? `?r=${ov.rev}` : ""}`;
        layer = (ov.sea ? seaTiles(url, opts, ov) : L.tileLayer(url, opts)).addTo(map);
        // Quick frames (the radar) melt into each other over the whole step instead of
        // jumping: the new one fades in over the old one (see showTiles), and the old
        // one goes at once when it has.
        const box = layer.getContainer?.();
        if (box && (ov.frame_ms || 500) <= 600) box.style.transition = `opacity ${Math.round((ov.frame_ms || 500) * 0.95)}ms linear`;
        e.frames.set(ft, layer);
      }
      return layer;
    }

    // A tiles overlay cut to the sea (sea: true, the algae map): each tile drawn on a canvas,
    // recoloured by its renderer's recolour(ImageData) if it has one, and cleared where the
    // drawn chart has no water (FerryFields.cutTileToWater). Past the source's deepest zoom
    // the tile is cut from its ancestor's picture, so the coast stays sharp however close.
    const SEA_RETRY_MS = 15000;
    const pictures = new Map(); // url -> { p: Promise<canvas|null>, img, users: Set<layer> }, the recoloured source tiles
    function picture(src, id, user) {
      let entry = pictures.get(src);
      if (!entry) {
        const img = new Image();
        entry = { img, users: new Set(), done: false };
        entry.p = new Promise((resolve) => {
          entry.resolve = resolve;
          img.onload = () => {
            entry.done = true;
            const c = document.createElement("canvas");
            c.width = img.naturalWidth;
            c.height = img.naturalHeight;
            const cx = c.getContext("2d", { willReadFrequently: true });
            cx.drawImage(img, 0, 0);
            const recolour = renderers[id]?.recolour;
            if (recolour) {
              const data = cx.getImageData(0, 0, c.width, c.height);
              recolour(data);
              cx.putImageData(data, 0, 0);
            }
            entry.img = null;
            resolve(c);
          };
          // Not kept: asked for again, a tile still being drawn on the NAS may come later.
          img.onerror = () => { entry.done = true; entry.img = null; if (pictures.get(src) === entry) pictures.delete(src); resolve(null); };
        });
        img.src = src;
        pictures.set(src, entry);
        for (const k of pictures.keys()) {
          if (pictures.size <= 64) break;
          if (pictures.get(k).done) pictures.delete(k);
          else break;
        }
      }
      entry.users.add(user);
      return entry.p;
    }
    // A frame switched off or let go: the pictures only it was still waiting for are dropped
    // (the browser stops fetching them) and not drawn.
    function dropPictures(user) {
      for (const [src, entry] of pictures) {
        if (!entry.users.delete(user) || entry.done || entry.users.size) continue;
        entry.img.onload = entry.img.onerror = null;
        entry.img.src = "";
        entry.done = true;
        entry.resolve(null);
        pictures.delete(src);
      }
    }
    function seaTiles(url, opts, ov) {
      const native = ov.max_zoom;
      const dayOf = (url.match(/\/overlay\/[^/]+\/(\d+)\//) || [])[1];
      let gone = false;
      const Layer = L.GridLayer.extend({
        onRemove(map) {
          gone = true;
          dropPictures(this);
          L.GridLayer.prototype.onRemove.call(this, map);
        },
        createTile(coords, done) {
          const tile = document.createElement("canvas");
          const px = Math.min(3, Math.ceil(window.devicePixelRatio || 1)) * opts.tileSize;
          tile.width = tile.height = px;
          const draw = async () => {
            const d = 2 ** Math.max(0, coords.z - native), z = coords.z - Math.log2(d);
            const sx = Math.floor(coords.x / d), sy = Math.floor(coords.y / d);
            const src = await picture(url.replace("{z}", z).replace("{x}", sx).replace("{y}", sy), ov.id, this);
            if (gone) return "none";
            const ctx = tile.getContext("2d");
            ctx.clearRect(0, 0, px, px);
            if (!src) {
              // Nothing from a day the NAS has read: no ice there. Otherwise maybe not yet.
              const read = entries.get(ov.id)?.ov.info?.read;
              return read && dayOf in read ? "none" : "missing";
            }
            const part = src.width / d;
            const paint = () => {
              ctx.imageSmoothingEnabled = d > 1;
              ctx.drawImage(src, (coords.x - sx * d) * part, (coords.y - sy * d) * part, part, part, 0, 0, px, px);
            };
            paint();
            const cut = typeof FerryFields !== "undefined" && FerryFields.cutTileToWater;
            const state = cut ? await cut(ctx, px, coords.z, coords.x, coords.y) : "none";
            // The sea ice (a day layer played through) shows uncut while the coast is still
            // coming, rather than a blank frame; it is cut when drawn again.
            if (state === "pending" && ov.pickable && !gone) { ctx.clearRect(0, 0, px, px); paint(); }
            return state;
          };
          // A picture that couldn't be had is asked for again (again.js): the app was away, or
          // the day's chart is still being downloaded there.
          const show = () => draw().then((state) => {
            done(state === "missing" ? new Error("no picture") : null, tile);
            // Chart data still downloading there: drawn again when it may have come.
            const again = (n) => setTimeout(() => {
              if (!gone && tile.isConnected) draw().then((st) => { if (st === "pending" && n < 8) again(n + 1); });
            }, (ov.pickable ? 3000 : SEA_RETRY_MS) * Math.min(4, n));
            if (state === "pending") again(1);
          }, (err) => done(err, tile));
          tile._again = show;
          show();
          return tile;
        },
      });
      const { maxNativeZoom, ...rest } = opts;
      return new Layer(rest);
    }

    // Frames other than the one showing, the one coming in and the next are let go.
    function trim(e, keep) {
      for (const [ft, layer] of e.frames) {
        if (!keep.includes(ft)) { layer.remove(); e.frames.delete(ft); }
      }
    }

    // ahead: the frames coming next while playing, which load out of sight.
    function showTiles(e, ft, ahead = [], held = false) {
      if (ft == null) { trim(e, []); e.current = e.visible = null; return; }
      const layer = frameLayer(e, ft);
      e.current = ft;
      // A frame standing in for a day without one is greyed (and named under the bar).
      layer.getContainer?.()?.classList.toggle("ov-held", held);
      // The frame on screen stays until the new one has its tiles, then they swap.
      // Quick frames (the radar) fade: the new one fades in over the old one, which only
      // then goes. Fading both at once made the rain blink between frames (two half-seen
      // frames show less than one whole one).
      const fade = (e.ov.frame_ms || 500) <= 600 ? Math.round((e.ov.frame_ms || 500) * 0.95) : 0;
      const reveal = () => {
        if (e.current !== ft || !e.on) return;
        if (fade) layer.bringToFront?.();
        layer.setOpacity(e.opacity);
        // (whatever frame is on screen by then stays: the play may have moved on)
        const hideOld = () => {
          if (!e.on) return;
          for (const [other, l] of e.frames) if (other !== e.visible) l.setOpacity(0);
          trim(e, [e.visible, e.current, ...ahead]);
        };
        const fading = fade && e.visible != null && e.visible !== ft;
        e.visible = ft;
        if (fading) setTimeout(hideOld, fade);
        else hideOld();
        trim(e, [ft, ...ahead, ...(fade ? [...e.frames.keys()].filter((k) => e.frames.get(k).options.opacity > 0) : [])]);
      };
      if (e.visible === ft || !layer.isLoading()) reveal();
      else layer.once("load", reveal);
      for (const a of ahead) if (a !== ft) frameLayer(e, a); // loads out of sight
      // (a frame still fading out stays until it has)
      trim(e, [ft, ...ahead, e.visible, ...[...e.frames.keys()].filter((k) => e.frames.get(k).options.opacity > 0)]);
    }

    function pointsData(e, ft) {
      if (!e.data.has(ft)) {
        // Switched off, the requests still on their way are dropped (see hide).
        const ctl = e.abort || (e.abort = new AbortController());
        const got = fetch(`api/overlay/${e.ov.id}/${ft}${e.ov.run ? `?run=${e.ov.run}` : ""}`, { signal: ctl.signal })
          .then((res) => (res.ok ? res.json() : null))
          .catch(() => null)
          .then((data) => {
            if (ctl.signal.aborted) return data;
            e.loaded.add(ft);
            if (!data && e.data.get(ft) === got) {
              e.data.delete(ft);
              FerryAgain.later(e.again);
            }
            return data;
          });
        e.data.set(ft, got);
        for (const old of e.data.keys()) {
          if (e.data.size <= 4) break;
          if (old !== ft) { e.data.delete(old); e.loaded.delete(old); }
        }
      }
      return e.data.get(ft);
    }

    // --- a period's frames of a layer with a history, asked for a month at a time ---

    const HIST_CHUNK = 31; // frames per request (the NAS takes up to 62)
    const HIST_KEEP = 4; // requests' answers kept per layer
    const histKey = () => `${period ? `${period.from}-${period.to}` : ""}|${barInfo.step}`;
    function histOf(e) {
      if (!e.hist || e.hist.key !== histKey()) {
        e.hist = { key: histKey(), chunks: new Map(), index: new Map(), frames: new Map(), empty: new Set(), failed: new Set() };
      }
      return e.hist;
    }
    // One frame of an answer: the stations with a value that day (as a points run's frame).
    function buildFrame(run, j) {
      const nf = run.fields.length, row = run.values[j] || [], keys = run.info?.keys || [], names = run.info?.names || [];
      const points = [], k2 = [], n2 = [];
      for (let i = 0; i < run.points.length; i++) {
        const vals = row.slice(i * nf, i * nf + nf);
        if (vals.every((v) => v == null)) continue;
        points.push([run.points[i][0], run.points[i][1], ...vals]);
        k2.push(keys[i]);
        n2.push(names[i]);
      }
      return { time: run.times[j], step: run.step, fields: run.fields, points, info: { ...run.info, keys: k2, names: n2 } };
    }
    function histData(e, ft) {
      const h = histOf(e);
      if (h.frames.has(ft)) return Promise.resolve(h.frames.get(ft));
      const got = h.index.get(ft);
      if (got) {
        const frame = buildFrame(got[0], got[1]);
        h.frames.set(ft, frame);
        for (const k of h.frames.keys()) { if (h.frames.size <= 40) break; if (k !== ft) h.frames.delete(k); }
        return Promise.resolve(frame);
      }
      const own = barInfo.times.filter((ts) => inHistory(e, ts));
      const i = own.indexOf(ft);
      if (i < 0) return Promise.resolve(null);
      const start = Math.floor(i / HIST_CHUNK) * HIST_CHUNK;
      const days = own.slice(start, start + HIST_CHUNK);
      let c = h.chunks.get(days[0]);
      if (!c) {
        const ctl = e.abort || (e.abort = new AbortController());
        const step = barInfo.step;
        c = fetch(`api/overlay-history/${e.ov.id}?step=${step}&days=${days.map((ts) => Math.round(ts / DAY)).join(",")}`, { signal: ctl.signal })
          .then((res) => (res.ok ? res.json() : Promise.reject(new Error(res.statusText))))
          .then((run) => {
            if (ctl.signal.aborted || e.hist !== h) return;
            run.times.forEach((ts, j) => {
              h.index.set(ts, [run, j]);
              const row = run.values[j] || [];
              if (!row.some((v) => v != null)) h.empty.add(ts);
            });
            renderLanes(true);
          })
          .catch((err) => {
            if (ctl.signal.aborted || e.hist !== h) return;
            console.error(`${e.ov.title} history:`, err);
            for (const ts of days) h.failed.add(ts);
            renderLanes(true);
            FerryAgain.later(e.again);
          });
        h.chunks.set(days[0], c);
        // Only the newest few answers are kept (a winter of snow is a few MB).
        for (const k of h.chunks.keys()) {
          if (h.chunks.size <= HIST_KEEP) break;
          if (k === days[0]) continue;
          h.chunks.delete(k);
          for (const [ts, [run]] of h.index) {
            if (run.times[0] === k) { h.index.delete(ts); h.frames.delete(ts); }
          }
        }
      }
      return c.then(() => histData2(h, ft));
    }
    const histData2 = (h, ft) => {
      if (h.frames.has(ft)) return h.frames.get(ft);
      const got = h.index.get(ft);
      if (!got) return null;
      const frame = buildFrame(got[0], got[1]);
      h.frames.set(ft, frame);
      return frame;
    };
    // While playing, the next month's answer is asked for before it's needed.
    function histAhead(e, ft) {
      const own = barInfo.times.filter((ts) => inHistory(e, ts));
      const i = own.indexOf(ft);
      if (i >= 0 && i + 10 < own.length) histData(e, own[i + 10]);
    }

    const dataFor = (e, ft) => (histMode(e) ? histData(e, ft) : pointsData(e, ft));

    // The values a layer is missing because they couldn't be fetched, again (again.js).
    async function valuesAgain(e) {
      if (!e.on || e.ft == null) return;
      if (histMode(e)) {
        const h = histOf(e);
        for (const first of h.chunks.keys()) if (h.failed.has(first)) h.chunks.delete(first);
        h.failed.clear();
      }
      if (await dataFor(e, e.ft)) render();
    }

    function showPoints(e, ft, nextFt, look = {}) {
      const id = histMode(e) ? `h${barInfo.step}:${ft}` : `r:${ft}`;
      e.current = id;
      if (!e.group) {
        e.group = L.layerGroup().addTo(map);
        map.attributionControl?.addAttribution(e.ov.attribution);
      }
      if (ft == null) { e.group.clearLayers(); renderers[e.ov.id]?.hide?.(); return; }
      const style = styles[e.ov.id] || { mode: "colour", cut: null };
      if (style.mode === "hidden") { e.group.clearLayers(); renderers[e.ov.id]?.hide?.(); return; }
      dataFor(e, ft).then((data) => {
        if (e.current !== id || !e.on || !e.group) return;
        e.group.clearLayers();
        if (data) {
          (renderers[e.ov.id] || defaultRenderer).draw(e.group, data, {
            opacity: e.opacity, canvas, map, style, state: look.state || "own", step: data.step || barInfo.step || null,
          });
        } else {
          renderers[e.ov.id]?.hide?.();
        }
        renderLegend();
      });
      if (nextFt != null) dataFor(e, nextFt);
      if (playing && histMode(e)) histAhead(e, ft);
    }

    function hide(e) {
      trim(e, []);
      e.current = e.visible = null;
      e.state = "none";
      if (e.abort) { e.abort.abort(); e.abort = null; e.data.clear(); e.loaded.clear(); e.hist = null; }
      if (e.group) {
        e.group.remove();
        e.group = null;
        map.attributionControl?.removeAttribution(e.ov.attribution);
        renderers[e.ov.id]?.hide?.();
      }
    }

    function ready(e, ft) {
      if (ft == null) return true;
      if (histMode(e)) { const h = histOf(e); return h.index.has(ft) || h.failed.has(ft); }
      if ((styles[e.ov.id] || {}).mode === "hidden") return true;
      if (e.ov.kind === "points") return e.loaded.has(ft);
      if (e.ov.static) return true;
      const layer = e.frames.get(ft);
      return Boolean(layer) && !layer.isLoading();
    }

    // --- the time bar ---

    // A static layer's day: the newest, or one picked under its switch (the ice chart),
    // or the one the add-on suggests (last winter's while the newest has no ice).
    function pickFor(e) {
      const times = e.ov.times, latest = times[times.length - 1];
      if (e.pick != null && times.includes(e.pick)) return e.pick;
      const d = e.ov.info?.default;
      return d != null && times.includes(d) ? d : latest;
    }

    const dayText = (ts, opts = { weekday: "short", day: "numeric", month: "short", year: "numeric" }) =>
      new Date(ts * 1000).toLocaleDateString("en-GB", { timeZone: "UTC", ...opts });
    const isoDay = (ts) => new Date(ts * 1000).toISOString().slice(0, 10);

    // A picked day the NAS hasn't read (or failed to read) yet.
    function dayPending(e) {
      const info = e.ov.info || {};
      if (!info.read || !e.ov.times?.length) return false;
      const d = String(pickFor(e));
      return !(d in info.read) && !(d in (info.failed || {}));
    }

    // Under a pickable layer's switch: the day shown, a date field, and Newest / Last winter.
    function dayControl(e) {
      const box = document.createElement("div");
      box.className = "ov-days";
      const times = e.ov.times || [];
      if (!times.length) return box;
      const info = e.ov.info || {};
      const latest = times[times.length - 1];
      const status = document.createElement("p");
      status.className = "small ov-days-status";
      const row = document.createElement("div");
      row.className = "ov-days-row";
      const input = document.createElement("input");
      input.type = "date";
      input.min = isoDay(times[0]);
      input.max = isoDay(latest);
      input.setAttribute("aria-label", `${e.ov.title} day`);
      const choose = (ts, how) => {
        e.pick = ts;
        // A layer on the time bar moves the player there: the newest to the latest, another
        // day into its winter (with every other layer that is on).
        if (!e.ov.static) {
          if (how === "newest") { setPeriod(null); setTime(ts); }
          else goTo(ts);
        } else render();
        dayStatus(e);
        // Its tiles start the read on the NAS: asked again shortly for how it went.
        if (dayPending(e)) { clearTimeout(infoTimer); infoTimer = setTimeout(() => load(), 6000); }
      };
      input.addEventListener("change", () => {
        if (!input.value) return;
        const want = Date.parse(`${input.value}T00:00:00Z`) / 1000;
        // The nearest day the service has (it may skip some).
        let best = times[0];
        for (const d of times) if (Math.abs(d - want) < Math.abs(best - want)) best = d;
        choose(best);
      });
      const button = (label, ts) => {
        const b = document.createElement("button");
        b.type = "button";
        b.className = "chip-btn";
        b.textContent = label;
        b.dataset.day = ts ?? "";
        b.addEventListener("click", () => choose(ts, label === "Newest" ? "newest" : ""));
        return b;
      };
      row.append(input, button("Newest", latest), button("Last winter", info.peak ?? null));
      box.append(status, row);
      e.dayBox = { status, input, buttons: [...row.querySelectorAll("button")] };
      dayStatus(e);
      return box;
    }

    // The line under a day picker: the day shown and how much ice it has. Kept up to date as
    // the time bar moves, without drawing the menu again.
    function dayStatus(e) {
      const box = e.dayBox;
      const times = e.ov.times || [];
      if (!box || !box.status.isConnected || !times.length) return;
      const info = e.ov.info || {};
      const shownDay = pickFor(e), latest = times[times.length - 1];
      let text = `Showing ${dayText(shownDay)}`;
      if (shownDay === latest) text += " (the newest chart)";
      else if (info.latest_ice === false) text += `. The newest chart (${dayText(latest, { day: "numeric", month: "short" })}) has no ice yet.`;
      // How much ice that day's chart has, once read on the NAS, or why it couldn't be.
      const read = info.read?.[String(shownDay)], failed = info.failed?.[String(shownDay)];
      let problem = false;
      if (read) {
        const [share, cm] = read;
        text += share > 0
          ? `: ice on ${share >= 0.01 ? Math.round(share * 100) : "under 1"} % of the sea${cm ? `, up to ${cm} cm thick` : ""}.`
          : ": no ice in this chart.";
      } else if (failed) {
        text += `. Couldn't read it: ${failed}`;
        problem = true;
      } else if (info.read) {
        text += " (reading it…)";
      }
      box.status.textContent = text;
      box.status.classList.toggle("problem", problem);
      box.input.value = isoDay(shownDay);
      for (const b of box.buttons) {
        b.disabled = b.dataset.day === "" || (Number(b.dataset.day) === shownDay && (b.textContent !== "Newest" || !period));
      }
    }

    // Where the bar starts: the time nearest now, but for the radar its newest real frame,
    // not the first forecast one a few minutes after it.
    function startAt(times) {
      const s = startTime(times, now());
      const real = Math.max(0, ...active().map((e) => e.ov.forecast_from || 0));
      return real && s > real && now() - real < 1800 && times.includes(real) ? real : s;
    }

    function nextTime(times) {
      const i = indexAt(times, t);
      return times.length > 1 ? times[(i + 1) % times.length] : null;
    }

    function render() {
      const times = barTimes();
      // A period's bar keeps its time on one of its steps.
      if (period && times.length && (t == null || !times.includes(t))) t = times[indexAt(times, t ?? times[0])];
      styles = shareGround(shown().filter((e) => e.ov.surface).map((e) => ({
        id: e.ov.id, surface: e.ov.surface, lines: e.ov.lines, want: e.want, order: e.order,
      })));
      // The next frames load out of sight only while playing: a paused bar (an algae
      // summer shown at its last day) doesn't fetch and draw a second, unseen map. A few
      // frames ahead, so one slow fetch (the radar's come from FMI through the NAS) doesn't
      // halt the play at every frame of the first round.
      const next = playing && times.length ? nextTime(times) : null;
      const ahead = [];
      if (next != null) {
        const i = indexAt(times, t);
        const most = Math.max(AHEAD_FRAMES, ...active().map(aheadFor));
        for (let k = 1; k <= Math.min(most, times.length - 1); k++) ahead.push(times[(i + k) % times.length]);
      }
      for (const e of entries.values()) {
        if (!e.on || !e.ov.times?.length) { hide(e); continue; }
        const f = frameOf(e, t);
        const nft = e.ov.static || next == null ? null : frameOf(e, next).ft;
        // Tiles only: a points layer keeps one answer ahead (they come whole and quick).
        const afts = e.ov.static || e.ov.kind === "points" ? [] : [...new Set(ahead.map((tt) => frameOf(e, tt).ft))]
          .filter((x) => x != null && x !== f.ft).slice(0, e.ov.kind === "local" ? 1 : aheadFor(e));
        e.state = f.state;
        e.ft = f.ft;
        // A picker's day follows the bar.
        if (e.ov.pickable && !e.ov.static && f.ft != null && e.pick !== f.ft) { e.pick = f.ft; dayStatus(e); }
        if ((styles[e.ov.id] || {}).mode === "hidden" && e.ov.kind !== "points") { showTiles(e, null); continue; }
        if (e.ov.kind === "points") showPoints(e, f.ft, nft, f);
        else showTiles(e, f.ft, afts, f.state === "held");
      }
      renderBar(times);
      renderLegend();
      for (const e of active()) renderers[e.ov.id]?.sync?.(control);
    }

    // What the bar says now, the period button, the lanes and the line under them.
    function renderBar(times = barTimes()) {
      const free = !strip || !strip.hidden;
      const cal = active().some(isCal);
      const show = (times.length > 1 || (period && times.length > 0)) && free;
      bar.hidden = !show;
      renderTuck();
      if (!show) { pause(); closePeriods(); return; }
      const i = indexAt(times, t);
      const n = Math.max(1, times.length - 1);
      range.max = String(times.length - 1);
      range.value = String(i);
      range.style.setProperty("--p", `${(i / n) * 100}%`);
      bar.classList.toggle("is-past", Boolean(period));
      if (period) {
        const snapshot = active().some((e) => (e.ov.history?.what === "snapshot" || (isCal(e) && !e.ov.history)) && e.state !== "none");
        clockEl.textContent = stepLabel(t, barInfo.step, snapshot, bar.clientWidth > 0 && bar.clientWidth < 440);
        relEl.textContent = "";
        bar.classList.remove("is-forecast");
      } else {
        const label = timeLabel(t, now(), active().every((e) => (e.ov.valid_for || 0) >= DAY));
        clockEl.textContent = label.clock;
        const forecast = !label.daily && active().some((e) => e.ov.forecast_from && t > e.ov.forecast_from);
        relEl.textContent = forecast ? `${label.rel} · forecast` : label.rel;
        bar.classList.toggle("is-forecast", forecast);
      }
      renderTuck();
      periodBtn.hidden = !cal;
      periodBtn.textContent = `${period ? periodLabel(period) : "Latest"} ▾`;
      speedBtn.textContent = `${speed === 0.5 ? "½" : speed}×`;
      renderDays(times);
      renderLanes();
      renderStatus();
      bar.querySelector('[data-step="-1"]').disabled = i === 0;
      bar.querySelector('[data-step="1"]').disabled = i === times.length - 1;
      if (!periodsEl.hidden) syncPeriods();
    }

    // One thin lane per layer under the slider: solid where it has its own frames, dotted
    // where an earlier one is held or the nearest stands in, empty where it has nothing.
    let lanesShown = "";
    function renderLanes(force = false) {
      const times = barInfo.times;
      const layers = active().filter((e) => e.ov.times?.length);
      const states = layers.map((e) => times.map((ts) => frameOf(e, ts).state));
      const gaps = states.some((row) => row.some((st) => st !== "own"));
      const want = times.length > 1 && (layers.length > 1 || gaps);
      const key = `${want}|${times.length}|${times[0]}|${layers.map((e) => `${e.ov.id}:${e.ov.color}`).join()}|${states.map((r) => r.join("")).join("/")}`;
      if (!force && key === lanesShown) return;
      lanesShown = key;
      lanesEl.hidden = !want;
      if (!want) return;
      const dpr = Math.min(2, window.devicePixelRatio || 1);
      const w = Math.max(40, lanesEl.clientWidth || 300), lane = 3, gap = 2;
      const h = layers.length * (lane + gap);
      lanesEl.width = Math.round(w * dpr);
      lanesEl.height = Math.round(h * dpr);
      lanesEl.style.height = `${h}px`;
      const ctx = lanesEl.getContext("2d");
      ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
      ctx.clearRect(0, 0, w, h);
      const n = Math.max(1, times.length - 1), cell = w / n;
      layers.forEach((e, k) => {
        const y = k * (lane + gap);
        ctx.fillStyle = e.ov.color || "#94a3b8";
        ctx.globalAlpha = 0.18;
        ctx.fillRect(0, y, w, lane);
        states[k].forEach((st, j) => {
          if (st === "none") return;
          const x0 = Math.max(0, (j - 0.5) * cell), x1 = Math.min(w, (j + 0.5) * cell);
          if (st === "own" || st === "latest") {
            ctx.globalAlpha = 1;
            ctx.fillRect(x0, y, Math.max(1, x1 - x0), lane);
          } else { // held or near: dotted
            ctx.globalAlpha = 0.9;
            for (let x = x0; x < x1; x += 4) ctx.fillRect(x, y, Math.min(2, x1 - x), lane);
          }
        });
      });
      ctx.globalAlpha = 1;
      lanesEl.title = layers.map((e) => e.ov.title).join(", ");
    }

    // Under the lanes: the layers not showing their own frame for this moment, and why.
    function renderStatus() {
      const out = [];
      for (const e of active()) {
        const text = statusText(e);
        // A layer with its scale on the map says it there, by its scale (ben's ask).
        if (text && !inLegend(e)) out.push(`<span><i style="background:${esc(e.ov.color || "#94a3b8")}"></i>${esc(e.ov.title)}: ${esc(text)}</span>`);
      }
      const html = out.join("");
      statusEl.hidden = !html;
      if (statusEl.innerHTML !== html) statusEl.innerHTML = html;
      renderLegend();
    }

    // Why a layer isn't showing its own frame for this moment ("" when it is).
    function statusText(e) {
        if (!e.ov.times?.length) return "";
        const st = e.state, ft = e.ft;
        const style = styles[e.ov.id];
        let text = "";
        if (style?.mode === "hidden") {
          const by = entries.get(style.by)?.ov.title;
          text = `hidden: ${by || "another layer"} colours the same ${e.ov.surface === "land" ? "land" : "sea"}`;
        } else if (st === "held") text = `from ${dayLabel(ft)} (none for this day)`;
        else if (st === "near") text = `nearest, ${dayLabel(ft)}`;
        else if (st === "latest" && dayStart(ft) !== dayStart(t)) text = `latest, ${dayLabel(ft, { year: false })}`;
        else if (st === "none") {
          if (period && !isCal(e)) text = "only recent hours and the forecast";
          else if (histMode(e) && e.hist?.failed.has(t)) text = "couldn't load this time";
          else if (histMode(e) && e.hist?.empty.has(t)) text = "no readings then";
          else if (histMode(e) && !inHistory(e, t)) text = "no records this far back";
          else text = "nothing for this time";
        }
        return text;
    }

    // Day names under the slider where each day starts, like Windy's timeline; months over
    // weeks, years over years.
    let daysShown = "";
    function renderDays(times) {
      const key = `${times[0]}:${times[times.length - 1]}:${times.length}`;
      if (key === daysShown) return;
      daysShown = key;
      const marks = [];
      let last = "";
      const span = times[times.length - 1] - times[0];
      const years = span > 400 * DAY, months = span > 20 * DAY;
      times.forEach((ts, i) => {
        const d = new Date(ts * 1000);
        const unit = years ? `${d.getUTCFullYear()}` : months ? `${d.getUTCFullYear()}-${d.getUTCMonth()}` : d.toDateString();
        if (unit !== last) {
          marks.push([i, years ? String(d.getUTCFullYear()) : months ? MONTHS[d.getUTCMonth()]
            : d.toLocaleDateString("en-GB", { weekday: "short", day: "numeric" })]);
          last = unit;
        }
      });
      const n = Math.max(1, times.length - 1);
      // Too many to name (three weeks of daily snow, a century of years): every few.
      let shown = marks;
      if (marks.length > 9) {
        const every = Math.ceil(marks.length / 6);
        shown = marks.filter((m, k) => (marks.length - 1 - k) % every === 0)
          .map(([i, text]) => [i, years || months ? text : new Date(times[i] * 1000).toLocaleDateString("en-GB", { day: "numeric", month: "short" })]);
      }
      // None closer than a label's width: a short first month (the ice chart's twice-weekly
      // November) gives way to the next.
      // A label is about 40 px wide whatever the bar's width (a phone's is narrow).
      const gap = daysEl.clientWidth > 120 ? Math.max(0.075, 44 / daysEl.clientWidth) : 0.12;
      const kept = [];
      for (const m of shown) {
        const prev = kept[kept.length - 1];
        if (prev && (m[0] - prev[0]) / n < gap) { if (kept.length === 1) kept[0] = m; continue; }
        kept.push(m);
      }
      shown = kept;
      daysEl.replaceChildren(...(shown.length > 1 || times.length > 12 ? shown : []).map(([i, text]) => {
        const span = document.createElement("span");
        span.textContent = text;
        span.style.left = `${(i / n) * 100}%`;
        return span;
      }));
      daysEl.hidden = !daysEl.children.length;
    }

    let picker = null; // the value popup from a tap on the map
    function setTime(ts) {
      // A value read off the map for another time would be stale (and covers the map).
      if (ts !== t && picker && map.hasLayer(picker)) map.closePopup(picker);
      t = ts;
      render();
    }

    function step(by) {
      const times = barTimes();
      if (!times.length) return;
      const i = Math.max(0, Math.min(times.length - 1, indexAt(times, t) + by));
      setTime(times[i]);
    }

    // --- periods: where the player goes back to ---

    // Earliest day any layer that is on has, for the period choices.
    function earliest() {
      const firsts = active().filter(isCal).map((e) => (e.ov.history
        ? Math.min(...Object.values(e.ov.history.from || {}))
        : listTimes(e)[0])).filter((v) => v != null && Number.isFinite(v));
      return firsts.length ? Math.min(...firsts) : now() - 365 * DAY;
    }

    function setPeriod(p, at = null) {
      pause();
      period = p;
      if (p) {
        const times = barTimes();
        t = times.length ? times[indexAt(times, at ?? t ?? times[0])] : null;
        if (at == null && t != null && (t < times[0] || t > times[times.length - 1])) t = times[0];
      } else {
        const times = barTimes();
        t = times.length ? startAt(times) : null;
        const picker = active().find((e) => e.ov.pickable);
        if (picker && !active().some((e) => !isCal(e))) t = pickFor(picker);
      }
      render();
      onPeriod();
    }

    // Go to a moment: within the period if it has it, else into its winter (or year), or
    // with want = "month" | "year" a period stepping that way (a month's or a year's climate).
    function goTo(ts, { step: want = null } = {}) {
      pause();
      const inside = period && ts >= period.from && ts <= Math.min(period.to, now()) && (!want || barInfo.step === want);
      if (!inside) {
        const [y, m, d] = parts(ts);
        if (want === "year") {
          const first = parts(earliest())[0];
          const last = parts(now())[0] - (m > parts(now())[1] || (m === parts(now())[1] && d > parts(now())[2]) ? 1 : 0);
          period = yearsPeriod(first, Math.max(first, last), m, d);
        } else if (want === "month") {
          period = yearPeriod(y, "month");
        } else {
          period = winterPeriod(ts);
          if (want) period.step = want;
        }
      }
      const times = barTimes();
      t = times.length ? times[indexAt(times, ts)] : null;
      render();
      onPeriod();
    }

    // Back to the latest (the "Newest" and "Back to now" buttons).
    const live = () => { if (period) setPeriod(null); };

    function onPeriod() {
      for (const e of active()) if (e.ov.pickable && e.dayBox) dayStatus(e);
    }

    function setStep(stepName) {
      if (!period) return;
      period = { ...period, step: stepName };
      // Every year: on the day the bar shows now.
      if (stepName === "year" && period.kind !== "years" && t != null) {
        const [, m, d] = parts(t);
        const first = parts(earliest())[0];
        period = yearsPeriod(first, parts(now())[0] - 1, m, d);
      }
      const at = t;
      const times = barTimes();
      t = times.length ? times[indexAt(times, at ?? times[0])] : null;
      render();
    }

    // The period panel above the bar.
    function closePeriods() {
      periodsEl.hidden = true;
      periodBtn.setAttribute("aria-expanded", "false");
    }
    function openPeriods() {
      pause();
      buildPeriods();
      periodsEl.hidden = false;
      periodBtn.setAttribute("aria-expanded", "true");
    }
    function buildPeriods() {
      const first = Math.max(1700, parts(earliest())[0]);
      const nowY = parts(now())[0];
      const curWinter = winterPeriod(now());
      const thisWinterY = curWinter.kind === "winter" ? curWinter.year : nowY;
      const years = [];
      for (let y = nowY; y >= first; y--) years.push(y);
      const opt = (y, label) => `<option value="${y}">${esc(label)}</option>`;
      const winters = years.filter((y) => y <= thisWinterY).map((y) => opt(y, `${y}–${String(y + 1).slice(2)}`)).join("");
      const yearsOpts = years.map((y) => opt(y, String(y))).join("");
      const iso = (ts) => new Date(ts * 1000).toISOString().slice(0, 10);
      const cover = active().filter(isCal).map((e) => {
        const h = e.ov.history;
        let text;
        if (h) {
          const d0 = h.from?.day, m0 = h.from?.month;
          text = m0 != null && d0 != null && m0 < d0 - 400 * DAY
            ? `days since ${parts(d0)[0]}, months since ${parts(m0)[0]}` : `since ${dayLabel(d0 ?? m0, { weekday: false })}`;
        } else {
          const lt = listTimes(e);
          text = lt.length ? `${dayLabel(lt[0], { weekday: false })} – ${dayLabel(lt[lt.length - 1], { weekday: false })}` : "nothing yet";
        }
        return `<li><i style="background:${esc(e.ov.color || "#94a3b8")}"></i>${esc(e.ov.title)}: ${esc(text)}</li>`;
      }).join("");
      const tt = t ?? now();
      periodsEl.innerHTML = `<div class="tbp-head"><strong>Play through</strong><button type="button" class="tbp-close" aria-label="Close">×</button></div>
        <div class="tbp-chips">
          <button type="button" data-preset="latest">Latest</button>
          <button type="button" data-preset="this">This winter</button>
          <button type="button" data-preset="last">Last winter</button>
        </div>
        <label class="tbp-row"><span>A winter</span><select data-pick="winter">${winters}</select></label>
        <label class="tbp-row"><span>A year</span><select data-pick="year">${yearsOpts}</select></label>
        <div class="tbp-row"><span>From</span><input type="date" data-pick="from" min="${iso(utc(first, 0, 1))}" max="${iso(now())}" value="${iso(period?.from ?? tt - 30 * DAY)}">
          <span>to</span><input type="date" data-pick="to" min="${iso(utc(first, 0, 1))}" max="${iso(now())}" value="${iso(Math.min(period?.to ?? tt, now()))}"></div>
        <div class="tbp-label">Step</div>
        <div class="segmented tbp-steps" role="group" aria-label="Step">
          <button type="button" data-step="auto">Auto</button><button type="button" data-step="day">Day</button><button type="button" data-step="week">Week</button><button type="button" data-step="month">Month</button><button type="button" data-step="year">Year</button>
        </div>
        <p class="tbp-note"></p>
        <div class="tbp-label">Speed</div>
        <div class="segmented tbp-speeds" role="group" aria-label="Speed">${[0.5, 1, 2, 4].map((v) => `<button type="button" data-speed="${v}">${v === 0.5 ? "½" : v}×</button>`).join("")}</div>
        ${cover ? `<div class="tbp-label">What the layers have</div><ul class="tbp-cover">${cover}</ul>` : ""}
        <p class="tbp-note small">Each layer shows its own day, month or year; one without a frame for a day shows its last one greyed for a while (named under the bar). The thin lanes under the slider show where each has its own frames.</p>`;
      periodsEl.querySelector(".tbp-close").addEventListener("click", closePeriods);
      for (const b of periodsEl.querySelectorAll("[data-preset]")) {
        b.addEventListener("click", () => {
          const which = b.dataset.preset;
          if (which === "latest") setPeriod(null);
          else if (which === "this") setPeriod(winterPeriod(now()), now());
          else {
            const p = winterPeriod(now());
            const y = (p.kind === "winter" ? p.year : nowY) - 1;
            setPeriod({ kind: "winter", year: y, from: utc(y, 9, 1), to: utc(y + 1, 4, 31), step: "auto" }, utc(y + 1, 1, 15));
          }
          syncPeriods();
        });
      }
      periodsEl.querySelector('[data-pick="winter"]').addEventListener("change", (ev) => {
        const y = Number(ev.target.value);
        setPeriod({ kind: "winter", year: y, from: utc(y, 9, 1), to: utc(y + 1, 4, 31), step: period?.step === "year" ? "auto" : period?.step || "auto" });
        syncPeriods();
      });
      periodsEl.querySelector('[data-pick="year"]').addEventListener("change", (ev) => {
        setPeriod(yearPeriod(Number(ev.target.value), period?.step === "year" ? "auto" : period?.step || "auto"));
        syncPeriods();
      });
      const fromIn = periodsEl.querySelector('[data-pick="from"]'), toIn = periodsEl.querySelector('[data-pick="to"]');
      const custom = () => {
        const a = Date.parse(`${fromIn.value}T00:00:00Z`) / 1000, b = Date.parse(`${toIn.value}T00:00:00Z`) / 1000;
        if (!Number.isFinite(a) || !Number.isFinite(b) || b <= a) return;
        setPeriod({ kind: "range", from: a, to: b, step: period?.step || "auto" }, a);
        syncPeriods();
      };
      fromIn.addEventListener("change", custom);
      toIn.addEventListener("change", custom);
      for (const b of periodsEl.querySelectorAll("[data-step]")) {
        b.addEventListener("click", () => {
          if (!period) {
            const base = winterPeriod(t ?? now());
            setPeriod(base, t);
          }
          setStep(b.dataset.step);
          syncPeriods();
        });
      }
      for (const b of periodsEl.querySelectorAll("[data-speed]")) {
        b.addEventListener("click", () => { setSpeed(Number(b.dataset.speed)); syncPeriods(); });
      }
      syncPeriods();
    }
    function syncPeriods() {
      if (periodsEl.hidden && !periodsEl.childElementCount) return;
      const pressed = (sel, on) => { for (const b of periodsEl.querySelectorAll(sel)) b.setAttribute("aria-pressed", String(on(b))); };
      const curWinter = winterPeriod(now());
      pressed("[data-preset]", (b) => (b.dataset.preset === "latest" ? !period
        : b.dataset.preset === "this" ? period?.kind === "winter" && period.year === curWinter.year
          : period?.kind === "winter" && period.year === curWinter.year - 1));
      pressed("[data-step]", (b) => Boolean(period) && b.dataset.step === period.step);
      pressed("[data-speed]", (b) => Number(b.dataset.speed) === speed);
      const w = periodsEl.querySelector('[data-pick="winter"]');
      if (w && period?.kind === "winter") w.value = String(period.year);
      const y = periodsEl.querySelector('[data-pick="year"]');
      if (y && period?.kind === "year") y.value = String(period.year);
      const note = periodsEl.querySelector(".tbp-note");
      if (note) {
        note.textContent = !period ? "Latest plays what the layers have now: the last hours and the forecast, this winter's ice charts, the last three weeks of snow."
          : `${periodLabel(period)}: ${barInfo.times.length} steps of a ${barInfo.step}${period.step === "auto" ? " (Auto)" : ""}${barInfo.empty ? ". None of the layers on have anything then." : "."}`;
      }
    }
    function setSpeed(v) {
      speed = SPEEDS.includes(v) ? v : 1;
      store.set("fw-ov-speed", String(speed));
      speedBtn.textContent = `${speed === 0.5 ? "½" : speed}×`;
    }

    const frameMs = () => Math.min(...active().map((e) => e.ov.frame_ms || 500)) / speed;

    function tick() {
      clearTimeout(playTimer);
      if (!playing) return;
      const times = barTimes();
      if (times.length < 2) { pause(); return; }
      const last = indexAt(times, t) === times.length - 1;
      const next = last ? times[0] : times[indexAt(times, t) + 1];
      const started = performance.now();
      const advance = () => {
        if (!playing) return;
        // Wait for the next frame's tiles, so a slow phone shows every frame, not gaps.
        const waiting = active().some((e) => !ready(e, frameOf(e, next).ft));
        // A day drawn on the NAS (the sea ice) may first need its chart downloaded there.
        const wait = active().some((e) => (e.ov.kind === "local" && e.ov.pickable) || histMode(e)) ? DAY_WAIT : LOAD_WAIT;
        if (waiting && performance.now() - started < wait) { playTimer = setTimeout(advance, 100); return; }
        setTime(next);
        tick();
      };
      playTimer = setTimeout(advance, frameMs() + (last ? LAST_HOLD : 0));
    }

    function play() {
      const times = barTimes();
      if (times.length < 2) return;
      closePeriods();
      playing = true;
      toggle.innerHTML = ICONS.pause;
      toggle.setAttribute("aria-label", "Pause");
      if (indexAt(times, t) === times.length - 1) setTime(times[0]);
      else render(); // and the next frame starts loading
      tick();
    }

    function pause() {
      playing = false;
      clearTimeout(playTimer);
      toggle.innerHTML = ICONS.play;
      toggle.setAttribute("aria-label", "Play");
    }

    // What a layer's own controls (the snow's day, the climate's month) use to move the player.
    const control = {
      goTo, live, step: (by) => { pause(); step(by); },
      get time() { return t; }, get period() { return period; },
      stepOf: () => barInfo.step, redraw: () => render(),
    };

    toggle.addEventListener("click", () => (playing ? pause() : play()));
    periodBtn.addEventListener("click", () => (periodsEl.hidden ? openPeriods() : closePeriods()));
    speedBtn.addEventListener("click", () => setSpeed(SPEEDS[(SPEEDS.indexOf(speed) + 1) % SPEEDS.length]));
    document.addEventListener("keydown", (ev) => { if (ev.key === "Escape" && !periodsEl.hidden) closePeriods(); });
    for (const b of bar.querySelectorAll(".tb-step")) {
      b.addEventListener("click", () => { pause(); step(Number(b.dataset.step)); });
    }
    range.addEventListener("input", () => {
      pause();
      const times = barTimes();
      setTime(times[Number(range.value)] ?? t);
    });
    document.addEventListener("visibilitychange", () => {
      if (document.hidden) pause();
      else if (active().length) load();
    });
    // The bar sits above the ship chips and gives way when something else has the bottom.
    if (strip) new MutationObserver(() => renderBar()).observe(strip, { attributes: true, attributeFilter: ["hidden"] });

    // --- switches ---

    function setOn(id, on) {
      const e = entries.get(id);
      if (!e) return;
      e.on = on;
      store.set(key(id), on ? "1" : "0");
      if (on) e.order = ++onOrder;
      // The radar or the forecast only have now: switched on while playing the past, the
      // player comes back to the latest.
      if (on && period && !isCal(e)) { period = null; t = null; }
      if (on && e.ov.group === "field") {
        // One colour layer at a time, as on Windy.
        for (const other of entries.values()) {
          if (other !== e && other.on && other.ov.group === "field") {
            other.on = false;
            store.set(key(other.ov.id), "0");
            hide(other);
          }
        }
      }
      if (!on) {
        hide(e);
        if (!active().length) { pause(); t = null; period = null; closePeriods(); }
        else if (period && !active().some(isCal)) { period = null; t = null; }
        render();
        scheduleRefresh();
        return;
      }
      // Its times and the bar's start come in the background: the switch is never held
      // (and can be switched off again at once) while a slow source loads.
      load();
    }

    function setOpacity(id, value) {
      const e = entries.get(id);
      if (!e) return;
      e.opacity = value;
      store.set(key(id, "-opacity"), String(value));
      if (e.ov.kind === "points") {
        const ft = e.current;
        e.current = null;
        showPoints(e, ft, null);
      } else {
        e.frames.get(e.current)?.setOpacity(value);
      }
    }

    function opacityControl(e) {
      const label = document.createElement("label");
      label.className = "ov-opacity small muted";
      const input = document.createElement("input");
      input.type = "range";
      input.min = "0.1";
      input.max = "1";
      input.step = "0.05";
      input.value = String(e.opacity);
      input.className = "player-range";
      input.setAttribute("aria-label", `${e.ov.title} opacity`);
      const paint = () => input.style.setProperty("--p", `${((input.value - 0.1) / 0.9) * 100}%`);
      paint();
      input.addEventListener("input", () => { paint(); setOpacity(e.ov.id, Number(input.value)); });
      label.append("Opacity", input);
      return label;
    }

    // Under a switch that is on: the opacity, and the overlay's own controls.
    function extras(e) {
      const box = document.createElement("div");
      box.append(opacityControl(e));
      if (e.ov.lines) box.append(drawControl(e));
      if (e.ov.pickable) box.append(dayControl(e));
      const own = renderers[e.ov.id]?.extra?.(control);
      if (own) box.append(own);
      return box;
    }

    // Colours or lines, for a layer that can be drawn as labelled lines: Auto shares the
    // ground (see shareGround), the others say which.
    function drawControl(e) {
      const box = document.createElement("div");
      box.className = "ov-draw";
      const style = styles[e.ov.id];
      const auto = style && style.mode !== "colour" && e.want == null && style.by
        ? `: now ${style.mode === "both" ? `colours the ${style.cut} and draws lines elsewhere` : "drawn as lines"}, as ${entries.get(style.by)?.ov.title || "another layer"} colours the ${style.mode === "both" ? (style.cut === "land" ? "sea" : "land") : e.ov.surface === "all" ? "map" : e.ov.surface}`
        : "";
      box.innerHTML = `<div class="ov-draw-row"><span class="small muted">Draw as</span>
        <div class="segmented" role="group" aria-label="${esc(e.ov.title)} drawn as">
          <button type="button" data-draw="">Auto</button><button type="button" data-draw="colour">Colours</button><button type="button" data-draw="lines">Lines</button></div></div>
        <p class="small muted ov-draw-note">${auto ? `Auto${esc(auto)}.` : "Auto: colours, or lines when another layer on colours the same ground."}</p>`;
      for (const b of box.querySelectorAll("[data-draw]")) {
        b.setAttribute("aria-pressed", String((e.want || "") === b.dataset.draw));
        b.addEventListener("click", () => {
          e.want = b.dataset.draw || null;
          store.set(key(e.ov.id, "-draw"), e.want || "");
          render();
          onChange();
        });
      }
      return box;
    }

    // One switch row per overlay that goes on top, for the weather panel.
    function rows() {
      return [...entries.values()].filter((e) => e.ov.group !== "field").map((e) => switchRow({
        title: e.ov.title, color: e.ov.color, checked: e.on,
        note: e.on && e.ov.error
          ? `Couldn't reach it just now (${e.ov.error}). It tries again in a few minutes.`
          : e.on && !e.ov.times?.length && (e.ov.loading || e.ov.times == null)
            ? "Loading… it shows up on the map by itself when it's here."
            : e.ov.note,
        extra: e.on ? extras(e) : null,
        onChange: async (on) => { await setOn(e.ov.id, on); onChange(); },
      }));
    }

    // The colour layers as Windy-style chips, one on at a time; under them, the one that is
    // on: what it shows, its opacity and its own switches.
    function fieldChips() {
      const box = document.createElement("div");
      box.className = "wx-fields";
      const grid = document.createElement("div");
      grid.className = "wx-chips";
      grid.setAttribute("role", "group");
      grid.setAttribute("aria-label", "Colour layer");
      const fields = [...entries.values()].filter((e) => e.ov.group === "field");
      // Wind next to its gusts, not last (the server lists it after the weather model's layers).
      const wind = fields.findIndex((e) => e.ov.id === "wind"), gusts = fields.findIndex((e) => e.ov.id === "gusts");
      if (wind > gusts && gusts >= 0) fields.splice(gusts, 0, ...fields.splice(wind, 1));
      for (const e of fields) {
        const b = document.createElement("button");
        b.type = "button";
        b.className = "wx-chip";
        b.setAttribute("aria-pressed", String(e.on));
        b.style.setProperty("--c", e.ov.color);
        b.innerHTML = `${layerIcon(e.ov.icon || ICON_OF[e.ov.id])}<span>${esc(e.ov.title)}</span>`;
        if (e.on && e.ov.error) b.classList.add("failing");
        b.addEventListener("click", async () => { await setOn(e.ov.id, !e.on); onChange(); });
        grid.append(b);
      }
      box.append(grid);
      const on = fields.find((e) => e.on);
      if (on) {
        const sel = document.createElement("div");
        sel.className = "wx-selected";
        const note = document.createElement("p");
        note.className = "small muted";
        note.textContent = on.ov.error
          ? `Couldn't reach it just now (${on.ov.error}). It tries again in a few minutes.`
          : on.ov.note;
        if (on.ov.error) note.classList.add("problem");
        sel.append(note);
        const summary = renderers[on.ov.id]?.summary?.();
        if (summary) {
          const p = document.createElement("p");
          p.className = "small strong wx-summary";
          p.textContent = summary;
          sel.append(p);
        }
        sel.append(extras(on));
        box.append(sel);
      } else {
        const p = document.createElement("p");
        p.className = "small muted";
        p.textContent = "Pick a layer to colour the map. Tap the map for the value there.";
        box.append(p);
      }
      return box;
    }

    // --- the legend and a tap on the map ---

    // The colour scale of each layer colouring the map (the field first; two when land and
    // sea each have their own), and one line each for those drawn as lines.
    // The layers the scale box on the map shows: two colour scales at most, and a line key
    // for each layer drawn as lines.
    function legendSets() {
      const withLegend = shown().filter((e) => renderers[e.ov.id]?.legend && (styles[e.ov.id]?.mode || "colour") !== "hidden"
        && e.state !== "none");
      withLegend.sort((a, b) => (a.ov.group === "field" ? -1 : 0) - (b.ov.group === "field" ? -1 : 0));
      const coloured = withLegend.filter((e) => (styles[e.ov.id]?.mode || "colour") !== "lines").slice(0, 2);
      const lined = withLegend.filter((e) => styles[e.ov.id]?.mode === "lines" || styles[e.ov.id]?.mode === "both");
      return { coloured, lined };
    }
    const inLegend = (e) => { const { coloured, lined } = legendSets(); return coloured.includes(e) || lined.includes(e); };

    function renderLegend() {
      const { coloured, lined } = legendSets();
      const parts = [];
      for (const e of coloured) {
        const lg = renderers[e.ov.id].legend(styles[e.ov.id]);
        if (!lg) continue;
        const cut = styles[e.ov.id]?.cut;
        // Only a tick at the very end is held inside the bar; the rest sit centred on their value.
        const ticks = lg.ticks.map(([p, v]) => `<span style="left:${p}%"${p <= 4 ? ' class="at-start"' : p >= 96 ? ' class="at-end"' : ""}>${esc(String(v))}</span>`).join("");
        const when = [statusText(e), lg.fresh].filter(Boolean).join(" · ");
        parts.push(`<div class="wx-legend-block"><div class="wx-legend-head"><strong>${esc(e.ov.title)}${cut ? ` <em>(${cut})</em>` : ""}</strong><span>${esc(lg.unit)}${lg.note ? `<span${lg.hint ? ' class="wx-legend-hint"' : ""}> · ${esc(lg.note)}</span>` : ""}</span></div>`
          + `<div class="wx-legend-bar" style="background:${lg.gradient}"></div><div class="wx-legend-ticks">${ticks}</div>`
          + `${when ? `<div class="wx-legend-when">${esc(when)}</div>` : ""}</div>`);
      }
      for (const e of lined) {
        const text = renderers[e.ov.id].linesKey?.() || "lines";
        const when = coloured.includes(e) ? "" : statusText(e);
        parts.push(`<div class="wx-legend-lines"><i style="border-color:${esc(e.ov.color || "#fff")}"></i><strong>${esc(e.ov.title)}</strong> <span>${esc(text)}${when ? ` · ${esc(when)}` : ""}</span></div>`);
      }
      legendEl.hidden = !parts.length;
      const html = parts.join("");
      if (legendEl.innerHTML !== html) legendEl.innerHTML = html;
    }

    async function showPicker(latlng) {
      const on = shown().filter((e) => renderers[e.ov.id]?.valueAt || e.ov.has_value)
        .sort((a, b) => (a.ov.group === "field" ? -1 : 0) - (b.ov.group === "field" ? -1 : 0));
      if (!on.length) return;
      const parts = [];
      for (const e of on) {
        let lines = null;
        try {
          if (renderers[e.ov.id]?.valueAt) lines = await renderers[e.ov.id].valueAt(latlng, map, t);
          if (!lines && e.ov.has_value) {
            const res = await fetch(`api/overlay-value/${e.ov.id}?lat=${latlng.lat.toFixed(5)}&lon=${latlng.lng.toFixed(5)}&t=${e.ov.static ? (e.current ?? "") : (t || "")}`);
            const data = res.ok ? await res.json() : null;
            lines = data && (renderers[e.ov.id]?.format ? renderers[e.ov.id].format(data) : [JSON.stringify(data)]);
          }
        } catch (err) { console.error(err); }
        if (lines && lines[0]) parts.push(lines);
      }
      if (!parts.length) return;
      const daily = active().every((e) => (e.ov.valid_for || 0) >= 86400);
      const when = t != null && active().length && !daily ? `<div class="wx-pick-time">${esc(timeLabel(t, now()).clock)}</div>` : "";
      // The weather model's next 48 hours here, large (forecastview.js), inside its area.
      const quiet = parts.every((p) => p.quiet);
      const fc = openForecast && !quiet && latlng.lat >= 55.5 && latlng.lat <= 66.9 && latlng.lng >= 13.4 && latlng.lng <= 32.6
        ? '<button type="button" class="wx-pick-fc">48-hour forecast here ›</button>' : "";
      // A layer can offer one step on from its value (the snow: the nearest station's winters).
      const go = (p, i) => (p.go ? `<button type="button" class="wx-pick-go" data-i="${i}">${esc(p.go.label)}</button>` : "");
      const html = parts.map((p, i) => {
        const [main, ...rest] = p;
        return `<div class="wx-pick${i ? " more" : ""}"><strong>${esc(main)}</strong>${rest.filter(Boolean).map((x) => `<span>${esc(x)}</span>`).join("")}${go(p, i)}</div>`;
      }).join("") + when + fc;
      picker = L.popup({ className: "wx-popup", offset: [0, -4], autoPan: false, closeButton: false })
        .setLatLng(latlng).setContent(html).openOn(map);
      const el = picker.getElement();
      el?.querySelector(".wx-pick-fc")?.addEventListener("click", (ev) => {
        L.DomEvent.stop(ev);
        map.closePopup(picker);
        openForecast(latlng.lat, latlng.lng);
      });
      el?.querySelectorAll(".wx-pick-go").forEach((b) => b.addEventListener("click", (ev) => {
        L.DomEvent.stop(ev);
        map.closePopup(picker);
        parts[Number(b.dataset.i)]?.go?.run();
      }));
      // Nothing there (no ice, no value worth keeping): the box goes away by itself.
      clearTimeout(pickerTimer);
      if (quiet) {
        const mine = picker;
        pickerTimer = setTimeout(() => { if (map.hasLayer(mine)) map.closePopup(mine); }, 2500);
      }
    }

    // A tap while the value box is open just closes it (Leaflet closes it on the tap's
    // preclick, just before the click), rather than opening a new one there.
    let pickerClosedAt = 0;
    let pickerTimer = null;
    map.on("movestart zoomstart", () => { if (picker && map.hasLayer(picker)) map.closePopup(picker); });
    map.on("popupclose", (e) => {
      if (e.popup !== picker) return;
      clearTimeout(pickerTimer);
      pickerClosedAt = Date.now();
    });

    map.on("click", (e) => {
      if (Date.now() - pickerClosedAt < 400) return;
      if (!shown().length || !canTap(e.latlng)) return;
      const before = map._popup;
      // A chart mark or station that opened its own popup for the same tap goes first.
      setTimeout(() => {
        if (map._popup && map._popup !== before && map._popup !== picker && map.hasLayer(map._popup)) return;
        showPicker(e.latlng);
      }, 0);
    });

    // Overlays whose source failed last time, for Settings.
    function problems() {
      return [...entries.values()].filter((e) => e.ov.error).map((e) => `${e.ov.title}: ${e.ov.error}`);
    }

    // What the overlays that are on say about themselves (the wind against the stations), for Settings.
    function checks() {
      return [...entries.values()].filter((e) => e.on && e.ov.check).map((e) => e.ov.check);
    }

    load();
    return { rows, fieldChips, problems, checks, load, setTime, play, pause, setOn, goTo, live, setPeriod, control,
      get time() { return t; }, get period() { return period; }, entries };
  }

  return { union, frameAt, frameState, indexAt, startTime, timeLabel, relative, renderers, create, stepAfter, calendarTimes,
    autoStep, historyTimes, winterPeriod, yearPeriod, yearsPeriod, periodLabel, stepLabel, dayLabel, shareGround, STEPS };
});
