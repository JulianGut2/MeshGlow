import asyncio

from bleak import BleakClient, BleakScanner
from scan import MESH_PROXY_UUID
from bleak.exc import BleakError

# Mesh Proxy characteristics and the bulb I use for connection tests
MESH_DATA_IN = "00002add-0000-1000-8000-00805f9b34fb"
MESH_DATA_OUT = "00002ade-0000-1000-8000-00805f9b34fb"
BULB_ADDRESS = "B0:CE:18:BC:26:01"
CONNECTION_TIMEOUT = 60
MAX_RETRIES = 3
RETRY_DELAY = 5


def notification_handler(sender, data: bytearray) -> None:
    print(f"Received data: {data.hex()}")

async def inspect_bulb(address: str) -> None:
    print(f"Searching for bulb: {address}")

    device = await BleakScanner.find_device_by_address(
        address,
        timeout=CONNECTION_TIMEOUT
    )

    if device is None:
        print(f"Bulb {address} not found.")
        return

    print(f"Bulb {address} found!")

    async with BleakClient(device, services=[MESH_PROXY_UUID], timeout=CONNECTION_TIMEOUT) as client:
        print(f"Connected: {client.is_connected}")

        for service in client.services:
            print(f"\nService: {service.uuid}")
            print(f"Description: {service.description}")

            for characteristic in service.characteristics:
                print(f"    Characteristic: {characteristic.uuid}")
                print(f"    Properties: {characteristic.properties}")

        await client.start_notify(MESH_DATA_OUT, notification_handler)

        print("\nListening for mesh notifications...")

        for second in range(30):
            await asyncio.sleep(1)

            if not client.is_connected:
                print(f"Connection lost after {second + 1} seconds.")
                return

            print(f"Connected {second + 1} seconds.")

        await client.stop_notify(MESH_DATA_OUT)

        print("Stopped listening.")

async def main():
    for attempt in range(MAX_RETRIES):
        print(f"\nConnection attempt {attempt + 1}/{MAX_RETRIES}")

        try:
            await inspect_bulb(BULB_ADDRESS)
            break

        except(TimeoutError, BleakError, OSError) as error:
            print(f"Connection failed: {type(error).__name__}: {error}")

            if attempt < MAX_RETRIES - 1:
                print(f"Retrying in {RETRY_DELAY} seconds...")
                await asyncio.sleep(RETRY_DELAY)
            else:
                print("All connection attemps failed.")

if __name__ == "__main__":
    asyncio.run(main())