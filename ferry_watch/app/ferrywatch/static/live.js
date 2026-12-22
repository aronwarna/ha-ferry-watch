/* The live connection to the app, which the ships move by. It is made again whenever it is
   lost, also when nobody says so: a phone that slept, or went from Wi-Fi to mobile data, can
   hold a dead connection for many minutes. So the app is asked now and then whether it is
   still there (it answers at once), and after more than a minute's sleep the connection is
   made anew. While the panel is hidden for longer than that it is closed, and the NAS stops
   its panel-only work (weather, the phone's position, aircraft). */
const FerryLive = (() => {
  "use strict";

  const HIDDEN_CLOSE_MS = 60000;
  const AGAIN_MS = 3000;
  const ANSWER_MS = 8000; // a slow mobile connection's time for an answer

  /* on.open(), on.message(msg) and on.change() (open or lost); env stands in for the browser
     in the tests. */
  function start(url, on, env = globalThis) {
    let socket = null, paused = false, hiddenAt = env.Date.now(), heardAt = 0, timer = 0;
    const live = { isOpen: false, lostSince: 0, connect, check, hidden, shown, get paused() { return paused; } };

    function connect() {
      if (paused) return;
      env.clearTimeout(timer);
      const old = socket;
      const ws = socket = new env.WebSocket(url);
      old?.close(); // whatever it still says or does no longer counts
      ws.onopen = () => {
        if (socket !== ws) return;
        live.isOpen = true;
        live.lostSince = 0;
        heardAt = env.Date.now();
        on.change();
        on.open();
      };
      ws.onmessage = (ev) => {
        if (socket !== ws) return;
        heardAt = env.Date.now();
        const msg = JSON.parse(ev.data);
        if (msg.type !== "pong") on.message(msg);
      };
      ws.onclose = () => {
        if (socket !== ws) return;
        socket = null;
        live.isOpen = false;
        if (!paused) {
          live.lostSince ||= env.Date.now();
          timer = env.setTimeout(connect, AGAIN_MS);
        }
        on.change();
      };
    }

    function anew() {
      live.isOpen = false;
      live.lostSince = env.Date.now();
      connect();
      on.change();
    }

    // Asks whether the app is still there, and makes the connection anew without an answer
    // (or if it hasn't come about by then).
    function check() {
      const ws = socket, asked = env.Date.now();
      if (!ws) return;
      if (ws.readyState === env.WebSocket.OPEN) ws.send("ping");
      env.setTimeout(() => {
        if (socket === ws && !paused && !env.document.hidden && heardAt < asked) anew();
      }, ANSWER_MS);
    }

    let closing = 0;
    function hidden() {
      hiddenAt = env.Date.now();
      env.clearTimeout(closing);
      closing = env.setTimeout(() => { paused = true; socket?.close(); }, HIDDEN_CLOSE_MS);
    }

    // Seen again. A phone may have stopped the timer above in its sleep: the clock tells.
    function shown() {
      env.clearTimeout(closing);
      const slept = env.Date.now() - hiddenAt >= HIDDEN_CLOSE_MS;
      if (!paused && !slept) { check(); return; }
      paused = false;
      anew();
    }

    return live;
  }

  return { start };
})();
if (typeof module !== "undefined") module.exports = FerryLive;
