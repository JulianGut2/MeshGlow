# Use test keys and a temporary database so the tests never touch my bulbs.

import argparse
import asyncio
import struct
import sqlite3
from contextlib import closing
from unittest.mock import AsyncMock, patch

import pytest

import mesh
from controller import BULBS, Light, main, parse_color
from protocol import CONTROLLER_ADDRESS


@pytest.fixture
def state(tmp_path):
    path = tmp_path / "test.sqlite"
    with closing(sqlite3.connect(path)) as db, db:
        db.execute("CREATE TABLE controller(src INTEGER PRIMARY KEY, iv INTEGER, seq INTEGER)")
        db.execute("INSERT INTO controller VALUES (?,0,22)", (CONTROLLER_ADDRESS,))
    return mesh.State(path)


def test_reserve_persists_and_detects_iv_change(state):
    assert int.from_bytes(state.reserve()) == 23
    with closing(state.connect()) as db, db:
        assert db.execute("SELECT seq FROM controller").fetchone() == (23,)
        db.execute("UPDATE controller SET iv=1")
    with pytest.raises(mesh.MeshError):
        state.reserve()


def test_missing_state_fails_closed(tmp_path):
    path = tmp_path / "absent.sqlite"
    with pytest.raises(sqlite3.OperationalError):
        mesh.State(path)
    assert not path.exists()


def test_replay_rejected(state):
    assert state.fresh(3, 5)
    assert not state.fresh(3, 5)
    assert not state.fresh(3, 4)
    assert state.fresh(3, 6)


def test_authenticated_reply():
    codec = mesh.Codec(bytes(16), bytes(range(16)), 0)
    message = bytes.fromhex("820401")
    packet = codec.access(bytes(3), mesh.SOURCE, message, src=b"\0\3")
    assert codec.decode(packet)[1] == message
    assert codec.decode(packet[:-1] + bytes([packet[-1] ^ 1])) is None
    other = mesh.Codec(bytes(16), bytes(16), 0)
    assert other.decode(packet) is None


@pytest.mark.parametrize("on", [False, True])
def test_switch_and_confirm(on):
    proxy = AsyncMock()
    proxy.request.side_effect = [bytes([not on, on, 1]), bytes([on])]
    light = Light(proxy)
    with patch("controller.asyncio.sleep", new_callable=AsyncMock):
        assert asyncio.run(light.turn_on() if on else light.turn_off()) == on
    first, second = proxy.request.await_args_list
    assert first.args == (3, b"\x82\x02" + bytes([on, light.tid]), 0x8204)
    assert second.args == (3, b"\x82\x01", 0x8204)


def test_unconfirmed_command_fails():
    proxy = AsyncMock()
    proxy.request.return_value = b"\0"
    with patch("controller.asyncio.sleep", new_callable=AsyncMock):
        with pytest.raises(mesh.MeshError, match="did not confirm"):
            asyncio.run(Light(proxy).turn_on())


def test_proxy_timeout(state):
    client = AsyncMock()
    proxy = mesh.Proxy(client, mesh.Codec(bytes(16), bytes(16), 0), state)
    proxy.send = AsyncMock()
    proxy.queue.get = AsyncMock(side_effect=TimeoutError)
    with pytest.raises(mesh.MeshError, match="bulb status"):
        asyncio.run(Light(proxy).status())


@pytest.mark.parametrize("action, value", [("on", 1), ("off", 0)])
def test_all_bulbs_share_one_connection(action, value):
    proxy = AsyncMock()
    proxy.request.return_value = bytes([value])
    with patch("mesh.connect") as connect, patch("controller.asyncio.sleep", new_callable=AsyncMock):
        connect.return_value.__aenter__.return_value = proxy
        asyncio.run(main(action, tuple(BULBS)))
        connect.assert_called_once()
    calls = proxy.request.await_args_list
    assert [call.args[0] for call in calls] == [3, 3, 7, 7, 11, 11]
    assert all(call.args[1][2] == value for call in calls[::2])


def test_status_continues_after_one_timeout():
    proxy = AsyncMock()
    proxy.request.side_effect = [bytes([1]), TimeoutError(), bytes([0])]
    with patch("mesh.connect") as connect:
        connect.return_value.__aenter__.return_value = proxy
        with pytest.raises(mesh.MeshError, match="2"):
            asyncio.run(main("status", tuple(BULBS)))
    assert [call.args[0] for call in proxy.request.await_args_list] == [3, 7, 11]


@pytest.mark.parametrize("name, level, hue, saturation", [
    ("RED", 32768, 0, 65535), ("#00ff00", 32768, 21845, 65535),
    ("0000ff", 32768, 43690, 65535), ("white", 65535, 0, 0),
    ("#CE1141", 28656, 62761, 55543),
])
def test_color_conversion(name, level, hue, saturation):
    assert parse_color(name) == (level, hue, saturation)


@pytest.mark.parametrize("color", ["black", "#000000", "unknown", "123", ""])
def test_invalid_color(color):
    with pytest.raises(argparse.ArgumentTypeError):
        parse_color(color)


def test_bulls_red_overrides_previous_lightness():
    proxy = AsyncMock()
    levels = [12500, 30000, 65535]
    replies = []
    for level in levels:
        red = struct.pack("<HHH", 28656, 62761, 55543)
        replies.extend([struct.pack("<HHH", level, 0, 0), red + bytes(1), red])
    proxy.request.side_effect = replies
    with patch("mesh.connect") as connect, patch("controller.asyncio.sleep", new_callable=AsyncMock):
        connect.return_value.__aenter__.return_value = proxy
        asyncio.run(main("status", tuple(BULBS), "#CE1141"))
    assert proxy.request.await_count == 9
    for call, addr in zip(proxy.request.await_args_list[1::3], BULBS.values()):
        target, message, status = call.args
        assert (target, status) == (addr, 0x8278)
        assert message[:-1] == bytes.fromhex("8276") + red


def test_color_leaves_off_bulb_alone():
    proxy = AsyncMock()
    proxy.request.return_value = bytes(6)
    with pytest.raises(mesh.MeshError, match="off"):
        asyncio.run(Light(proxy).set_color("green"))
    proxy.request.assert_awaited_once_with(3, bytes.fromhex("826d"), 0x8278)


def test_color_checks_reply():
    proxy = AsyncMock()
    proxy.request.return_value = bytes(5)
    with pytest.raises(mesh.MeshError, match="Invalid"):
        asyncio.run(Light(proxy).color_status())
