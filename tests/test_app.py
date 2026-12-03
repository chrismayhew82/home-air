import asyncio, json, time, os
from datetime import datetime
from zoneinfo import ZoneInfo

import aiohttp, pytest
from aiohttp import web
from aiohttp.test_utils import TestServer
from fastapi.testclient import TestClient

from app import energy, maintenance, tapo
from app.db import DB
from app.engine import Engine, TZ
from app.fake_module import FakeUnit, build_app
from app.main import create_app
from app.wfrac import Identity, Refused, SlotsFull, UnitClient, describe


async def no_sleep(_): return None


import app.wfrac as _w
_w.BUSY_WAITS = (0, 0, 0, 0, 0)


class Rig:
    """Real client + real HTTP + fake module frames."""
    async def __aenter__(self):
        self.session = aiohttp.ClientSession()
        self.servers = []
        return self
    async def __aexit__(self, *a):
        for s in self.servers:
            await s.close()
        await self.session.close()
    async def module(self, unit):
        s = TestServer(build_app(unit)); await s.start_server(); self.servers.append(s)
        return s.port
    async def client(self, unit, **kw):
        c = UnitClient(self.session, Identity("127.0.0.1", await self.module(unit), **kw), sleep=no_sleep)
        await c.register()
        return c


def run(coro): return asyncio.run(coro)


def test_counter_delta():
    assert energy.counter_delta(None, 1.0) == 0
    assert energy.counter_delta(1.0, None) == 0
    assert energy.counter_delta(1.0, 1.75) == .75
    assert energy.counter_delta(1.75, 1.75) == 0
    assert energy.counter_delta(1.75, 0) == 0


def test_cost_and_projection():
    assert energy.cost_dollars(10, 33) == pytest.approx(3.30)
    assert energy.project_month(10, 2026, 11, 2) == pytest.approx(150)
    assert energy.estimated_kwh(.8, 3600, True) == pytest.approx(.8)
    assert energy.estimated_kwh(.8, 3600, False) == 0


def test_read_decodes_frame():
    async def go():
        async with Rig() as r:
            unit = FakeUnit("A", power=True, mode=4, setpoint=21.5, indoor=25.0, outdoor=30.0, kwh=1.75, fan=2)
            s = await (await r.client(unit)).read()
            assert s["power"] and s["mode"] == 4 and s["setpoint"] == 21.5 and s["fan"] == 2
            assert s["raw_kwh"] == 1.75 and s["running"] and s["error"] is None
            assert abs(s["indoor"] - 25) < .6 and abs(s["outdoor"] - 30) < .6
    run(go())


def test_command_changes_only_named_fields():
    async def go():
        async with Rig() as r:
            unit = FakeUnit("A", power=False, mode=4, setpoint=22, fan=3, ud=2)
            c = await r.client(unit)
            s = await c.command({"power": True})
            assert s["power"] and unit.power
            assert (unit.mode, unit.setpoint, unit.fan, unit.ud) == (4, 22, 3, 2)
            await c.command({"setpoint": 23.5, "mode": 1})
            assert (unit.setpoint, unit.mode, unit.fan) == (23.5, 1, 3)
    run(go())


def test_every_mode_and_fan_round_trips():
    async def go():
        async with Rig() as r:
            unit = FakeUnit("A")
            c = await r.client(unit)
            for mode in range(5):
                assert (await c.command({"mode": mode}))["mode"] == mode
            for fan in range(5):
                assert (await c.command({"fan": fan}))["fan"] == fan
    run(go())


def test_waits_out_other_apps_lock():
    async def go():
        async with Rig() as r:
            unit = FakeUnit("A"); c = await r.client(unit)
            waits = []
            async def sleep(s):
                waits.append(s)
                if s > 2: unit.lock_until = 0
            c.sleep = sleep
            unit.lock_owner, unit.lock_until = "phone", time.time() + 30
            assert (await c.command({"power": True}))["power"]
            assert 25 < max(waits) < 33
    run(go())


def test_reports_when_lock_stays():
    async def go():
        async with Rig() as r:
            unit = FakeUnit("A"); c = await r.client(unit)
            unit.lock_owner, unit.lock_until = "phone", time.time() + 500
            with pytest.raises(Refused):
                await c.command({"power": True})
            assert not unit.power
    run(go())


def test_repairs_lost_pairing():
    async def go():
        async with Rig() as r:
            unit = FakeUnit("A"); c = await r.client(unit)
            unit.accounts.clear()
            assert (await c.command({"power": True}))["power"]
    run(go())


def test_full_slots_reported():
    async def go():
        async with Rig() as r:
            unit = FakeUnit("A", accounts={"a", "b", "c", "d"})
            with pytest.raises(SlotsFull):
                await r.client(unit)
    run(go())


async def _engine(r, tmp, units, clock):
    db = DB(str(tmp / "t.db"))
    e = Engine(db, r.session, clock=clock, sleep=no_sleep)
    ids = []
    for i, u in enumerate(units):
        port = await r.module(u); u.accounts.add("op")
        uid = db.run("INSERT INTO units(name,host,port,airco_id,operator_id,device_id,method) VALUES(?,?,?,?,?,?,?)",
                     f"U{i}", "127.0.0.1", port, u.airco_id, "op", "dev", "http")
        e.attach(db.one("SELECT * FROM units WHERE id=?", uid)); ids.append(uid)
    return db, e, ids


def test_energy_ledger_across_runs(tmp_path):
    async def go():
        async with Rig() as r:
            t = [1_790_000_000.0]
            u = FakeUnit("A", power=True, kwh=1.0)
            db, e, (uid,) = await _engine(r, tmp_path, [u], lambda: t[0])
            db.set("rate_c_per_kwh", 40)
            for kwh in (1.0, 1.5, 2.0, 2.0, 0.0, 0.5):   # new run after 2.0
                u.kwh = kwh; t[0] += 60
                await e.poll_unit(uid)
            row = db.one("SELECT SUM(kwh) k, SUM(cost) c FROM energy")
            assert row["k"] == pytest.approx(1.5) and row["c"] == pytest.approx(.6)
    run(go())


def test_rate_change_keeps_past_costs(tmp_path):
    async def go():
        async with Rig() as r:
            t = [1_790_000_000.0]
            u = FakeUnit("A", power=True, kwh=1.0)
            db, e, (uid,) = await _engine(r, tmp_path, [u], lambda: t[0])
            await e.poll_unit(uid)
            db.set("rate_c_per_kwh", 50); u.kwh = 2.0; t[0] += 60; await e.poll_unit(uid)
            db.set("rate_c_per_kwh", 10); u.kwh = 3.0; t[0] += 60; await e.poll_unit(uid)
            assert db.one("SELECT SUM(cost) c FROM energy")["c"] == pytest.approx(.6)
    run(go())


def test_estimate_when_no_counter(tmp_path):
    async def go():
        async with Rig() as r:
            t = [1_790_000_000.0]
            u = FakeUnit("A", power=True, kwh=None)
            db, e, (uid,) = await _engine(r, tmp_path, [u], lambda: t[0])
            await e.poll_unit(uid); t[0] += 3600; await e.poll_unit(uid)
            row = db.one("SELECT kwh, estimated FROM energy")
            assert row["kwh"] == pytest.approx(.8) and row["estimated"] == 1
    run(go())


def test_flags_outside_changes_only(tmp_path):
    async def go():
        async with Rig() as r:
            t = [1_790_000_000.0]
            u = FakeUnit("A")
            db, e, (uid,) = await _engine(r, tmp_path, [u], lambda: t[0])
            await e.poll_unit(uid)
            await e.command(uid, {"power": True}, "you"); t[0] += 80; await e.poll_unit(uid)
            assert not db.all("SELECT * FROM events WHERE source='outside'")
            u.power = False; t[0] += 60; await e.poll_unit(uid)
            assert len(db.all("SELECT * FROM events WHERE source='outside'")) == 1
    run(go())


def test_schedule_runs_once_on_right_day(tmp_path):
    async def go():
        async with Rig() as r:
            # Monday 2 Nov 2026 08:00 Brisbane
            base = datetime(2026, 11, 2, 8, 0, 5, tzinfo=TZ).timestamp()
            t = [base]
            u = FakeUnit("A")
            db, e, (uid,) = await _engine(r, tmp_path, [u], lambda: t[0])
            await e.poll_unit(uid)
            db.run("INSERT INTO schedules(name,unit_ids,days,time,action) VALUES('s',?,?,?,?)", f"[{uid}]", "[0]", "08:00", '{"power":true,"mode":1,"setpoint":23}')
            db.run("INSERT INTO schedules(name,unit_ids,days,time,action) VALUES('tue',?,?,?,?)", f"[{uid}]", "[1]", "08:00", '{"setpoint":30}')
            await e.tick()
            assert u.power and u.setpoint == 23 and u.writes == 1
            t[0] += 15; await e.tick()
            assert u.writes == 1
    run(go())


def test_timer_fires_and_clears(tmp_path):
    async def go():
        async with Rig() as r:
            t = [1_790_000_000.0]
            u = FakeUnit("A", power=True)
            db, e, (uid,) = await _engine(r, tmp_path, [u], lambda: t[0])
            await e.poll_unit(uid)
            db.run("INSERT INTO timers(unit_id,at,action) VALUES(?,?,?)", uid, int(t[0]) + 60, '{"power":false}')
            await e.tick(); assert u.power
            t[0] += 61; await e.tick(); assert not u.power
            assert not db.all("SELECT * FROM timers")
    run(go())


def test_rule_acts_on_crossing_and_respects_manual_off(tmp_path):
    async def go():
        async with Rig() as r:
            t = [1_790_000_000.0]
            u = FakeUnit("A", mode=1)
            db, e, (uid,) = await _engine(r, tmp_path, [u], lambda: t[0])
            await e.poll_unit(uid)
            db.run("INSERT INTO rules(name,unit_id,metric,high,low,action) VALUES('g',?,?,?,?,?)", uid, "humidity", 75, 62, '{"mode":4,"setpoint":21}')
            e.state[uid]["humidity"] = 70; await e.tick(); assert not u.power
            e.state[uid]["humidity"] = 80; await e.tick(); assert u.power and u.mode == 4
            u.power = False; e.state[uid]["power"] = False       # someone switches it off
            e.state[uid]["humidity"] = 81; await e.tick(); assert not u.power   # stays off
            u.power = True; e.state[uid]["power"] = True
            e.state[uid]["humidity"] = 60; await e.tick(); assert not u.power   # below low: off
    run(go())


def test_auto_off(tmp_path):
    async def go():
        async with Rig() as r:
            t = [1_790_000_000.0]
            u = FakeUnit("A", power=True)
            db, e, (uid,) = await _engine(r, tmp_path, [u], lambda: t[0])
            db.run("UPDATE units SET auto_off_hours=2 WHERE id=?", uid)
            await e.poll_unit(uid); t[0] += 3600; await e.tick(); assert u.power
            t[0] += 3700; await e.tick(); assert not u.power
    run(go())


def test_alerts_offline_fault_and_recovery(tmp_path):
    async def go():
        async with Rig() as r:
            t = [1_790_000_000.0]
            u = FakeUnit("A")
            db, e, (uid,) = await _engine(r, tmp_path, [u], lambda: t[0])
            await e.poll_unit(uid)
            active = lambda: [a["kind"] for a in db.all("SELECT kind FROM alerts WHERE resolved_ts IS NULL")]
            u.offline = True
            await e.poll_unit(uid); await e.poll_unit(uid); assert active() == []
            await e.poll_unit(uid); assert active() == ["offline"]
            u.offline = False; await e.poll_unit(uid); assert active() == []
            u.error = 5; await e.poll_unit(uid); assert active() == ["fault"]; await e.poll_unit(uid)
            assert len(db.all("SELECT * FROM alerts WHERE kind='fault'")) == 1
    run(go())


def test_sensibo_humidity_is_read_only(tmp_path):
    async def go():
        async with Rig() as r:
            hits = []
            async def pods(req):
                hits.append(req.method)
                return web.json_response({"result": [{"id": "pod1", "room": {"name": "Main"}, "measurements": {"humidity": 81, "temperature": 26}}]})
            app = web.Application(); app.router.add_get("/users/me/pods", pods)
            s = TestServer(app); await s.start_server(); r.servers.append(s)
            u = FakeUnit("A")
            db, e, (uid,) = await _engine(r, tmp_path, [u], lambda: time.time())
            e.sensibo_base = f"http://127.0.0.1:{s.port}"
            db.set("sensibo_api_key", "k"); db.run("UPDATE units SET sensibo_pod_id='pod1' WHERE id=?", uid)
            await e.poll_sensibo(); await e.poll_unit(uid)
            assert e.state[uid]["humidity"] == 81 and hits == ["GET"]
            assert db.one("SELECT humidity FROM samples")["humidity"] == 81
    run(go())


# ---- HTTP API -------------------------------------------------------------
def api(tmp_path, password=""):
    return TestClient(create_app(str(tmp_path / "a.db"), password=password, background=False))


def test_password_guard(tmp_path):
    with api(tmp_path, "secret") as c:
        assert c.get("/api/dashboard").status_code == 401
        assert c.post("/api/units/1/state", json={"power": True}).status_code == 401
        assert c.post("/api/login", json={"password": "x"}).status_code == 401
        assert c.post("/api/login", json={"password": "secret"}).status_code == 200
        assert c.get("/api/dashboard").status_code == 200
        assert c.get("/").status_code == 200


def test_settings_never_return_sensibo_key(tmp_path):
    with api(tmp_path) as c:
        c.patch("/api/settings", json={"sensibo_api_key": "TOPSECRET", "rate_c_per_kwh": 31.5})
        body = c.get("/api/settings").text
        assert "TOPSECRET" not in body and '"sensibo_connected":true' in body and '"rate_is_example":false' in body


def test_input_validation(tmp_path):
    with api(tmp_path) as c:
        bad = lambda r: r.status_code == 422
        assert bad(c.post("/api/units/1/state", json={"setpoint": 22.3}))
        assert bad(c.post("/api/units/1/state", json={"setpoint": 50}))
        assert bad(c.post("/api/units/1/state", json={"mode": 9}))
        assert bad(c.post("/api/units", json={"name": "x", "host": "bad host;"}))
        assert bad(c.post("/api/discover?subnet=8.8.8.0/24"))
        assert bad(c.post("/api/discover?subnet=10.0.0.0/8"))
        assert bad(c.get("/api/costs?month=2026-13"))
        assert c.post("/api/units/99/state", json={"power": True}).status_code == 404


def test_add_control_and_cost_flow(tmp_path):
    with api(tmp_path) as c:
        portal = c.portal
        unit = FakeUnit("A", power=False, kwh=0)
        async def start():
            s = TestServer(build_app(unit)); await s.start_server(); return s
        server = portal.call(start)
        r = c.post("/api/units", json={"name": "Office", "host": "127.0.0.1", "port": server.port})
        assert r.status_code == 200, r.text
        uid = r.json()["id"]
        assert c.post(f"/api/units/{uid}/state", json={"power": True, "mode": 1, "setpoint": 22.5}).json()["setpoint"] == 22.5
        assert unit.power
        d = c.get("/api/dashboard").json()
        assert d["units"][0]["state"]["power"] and d["rate_is_example"]
        assert c.post(f"/api/units/{uid}/timer", json={"minutes": 30, "action": {"power": False}}).status_code == 200
        assert c.get("/api/dashboard").json()["units"][0]["timer"]["action"] == {"power": False}
        assert c.get(f"/api/units/{uid}/history?range=hour").json()["samples"]
        assert c.post("/api/schedules", json={"name": "a", "unit_ids": [uid], "days": [0], "time": "08:00", "action": {"power": True}}).status_code == 200
        assert c.post("/api/rules", json={"name": "b", "unit_id": uid, "metric": "humidity", "high": 60, "low": 70, "action": {}}).status_code == 422
        assert c.delete(f"/api/units/{uid}").status_code == 200
        assert not unit.accounts   # slot freed
        portal.call(server.close)


# ---- room sensors, stats, maintenance ------------------------------------------
class Child:
    def __init__(self, id, mods): self.device_id, self.alias, self.model, self.modules = id, "Office", "T315", mods
class Temp:
    temperature = 23.4
class Hum:
    humidity = 58
class Hub:
    children = [Child("a", {tapo.Module.TemperatureSensor: Temp(), tapo.Module.HumiditySensor: Hum()}), Child("b", {})]


def test_tapo_hub_children_are_read():
    assert tapo.sensors_from(Hub()) == [{"id": "a", "name": "Office", "temperature": 23.4, "humidity": 58}]


def test_tapo_replaces_room_temp_and_stale_readings_drop(tmp_path):
    async def go():
        async with Rig() as r:
            t = [1_790_000_000.0]
            u = FakeUnit("A", indoor=30.0)
            db, e, (uid,) = await _engine(r, tmp_path, [u], lambda: t[0])
            async def reader(*a): return [{"id": "a", "name": "x", "temperature": 23.4, "humidity": 58}]
            e.tapo_reader = reader
            for k in ("tapo_host", "tapo_username", "tapo_password"): db.set(k, "x")
            db.run("UPDATE units SET tapo_device_id='a' WHERE id=?", uid)
            await e.poll_tapo(); await e.poll_unit(uid)
            s = db.one("SELECT sensor_temp, humidity, indoor FROM samples")
            assert s["sensor_temp"] == 23.4 and s["humidity"] == 58 and s["indoor"] > 29
            db.run("INSERT INTO rules(name,unit_id,metric,high,low,action) VALUES('g',?,?,?,?,?)", uid, "temperature", 28, 25, '{"mode":1,"setpoint":24}')
            await e._run_rules(); assert not u.power  # 23.4 from the sensor, not the AC's 30
            t[0] += 1300; await e.poll_unit(uid)
            assert e.state[uid]["humidity"] is None and e.state[uid]["sensor_temp"] is None
    run(go())


def test_tapo_failure_is_reported_not_raised(tmp_path):
    async def go():
        async with Rig() as r:
            db, e, (uid,) = await _engine(r, tmp_path, [FakeUnit("A")], time.time)
            async def reader(*a): raise tapo.TapoError("nope")
            e.tapo_reader = reader
            for k in ("tapo_host", "tapo_username", "tapo_password"): db.set(k, "x")
            db.run("UPDATE units SET tapo_device_id='a' WHERE id=?", uid)
            await e.poll_tapo(); assert e.tapo_error == "nope"
    run(go())


def test_maintenance_status():
    now = 1_790_000_000
    day = 86400
    t = lambda days, **kw: {"last_done_ts": now - days * day, "run_seconds_at_done": 0, "interval_days": 90, "interval_run_hours": 250, **kw}
    assert maintenance.status({**t(0), "last_done_ts": None}, 0, now)["state"] == "unknown"
    assert maintenance.status(t(10), 0, now)["state"] == "ok"
    assert maintenance.status(t(80), 0, now)["state"] == "soon"
    assert maintenance.status(t(91), 0, now)["state"] == "due"
    assert maintenance.status(t(10), 251 * 3600, now)["state"] == "due"       # hours arrive first
    assert maintenance.status(t(10), 230 * 3600, now)["state"] == "soon"
    s = maintenance.status(t(10, run_seconds_at_done=100 * 3600), 150 * 3600, now)
    assert s["days_left"] == 80 and s["hours_left"] == 200


def test_run_hours_count_only_while_on_and_cap_gaps(tmp_path):
    async def go():
        async with Rig() as r:
            t = [1_790_000_000.0]
            u = FakeUnit("A", power=True)
            db, e, (uid,) = await _engine(r, tmp_path, [u], lambda: t[0])
            await e.poll_unit(uid)
            t[0] += 60; await e.poll_unit(uid)
            t[0] += 7200; await e.poll_unit(uid)      # NAS was down: count at most 300s
            u.power = False; t[0] += 60; await e.poll_unit(uid)
            t[0] += 60; await e.poll_unit(uid)
            assert db.one("SELECT run_seconds r FROM units")["r"] == 360
    run(go())


def test_maintenance_flow_and_alert(tmp_path):
    with api(tmp_path) as c:
        unit = FakeUnit("A", power=False, kwh=0)
        async def start():
            s = TestServer(build_app(unit)); await s.start_server(); return s
        server = c.portal.call(start)
        uid = c.post("/api/units", json={"name": "Office", "host": "127.0.0.1", "port": server.port}).json()["id"]
        m = c.get("/api/maintenance").json()
        assert [t["name"] for t in m["tasks"]][0] == "Clean filters" and m["tasks"][0]["state"] == "unknown"
        assert c.get("/api/dashboard").json()["maintenance"]["unknown"] == 3
        tid = m["tasks"][0]["id"]
        assert c.post(f"/api/maintenance/{tid}/done", json={"date": "2020-01-01"}).status_code == 200
        d = c.get("/api/dashboard").json()
        assert d["maintenance"]["due"] == 1 and any(a["kind"] == f"care-{tid}" for a in d["alerts"])
        assert c.post(f"/api/maintenance/{tid}/done", json={"note": "washed"}).status_code == 200
        d = c.get("/api/dashboard").json()
        assert d["maintenance"]["due"] == 0 and not d["alerts"]
        m = c.get("/api/maintenance").json()
        assert m["tasks"][0]["state"] == "ok" and m["log"][0]["note"] == "washed" and len(m["log"]) == 2
        # an older date logs history but doesn't reset the reminder
        before = m["tasks"][0]["last_done_ts"]
        c.post(f"/api/maintenance/{tid}/done", json={"date": "2021-01-01"})
        assert c.get("/api/maintenance").json()["tasks"][0]["last_done_ts"] == before
        assert c.post("/api/maintenance", json={"unit_id": uid, "name": "Test drain"}).status_code == 422
        assert c.post(f"/api/maintenance/{tid}/done", json={"date": "2999-01-01"}).status_code == 422
        assert c.patch(f"/api/maintenance/{tid}", json={"interval_days": 0, "interval_run_hours": 0}).status_code == 422
        new = c.post("/api/maintenance", json={"unit_id": uid, "name": "Test drain", "interval_days": 30}).json()["id"]
        assert c.delete(f"/api/maintenance/{new}").status_code == 200
        c.portal.call(server.close)


def test_stats_ranges_and_summary(tmp_path):
    with api(tmp_path) as c:
        db = c.app.state.db
        now = int(time.time())
        uid = db.run("INSERT INTO units(name,host,port,airco_id,operator_id,device_id) VALUES('R','h',1,'a','o','d')")
        db.many("INSERT INTO samples(ts,unit_id,indoor,outdoor,humidity,sensor_temp,power) VALUES(?,?,?,?,?,?,0)", [
            (now - 100, uid, 30.0, 20.0, 50.0, 22.0), (now - 90000, uid, 26.0, 18.0, 70.0, None), (now - 400 * 86400, uid, 99.0, 99.0, 99.0, None)])
        day = c.get("/api/stats?range=day").json()["units"][0]
        assert day["avg_temp"] == 22 and day["max_hum"] == 50     # sensor wins over the AC reading
        year = c.get("/api/stats?range=year").json()
        u = year["units"][0]
        assert u["min_temp"] == 22 and u["max_temp"] == 26 and u["avg_hum"] == 60 and len(u["temp"]) >= 1  # old sample excluded
        assert c.get("/api/stats?range=decade").status_code == 422


def test_tapo_password_never_returned(tmp_path):
    with api(tmp_path) as c:
        c.patch("/api/settings", json={"tapo_host": "1.2.3.4", "tapo_username": "me@x", "tapo_password": "HUBSECRET"})
        body = c.get("/api/settings").text
        assert "HUBSECRET" not in body and '"tapo_connected":true' in body


def test_busy_module_is_retried():
    async def go():
        async with Rig() as r:
            unit = FakeUnit("A", busy_answers=3)
            c = await r.client(unit)                 # pairing rides out three 501s
            unit.busy_answers = 2
            assert (await c.command({"power": True}))["power"] and unit.power
            unit.busy_answers = 99
            with pytest.raises(Exception):
                await c.read()                       # still busy after every wait: gives up
    run(go())


def test_follows_ac_to_new_address_after_power_cut(tmp_path):
    async def go():
        async with Rig() as r:
            t = [1_790_000_000.0]
            u = FakeUnit("A")
            db, e, (uid,) = await _engine(r, tmp_path, [u], lambda: t[0])
            db.run("UPDATE units SET host='127.0.0.9' WHERE id=?", uid)  # router moved it
            e.attach(db.one("SELECT * FROM units WHERE id=?", uid))
            scans = []
            async def scanner(session, net):
                scans.append(net); return [{"host": "127.0.0.1", "airco_id": u.airco_id}]
            e.scanner = scanner
            for _ in range(3):
                await e.poll_unit(uid)
            assert scans == ["127.0.0.0/24"]
            assert db.one("SELECT host FROM units WHERE id=?", uid)["host"] == "127.0.0.1"
            await e.poll_unit(uid)
            assert db.all("SELECT kind FROM alerts WHERE resolved_ts IS NULL") == []
    run(go())


def test_untangles_two_acs_whose_addresses_swapped(tmp_path):
    async def go():
        async with Rig() as r:
            t = [1_790_000_000.0]
            a, b = FakeUnit("A"), FakeUnit("B")
            db, e, (ua, ub) = await _engine(r, tmp_path, [a, b], lambda: t[0])
            port = lambda uid: db.one("SELECT port FROM units WHERE id=?", uid)["port"]
            pa, pb = port(ua), port(ub)
            # router swapped them: each row now points at the other AC; both still answer
            db.run("UPDATE units SET host='127.0.0.1', port=? WHERE id=?", pb, ua)
            db.run("UPDATE units SET host='127.0.0.1', port=? WHERE id=?", pa, ub)
            for uid in (ua, ub):
                e.attach(db.one("SELECT * FROM units WHERE id=?", uid))
            async def scanner(session, net):
                return [{"host": "127.0.0.5", "airco_id": a.airco_id}, {"host": "127.0.0.9", "airco_id": b.airco_id}]
            e.scanner = scanner
            await e.check_identity()
            assert db.one("SELECT host FROM units WHERE id=?", ua)["host"] == "127.0.0.5"
            assert db.one("SELECT host FROM units WHERE id=?", ub)["host"] == "127.0.0.9"
    run(go())


def test_follows_tapo_hub_to_new_address(tmp_path):
    async def go():
        async with Rig() as r:
            db, e, (uid,) = await _engine(r, tmp_path, [FakeUnit("A")], time.time)
            async def reader(host, *a):
                if host != "192.168.68.90": raise tapo.TapoError("gone")
                return [{"id": "a", "name": "x", "temperature": 23.4, "humidity": 61}]
            async def finder(net, user, pw, ids):
                assert net == "192.168.68.0/24" and ids == {"a"}; return "192.168.68.90"
            e.tapo_reader, e.hub_finder = reader, finder
            db.set("tapo_host", "192.168.68.60"); db.set("tapo_username", "u"); db.set("tapo_password", "p")
            db.run("UPDATE units SET tapo_device_id='a' WHERE id=?", uid)
            await e.poll_tapo()
            assert db.get("tapo_host") == "192.168.68.90" and e.tapo_error is None
            assert e.sensor[uid]["humidity"] == 61
    run(go())
