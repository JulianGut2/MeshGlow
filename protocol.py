import asyncio
import json
import sqlite3

from pathlib import Path

from cryptography.hazmat.primitives import cmac
from cryptography.hazmat.primitives.ciphers import Cipher, algorithms, modes
from cryptography.hazmat.primitives.ciphers.aead import AESCCM

import os

# MeshGlow controller identity
CONTROLLER_ADDRESS = 0x199B

# Mesh application configuration
APP_KEY_INDEX = 0
NET_KEY_INDEX = 0

# Bluetooth Mesh Generic OnOff opcodes
GENERIC_ONOFF_GET = 0x8201
GENERIC_ONOFF_SET = 0x8202
GENERIC_ONOFF_STATUS = 0x8204

# Local MeshGlow config directory
CONFIG_DIR = Path(os.environ["LOCALAPPDATA"]) / "MeshGlow"

# Private network config
NETWORK_CONFIG_PATH = CONFIG_DIR / "nrf_mesh_network.json"

# Persistent controller state
DATABASE_PATH = CONFIG_DIR / "controller-199b.sqlite"

def load_network_config() -> dict:
    # Load the existing Bluetooth Mesh network config

    with NETWORK_CONFIG_PATH.open("r", encoding="utf-8-sig") as file:
        return json.load(file)

def get_network_key(config: dict) -> bytes:
    # Retrieve the Bluetooth Mesh network key

    for key in config["netKeys"]:
        if key["index"] == NET_KEY_INDEX:
            return bytes.fromhex(key["key"])

    raise ValueError("Network key not found.")

def get_application_key(config: dict) -> bytes:
    # Retrieve the Bluetooth Mesh application key
    for key in config["appKeys"]:
        if key["index"] == APP_KEY_INDEX:
            return bytes.fromhex(key["key"])

    raise ValueError("Application key not found.")

def aes_cmac(key: bytes, message: bytes) -> bytes:
    # Calculate an AES-CMAC authentication value
    calculator = cmac.CMAC(algorithms.AES(key))
    calculator.update(message)

    return calculator.finalize()

def s1(message: bytes) -> bytes:
    # Generate a Bluetooth Mesh salt
    zero_key = bytes(16)
    return aes_cmac(zero_key, message)

def k2(network_key: bytes) -> tuple[int, bytes, bytes]:
    # Derive Bluetooth Mesh Network security credentials
    salt = s1(b"smk2")
    t = aes_cmac(salt, network_key)

    p = b"\x00"

    t1 = aes_cmac(t, p + b"\x01")
    t2 = aes_cmac(t, t1 + p + b"\x02")
    t3 = aes_cmac(t, t2 + p + b"\x03")

    nid = t1[-1] & 0x7F

    return nid, t2, t3

def k3(network_key: bytes) -> bytes:
    # Derive the 64-bit Bluetooth Mesh Network ID.
    salt = s1(b"smk3")
    t = aes_cmac(salt, network_key)
    result = aes_cmac(t, b"id64" + b"\x01")
    return result[-8:]

def k4(application_key: bytes) -> int:
    # Derive the 6-bit Bluetooth Mesh Application Identifier
    salt = s1(b"smk4")
    t = aes_cmac(salt, application_key)
    result = aes_cmac(t, b"id6" + b"\x01")

    aid = result[-1] & 0x3F
    return aid

if __name__ == "__main__":
    config = load_network_config()

    print("Network configuration loaded successfully.")
    print(f"Network keys: {len(config['netKeys'])}")
    print(f"Application keys: {len(config['appKeys'])}")
    print(f"Nodes: {len(config['nodes'])}")

    network_key = get_network_key(config)
    application_key = get_application_key(config)
    print(f"Network key length: {len(network_key)} bytes")
    print(f"Application key length: {len(application_key)} bytes")

    # Public AES-CMAC test vector from RFC 4493
    test_key = bytes.fromhex("2b7e151628aed2a6abf7158809cf4f3c")
    test_message = b""

    result = aes_cmac(test_key, test_message)

    print(f"AES-CMAC result: {result.hex()}")

    salt = s1(b"test")
    print(f"S1 result: {salt.hex()}")

    test_network_key = bytes.fromhex(
        "7dd7364cd842ad18c17c2b820c84c3d6"
    )

    nid, encryption_key, privacy_key = k2(test_network_key)

    print(f"NID: {hex(nid)}")
    print(f"Encryption Key: {encryption_key.hex()}")
    print(f"Privacy Key: {privacy_key.hex()}")

    network_id = k3(test_network_key)

    print(f"Network ID: {network_id.hex()}")

    # Public Bluetooth Mesh application test key
    test_application_key = bytes.fromhex(
        "3216d1509884b533248541792b877f98"
    )
    aid = k4(test_application_key)

    print(f"AID: {hex(aid)}")