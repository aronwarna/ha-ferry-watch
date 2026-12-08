import asyncio
import time
from types import SimpleNamespace

from ferrywatch import aurora_alert as A


def local(y, mo, d, h, mi=0):
    return time.mktime((y, mo, d, h, mi, 0, 0, 0, -1))


def test_settings_defaults_and_floor():
    assert A.settings({}) == (True, 50, 21)
    assert A.settings({"fw-aurora-alert": "0"})[0] is False
    assert A.settings({"fw-aurora-level": "30"})[1] == 50  # never under 50 %
    assert A.settings({"fw-aurora-level": "70", "fw-aurora-until": "24"})[1:] == (70, 24)
    assert A.settings({"fw-aurora-level": "x"})[1] == 50


def test_quiet_hours_and_nights():
    assert not A.quiet_hours(local(2026, 12, 8, 17), 21)
    assert A.quiet_hours(local(2026, 12, 8, 21, 5), 21)
    assert A.quiet_hours(local(2026, 12, 9, 2), 21)
    assert not A.quiet_hours(local(2026, 12, 9, 2), 24)
    assert A.night_of(local(2026, 12, 9, 2)) == A.night_of(local(2026, 12, 8, 19)) == "2026-12-08"


def test_once_a_night_unless_it_climbs_a_lot():
    assert not A.should_send(49, 50, None, "n")
    assert A.should_send(55, 50, None, "n")
    assert not A.should_send(60, 50, {"night": "n", "seen": 55}, "n")
    assert A.should_send(75, 50, {"night": "n", "seen": 55}, "n")
    assert A.should_send(55, 50, {"night": "earlier", "seen": 90}, "n")


def fake_fw(seen, phone=(60.1, 24.4), prefs=None):
    kv = {"prefs": prefs or {}}
    sent = []
    run = {"times": [1000], "fields": ["prob", "seen", "cloud", "dark"],
           "points": [[59.0, 24.0], [60.0, 24.0], [65.0, 25.0]]}
    rows = [[10, 1, 50, 1], [80, seen, 10, 1], [90, 90, 0, 1]]

    async def run_for(oid, now):
        return run

    async def values_at(oid, t):
        return rows

    async def fix(entity):
        return (*phone, 60) if phone else None

    async def deliver(title, text, data):
        sent.append((title, text, data))

    async def panel():
        return "https://ha.local/ferry"

    fw = SimpleNamespace(
        store=SimpleNamespace(kv_get=lambda k, d=None: kv.get(k, d), kv_set=lambda k, v: kv.__setitem__(k, v)),
        ha=SimpleNamespace(_phone_fix=fix),
        overlays=SimpleNamespace(registry={"aurora": object()}, run_for=run_for, values_at=values_at),
        notifier=SimpleNamespace(_deliver=deliver, get_panel_url=panel),
        options=SimpleNamespace(phone_entity="device_tracker.p", notify_service="notify.p"),
        web=SimpleNamespace(broadcast=lambda m: sent.append(("panel", m))),
    )
    return fw, sent, kv


def test_check_sends_once_with_the_chance_at_the_phone():
    evening = local(2026, 12, 8, 19)
    fw, sent, kv = fake_fw(62)
    w = A.AuroraWatch(fw)
    assert asyncio.run(w.check(evening)) == "sent at 62%"
    title, text, data = sent[0]
    assert title == "Northern lights" and "62% chance" in text and "clear sky" in text
    assert data["clickAction"] == "https://ha.local/ferry" and sent[1][0] == "panel"
    assert kv[A.LAST_KEY]["seen"] == 62
    assert asyncio.run(w.check(evening + 900)).startswith("62%")  # not again tonight
    assert len(sent) == 2


def test_check_holds_back():
    fw, sent, _ = fake_fw(40)
    assert asyncio.run(A.AuroraWatch(fw).check(local(2026, 12, 8, 19))) == "40% (alert from 50%)"
    fw, sent, _ = fake_fw(80)
    assert asyncio.run(A.AuroraWatch(fw).check(local(2026, 12, 8, 22))) == "quiet after 21:00"
    fw, sent, _ = fake_fw(80, prefs={"fw-aurora-alert": "0"})
    assert asyncio.run(A.AuroraWatch(fw).check(local(2026, 12, 8, 19))) == "off"
    fw, sent, _ = fake_fw(80, phone=None)
    assert asyncio.run(A.AuroraWatch(fw).check(local(2026, 12, 8, 19))) == "phone location unknown"
    fw, sent, _ = fake_fw(80, phone=(40.0, 10.0))
    assert asyncio.run(A.AuroraWatch(fw).check(local(2026, 12, 8, 19))) == "outside the nowcast"
    assert not sent
