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
    "svg.snow-chart", "svg.snow-bars", "svg.sc-graph", "svg.sv-chart", "svg.fc-chart", "svg.sm-year", "svg.wx-rose", "svg.lb-profile",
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

  // --- the value under the finger or the mouse ---------------------------------------------
  // A graph with data-scrub (JSON [[x in its viewBox, text], ...]) shows the nearest point's
  // text and a line down the graph where a finger or the mouse is. (The snow, climate and
  // stats graphs have their own readouts, which the large view passes on; see below.)

  let tipEl = null;
  function tip() {
    if (!tipEl) {
      tipEl = document.createElement("div");
      tipEl.className = "cz-tip";
      tipEl.hidden = true;
      document.body.append(tipEl);
    }
    return tipEl;
  }
  function showTip(html, cx, cy) {
    const t = tip();
    t.innerHTML = html;
    t.hidden = false;
    const w = t.offsetWidth, h = t.offsetHeight;
    t.style.left = `${Math.max(4, Math.min(innerWidth - w - 4, cx - w / 2))}px`;
    t.style.top = `${cy - h - 18 > 4 ? cy - h - 18 : cy + 22}px`; // above the finger, else under it
  }
  function hideTip() {
    if (tipEl) tipEl.hidden = true;
    document.querySelectorAll(".cz-cross").forEach((l) => l.setAttribute("visibility", "hidden"));
  }
  const scrubOf = (svg) => {
    if (svg._scrub?.src !== svg.dataset.scrub) {
      try { svg._scrub = { src: svg.dataset.scrub, pts: JSON.parse(svg.dataset.scrub) }; } catch { svg._scrub = { src: svg.dataset.scrub, pts: [] }; }
    }
    return svg._scrub.pts;
  };
  // fx: 0..1 across the graph; returns the point's text, and draws the line at it
  function scrubAt(svg, fx) {
    const pts = scrubOf(svg), vb = svg.viewBox.baseVal;
    if (!pts.length || !vb?.width) return null;
    const vx = vb.x + fx * vb.width;
    let best = pts[0];
    for (const p of pts) if (Math.abs(p[0] - vx) < Math.abs(best[0] - vx)) best = p;
    let line = svg.querySelector(":scope > .cz-cross");
    if (!line) {
      line = document.createElementNS("http://www.w3.org/2000/svg", "line");
      line.setAttribute("class", "cz-cross");
      svg.append(line);
    }
    line.setAttribute("x1", best[0]);
    line.setAttribute("x2", best[0]);
    line.setAttribute("y1", vb.y);
    line.setAttribute("y2", vb.y + vb.height);
    line.setAttribute("visibility", "visible");
    return best[1];
  }
  const esc = (v) => String(v).replace(/[&<>"]/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;" }[c]));
  const fmt = (text) => {
    const [head, ...rest] = String(text).split(" · ");
    return `<strong>${esc(head)}</strong>${rest.length ? `<span>${esc(rest.join(" · "))}</span>` : ""}`;
  };
  // A part of a graph with a <title> of its own (a day's square, a bar): its title.
  function titled(ev) {
    const under = ev.pointerType === "mouse" ? ev.target : document.elementFromPoint(ev.clientX, ev.clientY);
    for (let n = under; n && n.ownerSVGElement; n = n.parentNode) {
      const t = n.querySelector?.(":scope > title");
      if (t?.textContent.trim()) return t.textContent.trim();
    }
    return null;
  }
  function scrubEvent(ev) {
    if (ev.target.closest?.(".cz-view, .cz-open")) return;
    const svg = ev.target.closest?.("svg[data-scrub]");
    if (!svg) {
      // (on a phone only: a mouse gets the browser's own title tooltip)
      if (ev.pointerType !== "mouse" && ev.target.closest?.(".cz-wrap > svg")) {
        const text = titled(ev);
        if (text) showTip(fmt(text.replace(": ", " · ")), ev.clientX, ev.clientY);
      }
      return;
    }
    const r = svg.getBoundingClientRect();
    const text = scrubAt(svg, (ev.clientX - r.left) / Math.max(1, r.width));
    if (text) showTip(fmt(text), ev.clientX, r.top + 4 > ev.clientY - 40 ? ev.clientY : r.top + 4);
  }
  document.addEventListener("pointermove", scrubEvent);
  document.addEventListener("pointerdown", (ev) => {
    if (ev.target.closest?.("svg[data-scrub], .cz-wrap > svg")) scrubEvent(ev);
    else if (!ev.target.closest?.(".cz-tip")) hideTip();
  });
  document.addEventListener("pointerout", (ev) => {
    // the mouse leaving a graph hides it; a finger's readout stays until the next touch elsewhere
    if (ev.pointerType === "mouse" && ev.target.closest?.("svg[data-scrub]") && !ev.relatedTarget?.closest?.("svg[data-scrub]")) hideTip();
  });
  addEventListener("scroll", hideTip, true);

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
      <div class="cz-read" hidden></div>
      <div class="cz-stage"><div class="cz-turnbox"><div class="cz-pan"></div></div></div>
      <div class="cz-keys"></div>
      <div class="cz-hint small">Move a finger along the graph for its values · pinch or double-tap to zoom</div>`;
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

    // The value under the finger or the mouse, in the large view too: from the copy's own
    // data-scrub, or else from the graph it was copied from (its own readout, passed on).
    const cross = document.createElement("div");
    cross.className = "cz-vline";
    cross.hidden = true;
    pan.append(cross);
    const where = (ev) => { // the pointer as fractions across and down the graph
      const b = stage.getBoundingClientRect();
      let dx = ev.clientX - (b.left + b.width / 2), dy = ev.clientY - (b.top + b.height / 2);
      if (turned) [dx, dy] = [dy, -dx];
      const w = parseFloat(pan.style.width), h = parseFloat(pan.style.height);
      return [((dx - x) / k) / w + 0.5, ((dy - y) / k) / h + 0.5];
    };
    const tipBox = view.querySelector(".cz-read");
    const read = (ev) => {
      const [fx, fy] = where(ev);
      if (fx < 0 || fx > 1 || fy < -0.05 || fy > 1.05) return;
      let html = "";
      if (pic.el.dataset?.scrub) {
        const text = scrubAt(pic.el, fx);
        if (text) html = fmt(text);
      } else if (chart.isConnected) {
        const r = chart.getBoundingClientRect();
        const cx = r.left + fx * r.width, cy = r.top + fy * r.height;
        view.style.pointerEvents = "none"; // to find what lies there under the view
        const under = document.elementFromPoint(cx, cy);
        view.style.pointerEvents = "";
        const target = under && chart.contains(under) ? under : chart;
        const init = { clientX: cx, clientY: cy, bubbles: true, pointerType: "mouse", pointerId: 99 };
        target.dispatchEvent(new PointerEvent("pointermove", init));
        target.dispatchEvent(new MouseEvent("mousemove", init));
        for (let a = chart.parentElement, n = 0; a && n < 8 && !html; a = a.parentElement, n++) {
          const t = a.querySelector(".snow-tip:not([hidden]), #stats-tip:not([hidden]), [class$='-tip']:not([hidden]):not(.cz-tip)");
          if (t && t.textContent.trim()) html = t.innerHTML;
        }
        if (!html && under && chart.contains(under)) {
          for (let n = under; n && n !== chart.parentNode && !html; n = n.parentNode) {
            const t = n.querySelector?.(":scope > title");
            if (t?.textContent.trim()) html = fmt(t.textContent.trim().replace(": ", " · "));
          }
        }
      }
      if (!html) return;
      tipBox.innerHTML = html;
      tipBox.hidden = false;
      cross.hidden = Boolean(pic.el.dataset?.scrub); // (a data-scrub graph draws its own line)
      cross.style.left = `${Math.max(0, Math.min(1, fx)) * 100}%`;
    };
    stage.addEventListener("pointermove", (ev) => { if (pts.size <= 1 && !(start && start.k > 1 && pts.size)) read(ev); });
    stage.addEventListener("pointerdown", (ev) => read(ev));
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
      chart.dispatchEvent(new PointerEvent("pointerleave", { bubbles: false }));
      chart.dispatchEvent(new MouseEvent("mouseleave", { bubbles: false }));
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
