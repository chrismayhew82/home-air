"""Maintenance due-date arithmetic. A task falls due on time or run hours, whichever comes first."""
from __future__ import annotations

from typing import Any

SOON_DAYS = 14
SOON_HOURS = 25
# Starting points only. Each is editable, and the AC's manual takes priority.
DEFAULT_TASKS = [
    ("Clean filters", 90, 250),
    ("Clean outdoor unit and check drain", 365, None),
    ("Professional service", 365, None),
]


def status(task: dict[str, Any], run_seconds: float, now: float) -> dict[str, Any]:
    if task["last_done_ts"] is None:
        return {"state": "unknown", "days_left": None, "hours_left": None}
    days_left = hours_left = None
    if task["interval_days"]:
        days_left = task["interval_days"] - (now - task["last_done_ts"]) / 86400
    if task["interval_run_hours"]:
        used = (run_seconds - (task["run_seconds_at_done"] or 0)) / 3600
        hours_left = task["interval_run_hours"] - used
    if (days_left is not None and days_left <= 0) or (hours_left is not None and hours_left <= 0):
        state = "due"
    elif (days_left is not None and days_left <= SOON_DAYS) or (hours_left is not None and hours_left <= SOON_HOURS):
        state = "soon"
    else:
        state = "ok"
    return {"state": state, "days_left": days_left, "hours_left": hours_left}
