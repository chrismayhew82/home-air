"""A software stand-in for a WF-RAC module, speaking the real wire format.

Used by the demo mode and the tests. Frames are built and read with pywfrac,
so the app's real client code runs against it unchanged over real HTTP.
"""
from __future__ import annotations

import time
from dataclasses import dataclass, field

from aiohttp import web
from pywfrac import AirconStat, RacParser
from pywfrac.utils import indoorTempList, outdoorTempList
from base64 import b64encode


def _index(table: list[float], value: float) -> int:
    return min(range(256), key=lambda i: abs(table[i] - value))


@dataclass
class FakeUnit:
    airco_id: str
    power: bool = False
    mode: int = 1
    setpoint: float = 24.0
    fan: int = 0
    ud: int = 0
    lr: int = 0
    entrust: bool = False
    indoor: float = 27.0
    outdoor: float = 29.0
    kwh: float | None = 0.0
    error: int = 0
    accounts: set[str] = field(default_factory=set)
    lock_until: float = 0
    lock_owner: str | None = None
    offline: bool = False
    writes: int = 0
    max_accounts: int = 4
    busy_answers: int = 0

    def frame(self) -> str:
        parser = RacParser()
        stat = AirconStat(Operation=self.power, OperationMode=self.mode, AirFlow=self.fan,
                          WindDirectionUD=self.ud, WindDirectionLR=self.lr, PresetTemp=self.setpoint,
                          Entrust=self.entrust, ModelNr=2, ModelNrRaw=2)
        command = parser.add_crc16(parser.add_variable(parser.command_to_byte(stat)))
        state = parser.receive_to_bytes(stat)
        state[5] = 0xFF
        if self.power and self.mode != 3:
            state[9] |= 2
        if self.error:
            state[6] = self.error
        segments = bytearray([0x80, 0x10, _index(outdoorTempList, self.outdoor), 0,
                              0x80, 0x20, _index(indoorTempList, self.indoor), 0])
        if self.kwh is not None:
            raw = int(self.kwh * 4)
            segments += bytes([0x94, 0x10, raw & 0xFF, raw >> 8])
        receive = parser.add_crc16(state + bytes([len(segments) // 4]) + segments)
        return b64encode(bytes(command + receive)).decode()

    def apply(self, blob: str) -> None:
        got = RacParser().translate_bytes(blob)
        if got.Operation and not self.power and self.kwh is not None:
            self.kwh = 0.0
        self.power, self.mode, self.setpoint = got.Operation, got.OperationMode, got.PresetTemp
        self.fan, self.ud, self.lr, self.entrust = got.AirFlow, got.WindDirectionUD, got.WindDirectionLR, got.Entrust


def build_app(unit: FakeUnit) -> web.Application:
    async def handle(request: web.Request) -> web.Response:
        if unit.offline:
            request.transport.close()
            return web.Response(status=503)
        peek = await request.json()
        if len(peek.get("operatorId", "")) > 36:   # matches the real module's field limit
            return web.Response(status=501, text="Not supported this command")
        if unit.busy_answers > 0:
            unit.busy_answers -= 1
            return web.Response(status=501, text="Not supported this command")
        body = await request.json()
        command = request.match_info["command"]
        answer = {"apiVer": "1.0", "command": command, "deviceId": body["deviceId"],
                  "operatorId": body["operatorId"], "timestamp": body["timestamp"], "result": 0}
        contents = body.get("contents") or {}
        if command == "getDeviceInfo":
            answer["contents"] = {"airconId": unit.airco_id, "macAddress": unit.airco_id, "apMode": False}
        elif command == "updateAccountInfo":
            if body["operatorId"] not in unit.accounts and len(unit.accounts) >= unit.max_accounts:
                answer["result"] = 2
            else:
                unit.accounts.add(body["operatorId"])
        elif command == "deleteAccountInfo":
            unit.accounts.discard(body["operatorId"])
        elif command == "getAirconStat":
            answer["contents"] = {"airconStat": unit.frame(), "expires": int(unit.lock_until)}
        elif command == "setAirconStat":
            now = time.time()
            if body["operatorId"] not in unit.accounts:
                answer["result"] = 2
            elif unit.lock_owner not in (None, body["deviceId"]) and unit.lock_until >= now:
                answer["result"] = 12
            else:
                unit.apply(contents["airconStat"])
                unit.writes += 1
                unit.lock_owner, unit.lock_until = body["deviceId"], now + 60
                answer["contents"] = {"airconStat": unit.frame()}
        return web.json_response(answer)

    app = web.Application()
    app.router.add_post("/beaver/command/{command}", handle)
    return app
