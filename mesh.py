# Windows Mesh Proxy transport for unsegmented application messages.

import asyncio
import hmac
import logging
import sqlite3
from contextlib import asynccontextmanager, closing
from pathlib import Path

from bleak import BleakClient, BleakScanner
from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives.ciphers import Cipher, algorithms, modes
from cryptography.hazmat.primitives.ciphers.aead import AESCCM

import protocol as p
from scan import MESH_PROXY_UUID

DATA_IN = "00002add-0000-1000-8000-00805f9b34fb"
DATA_OUT = "00002ade-0000-1000-8000-00805f9b34fb"
SOURCE = p.CONTROLLER_ADDRESS.to_bytes(2, "big")
LOG = logging.getLogger(__name__)


class MeshError(Exception):
    # A missing prerequisite or incomplete Mesh exchange.


class State:
    # Use only the existing desktop identity. Never initialize a missing file.

    def __init__(self, path: Path):
        self.uri = path.as_uri() + "?mode=rw"
        with closing(self.connect()) as db:
            row = db.execute(
                "SELECT iv, seq FROM controller WHERE src=?", (p.CONTROLLER_ADDRESS,)
            ).fetchone()
            if not row or not all(type(i) is int for i in row):
                raise MeshError("Missing or invalid desktop controller state.")
            self.iv, seq = row
            if not 0 <= self.iv <= 0xFFFFFFFF or not 0 <= seq < 0xFFFFFF:
                raise MeshError("Invalid IV or exhausted sequence range.")

    def connect(self):
        db = sqlite3.connect(self.uri, uri=True)
        db.execute("PRAGMA synchronous=FULL")
        return db

    def reserve(self) -> bytes:
        with closing(self.connect()) as db, db:
            row = db.execute(
                """UPDATE controller SET seq=seq+1
                   WHERE src=? AND iv=? AND seq BETWEEN 0 AND 16777214
                   RETURNING seq""", (p.CONTROLLER_ADDRESS, self.iv)
            ).fetchone()
            if not row:
                raise MeshError("Controller state changed or sequence exhausted.")
            value = row[0].to_bytes(3, "big")
        return value

    def fresh(self, source: int, seq: int) -> bool:
        # Reject repeated authenticated application responses across runs.
        with closing(self.connect()) as db, db:
            db.execute("""CREATE TABLE IF NOT EXISTS mesh_rx
                          (src INTEGER PRIMARY KEY, iv INTEGER, seq INTEGER)""")
            return db.execute(
                """INSERT INTO mesh_rx VALUES (?,?,?)
                   ON CONFLICT(src) DO UPDATE SET iv=excluded.iv, seq=excluded.seq
                   WHERE (excluded.iv, excluded.seq) > (mesh_rx.iv, mesh_rx.seq)""",
                (source, self.iv, seq)
            ).rowcount == 1


class Codec:
    # Bluetooth Mesh flooding credentials and application message framing.

    def __init__(self, net: bytes, app: bytes, iv: int):
        if len(net) != 16 or len(app) != 16:
            raise MeshError("Expected two 128-bit credentials.")
        nid, enc, privacy = p.k2(net)
        self.iv = iv.to_bytes(4, "big")
        self.network = bytes([nid | ((iv & 1) << 7)])
        self.net_id = p.k3(net)
        self.beacon_key = p.aes_cmac(p.aes_cmac(p.s1(b"nkbk"), net), b"id128\x01")
        self.privacy = Cipher(algorithms.AES(privacy), modes.ECB())
        self.enc = enc
        self.app = AESCCM(app, 4)
        self.akf_aid = bytes([0x40 | p.k4(app)])

    def verify_beacon(self, data: bytes) -> bool:
        if len(data) != 22 or data[:1] != b"\x01" or data[2:10] != self.net_id:
            return False
        tag = p.aes_cmac(self.beacon_key, data[1:14])[:8]
        if not hmac.compare_digest(tag, data[14:]):
            return False
        if data[1] or data[10:14] != self.iv:
            raise MeshError("Live IV or key phase changed. Preserve the database.")
        return True

    def mask(self, header: bytes, payload: bytes) -> bytes:
        block = bytes(5) + self.iv + payload[:7]
        pad = self.privacy.encryptor().update(block)
        return bytes(a ^ b for a, b in zip(header, pad))

    def nonce(self, header: bytes, proxy: bool) -> bytes:
        prefix = b"\x03\x00" + header[1:] if proxy else b"\x00" + header
        return prefix + bytes(2) + self.iv

    def wrap(self, header: bytes, payload: bytes, proxy=False) -> bytes:
        cipher = AESCCM(self.enc, 8 if proxy else 4)
        body = cipher.encrypt(self.nonce(header, proxy), payload, None)
        return self.network + self.mask(header, body) + body

    def filter_add(self, seq: bytes) -> bytes:
        # Proxy configuration, add only this controller to the session filter.
        return self.wrap(b"\x80" + seq + SOURCE, b"\0\0\1" + SOURCE, True)

    def access(self, seq: bytes, dst: bytes, message: bytes, src=SOURCE) -> bytes:
        if not 1 <= len(message) <= 11:
            raise MeshError("Only unsegmented access messages are supported.")
        nonce = b"\1\0" + seq + src + dst + self.iv
        body = self.app.encrypt(nonce, message, None)
        return self.wrap(b"\x05" + seq + src, dst + self.akf_aid + body)

    def decode(self, packet: bytes, proxy=False):
        """Authenticate both layers before exposing an application response."""
        if len(packet) < 14 or packet[:1] != self.network:
            return None
        header = self.mask(packet[1:7], packet[7:])
        if bool(header[0] & 0x80) != proxy:
            return None
        try:
            body = AESCCM(self.enc, 8 if proxy else 4).decrypt(
                self.nonce(header, proxy), packet[7:], None
            )
            if proxy:
                return (header, body[2:]) if body[:2] == bytes(2) else None
            if body[:3] != SOURCE + self.akf_aid or len(body) < 8:
                return None
            nonce = b"\1\0" + header[1:] + SOURCE + self.iv
            return header, self.app.decrypt(nonce, body[3:], None)
        except InvalidTag:
            return None


async def verify_network(codec: Codec):
    """Listen for a signed Secure Network Beacon without transmitting."""
    from winrt.windows.devices.bluetooth.advertisement import BluetoothLEAdvertisementWatcher
    from winrt.windows.storage.streams import DataReader

    watcher = BluetoothLEAdvertisementWatcher()
    loop = asyncio.get_running_loop()
    queue = asyncio.Queue()

    def received(_, event):
        for part in event.advertisement.data_sections:
            if part.data_type == 0x2B and part.data.length == 22:
                buf = bytearray(22)
                DataReader.from_buffer(part.data).read_bytes(buf)
                loop.call_soon_threadsafe(queue.put_nowait, bytes(buf))

    token = watcher.add_received(received)
    try:
        watcher.start()
        async with asyncio.timeout(45):
            while not codec.verify_beacon(await queue.get()):
                pass
    except TimeoutError:
        raise MeshError("No authenticated network beacon within 45 seconds.") from None
    finally:
        watcher.stop()
        watcher.remove_received(token)


class Proxy:
    """One request at a time over a connected GATT proxy."""

    def __init__(self, client, codec: Codec, state: State):
        self.client = client
        self.codec = codec
        self.state = state
        self.queue = asyncio.Queue()
        self.partial = bytearray()
        self.lock = asyncio.Lock()

    def receive(self, _, data):
        if not data:
            return
        sar, kind = divmod(data[0], 64)
        if sar in (0, 1):
            self.partial = bytearray([kind])
        elif self.partial[:1] != bytes([kind]):
            self.partial.clear()
            return
        self.partial.extend(data[1:])
        if len(self.partial) > 30:
            self.partial.clear()
        elif sar in (0, 3):
            if kind in (0, 2):
                self.queue.put_nowait(bytes(self.partial))
            self.partial.clear()

    async def send(self, kind, packet):
        # A small negotiated MTU can require multiple GATT writes per Mesh PDU.
        size = self.client.services.get_characteristic(DATA_IN).max_write_without_response_size - 1
        if size < 1:
            raise MeshError("Invalid proxy write size.")
        for pos in range(0, len(packet), size):
            sar = 0
            if len(packet) > size:
                sar = 1 if pos == 0 else (3 if pos + size >= len(packet) else 2)
            frame = bytes([sar * 64 + kind]) + packet[pos:pos + size]
            await self.client.write_gatt_char(DATA_IN, frame, response=False)

    async def exchange(self, packet, *, dst=None, opcode=b""):
        proxy = dst is None
        kind = 2 if proxy else 0
        while not self.queue.empty():
            self.queue.get_nowait()
        try:
            async with asyncio.timeout(10):
                await self.send(kind, packet)
                while True:
                    frame = await self.queue.get()
                    if not frame:
                        raise MeshError("Proxy disconnected.")
                    if frame[0] != kind:
                        continue
                    decoded = self.codec.decode(frame[1:], proxy)
                    if decoded is None:
                        continue
                    header, reply = decoded
                    if proxy:
                        if reply == b"\x03\x00\x00\x01":
                            return reply
                        continue
                    if header[4:] != dst or not reply.startswith(opcode):
                        continue
                    if self.state.fresh(int.from_bytes(dst), int.from_bytes(header[1:4])):
                        return reply[len(opcode):]
        except TimeoutError:
            stage = "proxy filter" if proxy else "bulb status"
            raise MeshError(f"No authenticated {stage} reply within 10 seconds.") from None

    async def request(self, address: int, message: bytes, status_opcode: int) -> bytes:
        async with self.lock:
            dst = address.to_bytes(2, "big")
            packet = self.codec.access(self.state.reserve(), dst, message)
            return await self.exchange(packet, dst=dst, opcode=status_opcode.to_bytes(2, "big"))


@asynccontextmanager
async def connect():
    # Find a matching network proxy and verify its temporary reply filter.
    config = p.load_network_config()
    state = State(p.DATABASE_PATH)
    codec = Codec(p.get_network_key(config), p.get_application_key(config), state.iv)
    LOG.info("Checking network beacon")
    await verify_network(codec)
    LOG.info("Finding a Mesh Proxy on the verified network")
    device = await BleakScanner.find_device_by_filter(
        lambda _, ad: ad.service_data.get(MESH_PROXY_UUID) == b"\0" + codec.net_id,
        timeout=25,
    )
    if device is None:
        raise MeshError("No proxy advertised the expected Network ID.")
    LOG.info("Connecting through proxy ending %s", device.address[-5:])
    async with BleakClient(device, services=[MESH_PROXY_UUID], timeout=35) as client:
        session = Proxy(client, codec, state)
        await client.start_notify(DATA_OUT, session.receive)
        await session.exchange(codec.filter_add(state.reserve()))
        LOG.info("Proxy confirmed controller filter")
        yield session
