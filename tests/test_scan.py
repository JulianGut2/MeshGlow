from scan import is_mesh_proxy, MESH_PROXY_UUID, discover_mesh_devices

import asyncio
from unittest.mock import AsyncMock, patch, MagicMock

def test_is_mesh_proxy():
    assert is_mesh_proxy([MESH_PROXY_UUID]) is True

def test_rejects_mesh_provisioning_service():
    provisioning_uuid = "00001827-0000-1000-8000-00805f9b34fb"
    assert is_mesh_proxy([provisioning_uuid]) is False


def test_rejects_empty_service_list():
    assert is_mesh_proxy([]) is False


def test_finds_proxy_among_multiple_services():
    services = [
        "0000180f-0000-1000-8000-00805f9b34fb",
        "00001828-0000-1000-8000-00805f9b34fb",
    ]
    assert is_mesh_proxy(services) is True

def test_discover_mesh_devices_empty():
    with patch("scan.BleakScanner.discover", new_callable=AsyncMock) as mock_discover:
        mock_discover.return_value = {}
        result = asyncio.run(discover_mesh_devices())
        assert result == []

def test_discover_mesh_devices_no_duplicates():
    device = MagicMock()
    device.address = "AA:BB:CC:DD:EE:FF"

    advertisement = MagicMock()
    advertisement.service_uuids = [MESH_PROXY_UUID]

    with patch("scan.BleakScanner.discover", new_callable=AsyncMock) as mock_discover:
        mock_discover.return_value = {device.address: (device, advertisement)}
        result = asyncio.run(discover_mesh_devices())
        assert len(result) == 1

def test_discover_mesh_devices_across_scans():
    device_a = MagicMock()
    device_a.address("AA:BB:CC:DD:EE:01")

    device_b = MagicMock