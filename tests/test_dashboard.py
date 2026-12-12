# Exercise button routing without opening a window or switching real bulbs.
import asyncio
import threading
from unittest.mock import AsyncMock, Mock, patch

import pytest

from dashboard import ALL, Dashboard, hue_hex, run_command


@pytest.mark.parametrize("angle, expected", [(0, "#FF0000"), (120, "#00FF00"),
                                              (240, "#0000FF"), (360, "#FF0000")])
def test_hue(angle, expected):
    assert hue_hex(angle) == expected


@pytest.mark.parametrize("action", ["on", "off"])
def test_master_buttons(action):
    lights = {i: AsyncMock() for i in ALL}
    asyncio.run(run_command(lights, ALL, action, "", lambda *args: None))
    for light in lights.values():
        getattr(light, "turn_" + action).assert_awaited_once_with()


def test_selected_bulb_only():
    lights = {i: AsyncMock() for i in ALL}
    asyncio.run(run_command(lights, (2,), "color", "#CE1141", lambda *args: None))
    lights[2].set_color.assert_awaited_once_with("#CE1141")
    for i in (1, 3):
        lights[i].set_color.assert_not_awaited()


def test_partial_failure():
    lights = {i: AsyncMock() for i in ALL}
    lights[2].turn_off.side_effect = TimeoutError()
    result = asyncio.run(run_command(lights, ALL, "off", "", lambda *args: None))
    assert "2 unconfirmed" in result
    lights[3].turn_off.assert_awaited_once()


@pytest.fixture
def ui():
    panel = Dashboard.__new__(Dashboard)
    panel.worker = Mock()
    panel.target = Mock()
    panel.target.get.return_value = 0
    panel.strip = Mock()
    panel.preview = Mock()
    panel.info = Mock()
    panel.buttons = []
    panel.busy = False
    panel.pending_colors = {}
    panel.party_stop = None
    panel.after_party = None
    panel.party_button = Mock()
    return panel


def test_selection_sends_immediately_but_preview_does_not(ui):
    ui.select("#CE1141", preview_only=True)
    ui.worker.commands.put.assert_not_called()
    ui.select("#CE1141")
    ui.worker.commands.put.assert_called_once_with((ALL, "color", "#CE1141"))


def test_drag_keeps_last_color_for_each_target(ui):
    ui.send("status", ALL)
    ui.select("#00FF00")
    ui.select("#0000FF")
    ui.target.get.return_value = 2
    ui.select("#CE1141")
    ui.worker.commands.put.assert_called_once_with((ALL, "status", None))
    ui.busy = False
    ui.send_pending()
    ui.worker.commands.put.assert_called_with(((1, 3), "color", "#0000FF"))
    ui.busy = False
    ui.send_pending()
    ui.worker.commands.put.assert_called_with(((2,), "color", "#CE1141"))
    assert not ui.pending_colors


def test_custom_picker_cancel_and_confirm(ui):
    ui.root = Mock()
    ui.select("#FFFFFF", preview_only=True)
    with patch("dashboard.colorchooser.askcolor", side_effect=[(None, None), (None, "#abcdef")]):
        ui.choose()
        ui.worker.commands.put.assert_not_called()
        ui.choose()
        ui.worker.commands.put.assert_called_once_with((ALL, "color", "#ABCDEF"))


def test_party_staggers_colors_and_skips_off_bulbs():
    stop = threading.Event()
    lights = {n: AsyncMock() for n in ALL}
    for n in ALL:
        lights[n].status.return_value = n != 2
    colors = []

    def report(kind, *values):
        if kind == "state" and values[1] != "Off":
            colors.append(values)
            if len(colors) == 3:
                stop.set()

    with patch("dashboard.asyncio.sleep", new_callable=AsyncMock):
        asyncio.run(run_command(lights, ALL, "party", stop, report))
    assert [n for n, _ in colors] == [1, 3, 1]
    assert len({color for _, color in colors}) == 3
    lights[2].send_hsl.assert_not_awaited()
    for n in (1, 3):
        for call in lights[n].send_hsl.await_args_list:
            assert call.args[0] == 32768


def test_party_all_off():
    lights = {n: AsyncMock() for n in ALL}
    for light in lights.values():
        light.status.return_value = False
    message = asyncio.run(run_command(lights, ALL, "party", threading.Event(), Mock()))
    assert "Turn on" in message
    for light in lights.values():
        light.send_hsl.assert_not_awaited()


@pytest.mark.parametrize("action", ["color", "off", "stop"])
def test_party_manual_override(ui, action):
    ui.root = Mock()
    ui.toggle_party()
    stop = ui.party_stop
    assert not stop.is_set()
    if action == "color":
        ui.select("#CE1141")
    elif action == "off":
        ui.send("off", ALL)
    else:
        ui.toggle_party()
    assert stop.is_set()
    ui.worker.events.empty.side_effect = [False, True]
    ui.worker.events.get.return_value = ("done", "Stopped")
    ui.poll()
    assert ui.party_stop is None
    if action == "stop":
        assert not ui.busy
        assert ui.worker.commands.put.call_count == 1
    else:
        ui.worker.commands.put.assert_called_with((ALL, action, "#CE1141" if action == "color" else None))
