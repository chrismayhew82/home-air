"""Optional read-only temperature and humidity from Tapo sensors, through their hub, on your own network."""
from __future__ import annotations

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
