"""Energy and cost arithmetic, kept free of I/O so it can be tested exactly."""
from __future__ import annotations

import calendar


def counter_delta(last: float | None, raw: float | None) -> float:
    """kWh used since the last reading of a unit's per-run counter.

    The counter resets when a unit is switched on and holds while it is off,
    so only upward steps count. A drop starts a new run.
    """
    if raw is None or last is None or raw <= last:
        return 0.0
    return raw - last


def estimated_kwh(kw: float, seconds: float, running: bool) -> float:
    """Fallback for a unit that reports no counter."""
    return kw * seconds / 3600 if running else 0.0


def cost_dollars(kwh: float, c_per_kwh: float) -> float:
    return kwh * c_per_kwh / 100


def project_month(spent: float, year: int, month: int, day: int) -> float:
    """Straight-line month-end estimate from the days so far, today included."""
    return spent / day * calendar.monthrange(year, month)[1] if day > 0 else 0.0
