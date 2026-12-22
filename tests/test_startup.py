"""The app itself, simulated: started, asked, stopped as Home Assistant stops it, and started
again on the same data. Everything __main__ wires together runs here."""

import json
import os
import signal
import socket
import subprocess
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

APP = Path(__file__).resolve().parents[1] / "ferry_watch" / "app"


class App:
    def __init__(self, data: Path):
        with socket.socket() as s:
            s.bind(("127.0.0.1", 0))
            self.port = s.getsockname()[1]
        self.log = data / "log.txt"
        env = {**os.environ, "FW_DEV": "1", "FW_SIMULATE": "1", "FW_DATA_DIR": str(data), "FW_PORT": str(self.port)}
        with open(self.log, "ab") as log:
            self.proc = subprocess.Popen([sys.executable, "-m", "ferrywatch"], cwd=APP, env=env, stdout=log, stderr=log)
        end = time.time() + 60
        while True:
            try:
                self.get("api/health")
                return
            except (urllib.error.URLError, OSError):
                if self.proc.poll() is not None or time.time() > end:
                    self.proc.kill()
                    raise AssertionError(f"didn't start:\n{self.log.read_text()[-3000:]}") from None
                time.sleep(0.1)

    def get(self, path, method="GET"):
        request = urllib.request.Request(f"http://127.0.0.1:{self.port}/{path}", method=method)
        with urllib.request.urlopen(request, timeout=30) as r:
            return json.loads(r.read())

    def stop(self) -> int:
        self.proc.send_signal(signal.SIGTERM)
        try:
            return self.proc.wait(10)  # Home Assistant kills it after 10 s
        except subprocess.TimeoutExpired:
            self.proc.kill()
            raise


def test_the_app_starts_stops_and_starts_again(tmp_path):
    app = App(tmp_path)
    try:
        end = time.time() + 30
        state = app.get("api/state")
        while not all(s["position"] for s in state["ships"]) and time.time() < end:
            time.sleep(0.2)
            state = app.get("api/state")
        assert {s["name"] for s in state["ships"]} == {"Silja Serenade", "Silja Symphony", "Viking Cinderella",
                                                       "Viking Gabriella"}
        assert all(s["position"] for s in state["ships"]) and state["fleet_ships"] and state["zones"]
        assert app.get("api/backup/begin", "POST") == {"begin": True}
        assert app.get("api/backup/end", "POST") == {"end": True}
    finally:
        code = app.stop()
    assert code == 0

    app = App(tmp_path)
    try:
        again = app.get("api/state")
        assert [s["mmsi"] for s in again["ships"]] == [s["mmsi"] for s in state["ships"]]
        assert again["positions_stored"] >= state["positions_stored"] > 0
    finally:
        code = app.stop()
    assert code == 0
    log = (tmp_path / "log.txt").read_text()
    assert "Traceback" not in log and "stopped on an error" not in log, log[-3000:]
