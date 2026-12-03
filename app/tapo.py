"""Optional read-only temperature and humidity from Tapo sensors, through their hub, on your own network."""
from __future__ import annotations

import asyncio
import ipaddress
from typing import Any

from kasa import Credentials, Device, Discover, KasaException, Module


class TapoError(Exception):
    pass


def sensors_from(hub: Device) -> list[dict[str, Any]]:
    found = []
    for child in hub.children:
        temp = child.modules.get(Module.TemperatureSensor)
        humidity = child.modules.get(Module.HumiditySensor)
        if temp is None and humidity is None:
            continue
        found.append({"id": child.device_id, "name": child.alias or child.model,
                      "temperature": temp.temperature if temp else None,
                      "humidity": humidity.humidity if humidity else None})
    return found


async def read_sensors(host: str, username: str, password: str) -> list[dict[str, Any]]:
    hub = None
    try:
        hub = await Discover.discover_single(host, credentials=Credentials(username, password), timeout=15)
        if hub is None:
            raise TapoError(f"No Tapo hub answered at {host}.")
        await hub.update()
        return sensors_from(hub)
    except KasaException as ex:
        raise TapoError("Could not read the Tapo hub. Check its address and your Tapo sign-in.") from ex
    except (OSError, TimeoutError) as ex:
        raise TapoError(f"Could not reach the Tapo hub at {host}.") from ex
    finally:
        if hub is not None:
            await hub.disconnect()


async def find_hub(subnet: str, username: str, password: str, sensor_ids: set[str]) -> str | None:
    """Search a /24 home network for the Tapo hub that holds these sensors.
    Used when the hub has been given a new address (for example after a power cut)."""
    gate = asyncio.Semaphore(32)

    async def answers(host: str) -> str | None:
        async with gate:
            try:
                dev = await Discover.discover_single(host, timeout=3)
            except (KasaException, OSError, TimeoutError):
                return None
            if dev is None:
                return None
            try:
                await dev.disconnect()
            except Exception:
                pass
            return host

    hosts = [h for h in await asyncio.gather(*(answers(str(h)) for h in ipaddress.ip_network(subnet, strict=False).hosts())) if h]
    for host in hosts:
        try:
            sensors = await read_sensors(host, username, password)
        except TapoError:
            continue
        if any(s["id"] in sensor_ids for s in sensors):
            return host
    return None
