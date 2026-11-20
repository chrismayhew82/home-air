"""HTTP API and static web app."""
from __future__ import annotations

import asyncio
import calendar
import hashlib
import hmac
import ipaddress
import json
import logging
import os
import re
import secrets
import uuid
from contextlib import asynccontextmanager
from datetime import datetime
from pathlib import Path
from typing import Any, Literal

import aiohttp
from fastapi import Depends, FastAPI, HTTPException, Request, Response
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field, field_validator
from pywfrac import WfRacError

from . import energy, maintenance, sensibo, tapo, wfrac
from .db import DB
from .engine import TZ, Engine, local_day

STATIC = Path(__file__).resolve().parent.parent / "static"
RANGES = {"hour": (3600, 60), "day": (86400, 300), "week": (604800, 1800), "month": (2592000, 7200)}
COOKIE = "homeair_session"
STATS_RANGES = {"day": (86400, 600), "week": (604800, 3600), "month": (2592000, 10800), "year": (31536000, 86400)}


class Action(BaseModel):
    power: bool | None = None
    mode: int | None = Field(None, ge=0, le=4)
    setpoint: float | None = Field(None, ge=16, le=31)
    fan: int | None = Field(None, ge=0, le=4)
    ud: int | None = Field(None, ge=0, le=4)
    lr: int | None = Field(None, ge=0, le=7)
    entrust: bool | None = None

    @field_validator("setpoint")
    @classmethod
    def half_degrees(cls, v: float | None) -> float | None:
        if v is not None and v * 2 != int(v * 2):
            raise ValueError("Temperature must be in half-degree steps")
        return v

    def changes(self) -> dict[str, Any]:
        return self.model_dump(exclude_none=True)


class NewUnit(BaseModel):
    name: str = Field(min_length=1, max_length=40)
    host: str = Field(min_length=1, max_length=64, pattern=r"^[A-Za-z0-9.\-]+$")
    port: int = Field(51443, ge=1, le=65535)


class UnitEdit(BaseModel):
    name: str | None = Field(None, min_length=1, max_length=40)
    host: str | None = Field(None, min_length=1, max_length=64, pattern=r"^[A-Za-z0-9.\-]+$")
    kw_estimate: float | None = Field(None, gt=0, le=10)
    auto_off_hours: float | None = Field(None, ge=0, le=48)
    sensibo_pod_id: str | None = Field(None, max_length=32)
    tapo_device_id: str | None = Field(None, max_length=128)


class Schedule(BaseModel):
    name: str = Field(min_length=1, max_length=40)
    unit_ids: list[int] = Field(min_length=1)
    days: list[int] = Field(min_length=1)
    time: str = Field(pattern=r"^([01]\d|2[0-3]):[0-5]\d$")
    action: Action
    enabled: bool = True


class Rule(BaseModel):
    name: str = Field(min_length=1, max_length=40)
    unit_id: int
    metric: Literal["temperature", "humidity"]
    high: float
    low: float
    action: Action
    enabled: bool = True


class Timer(BaseModel):
    minutes: int = Field(gt=0, le=1440)
    action: Action


class Settings(BaseModel):
    rate_c_per_kwh: float | None = Field(None, gt=0, le=200)
    humidity_alert: float | None = Field(None, ge=30, le=100)
    long_run_alert_hours: float | None = Field(None, gt=0, le=72)
    sensibo_api_key: str | None = Field(None, max_length=128)
    ntfy_url: str | None = Field(None, max_length=256, pattern=r"^(https?://\S+)?$")
    tapo_host: str | None = Field(None, max_length=64, pattern=r"^[A-Za-z0-9.\-]*$")
    tapo_username: str | None = Field(None, max_length=128)
    tapo_password: str | None = Field(None, max_length=128)


class Task(BaseModel):
    unit_id: int
    name: str = Field(min_length=1, max_length=60)
    interval_days: int | None = Field(None, gt=0, le=3650)
    interval_run_hours: int | None = Field(None, gt=0, le=20000)


class TaskEdit(BaseModel):
    interval_days: int | None = Field(None, ge=0, le=3650)
    interval_run_hours: int | None = Field(None, ge=0, le=20000)


class TaskDone(BaseModel):
    date: str | None = Field(None, pattern=r"^\d{4}-\d{2}-\d{2}$")
    note: str | None = Field(None, max_length=200)


class Login(BaseModel):
    password: str


def create_app(db_path: str | None = None, password: str | None = None, *, engine_factory=None,
               background: bool = True, sensibo_base: str = sensibo.BASE) -> FastAPI:
    db_path = db_path or os.environ.get("DATA_DIR", "/data").rstrip("/") + "/homeair.db"
    password = password if password is not None else os.environ.get("APP_PASSWORD", "")
    db = DB(db_path)
    secret = db.get("session_secret")
    if not secret:
        secret = secrets.token_hex(32)
        db.set("session_secret", secret)
    token = hmac.new(secret.encode(), hashlib.sha256(password.encode()).digest(), "sha256").hexdigest()

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        # The modules use old TLS and self-signed certificates; pywfrac handles that per request.
        # A fresh connection per request: the modules drop reused (keep-alive) connections.
        app.state.session = aiohttp.ClientSession(connector=aiohttp.TCPConnector(force_close=True, limit_per_host=1))
        app.state.engine = Engine(db, app.state.session, sensibo_base=sensibo_base) \
            if engine_factory is None else engine_factory(db, app.state.session)
        if background:
            app.state.engine.start()
        yield
        await app.state.engine.stop()
        await app.state.session.close()

    app = FastAPI(title="Home Air", lifespan=lifespan, docs_url=None, redoc_url=None)
    app.state.db = db

    def authed(request: Request) -> None:
        if password and not hmac.compare_digest(request.cookies.get(COOKIE, ""), token):
            raise HTTPException(401, "Sign in to continue.")

    guard = [Depends(authed)]

    def engine(request: Request) -> Engine:
        return request.app.state.engine

    def require_unit(unit_id: int) -> dict[str, Any]:
        unit = db.one("SELECT * FROM units WHERE id=?", unit_id)
        if not unit:
            raise HTTPException(404, "That AC is no longer set up.")
        return unit

    @app.post("/api/login")
    async def login(body: Login, response: Response):
        if not password or hmac.compare_digest(body.password.encode(), password.encode()):
            response.set_cookie(COOKIE, token, httponly=True, samesite="strict", max_age=31536000)
            return {"ok": True}
        await asyncio.sleep(1)
        raise HTTPException(401, "That password is not right.")

    def add_default_tasks(unit_id: int) -> None:
        for name, days, hours in maintenance.DEFAULT_TASKS:
            db.run("INSERT INTO maintenance(unit_id,name,interval_days,interval_run_hours) VALUES(?,?,?,?)",
                   unit_id, name, days, hours)

    def maintenance_rows(e: Engine) -> list[dict[str, Any]]:
        rows = db.all("SELECT m.*, u.name unit FROM maintenance m JOIN units u ON u.id=m.unit_id ORDER BY u.sort,u.id,m.id")
        return [{**t, **e.task_status(t)} for t in rows]

    def maintenance_summary(e: Engine) -> dict[str, int]:
        states = [t["state"] for t in maintenance_rows(e)]
        return {k: states.count(k) for k in ("due", "soon", "unknown")}

    if not db.get("maintenance_seeded"):  # ACs added before maintenance tracking existed
        for u in db.all("SELECT id FROM units WHERE id NOT IN (SELECT unit_id FROM maintenance)"):
            add_default_tasks(u["id"])
        db.set("maintenance_seeded", True)

    @app.get("/api/dashboard", dependencies=guard)
    def dashboard(request: Request):
        e = engine(request)
        now = e.clock()
        today, month = local_day(now), local_day(now)[:7]
        by_unit = {r["unit_id"]: r for r in db.all(
            "SELECT unit_id, SUM(kwh) kwh, SUM(cost) cost FROM energy WHERE day=? GROUP BY unit_id", today)}
        timers = {r["unit_id"]: r for r in db.all("SELECT unit_id, MIN(at) at, action FROM timers GROUP BY unit_id")}
        units = []
        for u in db.all("SELECT id,name,sensibo_pod_id FROM units ORDER BY sort,id"):
            used = by_unit.get(u["id"], {})
            t = timers.get(u["id"])
            units.append({"id": u["id"], "name": u["name"], "state": e.state.get(u["id"]),
                          "today_kwh": used.get("kwh", 0), "today_cost": used.get("cost", 0),
                          "timer": {"at": t["at"], "action": json.loads(t["action"])} if t else None})
        month_total = db.one("SELECT COALESCE(SUM(cost),0) c, COALESCE(SUM(kwh),0) k FROM energy WHERE substr(day,1,7)=?", month)
        outdoor = next((s["outdoor"] for s in e.state.values() if s and s.get("outdoor") is not None), None)
        return {"units": units, "outdoor": outdoor,
                "today_cost": sum(u["today_cost"] for u in units), "today_kwh": sum(u["today_kwh"] for u in units),
                "month_cost": month_total["c"], "month_kwh": month_total["k"],
                "alerts": db.all("SELECT id,ts,unit_id,kind,text FROM alerts WHERE resolved_ts IS NULL ORDER BY ts DESC"),
                "rate_is_example": db.get("rate_is_example"), "now": int(now),
                "maintenance": maintenance_summary(e)}

    @app.post("/api/units/{unit_id}/state", dependencies=guard)
    async def set_state(unit_id: int, body: Action, request: Request):
        require_unit(unit_id)
        changes = body.changes()
        if not changes:
            raise HTTPException(422, "Nothing to change.")
        try:
            return await engine(request).command(unit_id, changes, "you")
        except wfrac.Refused as ex:
            raise HTTPException(409, str(ex)) from ex
        except (WfRacError, KeyError, OSError) as ex:
            raise HTTPException(502, "This AC did not answer. Check it has power and Wi-Fi, then try again.") from ex

    @app.get("/api/units/{unit_id}/history", dependencies=guard)
    def history(unit_id: int, request: Request, range: str = "day"):
        unit = require_unit(unit_id)
        if range not in RANGES:
            raise HTTPException(422, "Unknown range.")
        span, bucket = RANGES[range]
        since = int(engine(request).clock()) - span
        rows = db.all(
            "SELECT (ts/?)*? ts, ROUND(AVG(COALESCE(sensor_temp,indoor)),2) indoor, ROUND(AVG(outdoor),2) outdoor,"
            " ROUND(AVG(humidity),1) humidity, MAX(power) power, MAX(CASE WHEN power=1 THEN setpoint END) setpoint,"
            " MAX(mode) mode FROM samples WHERE unit_id=? AND ts>=? GROUP BY ts/? ORDER BY 1",
            bucket, bucket, unit_id, since, bucket)
        events = db.all("SELECT ts,source,text FROM events WHERE unit_id=? AND ts>=? ORDER BY ts DESC LIMIT 60", unit_id, since)
        return {"unit": unit["name"], "range": range, "bucket": bucket, "since": since, "samples": rows, "events": events}

    @app.get("/api/stats", dependencies=guard)
    def stats(request: Request, range: str = "week"):
        if range not in STATS_RANGES:
            raise HTTPException(422, "Unknown range.")
        span, bucket = STATS_RANGES[range]
        since = int(engine(request).clock()) - span
        rows = db.all(
            "SELECT unit_id, (ts/?)*? t, AVG(COALESCE(sensor_temp,indoor)) temp, AVG(humidity) hum, AVG(outdoor) outdoor"
            " FROM samples WHERE ts>=? GROUP BY unit_id, ts/? ORDER BY t", bucket, bucket, since, bucket)
        units = []
        for u in db.all("SELECT id,name FROM units ORDER BY sort,id"):
            mine = [r for r in rows if r["unit_id"] == u["id"]]
            detail = db.one(
                "SELECT AVG(COALESCE(sensor_temp,indoor)) avg_temp, MIN(COALESCE(sensor_temp,indoor)) min_temp,"
                " MAX(COALESCE(sensor_temp,indoor)) max_temp, AVG(humidity) avg_hum, MIN(humidity) min_hum,"
                " MAX(humidity) max_hum FROM samples WHERE unit_id=? AND ts>=?", u["id"], since)
            units.append({**u, **detail,
                          "temp": [[r["t"], round(r["temp"], 2)] for r in mine if r["temp"] is not None],
                          "humidity": [[r["t"], round(r["hum"], 1)] for r in mine if r["hum"] is not None]})
        outside: dict[int, list[float]] = {}
        for r in rows:
            if r["outdoor"] is not None:
                outside.setdefault(r["t"], []).append(r["outdoor"])
        first = db.one("SELECT MIN(ts) ts FROM samples")["ts"]
        return {"range": range, "bucket": bucket, "since": since, "units": units, "first_reading": first,
                "outside": [[t, round(sum(v) / len(v), 2)] for t, v in sorted(outside.items())]}

    @app.get("/api/maintenance", dependencies=guard)
    def get_maintenance(request: Request):
        return {"tasks": maintenance_rows(engine(request)), "units": db.all("SELECT id,name FROM units ORDER BY sort,id"),
                "log": db.all("SELECT ts,unit_name,name,note FROM maintenance_log ORDER BY ts DESC, id DESC LIMIT 30")}

    @app.post("/api/maintenance", dependencies=guard)
    def add_task(body: Task):
        require_unit(body.unit_id)
        if not body.interval_days and not body.interval_run_hours:
            raise HTTPException(422, "Set how often this is due, in days or run hours.")
        return {"id": db.run("INSERT INTO maintenance(unit_id,name,interval_days,interval_run_hours) VALUES(?,?,?,?)",
                             body.unit_id, body.name, body.interval_days, body.interval_run_hours)}

    @app.post("/api/maintenance/{item}/done", dependencies=guard)
    async def task_done(item: int, body: TaskDone, request: Request):
        e = engine(request)
        task = db.one("SELECT * FROM maintenance WHERE id=?", item)
        if not task:
            raise HTTPException(404, "That task no longer exists.")
        unit = require_unit(task["unit_id"])
        ts = int(e.clock())
        if body.date:
            try:
                ts = int(datetime.fromisoformat(body.date).replace(hour=12, tzinfo=TZ).timestamp())
            except ValueError as ex:
                raise HTTPException(422, "Enter a real date.") from ex
            if ts > e.clock() + 86400:
                raise HTTPException(422, "The date can't be in the future.")
        if task["last_done_ts"] is None or ts >= task["last_done_ts"]:
            db.run("UPDATE maintenance SET last_done_ts=?, run_seconds_at_done=? WHERE id=?", ts, unit["run_seconds"], item)
        db.run("INSERT INTO maintenance_log(ts,unit_id,unit_name,name,note) VALUES(?,?,?,?,?)",
               ts, unit["id"], unit["name"], task["name"], body.note)
        await e.check_maintenance()
        return {"ok": True}

    @app.patch("/api/maintenance/{item}", dependencies=guard)
    async def edit_task(item: int, body: TaskEdit, request: Request):
        task = db.one("SELECT * FROM maintenance WHERE id=?", item)
        if not task:
            raise HTTPException(404, "That task no longer exists.")
        days = body.interval_days or None
        hours = body.interval_run_hours or None
        if not days and not hours:
            raise HTTPException(422, "Set how often this is due, in days or run hours.")
        db.run("UPDATE maintenance SET interval_days=?, interval_run_hours=? WHERE id=?", days, hours, item)
        await engine(request).check_maintenance()
        return {"ok": True}

    @app.delete("/api/maintenance/{item}", dependencies=guard)
    async def delete_task(item: int, request: Request):
        task = db.one("SELECT * FROM maintenance WHERE id=?", item)
        if task:
            db.run("DELETE FROM maintenance WHERE id=?", item)
            await engine(request).resolve(task["unit_id"], f"care-{item}")
        return {"ok": True}

    @app.get("/api/costs", dependencies=guard)
    def costs(request: Request, month: str | None = None):
        now = engine(request).clock()
        current = local_day(now)[:7]
        month = month or current
        if not re.fullmatch(r"\d{4}-(0[1-9]|1[0-2])", month):
            raise HTTPException(422, "Month must look like 2026-11.")
        year, mon = int(month[:4]), int(month[5:])
        rows = db.all("SELECT day,unit_id,SUM(kwh) kwh,SUM(cost) cost,MAX(estimated) estimated FROM energy"
                      " WHERE substr(day,1,7)=? GROUP BY day,unit_id ORDER BY day", month)
        total = sum(r["cost"] for r in rows)
        previous = f"{year - 1}-12" if mon == 1 else f"{year}-{mon - 1:02d}"
        prev = db.one("SELECT COALESCE(SUM(cost),0) c FROM energy WHERE substr(day,1,7)=?", previous)["c"]
        months = db.all("SELECT substr(day,1,7) month,SUM(kwh) kwh,SUM(cost) cost FROM energy GROUP BY 1 ORDER BY 1 DESC LIMIT 12")
        projected = None
        if month == current:
            projected = energy.project_month(total, year, mon, datetime.fromtimestamp(now, TZ).day)
        return {"month": month, "days_in_month": calendar.monthrange(year, mon)[1], "days": rows,
                "total": total, "kwh": sum(r["kwh"] for r in rows), "previous_total": prev,
                "projected": projected, "months": months,
                "units": db.all("SELECT id,name FROM units ORDER BY sort,id"),
                "rate": db.get("rate_c_per_kwh"), "rate_is_example": db.get("rate_is_example"),
                "any_estimated": any(r["estimated"] for r in rows)}

    # ---- setup ---------------------------------------------------------------
    @app.get("/api/settings", dependencies=guard)
    def get_settings(request: Request):
        return {"rate_c_per_kwh": db.get("rate_c_per_kwh"), "rate_is_example": db.get("rate_is_example"),
                "humidity_alert": db.get("humidity_alert"), "long_run_alert_hours": db.get("long_run_alert_hours"),
                "ntfy_url": db.get("ntfy_url"), "sensibo_connected": bool(db.get("sensibo_api_key")),
                "sensibo_error": engine(request).sensibo_error,
                "tapo_connected": bool(db.get("tapo_host") and db.get("tapo_username") and db.get("tapo_password")),
                "tapo_host": db.get("tapo_host"), "tapo_username": db.get("tapo_username"),
                "tapo_error": engine(request).tapo_error,
                "units": db.all("SELECT id,name,host,port,kw_estimate,auto_off_hours,sensibo_pod_id,tapo_device_id FROM units ORDER BY sort,id")}

    @app.patch("/api/settings", dependencies=guard)
    def patch_settings(body: Settings):
        changed = body.model_dump(exclude_none=True)
        for key, value in changed.items():
            db.set(key, value)
        if "rate_c_per_kwh" in changed:
            db.set("rate_is_example", False)
        return {"ok": True}

    @app.get("/api/sensibo/pods", dependencies=guard)
    async def pods(request: Request):
        key = db.get("sensibo_api_key")
        if not key:
            return []
        try:
            return await sensibo.list_pods(request.app.state.session, key, engine(request).sensibo_base)
        except sensibo.SensiboError as ex:
            raise HTTPException(502, str(ex)) from ex

    @app.get("/api/tapo/sensors", dependencies=guard)
    async def tapo_sensors(request: Request):
        host, user, secret_value = (db.get(k) for k in ("tapo_host", "tapo_username", "tapo_password"))
        if not (host and user and secret_value):
            return []
        try:
            return await engine(request).tapo_reader(host, user, secret_value)
        except tapo.TapoError as ex:
            raise HTTPException(502, str(ex)) from ex

    @app.post("/api/discover", dependencies=guard)
    async def discover(request: Request, subnet: str):
        try:
            net = ipaddress.ip_network(subnet, strict=False)
        except ValueError as ex:
            raise HTTPException(422, "Enter a network like 192.168.4.0/24.") from ex
        if not net.is_private or net.prefixlen != 24:
            raise HTTPException(422, "Enter a private home network ending in /24.")
        session = request.app.state.session
        gate = asyncio.Semaphore(32)

        async def check(host: str):
            async with gate:
                try:
                    _, writer = await asyncio.wait_for(asyncio.open_connection(host, 51443), 1.5)
                    writer.close()
                except (OSError, TimeoutError):
                    return None
                airco = await wfrac.probe(session, host, 51443)
                return {"host": host, "airco_id": airco} if airco else None

        found = await asyncio.gather(*(check(str(h)) for h in net.hosts()))
        known = {u["host"] for u in db.all("SELECT host FROM units")}
        return [{**f, "added": f["host"] in known} for f in found if f]

    @app.post("/api/units", dependencies=guard)
    async def add_unit(body: NewUnit, request: Request):
        e = engine(request)
        log = logging.getLogger("homeair")
        steps: list[str] = []
        loop = asyncio.get_running_loop()

        def variants() -> list[tuple[str, wfrac.Identity]]:
            """ID styles to try, in order. Modules differ in what they accept, so pairing
            tries each and keeps the first one the AC answers."""
            u = uuid.uuid4()
            return [
                ("short id", wfrac.Identity(body.host, body.port, f"homeair-{str(u)[8:]}", f"homeair-device-{u.hex[:16]}")),
                ("tiny id", wfrac.Identity(body.host, body.port, f"homeair{u.hex[:8]}", f"homeair{u.hex[8:16]}")),
                ("uuid id", wfrac.Identity(body.host, body.port, str(uuid.uuid4()), uuid.uuid4().hex[:16])),
                ("app-style id", wfrac.Identity(body.host, body.port, f"hassio-{str(uuid.uuid4())[7:]}", f"homeassistant-device-{uuid.uuid4().hex[21:]}")),
            ]

        async def step(client: wfrac.UnitClient, label: str, call, tries: int = 3):
            """One labelled request over plain HTTP. Retries a busy answer a few times, briefly."""
            started = loop.time()
            for attempt in range(tries):
                client.repo._method = "http"
                try:
                    result = await call()
                    steps.append(f"{label} ok ({loop.time() - started:.1f}s)")
                    return result
                except WfRacError as ex:
                    if attempt < tries - 1 and wfrac.is_busy(ex):
                        await asyncio.sleep(3)
                        continue
                    steps.append(f"{label} failed after {loop.time() - started:.1f}s: {type(ex).__name__}: {str(ex)[-90:]}")
                    log.warning("Adding %s: %s failed: %s", body.host, label, ex)
                    raise

        first = ident = client = None
        last_error: Exception | None = None
        for name, candidate in variants():
            c = wfrac.UnitClient(request.app.state.session, candidate)
            try:
                airco_id = await step(c, f"[{name}] device info", c.repo.get_airco_id)
                await asyncio.sleep(1.5)
                answer = await step(c, f"[{name}] pairing", lambda: c.repo.update_account_info(airco_id, wfrac.TIMEZONE))
                code = int(answer.get("result", 0))
                if code == 2:
                    raise wfrac.SlotsFull()
                if code != 0:
                    steps.append(f"[{name}] pairing refused (code {code})")
                    raise wfrac.Refused(f"The unit refused pairing (code {code}).")
                candidate.airco_id = airco_id
                await asyncio.sleep(1.5)
                first = await step(c, f"[{name}] first reading", c.read)
                ident, client, last_error = candidate, c, None
                log.info("Added %s using %s", body.host, name)
                break
            except wfrac.SlotsFull as ex:
                last_error = ex
                break
            except (wfrac.Refused, WfRacError, KeyError, ValueError, OSError, asyncio.TimeoutError) as ex:
                last_error = ex
                await asyncio.sleep(2)
        if last_error is not None or client is None:
            if isinstance(last_error, wfrac.SlotsFull):
                raise HTTPException(409, "This AC already has four paired apps. Remove one in Smart M-Air, then try again.")
            raise HTTPException(502, f"The AC at {body.host} didn't pair. Results: " + " | ".join(steps))
        uid = db.run("INSERT INTO units(name,host,port,airco_id,operator_id,device_id,method,last_raw_kwh) VALUES(?,?,?,?,?,?,?,?)",
                     body.name, body.host, body.port, ident.airco_id, ident.operator_id, ident.device_id,
                     client.repo.method, first["raw_kwh"])
        e.attach(db.one("SELECT * FROM units WHERE id=?", uid))
        add_default_tasks(uid)
        await e.record(uid, first)
        return {"id": uid}

    @app.patch("/api/units/{unit_id}", dependencies=guard)
    def edit_unit(unit_id: int, body: UnitEdit, request: Request):
        require_unit(unit_id)
        changes = body.model_dump(exclude_unset=True)
        if changes.get("auto_off_hours") == 0:
            changes["auto_off_hours"] = None
        for link in ("sensibo_pod_id", "tapo_device_id"):
            if changes.get(link) == "":
                changes[link] = None
        for column, value in changes.items():
            db.run(f"UPDATE units SET {column}=? WHERE id=?", value, unit_id)  # column names come from the model
        if "host" in changes:
            e = engine(request)
            e.attach(db.one("SELECT * FROM units WHERE id=?", unit_id))
        return {"ok": True}

    @app.delete("/api/units/{unit_id}", dependencies=guard)
    async def delete_unit(unit_id: int, request: Request):
        require_unit(unit_id)
        e = engine(request)
        client = e.clients.get(unit_id)
        if client:
            try:
                await client.unregister()  # frees its account slot
            except (WfRacError, KeyError, OSError):
                pass
        e.detach(unit_id)
        for table in ("timers", "rules", "maintenance"):
            db.run(f"DELETE FROM {table} WHERE unit_id=?", unit_id)
        db.run("DELETE FROM units WHERE id=?", unit_id)
        db.run("UPDATE alerts SET resolved_ts=? WHERE unit_id=? AND resolved_ts IS NULL", int(e.clock()), unit_id)
        return {"ok": True}

    # ---- automations -----------------------------------------------------------
    @app.get("/api/automations", dependencies=guard)
    def automations():
        def decode(row: dict[str, Any], *keys: str) -> dict[str, Any]:
            return {**row, **{k: json.loads(row[k]) for k in keys}}
        return {"schedules": [decode(s, "unit_ids", "days", "action") for s in db.all("SELECT * FROM schedules ORDER BY time")],
                "rules": [decode(r, "action") for r in db.all("SELECT * FROM rules ORDER BY id")],
                "units": db.all("SELECT id,name,auto_off_hours,sensibo_pod_id FROM units ORDER BY sort,id")}

    @app.post("/api/schedules", dependencies=guard)
    def add_schedule(body: Schedule):
        if any(d not in range(7) for d in body.days):
            raise HTTPException(422, "Days must be Monday to Sunday.")
        for uid in body.unit_ids:
            require_unit(uid)
        return {"id": db.run("INSERT INTO schedules(name,unit_ids,days,time,action,enabled) VALUES(?,?,?,?,?,?)",
                             body.name, json.dumps(body.unit_ids), json.dumps(sorted(set(body.days))), body.time,
                             json.dumps(body.action.changes()), int(body.enabled))}

    @app.patch("/api/schedules/{item}", dependencies=guard)
    def toggle_schedule(item: int, enabled: bool):
        db.run("UPDATE schedules SET enabled=? WHERE id=?", int(enabled), item)
        return {"ok": True}

    @app.delete("/api/schedules/{item}", dependencies=guard)
    def remove_schedule(item: int):
        db.run("DELETE FROM schedules WHERE id=?", item)
        return {"ok": True}

    @app.post("/api/rules", dependencies=guard)
    def add_rule(body: Rule):
        require_unit(body.unit_id)
        if body.low >= body.high:
            raise HTTPException(422, "The turn-off level must be below the turn-on level.")
        return {"id": db.run("INSERT INTO rules(name,unit_id,metric,high,low,action,enabled) VALUES(?,?,?,?,?,?,?)",
                             body.name, body.unit_id, body.metric, body.high, body.low,
                             json.dumps(body.action.changes()), int(body.enabled))}

    @app.patch("/api/rules/{item}", dependencies=guard)
    def toggle_rule(item: int, enabled: bool):
        db.run("UPDATE rules SET enabled=?, armed=1 WHERE id=?", int(enabled), item)
        return {"ok": True}

    @app.delete("/api/rules/{item}", dependencies=guard)
    def remove_rule(item: int):
        db.run("DELETE FROM rules WHERE id=?", item)
        return {"ok": True}

    @app.post("/api/units/{unit_id}/timer", dependencies=guard)
    def set_timer(unit_id: int, body: Timer, request: Request):
        require_unit(unit_id)
        changes = body.action.changes()
        if not changes:
            raise HTTPException(422, "Choose what the timer should do.")
        at = int(engine(request).clock()) + body.minutes * 60
        db.run("DELETE FROM timers WHERE unit_id=?", unit_id)
        db.run("INSERT INTO timers(unit_id,at,action) VALUES(?,?,?)", unit_id, at, json.dumps(changes))
        return {"at": at}

    @app.delete("/api/units/{unit_id}/timer", dependencies=guard)
    def cancel_timer(unit_id: int):
        db.run("DELETE FROM timers WHERE unit_id=?", unit_id)
        return {"ok": True}

    @app.get("/")
    def index():
        return FileResponse(STATIC / "index.html")

    @app.get("/sw.js")
    def service_worker():
        return FileResponse(STATIC / "sw.js", media_type="text/javascript")

    app.mount("/static", StaticFiles(directory=STATIC), name="static")
    return app


def app_from_env() -> FastAPI:
    if os.environ.get("DEMO") == "1":
        from .demo import create_demo_app
        return create_demo_app()
    password = os.environ.get("APP_PASSWORD", "")
    if not password and os.environ.get("ALLOW_NO_PASSWORD") != "1":
        raise SystemExit("Set APP_PASSWORD in the .env file so other people on your network cannot control your ACs.")
    return create_app(password=password)
