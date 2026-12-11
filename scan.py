import asyncio
from bleak import BleakScanner

async def main():
    print("Scanning for Bluetooth devices...")

    # Scan for nearby BLE devices for 15 seconds, return_adv = TRUE includes adverisement data alongside each discovered device
    devices = await BleakScanner.discover(
        timeout = 15,
        return_adv = True
    )

    # Iterate through each discovered Bluetooth device.
    for device, advertisement in devices.values():
        print(f"Name: {device.name}")
        print(f"Addresses: {device.address}")
        print(f"Service: {advertisement.service_uuids}")
        print(f"Manufacturer: {advertisement.manufacturer_data}")
        print(f"RSSI: {advertisement.rssi} dBm")
        # Readability line
        print(f"-" * 50)

if __name__ == "__main__":
    asyncio.run(main())