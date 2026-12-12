import asyncio
from bleak import BleakScanner

MESH_PROXY_UUID = "00001828-0000-1000-8000-00805f9b34fb"

SCAN_TIMEOUT = 10
SCAN_ATTEMPTS = 3


def is_mesh_proxy(service_uuids: list[str]) -> bool:
    # Checking if a device advertises the Mesh Proxy Service
    return MESH_PROXY_UUID in service_uuids


def display_device(device, advertisement) -> None:
    # Display Bluetooth device information
    print(f"Name: {device.name}")
    print(f"Addresses: {device.address}")
    print(f"Service: {advertisement.service_uuids}")
    print(f"Manufacturer: {advertisement.manufacturer_data}")
    print(f"RSSI: {advertisement.rssi} dBm")
        # Readability line
    print(f"-" * 50)


async def discover_mesh_devices():
    mesh_devices = {}

    for attempt in range(SCAN_ATTEMPTS):
        print(f"Scanning... Attempt {attempt + 1}/{SCAN_ATTEMPTS}")

        devices = await BleakScanner.discover(
            timeout=SCAN_TIMEOUT,
            return_adv=True
        )

        for device, advertisement in devices.values():
            if not is_mesh_proxy(advertisement.service_uuids):
                continue

            mesh_devices[device.address] = (device, advertisement)

    return list(mesh_devices.values())


async def main():
    mesh_devices = await discover_mesh_devices()

    for device, advertisement in mesh_devices:
        display_device(device, advertisement)

    print(f"Found {len(mesh_devices)} Mesh Proxy devices.")


if __name__ == "__main__":
    asyncio.run(main())
