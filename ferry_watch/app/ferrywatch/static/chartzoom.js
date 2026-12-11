/* Every graph in the app opens the same large view (ben, Dec 2026): a small ⤢ button in a
   graph's corner, wherever it is (a card on the map, the snow and climate views, the stats,
   the logbook), opens it full screen with its heading and description over it. On a phone
   held upright a wide graph turns sideways to use the whole screen (a button turns it back);
   pinch or double-tap zooms, a drag moves it, ✕, Esc or the phone's back button closes it.

   The graphs themselves stay as they are, with their own taps (a winter to compare, a bar's
   details): the button is the one way in, the same everywhere. A graph drawn again (a new
   winter compared, another station) gets its button again; nothing to wire up per graph. */
(() => {
  "use strict";

  // The graphs: SVG charts and the canvases of stripes and maps.
  const SELECTOR = [
    "svg.snow-chart", "svg.snow-bars", "svg.sc-graph", "svg.sm-year", "svg.wx-rose", "svg.lb-profile",
    "#stats-chart > svg", ".time-strip > svg",
    "canvas.snow-stripes", "canvas.climate-stripes", "canvas.climate-grid", "canvas.snow-pic",
  ].join(",");
  const EXPAND = '<svg viewBox="0 0 24 24" aria-hidden="true"><path d="M14 4h6v6M10 20H4v-6M20 4l-7 7M4 20l7-7"/></svg>';

  // --- the ⤢ button on each graph ---------------------------------------------------------

  function equip(chart) {
    if (chart.closest(".cz-view") || chart.parentElement?.classList.contains("cz-wrap")) return;
    const wrap = document.createElement("div");
    wrap.className = "cz-wrap";
    chart.replaceWith(wrap);
    wrap.append(chart);
    // a span, not a button: some graphs sit inside a button of their own (the station card's)
    const b = document.createElement("span");
    b.className = "cz-open";
    b.setAttribute("role", "button");
    b.tabIndex = 0;
    b.title = "Open large";
    b.setAttribute("aria-label", "Open this graph large");
    b.innerHTML = EXPAND;
    wrap.append(b);
  }
  function scan(root) {
    if (root.nodeType !== 1) return;
    if (root.matches?.(SELECTOR)) equip(root);
    root.querySelectorAll?.(SELECTOR).forEach(equip);
  }
  new MutationObserver((list) => {
    for (const m of list) for (const n of m.addedNodes) scan(n);
  }).observe(document.documentElement, { childList: true, subtree: true });
  document.addEventListener("DOMContentLoaded", () => scan(document.body));

  const go = (ev) => {
    const b = ev.target.closest?.(".cz-open");
    if (!b) return;
    if (ev.type === "keydown" && ev.key !== "Enter" && ev.key !== " ") return;
    ev.preventDefault();
    ev.stopPropagation(); // not the graph's own tap, nor the button it may sit in
    open(b.parentElement.firstElementChild);
  };
  document.addEventListener("click", go, true);
  document.addEventListener("keydown", go, true);
  // (a press on it shouldn't start the graph's own pointer handling either)
  document.addEventListener("pointerdown", (ev) => { if (ev.target.closest?.(".cz-open")) ev.stopPropagation(); }, true);

  // --- what the graph is: its section's heading and description ---------------------------

  function caption(chart) {
    const box = chart.closest("section, .snow-card, .sc, .panel-section, .group, figure, .lb-track, details, dialog") || chart.parentElement;
    const head = box?.querySelector("h2, h3, h4, .sc-head strong, summary, figcaption, .strong");
    const sub = box?.querySelector(".snow-card-head small, .sc-head small, .snow-sentence, p.small, .muted");
    let title = head?.textContent.trim() || "";
    if (chart.closest(".sc") && chart.closest(".sc-live, .sc-week")) {
      const tab = chart.closest(".sc").querySelector('.sc-tab[aria-selected="true"]');
      if (tab) title = `${title} · ${tab.textContent.trim()}`;
    }
    title = title || chart.getAttribute("aria-label") || "Graph";
    // Keys drawn as HTML next to the graph (the snow chart's legend, the logbook's): along too.
    const keys = box?.querySelector(".snow-legend, .lb-profile-key, .snow-chart-key, .climate-key, .stats-legend");
    return { title, sub: sub && sub.textContent.trim() !== title ? sub.textContent.trim() : "", keys };
  }

  // --- the large view ---------------------------------------------------------------------

  let view = null, closeView = null;

  function copyOf(chart) {
    if (chart.tagName.toLowerCase() === "canvas") {
      const c = document.createElement("canvas");
      c.width = chart.width;
      c.height = chart.height;
      c.getContext("2d").drawImage(chart, 0, 0);
      return { el: c, w: chart.clientWidth || chart.width, h: chart.clientHeight || chart.height };
    }
    const r = chart.getBoundingClientRect();
    const vb = chart.viewBox?.baseVal;
    const el = chart.cloneNode(true);
    el.removeAttribute("width");
    el.removeAttribute("height");
    el.removeAttribute("style");
    el.querySelectorAll("[visibility=visible]").forEach((n) => n.setAttribute("visibility", "hidden")); // a crosshair left on
    // A chart drawn to fill its box (preserveAspectRatio none) keeps the shape it was shown at.
    if (chart.getAttribute("preserveAspectRatio") === "none" && r.width && r.height) return { el, w: r.width, h: r.height };
    return { el, w: vb && vb.width ? vb.width : r.width, h: vb && vb.height ? vb.height : r.height };
  }

  function open(chart) {
    if (!chart) return;
    closeView?.(true);
    const { title, sub, keys } = caption(chart);
    const pic = copyOf(chart);
    view = document.createElement("div");
    view.className = "cz-view";
    view.setAttribute("role", "dialog");
    view.setAttribute("aria-modal", "true");
    view.setAttribute("aria-label", title);
    view.innerHTML = `<div class="cz-bar">
        <div class="cz-title"><strong></strong><small></small></div>
        <button type="button" class="cz-turn" title="Turn the graph" aria-label="Turn the graph">⟳</button>
        <button type="button" class="cz-close" title="Close" aria-label="Close">✕</button>
      </div>
      <div class="cz-stage"><div class="cz-turnbox"><div class="cz-pan"></div></div></div>
      <div class="cz-keys"></div>
      <div class="cz-hint small">Pinch or double-tap to zoom · drag to move</div>`;
    view.querySelector(".cz-title strong").textContent = title;
    view.querySelector(".cz-title small").textContent = sub;
    if (!sub) view.querySelector(".cz-title small").remove();
    if (keys) view.querySelector(".cz-keys").append(keys.cloneNode(true));
    else view.querySelector(".cz-keys").remove();
    const pan = view.querySelector(".cz-pan");
    pan.append(pic.el);
    document.body.append(view);
    document.body.classList.add("cz-open-body");

    const stage = view.querySelector(".cz-stage"), turnbox = view.querySelector(".cz-turnbox");
    const ratio = pic.w / Math.max(1, pic.h);
    // Sideways when the screen is upright and the graph wide: it then uses the screen's length.
    let turned = innerHeight > innerWidth * 1.15 && ratio > 1.3;
    let k = 1, x = 0, y = 0; // zoom and move

    function layout() {
      const sw = stage.clientWidth, sh = stage.clientHeight;
      const room = turned ? [sh, sw] : [sw, sh];
      const fit = Math.min(room[0] / pic.w, room[1] / pic.h);
      const w = pic.w * fit, h = pic.h * fit;
      Object.assign(pan.style, { width: `${w}px`, height: `${h}px` });
      Object.assign(turnbox.style, {
        width: `${w}px`, height: `${h}px`,
        transform: `translate(-50%, -50%)${turned ? " rotate(90deg)" : ""}`,
      });
      view.classList.toggle("cz-turned", turned);
      apply();
    }
    function apply() {
      k = Math.min(6, Math.max(1, k));
      if (k === 1) { x = 0; y = 0; }
      pan.style.transform = `translate(${x}px, ${y}px) scale(${k})`;
    }

    // Pinch, double-tap and drag, in the graph's own (possibly turned) frame.
    const pts = new Map();
    let start = null, lastTap = 0;
    const local = (dx, dy) => (turned ? [dy, -dx] : [dx, dy]);
    stage.addEventListener("pointerdown", (ev) => {
      stage.setPointerCapture(ev.pointerId);
      pts.set(ev.pointerId, [ev.clientX, ev.clientY]);
      const now = performance.now();
      if (pts.size === 1 && now - lastTap < 300) { // double-tap: in, or back out
        k = k > 1.5 ? 1 : 2.5;
        apply();
        lastTap = 0;
      } else if (pts.size === 1) lastTap = now;
      start = { k, x, y, pts: new Map(pts) };
    });
    stage.addEventListener("pointermove", (ev) => {
      if (!pts.has(ev.pointerId) || !start) return;
      pts.set(ev.pointerId, [ev.clientX, ev.clientY]);
      const now = [...pts.values()], was = [...start.pts.values()];
      if (now.length >= 2 && was.length >= 2) {
        const d = (a, b) => Math.hypot(a[0] - b[0], a[1] - b[1]);
        k = start.k * (d(now[0], now[1]) / Math.max(1, d(was[0], was[1])));
      } else if (now.length === 1 && was.length === 1 && start.k > 1) {
        const [dx, dy] = local(now[0][0] - was[0][0], now[0][1] - was[0][1]);
        x = start.x + dx;
        y = start.y + dy;
      }
      apply();
    });
    const up = (ev) => {
      pts.delete(ev.pointerId);
      start = pts.size ? { k, x, y, pts: new Map(pts) } : null;
    };
    stage.addEventListener("pointerup", up);
    stage.addEventListener("pointercancel", up);

    const onResize = () => layout();
    const onKey = (ev) => { if (ev.key === "Escape") closeView(); };
    // The phone's back button closes the view, not the page.
    history.pushState({ cz: true }, "");
    const onPop = () => closeView(true);
    addEventListener("resize", onResize);
    addEventListener("keydown", onKey);
    addEventListener("popstate", onPop);
    closeView = (fromHistory = false) => {
      removeEventListener("resize", onResize);
      removeEventListener("keydown", onKey);
      removeEventListener("popstate", onPop);
      view?.remove();
      view = null;
      closeView = null;
      document.body.classList.remove("cz-open-body");
      if (!fromHistory && history.state?.cz) history.back();
    };
    view.querySelector(".cz-close").addEventListener("click", () => closeView());
    view.querySelector(".cz-turn").addEventListener("click", () => { turned = !turned; k = 1; layout(); });
    layout();
    view.querySelector(".cz-close").focus({ preventScroll: true });
  }

  globalThis.FerryChartZoom = { open, scan };
})();
