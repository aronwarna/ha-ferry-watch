/* What couldn't be fetched is asked for again: the app was restarting, the phone had no
   network for a moment, or Home Assistant's sign-in had run out while it slept. Without this
   a map square stays blank until the map is moved away from it and back, and a layer whose
   values didn't come stays empty. */
const FerryAgain = (() => {
  "use strict";

  // After the first failure, the second and so on; then not until the app is back (all()).
  // A square known to have nothing costs little: the browser has kept that answer.
  const WAITS_MS = [5000, 20000, 60000];
  const failed = new Map(); // a square's element, or a load -> { again, tries, due }
  let timer = 0;

  function missed(what, again, waits = WAITS_MS) {
    const f = failed.get(what) || { tries: 0 };
    f.again = again;
    f.due = Date.now() + (waits[f.tries++] ?? Infinity);
    failed.set(what, f);
    plan();
  }

  // On every Leaflet layer made of squares. A picture is asked for again by its address; a
  // square that is drawn has its own way (tile._again). A layer can have its own waits.
  function watch(layer) {
    layer.on("tileerror", ({ tile }) => {
      if (!tile._again && tile.tagName !== "IMG") return;
      missed(tile, () => {
        if (!layer._map || !tile.isConnected) failed.delete(tile);
        else if (tile._again) tile._again();
        else tile.src = tile.getAttribute("src");
      }, layer.options.againMs);
    });
    layer.on("tileload tileunload tileabort", ({ tile }) => failed.delete(tile));
  }

  // Called by a load that failed: it is run again, until it comes. It looks by itself whether
  // it is still wanted, and its promise settles when it has come or failed.
  function later(load) {
    missed(load, async (f) => {
      const { tries } = f;
      await load();
      if (f.tries === tries) failed.delete(load);
    });
  }

  function plan() {
    clearTimeout(timer);
    const next = Math.min(...[...failed.values()].map((f) => f.due));
    if (Number.isFinite(next)) timer = setTimeout(() => ask((f) => f.due <= Date.now()), Math.max(0, next - Date.now()));
  }

  function ask(which) {
    for (const f of [...failed.values()].filter(which)) {
      f.due = Infinity; // until it has failed again
      f.again(f);
    }
    plan();
  }

  // The app is there again: everything still missing, now, and with new tries.
  function all() {
    for (const f of failed.values()) f.tries = 0;
    ask(() => true);
  }

  if (typeof L !== "undefined") L.GridLayer.addInitHook(function () { watch(this); });
  return { watch, later, all };
})();
if (typeof module !== "undefined") module.exports = FerryAgain;
