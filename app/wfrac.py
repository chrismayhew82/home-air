"""Talks to one air conditioner's WF-RAC module through pywfrac.

Rules from the module's protocol that this code keeps:
- reads are free; a write takes a 60-second lock against every other client
- one request at a time per unit, at least a second apart (pywfrac enforces it)
- a command is a full state block, so always read immediately before writing
- operation-data requests are never sent: they renew the lock with no benefit here
"""
from __future__ import annotations

import asyncio
import time
import uuid
from dataclasses import dataclass, field
from typing import Any

import aiohttp
from pywfrac import (
    AIRFLOW_UNKNOWN, Aircon, AirconStat, RacParser, Repository, WfRacCommandError, WfRacError,
    WfRacRegistrationError, WfRacWriteRefusedError,
)

LOCK_MAX_WAIT = 61.0
LOCK_FALLBACK_WAIT = 10.0
TIMEZONE = "Australia/Brisbane"


BUSY_WAITS = (2, 4, 8, 15, 25)  # seconds; a busy module answers HTTP 501 until it is ready again


def is_busy(ex: Exception) -> bool:
    return isinstance(ex, WfRacCommandError) and "HTTP 501" in str(ex)


async def patient(call, sleep=asyncio.sleep, repo: Repository | None = None):
    """Run one request, waiting and retrying while the module says it is busy.

    A busy answer must not send the library looking for another protocol, so the
    known one is pinned before every attempt.
    """
    pinned = repo.method if repo is not None else None
    for wait in (*BUSY_WAITS, None):
        if pinned and repo.method is None:
            repo._method = pinned
        try:
            return await call()
        except WfRacCommandError as ex:
            if not is_busy(ex) or wait is None:
                raise
            await sleep(wait)


class SlotsFull(Exception):
    """All four account slots on the module are taken."""


class Refused(Exception):
    """The unit would not apply a command."""


class WrongUnit(OSError):
    """A different AC answered at this unit's address (the router swapped them)."""


@dataclass
class Identity:
    host: str
    port: int
    # The module keeps operatorId in a 36-character field (a UUID's length) and refuses
    # every request with a longer one, so the prefix replaces part of the UUID.
    operator_id: str = field(default_factory=lambda: f"homeair-{str(uuid.uuid4())[8:]}")
    device_id: str = field(default_factory=lambda: f"homeair-device-{uuid.uuid4().hex[:16]}")
    airco_id: str | None = None
    method: str | None = None


def describe(a: Aircon) -> dict[str, Any]:
    power_data = a.Electric
    return {
        "power": a.Operation,
        "mode": a.OperationMode,
        "setpoint": a.PresetTemp,
        "fan": 0 if a.AirFlow == AIRFLOW_UNKNOWN else a.AirFlow,
        "ud": a.WindDirectionUD,
        "lr": a.WindDirectionLR,
        "entrust": a.Entrust,
        "indoor": a.IndoorTemp,
        "outdoor": a.OutdoorTemp,
        "raw_kwh": power_data,
        "running": a.CompressorRunning,
        "error": a.ErrorCode if a.ErrorCode != "00" else None,
        "has_lr": a.Capabilities.wind_direction_lr,
        "has_3d": a.Capabilities.entrust,
    }


FIELDS = {
    "power": "Operation", "mode": "OperationMode", "setpoint": "PresetTemp", "fan": "AirFlow",
    "ud": "WindDirectionUD", "lr": "WindDirectionLR", "entrust": "Entrust",
}


class UnitClient:
    def __init__(self, session: aiohttp.ClientSession, identity: Identity,
                 sleep=asyncio.sleep) -> None:
        self.id = identity
        # These modules answer over plain HTTP; HTTPS is only tried if HTTP cannot connect at all.
        self.repo = Repository(session, identity.host, identity.port, identity.operator_id,
                               identity.device_id, method=identity.method or "http")
        self.parser = RacParser()
        self.lock = asyncio.Lock()
        self.sleep = sleep

    async def register(self) -> str:
        """Take one account slot. Re-registering the same identity takes no extra slot."""
        airco_id = await patient(self.repo.get_airco_id, self.sleep, self.repo)
        await self.sleep(1.5)
        result = await patient(lambda: self.repo.update_account_info(airco_id, TIMEZONE), self.sleep, self.repo)
        code = int(result.get("result", 0))
        if code == 2:
            raise SlotsFull()
        if code != 0:
            raise Refused(f"The unit refused pairing (code {code}).")
        self.id.airco_id = airco_id
        return airco_id

    async def unregister(self) -> None:
        if self.id.airco_id:
            await self.repo.del_account_info(self.id.airco_id)

    async def _read_raw(self) -> tuple[Aircon, int | None]:
        response = await patient(lambda: self.repo.get_aircon_stats(self.id.airco_id), self.sleep, self.repo)
        seen = response.get("airconId")
        if seen and self.id.airco_id and seen != self.id.airco_id:
            raise WrongUnit(f"A different AC ({seen}) answered at {self.id.host}.")
        expires = response.get("expires")
        return self.parser.translate_bytes(response["airconStat"]), expires if isinstance(expires, int) else None

    async def whoami(self) -> str:
        """The ID of whichever AC is at this address right now."""
        return await patient(self.repo.get_airco_id, self.sleep, self.repo)

    async def read(self) -> dict[str, Any]:
        async with self.lock:
            aircon, _ = await self._read_raw()
        return describe(aircon)

    async def _send(self, changes: dict[str, Any]) -> Aircon:
        aircon, _ = await self._read_raw()
        stat = AirconStat.from_aircon(aircon)
        if stat.AirFlow == AIRFLOW_UNKNOWN:
            stat.AirFlow = 0
        for key, value in changes.items():
            setattr(stat, FIELDS[key], value)
        await self.sleep(1.2)
        answer = await patient(lambda: self.repo.send_airco_command(self.id.airco_id, self.parser.to_base64(stat)), self.sleep, self.repo)
        return self.parser.translate_bytes(answer)

    async def command(self, changes: dict[str, Any]) -> dict[str, Any]:
        """Apply changes. Waits out another client's lock and re-pairs once if needed."""
        unknown = set(changes) - set(FIELDS)
        if unknown:
            raise ValueError(f"Unknown settings: {sorted(unknown)}")
        async with self.lock:
            try:
                return describe(await self._send(changes))
            except WfRacWriteRefusedError:
                await self.sleep(await self._lock_wait())
            except WfRacRegistrationError:
                await self.register()
            try:
                return describe(await self._send(changes))
            except WfRacWriteRefusedError as ex:
                raise Refused("Another app is controlling this AC. Try again in a minute.") from ex
            except WfRacCommandError as ex:
                raise Refused(str(ex)) from ex

    async def _lock_wait(self) -> float:
        try:
            _, expires = await self._read_raw()
        except (WfRacError, KeyError, ValueError):
            return LOCK_FALLBACK_WAIT
        if expires is None:
            return LOCK_FALLBACK_WAIT
        return max(0.0, min(expires - time.time() + 1, LOCK_MAX_WAIT))


async def probe(session: aiohttp.ClientSession, host: str, port: int) -> str | None:
    """Return the airconId if a WF-RAC module answers at this address."""
    repo = Repository(session, host, port, "probe", "probe")
    try:
        return await asyncio.wait_for(repo.get_airco_id(), 8)
    except (WfRacError, KeyError, ValueError, TimeoutError, OSError):
        return None


async def scan(session: aiohttp.ClientSession, subnet: str, port: int = 51443) -> list[dict[str, str]]:
    """Every WF-RAC module on a /24 home network, as {host, airco_id}."""
    import ipaddress
    gate = asyncio.Semaphore(32)

    async def check(host: str):
        async with gate:
            try:
                _, writer = await asyncio.wait_for(asyncio.open_connection(host, port), 1.5)
                writer.close()
            except (OSError, TimeoutError):
                return None
            for attempt in range(3):  # a module busy answering a poll can miss one probe
                airco = await probe(session, host, port)
                if airco:
                    return {"host": host, "airco_id": airco}
                await asyncio.sleep(2)
            return None

    found = await asyncio.gather(*(check(str(h)) for h in ipaddress.ip_network(subnet, strict=False).hosts()))
    return [f for f in found if f]
