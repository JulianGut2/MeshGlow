# Exercise button routing without opening a window or switching real bulbs.
import asyncio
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
