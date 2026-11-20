"""Demo mode: four simulated ACs and 60 days of sample history. No hardware needed."""
from __future__ import annotations

import asyncio
import math
import os
import random
import tempfile
import time

from aiohttp import web
from fastapi import FastAPI

from .db import DB
from .engine import local_day
from .fake_module import FakeUnit, build_app
from .maintenance import DEFAULT_TASKS
from .main import create_app

# name, (on-hour, off-hour), mode, setpoint, kW while running, starting indoor temp, starting power
ROOMS = [
    ("Kids Bedroom", (19, 6), 4, 22.0, 0.55, 29.7, False),
    ("Office", (8, 17), 1, 22.5, 0.65, 22.7, True),
    ("Living Room", (17, 21), 1, 24.0, 1.25, 31.3, False),
    ("Main Bedroom", (20, 6), 4, 21.0, 0.6, 29.5, False),
]


def _running(hour: int, window: tuple[int, int]) -> bool:
    on, off = window
    return on <= hour < off if on < off else hour >= on or hour < off


def seed(db: DB, days: int = 370, now: float | None = None) -> None:
    now = now or time.time()
    rng = random.Random(7)
    start = int(now - days * 86400) // 900 * 900
    stamps = [(t, 900) for t in range(start, int(now - 93600), 900)]
    stamps += [(t, 300) for t in range(stamps[-1][0] + 900, int(now - 3600), 300)]
    stamps += [(t, 60) for t in range(stamps[-1][0] + 300, int(now), 60)]
    for uid, (_, window, mode, setpoint, kw, _, _) in enumerate(ROOMS, 1):
        samples, ledger = [], []
        for ts, step in stamps:
            local = time.gmtime(ts + 36000)
            hour = local.tm_hour + local.tm_min / 60
            day_factor = 1 + 0.35 * math.sin(ts / 86400 / 9)
            season = math.cos((local.tm_yday - 15) / 365 * 2 * math.pi)  # Brisbane: warmest in January
            outdoor = 21 + 5.5 * season + 4.5 * math.sin((hour - 9) / 24 * 2 * math.pi) + rng.uniform(-.6, .6)
            used = _running(local.tm_hour, window) and (ts // 86400 * 31 + uid) % 9 != 0 and (local.tm_wday < 5 or uid != 2) and season > -.2
            drift = rng.uniform(-.2, .2)
            indoor = setpoint + 1 + drift if used else outdoor + 1.6 + drift
            humidity = (58 + rng.uniform(-3, 3) if used else 74 + 6 * math.sin(hour / 24 * 6.28) + rng.uniform(-3, 3)) if uid in (2, 4) else None
            samples.append((ts, uid, round(indoor, 1), round(outdoor, 1), humidity, int(used), mode, setpoint, int(used)))
            if used:
                kwh = kw * day_factor * step / 3600 * rng.uniform(.75, 1.15)
                ledger.append((ts, local_day(ts), uid, kwh, kwh * .33, 0))
        db.many("INSERT OR REPLACE INTO samples(ts,unit_id,indoor,outdoor,humidity,power,mode,setpoint,running) VALUES(?,?,?,?,?,?,?,?,?)", samples)
        db.many("INSERT INTO energy(ts,day,unit_id,kwh,cost,estimated) VALUES(?,?,?,?,?,?)", ledger)
    t = int(now)
    db.many("INSERT INTO events(ts,unit_id,source,text) VALUES(?,?,?,?)", [
        (t - 21600, 2, "schedule", "Office hours set Cool 22.5°"),
        (t - 50400, 4, "outside", "Changed outside this app to off (remote or Smart M-Air)"),
        (t - 79200, 4, "rule", "Mould guard turned on Dry 21°"),
        (t - 90000, 1, "you", "Set to Dry 22°"),
    ])
    db.run("INSERT INTO schedules(name,unit_ids,days,time,action) VALUES(?,?,?,?,?)", "Office hours", "[2]", "[0,1,2,3,4]", "08:00", '{"power":true,"mode":1,"setpoint":22.5}')
    db.run("INSERT INTO schedules(name,unit_ids,days,time,action) VALUES(?,?,?,?,?)", "Bedrooms off", "[1,4]", "[0,1,2,3,4,5,6]", "06:00", '{"power":false}')
    db.run("INSERT INTO rules(name,unit_id,metric,high,low,action,armed) VALUES(?,?,?,?,?,?,0)", "Mould guard", 4, "humidity", 75, 62, '{"mode":4,"setpoint":21}')
    db.run("INSERT INTO alerts(ts,unit_id,kind,text) VALUES(?,4,'humidity',?)", t - 7400, "Main Bedroom has been above 75% humidity. Running Dry mode helps prevent mould.")
    db.set("sensibo_api_key", "demo")
    db.set("tapo_host", "192.168.4.60"); db.set("tapo_username", "demo"); db.set("tapo_password", "demo")
    db.run("UPDATE units SET tapo_device_id='demo-tapo' WHERE id=2")
    db.run("UPDATE units SET run_seconds=? WHERE id IS NOT NULL", 900 * 3600)
    for uid, room in enumerate(ROOMS, 1):
        for i, (name, every, hours) in enumerate(DEFAULT_TASKS):
            ago = {0: 95 if uid == 2 else 40, 1: 200, 2: 300}[i] * 86400
            used = (700 if uid == 2 and i == 0 else 850) * 3600
            db.run("INSERT INTO maintenance(unit_id,name,interval_days,interval_run_hours,last_done_ts,run_seconds_at_done) VALUES(?,?,?,?,?,?)",
                   uid, name, every, hours, t - ago, used)
            db.run("INSERT INTO maintenance_log(ts,unit_id,unit_name,name) VALUES(?,?,?,?)", t - ago, uid, room[0], name)
    db.run("UPDATE units SET auto_off_hours=10 WHERE id=1")
    db.run("UPDATE units SET sensibo_pod_id='demo-pod' WHERE id=4")


def create_demo_app() -> FastAPI:
    data = os.environ.get("DATA_DIR") or tempfile.mkdtemp(prefix="homeair-demo")
    path = f"{data}/demo.db"
    base_port = 52000
    fakes = [FakeUnit(f"demo{i:02d}", power=room[6], mode=room[2], setpoint=room[3], indoor=room[5], kwh=1.75 if room[6] else 0)
             for i, room in enumerate(ROOMS)]
    db = DB(path)
    if not db.one("SELECT id FROM units"):
        for i, room in enumerate(ROOMS):
            db.run("INSERT INTO units(name,host,port,airco_id,operator_id,device_id,method,last_raw_kwh) VALUES(?,?,?,?,?,?,?,?)",
                   room[0], "127.0.0.1", base_port + i, fakes[i].airco_id, "demo-op", "demo-dev", "http", fakes[i].kwh)
        seed(db)
    for fake in fakes:
        fake.accounts.add("demo-op")
    app = create_app(path, password="", background=True)
    lifespan = app.router.lifespan_context

    from contextlib import asynccontextmanager

    @asynccontextmanager
    async def wrapped(a: FastAPI):
        runners = []
        for i, fake in enumerate(fakes):
            runner = web.AppRunner(build_app(fake))
            await runner.setup()
            await web.TCPSite(runner, "127.0.0.1", base_port + i).start()
            runners.append(runner)

        async def physics() -> None:
            while True:
                await asyncio.sleep(30)
                for fake in fakes:
                    if fake.power and fake.mode != 3:
                        fake.indoor += (fake.setpoint - fake.indoor) * .05
                        fake.kwh = (fake.kwh or 0) + .01
                    else:
                        fake.indoor += (fake.outdoor + 1.5 - fake.indoor) * .01
        task = asyncio.create_task(physics())
        async with lifespan(a):
            e = a.state.engine
            e.set_sensor(4, 80.0, None)
            e.set_sensor(2, 58.0, 23.4)
            yield
        task.cancel()
        for runner in runners:
            await runner.cleanup()

    app.router.lifespan_context = wrapped
    return app
