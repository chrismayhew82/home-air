"""Optional read-only humidity and temperature from a Sensibo pod (free API).

This app never sends the pod a command, so the pod cannot fight the app.
"""
from __future__ import annotations

from typing import Any

import aiohttp

BASE = "https://home.sensibo.com/api/v2"


class SensiboError(Exception):
    pass


async def list_pods(session: aiohttp.ClientSession, api_key: str, base: str = BASE) -> list[dict[str, Any]]:
    url = f"{base}/users/me/pods"
    params = {"fields": "id,room,measurements", "apiKey": api_key}
    try:
        async with session.get(url, params=params, timeout=aiohttp.ClientTimeout(total=20)) as r:
            if r.status in (401, 403):
                raise SensiboError("Sensibo rejected the API key.")
            if r.status != 200:
                raise SensiboError(f"Sensibo answered with status {r.status}.")
            body = await r.json(content_type=None)
    except (aiohttp.ClientError, TimeoutError) as ex:
        raise SensiboError("Could not reach Sensibo.") from ex
    pods = []
    for pod in body.get("result", []):
        m = pod.get("measurements") or {}
        pods.append({"id": pod.get("id"), "room": (pod.get("room") or {}).get("name"),
                     "humidity": m.get("humidity"), "temperature": m.get("temperature")})
    return pods
