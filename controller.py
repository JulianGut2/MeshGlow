# Power and color controls for the three MeshGlow bulbs.

import argparse
import asyncio
import colorsys
import re
import struct
import logging
import secrets
import sqlite3

from bleak.exc import BleakError

import mesh
import protocol as p


# Map the bulb numbers to their primary addresses in my Mesh network.
BULBS = {1: 0x0003, 2: 0x0007, 3: 0x000B}


COLORS = {
    "red": "ff0000", "orange": "ff8000", "yellow": "ffff00",
    "green": "00ff00", "cyan": "00ffff", "blue": "0000ff",
    "purple": "8000ff", "pink": "ff4080", "magenta": "ff00ff",
    "white": "ffffff", "navy": "001f3f",
}
HSL_GET = bytes.fromhex("826d")
HSL_SET = bytes.fromhex("8276")
HSL_STATUS = 0x8278


def parse_color(value: str) -> tuple[int, int, int]:
    # Mesh takes lightness first. Maximum HSL lightness washes out saturated colors.
    value = value.strip().lower()
    code = COLORS.get(value, value.removeprefix("#"))
    if not re.fullmatch("[0-9a-f]{6}", code):
        raise argparse.ArgumentTypeError("Use a color name or six hex digits, e.g. FF8000.")
    if code == "000000":
        raise argparse.ArgumentTypeError("Use --off for black.")
    hue, lightness, saturation = colorsys.rgb_to_hls(*(v / 255 for v in bytes.fromhex(code)))
    return round(lightness * 65535), round(hue * 65535), round(saturation * 65535)


class Light:

    def __init__(self, session: mesh.Proxy, bulb: int = 1):
        self.session = session
        self.address = BULBS[bulb]
        self.tid = secrets.randbelow(256)

    async def _hsl(self, message: bytes) -> tuple[int, int, int]:
        reply = await self.session.request(self.address, message, HSL_STATUS)
        if len(reply) not in (6, 7):
            raise mesh.MeshError("Invalid Light HSL status.")
        # Mesh sends lightness, hue and saturation as little-endian values.
        return struct.unpack_from("<HHH", reply)

    async def color_status(self) -> tuple[int, int, int]:
        return await self._hsl(HSL_GET)

    async def send_hsl(self, lightness: int, hue: int, saturation: int):
        self.tid = (self.tid + 1) % 256
        payload = struct.pack("<HHHB", lightness, hue, saturation, self.tid)
        return await self._hsl(HSL_SET + payload)

    async def set_hsl(self, lightness: int, hue: int, saturation: int):
        await self.send_hsl(lightness, hue, saturation)
        for _ in range(3):
            await asyncio.sleep(0.5)
            actual = await self.color_status()
            if actual == (lightness, hue, saturation):
                return actual
        raise mesh.MeshError(f"Bulb reported different HSL values {actual}.")

    async def set_color(self, color: str):
        target = parse_color(color)
        lightness, _, _ = await self.color_status()
        if not lightness:
            raise mesh.MeshError("Bulb is off. Turn it on before setting color.")
        return await self.set_hsl(*target)

    async def _request(self, opcode: int, params: bytes = b"") -> bool:
        status = await self.session.request(
            self.address, opcode.to_bytes(2, "big") + params, p.GENERIC_ONOFF_STATUS
        )
        if len(status) not in (1, 3) or status[0] not in (0, 1):
            raise mesh.MeshError("Invalid Generic OnOff status.")
        return bool(status[0])

    async def status(self) -> bool:
        return await self._request(p.GENERIC_ONOFF_GET)

    async def _set(self, on: bool) -> bool:
        self.tid = (self.tid + 1) % 256
        await self._request(p.GENERIC_ONOFF_SET, bytes([on, self.tid]))
        # Give the bulb time to finish switching before checking its state.
        for _ in range(3):
            await asyncio.sleep(0.5)
            if await self.status() == on:
                return on
        raise mesh.MeshError("Bulb did not confirm the requested state.")

    async def turn_on(self) -> bool:
        return await self._set(True)

    async def turn_off(self) -> bool:
        return await self._set(False)


async def main(action: str, bulbs=(1,), color=None):
    failed = []
    # Reuse one connection and check each bulb's reply separately.
    async with mesh.connect() as session:
        for number in bulbs:
            light = Light(session, number)
            command = {"status": light.status, "on": light.turn_on, "off": light.turn_off}
            try:
                if color or action == "color-status":
                    values = await light.set_color(color) if color else await light.color_status()
                    level, hue, saturation = values
                    print(f"Bulb {number} confirmed {color or 'HSL'} "
                          f"(lightness {level}, hue {hue}, saturation {saturation})")
                    continue
                on = await command[action]()
            except (mesh.MeshError, BleakError, OSError) as exc:
                failed.append(str(number))
                logging.error("Bulb %d failed (%s)", number, str(exc) if isinstance(exc, mesh.MeshError) else type(exc).__name__)
                continue
            print(f"Bulb {number} (0x{light.address:04X}) confirmed {'ON' if on else 'OFF'}")
    if failed:
        raise mesh.MeshError("No confirmation from bulb(s) " + ", ".join(failed))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Check power, switch bulbs or set a color. Defaults to bulb 1 status.")
    target = parser.add_mutually_exclusive_group()
    target.add_argument("--bulb", type=int, choices=BULBS, default=1)
    target.add_argument("--all", action="store_true", help="Target all three bulbs")
    group = parser.add_mutually_exclusive_group()
    group.add_argument("--color", help="Six hex digits or " + ", ".join(COLORS))
    for action in ("status", "on", "off", "color-status"):
        group.add_argument("--" + action, dest="action", action="store_const", const=action)
    parser.set_defaults(action="status")
    args = parser.parse_args()
    if args.color is not None:
        try:
            parse_color(args.color)
        except argparse.ArgumentTypeError as exc:
            parser.error(str(exc))
    logging.basicConfig(level=logging.INFO, format="%(message)s")
    try:
        asyncio.run(main(args.action, tuple(BULBS) if args.all else (args.bulb,), args.color))
    except (mesh.MeshError, BleakError, OSError, sqlite3.Error, ValueError, KeyError) as exc:
        reason = str(exc) if isinstance(exc, mesh.MeshError) else type(exc).__name__
        parser.exit(1, f"Could not confirm bulb state ({reason}). Check config and Bluetooth.\n")
