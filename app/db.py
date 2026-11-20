"""SQLite storage. All timestamps are Unix seconds; `day` is the local date."""
from __future__ import annotations

import json
import sqlite3
import threading
from typing import Any

SCHEMA = """
CREATE TABLE IF NOT EXISTS units(
  id INTEGER PRIMARY KEY, name TEXT NOT NULL, host TEXT NOT NULL, port INTEGER NOT NULL,
  airco_id TEXT NOT NULL, operator_id TEXT NOT NULL, device_id TEXT NOT NULL, method TEXT,
  kw_estimate REAL NOT NULL DEFAULT 0.8, sensibo_pod_id TEXT, last_raw_kwh REAL,
  auto_off_hours REAL, sort INTEGER NOT NULL DEFAULT 0);
CREATE TABLE IF NOT EXISTS samples(
  ts INTEGER NOT NULL, unit_id INTEGER NOT NULL, indoor REAL, outdoor REAL, humidity REAL,
  power INTEGER, mode INTEGER, setpoint REAL, running INTEGER,
  PRIMARY KEY(unit_id, ts)) WITHOUT ROWID;
CREATE TABLE IF NOT EXISTS energy(
  id INTEGER PRIMARY KEY, ts INTEGER NOT NULL, day TEXT NOT NULL, unit_id INTEGER NOT NULL,
  kwh REAL NOT NULL, cost REAL NOT NULL, estimated INTEGER NOT NULL DEFAULT 0);
CREATE INDEX IF NOT EXISTS energy_day ON energy(day, unit_id);
CREATE TABLE IF NOT EXISTS events(
  id INTEGER PRIMARY KEY, ts INTEGER NOT NULL, unit_id INTEGER, source TEXT NOT NULL, text TEXT NOT NULL);
CREATE INDEX IF NOT EXISTS events_ts ON events(unit_id, ts);
CREATE TABLE IF NOT EXISTS schedules(
  id INTEGER PRIMARY KEY, name TEXT NOT NULL, unit_ids TEXT NOT NULL, days TEXT NOT NULL,
  time TEXT NOT NULL, action TEXT NOT NULL, enabled INTEGER NOT NULL DEFAULT 1, last_run TEXT);
CREATE TABLE IF NOT EXISTS rules(
  id INTEGER PRIMARY KEY, name TEXT NOT NULL, unit_id INTEGER NOT NULL, metric TEXT NOT NULL,
  high REAL NOT NULL, low REAL NOT NULL, action TEXT NOT NULL,
  enabled INTEGER NOT NULL DEFAULT 1, armed INTEGER NOT NULL DEFAULT 1, last_value REAL);
CREATE TABLE IF NOT EXISTS timers(
  id INTEGER PRIMARY KEY, unit_id INTEGER NOT NULL, at INTEGER NOT NULL, action TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS maintenance(
  id INTEGER PRIMARY KEY, unit_id INTEGER NOT NULL, name TEXT NOT NULL, interval_days INTEGER,
  interval_run_hours INTEGER, last_done_ts INTEGER, run_seconds_at_done REAL);
CREATE TABLE IF NOT EXISTS maintenance_log(
  id INTEGER PRIMARY KEY, ts INTEGER NOT NULL, unit_id INTEGER, unit_name TEXT NOT NULL, name TEXT NOT NULL, note TEXT);
CREATE TABLE IF NOT EXISTS settings(key TEXT PRIMARY KEY, value TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS alerts(
  id INTEGER PRIMARY KEY, ts INTEGER NOT NULL, unit_id INTEGER, kind TEXT NOT NULL, text TEXT NOT NULL,
  resolved_ts INTEGER);
"""

MIGRATIONS = [
    ("samples", "sensor_temp", "REAL"),
    ("units", "tapo_device_id", "TEXT"),
    ("units", "run_seconds", "REAL NOT NULL DEFAULT 0"),
]

DEFAULTS: dict[str, Any] = {
    "rate_c_per_kwh": 33.0,
    "rate_is_example": True,
    "humidity_alert": 75.0,
    "humidity_alert_minutes": 120,
    "long_run_alert_hours": 12,
    "sensibo_api_key": "",
    "ntfy_url": "",
    "tapo_host": "",
    "tapo_username": "",
    "tapo_password": "",
}


class DB:
    def __init__(self, path: str) -> None:
        self.conn = sqlite3.connect(path, check_same_thread=False)
        self.conn.row_factory = sqlite3.Row
        self.lock = threading.RLock()
        with self.lock:
            self.conn.execute("PRAGMA journal_mode=WAL")
            self.conn.executescript(SCHEMA)
            for table, column, kind in MIGRATIONS:
                existing = [r["name"] for r in self.conn.execute(f"PRAGMA table_info({table})")]
                if column not in existing:
                    self.conn.execute(f"ALTER TABLE {table} ADD COLUMN {column} {kind}")
            self.conn.commit()

    def all(self, sql: str, *args: Any) -> list[dict[str, Any]]:
        with self.lock:
            return [dict(r) for r in self.conn.execute(sql, args).fetchall()]

    def one(self, sql: str, *args: Any) -> dict[str, Any] | None:
        rows = self.all(sql, *args)
        return rows[0] if rows else None

    def run(self, sql: str, *args: Any) -> int:
        with self.lock:
            cur = self.conn.execute(sql, args)
            self.conn.commit()
            return int(cur.lastrowid or 0)

    def many(self, sql: str, rows: list[tuple]) -> None:
        with self.lock:
            self.conn.executemany(sql, rows)
            self.conn.commit()

    def get(self, key: str) -> Any:
        row = self.one("SELECT value FROM settings WHERE key=?", key)
        return json.loads(row["value"]) if row else DEFAULTS.get(key)

    def set(self, key: str, value: Any) -> None:
        self.run(
            "INSERT INTO settings(key,value) VALUES(?,?) ON CONFLICT(key) DO UPDATE SET value=excluded.value",
            key, json.dumps(value),
        )
