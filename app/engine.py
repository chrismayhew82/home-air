"""Polling, cost ledger, automations and alerts."""
from __future__ import annotations

import asyncio
import ipaddress
import json
import logging
import time
from datetime import datetime
from typing import Any, Callable
from zoneinfo import ZoneInfo

import aiohttp
from pywfrac import WfRacError

from . import energy, maintenance, sensibo, tapo
from .db import DB
from .wfrac import Identity, Refused, UnitClient, WrongUnit, scan

log = logging.getLogger("homeair")
TZ = ZoneInfo("Australia/Brisbane")
POLL_SECONDS = 60
SENSIBO_SECONDS = 300
TAPO_SECONDS = 300
SENSOR_STALE_SECONDS = 1200
MAX_RUN_STEP_SECONDS = 300
MAINTENANCE_CHECK_SECONDS = 3600
OFFLINE_AFTER_FAILURES = 3
RELOCATE_EVERY_SECONDS = 600
IDENTITY_CHECK_SECONDS = 900
KEEP_FULL_DETAIL_DAYS = 90
MODES = ["Auto", "Cool", "Heat", "Fan", "Dry"]
WATCHED = ("power", "mode", "setpoint")


def local_day(ts: float) -> str:
    return datetime.fromtimestamp(ts, TZ).strftime("%Y-%m-%d")


def summary(state: dict[str, Any]) -> str:
    if not state.get("power"):
        return "off"
    mode = MODES[state["mode"]] if 0 <= state["mode"] < 5 else "?"
    return mode if state["mode"] == 3 else f"{mode} {state['setpoint']:g}°"


def action_text(action: dict[str, Any]) -> str:
    if not action.get("power", True):
        return "off"
    parts = []
    if "mode" in action:
        parts.append(MODES[action["mode"]])
    if "setpoint" in action:
        parts.append(f"{action['setpoint']:g}°")
    return " ".join(parts) or "on"


class Engine:
    def __init__(self, db: DB, session: aiohttp.ClientSession,
                 clock: Callable[[], float] = time.time, sensibo_base: str = sensibo.BASE,
                 sleep=asyncio.sleep) -> None:
        self.db, self.session, self.clock, self.sensibo_base = db, session, clock, sensibo_base
        self.sleep = sleep
        self.clients: dict[int, UnitClient] = {}
        self.state: dict[int, dict[str, Any]] = {}
        self.failures: dict[int, int] = {}
        self.sensor: dict[int, dict[str, Any]] = {}
        self.tapo_reader = tapo.read_sensors
        self.hub_finder = tapo.find_hub
        self.last_hub_search = 0.0
        self.tapo_error: str | None = None
        self.humid_since: dict[int, float] = {}
        self.on_since: dict[int, float] = {}
        self.last_poll: dict[int, float] = {}
        self.expect_until: dict[int, float] = {}
        self.sensibo_error: str | None = None
        self.tasks: list[asyncio.Task] = []
        self.last_relocate = 0.0
        self.scanner = scan
        for unit in db.all("SELECT * FROM units"):
            self.attach(unit)

    def attach(self, unit: dict[str, Any]) -> None:
        self.clients[unit["id"]] = UnitClient(self.session, Identity(
            unit["host"], unit["port"], unit["operator_id"], unit["device_id"],
            unit["airco_id"], unit["method"]), sleep=self.sleep)

    def detach(self, unit_id: int) -> None:
        self.clients.pop(unit_id, None)
        self.state.pop(unit_id, None)

    def start(self) -> None:
        self.tasks = [asyncio.create_task(self._forever(self.poll_all, POLL_SECONDS)),
                      asyncio.create_task(self._forever(self.tick, 15)),
                      asyncio.create_task(self._forever(self.check_identity, IDENTITY_CHECK_SECONDS)),
                      asyncio.create_task(self._forever(self.poll_sensibo, SENSIBO_SECONDS)),
                      asyncio.create_task(self._forever(self.poll_tapo, TAPO_SECONDS)),
                      asyncio.create_task(self._forever(self.check_maintenance, MAINTENANCE_CHECK_SECONDS)),
                      asyncio.create_task(self._forever(self.prune, 86400))]

    async def stop(self) -> None:
        for task in self.tasks:
            task.cancel()
        await asyncio.gather(*self.tasks, return_exceptions=True)

    async def _forever(self, fn, every: float) -> None:
        while True:
            try:
                await fn()
            except asyncio.CancelledError:
                raise
            except Exception:  # keep the service alive through any one bad cycle
                log.exception("%s failed", fn.__name__)
            await asyncio.sleep(every)

    # ---- polling -----------------------------------------------------------
    async def poll_all(self) -> None:
        async def staggered(i: int, uid: int) -> None:
            await self.sleep(i * 2)
            await self.poll_unit(uid)
        await asyncio.gather(*(staggered(i, u) for i, u in enumerate(list(self.clients))))

    async def poll_unit(self, unit_id: int) -> None:
        client = self.clients.get(unit_id)
        if not client:
            return
        try:
            state = await client.read()
        except WrongUnit as ex:
            log.warning("unit %s: %s", unit_id, ex)
            self.failures[unit_id] = OFFLINE_AFTER_FAILURES
            await self.relocate(force=True)
            return
        except (WfRacError, KeyError, ValueError, OSError) as ex:
            log.info("unit %s not answering: %s", unit_id, ex)
            self.failures[unit_id] = self.failures.get(unit_id, 0) + 1
            if self.failures[unit_id] >= OFFLINE_AFTER_FAILURES:
                if unit_id in self.state:
                    self.state[unit_id]["online"] = False
                await self.alert(unit_id, "offline", f"{self.name(unit_id)} is not answering on the network.")
                await self.relocate()
            return
        self.failures[unit_id] = 0
        await self.resolve(unit_id, "offline")
        await self.record(unit_id, state)

    async def check_identity(self) -> None:
        """Make sure each address still holds the same AC. After a power cut the router
        can swap two ACs' addresses, and both still answer, so polling alone won't notice."""
        swapped = False
        for unit_id, client in list(self.clients.items()):
            try:
                seen = await client.whoami()
            except (WfRacError, KeyError, ValueError, OSError):
                continue  # offline is handled by polling
            if client.id.airco_id and seen != client.id.airco_id:
                log.warning("unit %s: a different AC (%s) is at %s", unit_id, seen, client.id.host)
                self.failures[unit_id] = OFFLINE_AFTER_FAILURES
                swapped = True
            await self.sleep(2)
        if swapped:
            await self.relocate(force=True)

    async def relocate(self, force: bool = False) -> None:
        """After a power cut the router can hand an AC a new address. Scan the home
        network for each offline AC's ID and follow it to its new address."""
        now = self.clock()
        if not force and now - self.last_relocate < RELOCATE_EVERY_SECONDS:
            return
        self.last_relocate = now
        lost = {u["airco_id"]: u for u in self.db.all("SELECT * FROM units")
                if self.failures.get(u["id"], 0) >= OFFLINE_AFTER_FAILURES}
        if not lost:
            return
        nets = {str(ipaddress.ip_network(f"{u['host']}/24", strict=False)) for u in lost.values()}
        for net in nets:
            for found in await self.scanner(self.session, net):
                unit = lost.get(found["airco_id"])
                if unit and found["host"] != unit["host"]:
                    log.info("%s moved from %s to %s", unit["name"], unit["host"], found["host"])
                    # forget the counter from whichever AC was at the old address, so no bogus cost
                    self.db.run("UPDATE units SET host=?, last_raw_kwh=NULL WHERE id=?", found["host"], unit["id"])
                    self.state.pop(unit["id"], None)
                    self.attach(self.db.one("SELECT * FROM units WHERE id=?", unit["id"]))
                    self.event(unit["id"], "moved", f"Found {unit['name']} at its new address {found['host']}")
                    self.failures[unit["id"]] = 0

    async def record(self, unit_id: int, state: dict[str, Any]) -> None:
        now = self.clock()
        previous = self.state.get(unit_id)
        unit = self.db.one("SELECT * FROM units WHERE id=?", unit_id)
        if unit is None:
            return
        state["online"] = True
        state.update(self.sensor_reading(unit_id))
        state["checked"] = int(now)
        if (previous and previous.get("online", True)
                and any(previous.get(k) != state.get(k) for k in WATCHED)
                and now > self.expect_until.get(unit_id, 0)):
            self.event(unit_id, "outside",
                       f"Changed outside this app to {summary(state)} (remote or Smart M-Air)")
        self.state[unit_id] = state
        if state["power"]:
            self.on_since.setdefault(unit_id, now)
        else:
            self.on_since.pop(unit_id, None)
        self.db.run(
            "INSERT OR REPLACE INTO samples(ts,unit_id,indoor,outdoor,humidity,sensor_temp,power,mode,setpoint,running)"
            " VALUES(?,?,?,?,?,?,?,?,?,?)", int(now), unit_id, state["indoor"], state["outdoor"],
            state["humidity"], state["sensor_temp"], int(state["power"]), state["mode"], state["setpoint"], int(state["running"]))
        self._account(unit, state, now)
        if state["power"] and unit_id in self.last_poll:
            self.db.run("UPDATE units SET run_seconds=run_seconds+? WHERE id=?",
                        min(now - self.last_poll[unit_id], MAX_RUN_STEP_SECONDS), unit_id)
        self.last_poll[unit_id] = now
        await self._check_alerts(unit, state, now)

    def _account(self, unit: dict[str, Any], state: dict[str, Any], now: float) -> None:
        raw = state["raw_kwh"]
        estimated = raw is None
        if estimated:
            elapsed = now - self.last_poll[unit["id"]] if unit["id"] in self.last_poll else 0
            kwh = energy.estimated_kwh(unit["kw_estimate"], elapsed,
                                       state["running"] or (state["power"] and state["mode"] == 3))
        else:
            kwh = energy.counter_delta(unit["last_raw_kwh"], raw)
            if raw != unit["last_raw_kwh"]:
                self.db.run("UPDATE units SET last_raw_kwh=? WHERE id=?", raw, unit["id"])
        if kwh > 0:
            rate = float(self.db.get("rate_c_per_kwh"))
            self.db.run("INSERT INTO energy(ts,day,unit_id,kwh,cost,estimated) VALUES(?,?,?,?,?,?)",
                        int(now), local_day(now), unit["id"], kwh, energy.cost_dollars(kwh, rate), int(estimated))

    async def poll_sensibo(self) -> None:
        key = self.db.get("sensibo_api_key")
        links = {u["sensibo_pod_id"]: u["id"] for u in self.db.all(
            "SELECT id,sensibo_pod_id FROM units WHERE sensibo_pod_id IS NOT NULL")}
        if not key or not links:
            return
        try:
            pods = await sensibo.list_pods(self.session, key, self.sensibo_base)
        except sensibo.SensiboError as ex:
            self.sensibo_error = str(ex)
            return
        self.sensibo_error = None
        for pod in pods:
            uid = links.get(pod["id"])
            if uid is not None:
                self.set_sensor(uid, pod["humidity"], pod["temperature"])

    def set_sensor(self, unit_id: int, humidity: float | None, temperature: float | None) -> None:
        self.sensor[unit_id] = {"humidity": humidity, "temp": temperature, "at": self.clock()}
        if unit_id in self.state:
            self.state[unit_id].update(self.sensor_reading(unit_id))

    def sensor_reading(self, unit_id: int) -> dict[str, Any]:
        """A room sensor's latest values, ignored once they are too old to trust."""
        s = self.sensor.get(unit_id)
        if not s or self.clock() - s["at"] > SENSOR_STALE_SECONDS:
            return {"humidity": None, "sensor_temp": None}
        return {"humidity": s["humidity"], "sensor_temp": s["temp"]}

    async def poll_tapo(self) -> None:
        host, user, password = (self.db.get(k) for k in ("tapo_host", "tapo_username", "tapo_password"))
        links = {u["tapo_device_id"]: u["id"] for u in self.db.all(
            "SELECT id,tapo_device_id FROM units WHERE tapo_device_id IS NOT NULL")}
        if not (host and user and password and links):
            return
        try:
            found = await self.tapo_reader(host, user, password)
        except tapo.TapoError as ex:
            self.tapo_error = str(ex)
            moved = await self.find_tapo_hub(host, user, password, set(links))
            if not moved:
                return
            host = moved
            try:
                found = await self.tapo_reader(host, user, password)
            except tapo.TapoError as ex2:
                self.tapo_error = str(ex2)
                return
        self.tapo_error = None
        for sensor in found:
            uid = links.get(sensor["id"])
            if uid is not None:
                self.set_sensor(uid, sensor["humidity"], sensor["temperature"])

    async def find_tapo_hub(self, host: str, user: str, password: str, sensor_ids: set[str]) -> str | None:
        """The hub may have a new address after a power cut. Look for it, at most every 10 minutes."""
        now = self.clock()
        if now - self.last_hub_search < RELOCATE_EVERY_SECONDS:
            return None
        self.last_hub_search = now
        try:
            net = str(ipaddress.ip_network(f"{host}/24", strict=False))
        except ValueError:
            return None
        new = await self.hub_finder(net, user, password, sensor_ids)
        if new and new != host:
            log.info("Tapo hub moved from %s to %s", host, new)
            self.db.set("tapo_host", new)
            self.event(None, "moved", f"Found the Tapo hub at its new address {new}")
            return new
        return None

    # ---- commands ----------------------------------------------------------
    async def command(self, unit_id: int, changes: dict[str, Any], source: str, text: str | None = None) -> dict[str, Any]:
        client = self.clients[unit_id]
        self.expect_until[unit_id] = self.clock() + 130
        result = await client.command(changes)
        self.expect_until[unit_id] = self.clock() + POLL_SECONDS + 10
        before = self.state.get(unit_id, {})
        merged = {**before, **result, "online": True, **self.sensor_reading(unit_id)}
        self.state[unit_id] = merged
        if merged.get("power"):
            self.on_since.setdefault(unit_id, self.clock())
        else:
            self.on_since.pop(unit_id, None)
        if text is None:
            text = f"Set to {summary(merged)}" if merged.get("power") or "power" in changes else "Changed settings while off"
        self.event(unit_id, source, text)
        return merged

    def event(self, unit_id: int | None, source: str, text: str) -> None:
        self.db.run("INSERT INTO events(ts,unit_id,source,text) VALUES(?,?,?,?)",
                    int(self.clock()), unit_id, source, text)

    def name(self, unit_id: int | None) -> str:
        row = self.db.one("SELECT name FROM units WHERE id=?", unit_id)
        return row["name"] if row else "AC"

    # ---- automations -------------------------------------------------------
    async def _apply(self, unit_id: int, action: dict[str, Any], source: str, text: str) -> None:
        if unit_id not in self.clients:
            return
        try:
            await self.command(unit_id, action, source, text)
        except (Refused, WfRacError, KeyError, ValueError, OSError) as ex:
            log.warning("%s failed on unit %s: %s", source, unit_id, ex)
            self.event(unit_id, "failed", f"{text} did not go through: {ex}")
            await self.alert(unit_id, "automation", f"{self.name(unit_id)}: {text} did not go through.")

    async def tick(self) -> None:
        now = self.clock()
        await self._run_timers(now)
        await self._run_schedules(now)
        await self._run_rules()
        await self._run_auto_off(now)

    async def _run_timers(self, now: float) -> None:
        for t in self.db.all("SELECT * FROM timers WHERE at<=?", int(now)):
            self.db.run("DELETE FROM timers WHERE id=?", t["id"])
            action = json.loads(t["action"])
            await self._apply(t["unit_id"], action, "timer", f"Timer turned {action_text(action)}")

    async def _run_schedules(self, now: float) -> None:
        local = datetime.fromtimestamp(now, TZ)
        hhmm, weekday, stamp = local.strftime("%H:%M"), local.weekday(), local.strftime("%Y-%m-%d %H:%M")
        for s in self.db.all("SELECT * FROM schedules WHERE enabled=1 AND time=?", hhmm):
            if weekday in json.loads(s["days"]) and s["last_run"] != stamp:
                self.db.run("UPDATE schedules SET last_run=? WHERE id=?", stamp, s["id"])
                action = json.loads(s["action"])
                for uid in json.loads(s["unit_ids"]):
                    await self._apply(uid, action, "schedule", f"{s['name']} set {action_text(action)}")

    async def _run_rules(self) -> None:
        """Act only when a reading crosses a limit, so manual changes are left alone."""
        for r in self.db.all("SELECT * FROM rules WHERE enabled=1"):
            state = self.state.get(r["unit_id"])
            state = state or {}
            value = (state.get("sensor_temp") if state.get("sensor_temp") is not None else state.get("indoor")) \
                if r["metric"] == "temperature" else state.get("humidity")
            if value is None:
                continue
            if r["armed"] and value >= r["high"]:
                self.db.run("UPDATE rules SET armed=0 WHERE id=?", r["id"])
                if not state["power"]:
                    action = json.loads(r["action"])
                    await self._apply(r["unit_id"], {**action, "power": True}, "rule",
                                      f"{r['name']} turned on {action_text(action)}")
            elif not r["armed"] and value <= r["low"]:
                self.db.run("UPDATE rules SET armed=1 WHERE id=?", r["id"])
                if state["power"]:
                    await self._apply(r["unit_id"], {"power": False}, "rule", f"{r['name']} turned off")

    async def _run_auto_off(self, now: float) -> None:
        for u in self.db.all("SELECT id,auto_off_hours FROM units WHERE auto_off_hours IS NOT NULL"):
            since = self.on_since.get(u["id"])
            if since and now - since >= u["auto_off_hours"] * 3600:
                self.on_since.pop(u["id"], None)
                await self._apply(u["id"], {"power": False}, "auto-off",
                                  f"Auto-off after {u['auto_off_hours']:g} hours")

    # ---- alerts ------------------------------------------------------------
    async def _check_alerts(self, unit: dict[str, Any], state: dict[str, Any], now: float) -> None:
        uid = unit["id"]
        if state["error"]:
            await self.alert(uid, "fault", f"{unit['name']} reports fault code {state['error']}.")
        else:
            await self.resolve(uid, "fault")
        humidity = state["humidity"]
        limit = float(self.db.get("humidity_alert"))
        if humidity is not None and humidity >= limit:
            since = self.humid_since.setdefault(uid, now)
            if now - since >= float(self.db.get("humidity_alert_minutes")) * 60:
                await self.alert(uid, "humidity", f"{unit['name']} has been above {limit:g}% humidity. Running Dry mode helps prevent mould.")
        elif humidity is not None:
            self.humid_since.pop(uid, None)
            await self.resolve(uid, "humidity")
        hours = float(self.db.get("long_run_alert_hours"))
        since_on = self.on_since.get(uid)
        if since_on and now - since_on >= hours * 3600:
            await self.alert(uid, "long-run", f"{unit['name']} has been on for over {hours:g} hours.")
        else:
            await self.resolve(uid, "long-run")

    async def alert(self, unit_id: int | None, kind: str, text: str) -> None:
        if self.db.one("SELECT id FROM alerts WHERE unit_id IS ? AND kind=? AND resolved_ts IS NULL", unit_id, kind):
            return
        self.db.run("INSERT INTO alerts(ts,unit_id,kind,text) VALUES(?,?,?,?)", int(self.clock()), unit_id, kind, text)
        url = self.db.get("ntfy_url")
        if url:
            try:
                async with self.session.post(url, data=text.encode(), headers={"Title": "Home Air"},
                                             timeout=aiohttp.ClientTimeout(total=10)):
                    pass
            except (aiohttp.ClientError, TimeoutError, ValueError) as ex:
                log.warning("notification failed: %s", ex)

    async def resolve(self, unit_id: int | None, kind: str) -> None:
        self.db.run("UPDATE alerts SET resolved_ts=? WHERE unit_id IS ? AND kind=? AND resolved_ts IS NULL",
                    int(self.clock()), unit_id, kind)

    def task_status(self, task: dict[str, Any], now: float | None = None) -> dict[str, Any]:
        unit = self.db.one("SELECT run_seconds FROM units WHERE id=?", task["unit_id"])
        return maintenance.status(task, unit["run_seconds"] if unit else 0, now or self.clock())

    async def check_maintenance(self) -> None:
        for task in self.db.all("SELECT m.*, u.name unit FROM maintenance m JOIN units u ON u.id=m.unit_id"):
            kind = f"care-{task['id']}"
            if self.task_status(task)["state"] == "due":
                await self.alert(task["unit_id"], kind, f"{task['unit']}: {task['name'].lower()} is due.")
            else:
                await self.resolve(task["unit_id"], kind)

    async def prune(self) -> None:
        """Past 90 days keep one reading per 15 minutes, which bounds the file size."""
        cutoff = int(self.clock()) - KEEP_FULL_DETAIL_DAYS * 86400
        self.db.run("DELETE FROM samples WHERE ts<? AND ts%900>=60", cutoff)
