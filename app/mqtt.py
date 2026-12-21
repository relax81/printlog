"""Kleiner MQTT-5-Client auf asyncio, gerade genug für den Barcode-Scanner (siehe app/scanner.py).

Kann: verbinden (Benutzer/Passwort), abonnieren (QoS 0/1), empfangen (QoS 0/1 mit PUBACK), senden (QoS 0) und
Keep-alive. MQTT 5, weil scanbridge Antwort-Topic und Korrelationsdaten mitschickt; die Antwort trägt beides zurück.
Kein TLS, kein QoS 2, keine Topic-Aliase (printlog meldet ``Topic Alias Maximum`` 0, der Broker nutzt dann keine).
Ohne zusätzliche Abhängigkeit, damit das Image klein bleibt.
"""

from __future__ import annotations

import asyncio
import struct
from typing import Any, Awaitable, Callable

CONNECT, CONNACK, PUBLISH, PUBACK, SUBSCRIBE, SUBACK, PINGREQ, PINGRESP, DISCONNECT = 1, 2, 3, 4, 8, 9, 12, 13, 14

# Eigenschaften (MQTT 5, Kapitel 2.2.2.2): Kennung → Datentyp
_PROP_TYPES = {
    **dict.fromkeys((0x01, 0x17, 0x19, 0x24, 0x25, 0x28, 0x29, 0x2A), "byte"),
    **dict.fromkeys((0x13, 0x21, 0x22, 0x23), "u16"),
    **dict.fromkeys((0x02, 0x11, 0x18, 0x27), "u32"),
    0x0B: "varint",
    **dict.fromkeys((0x03, 0x08, 0x12, 0x15, 0x1A, 0x1C, 0x1F), "str"),
    **dict.fromkeys((0x09, 0x16), "bin"),
    0x26: "pair",
}
RESPONSE_TOPIC, CORRELATION = 0x08, 0x09

CONNACK_REASONS = {
    0x84: "protocol", 0x85: "client id", 0x86: "login", 0x87: "not authorized", 0x88: "unavailable", 0x8A: "banned",
}


class MqttError(Exception):
    def __init__(self, code: str, detail: str = "") -> None:
        super().__init__(f"{code} {detail}".strip())
        self.code, self.detail = code, detail


# ---- Kodieren -----------------------------------------------------------------------

def varint(n: int) -> bytes:
    out = bytearray()
    while True:
        b, n = n % 128, n // 128
        out.append(b | (0x80 if n else 0))
        if not n:
            return bytes(out)


def _str(s: str | bytes) -> bytes:
    b = s.encode() if isinstance(s, str) else s
    return struct.pack("!H", len(b)) + b


def _props(props: dict[int, Any] | None) -> bytes:
    body = b""
    for k, v in (props or {}).items():
        kind = _PROP_TYPES[k]
        body += bytes([k]) + (bytes([v]) if kind == "byte" else struct.pack("!H", v) if kind == "u16"
                              else struct.pack("!I", v) if kind == "u32" else varint(v) if kind == "varint" else _str(v))
    return varint(len(body)) + body


def packet(kind: int, body: bytes, flags: int = 0) -> bytes:
    return bytes([(kind << 4) | flags]) + varint(len(body)) + body


def connect_packet(client_id: str, user: str = "", password: str = "", keepalive: int = 60) -> bytes:
    flags = 0x02 | (0x80 if user else 0) | (0x40 if user and password else 0)  # Clean Start
    body = _str("MQTT") + bytes([5, flags]) + struct.pack("!H", keepalive) + _props({})
    body += _str(client_id) + (_str(user) if user else b"") + (_str(password) if user and password else b"")
    return packet(CONNECT, body)


def subscribe_packet(pid: int, topics: list[tuple[str, int]]) -> bytes:
    body = struct.pack("!H", pid) + _props({}) + b"".join(_str(tp) + bytes([q]) for tp, q in topics)
    return packet(SUBSCRIBE, body, 0x02)


def publish_packet(topic: str, payload: bytes, props: dict[int, Any] | None = None, qos: int = 0, pid: int = 0) -> bytes:
    body = _str(topic) + (struct.pack("!H", pid) if qos else b"") + _props(props) + payload
    return packet(PUBLISH, body, qos << 1)


# ---- Dekodieren ---------------------------------------------------------------------

def read_props(buf: bytes, i: int) -> tuple[dict[int, Any], int]:
    """Eigenschaften ab ``i`` lesen; gibt (Eigenschaften, Position danach) zurück."""
    n, i = read_varint(buf, i)
    end, out = i + n, {}
    while i < end:
        k = buf[i]
        i += 1
        kind = _PROP_TYPES.get(k)
        if kind is None:
            raise MqttError("protocol", f"property {k:#x}")
        if kind == "byte":
            v, i = buf[i], i + 1
        elif kind == "u16":
            v, i = struct.unpack_from("!H", buf, i)[0], i + 2
        elif kind == "u32":
            v, i = struct.unpack_from("!I", buf, i)[0], i + 4
        elif kind == "varint":
            v, i = read_varint(buf, i)
        elif kind == "pair":
            ln = struct.unpack_from("!H", buf, i)[0]
            i += 2 + ln
            ln = struct.unpack_from("!H", buf, i)[0]
            i += 2 + ln
            continue
        else:
            ln = struct.unpack_from("!H", buf, i)[0]
            v, i = bytes(buf[i + 2:i + 2 + ln]), i + 2 + ln
            if kind == "str":
                v = v.decode("utf-8", "replace")
        out[k] = v
    return out, end


def read_varint(buf: bytes, i: int) -> tuple[int, int]:
    n, mul = 0, 1
    for _ in range(4):
        b = buf[i]
        i += 1
        n += (b & 0x7F) * mul
        if not b & 0x80:
            return n, i
        mul *= 128
    raise MqttError("protocol", "varint")


def parse_publish(flags: int, body: bytes) -> tuple[str, bytes, dict[int, Any], int, int]:
    """PUBLISH → (Topic, Nutzdaten, Eigenschaften, QoS, Paket-ID)."""
    qos = (flags >> 1) & 3
    ln = struct.unpack_from("!H", body, 0)[0]
    topic = body[2:2 + ln].decode("utf-8", "replace")
    i, pid = 2 + ln, 0
    if qos:
        pid = struct.unpack_from("!H", body, i)[0]
        i += 2
    props, i = read_props(body, i)
    return topic, bytes(body[i:]), props, qos, pid


async def read_packet(reader: asyncio.StreamReader) -> tuple[int, int, bytes]:
    head = await reader.readexactly(1)
    n, mul = 0, 1
    for _ in range(4):
        b = (await reader.readexactly(1))[0]
        n += (b & 0x7F) * mul
        if not b & 0x80:
            break
        mul *= 128
    body = await reader.readexactly(n) if n else b""
    return head[0] >> 4, head[0] & 0x0F, body


# ---- Client -------------------------------------------------------------------------

OnMessage = Callable[[str, bytes, dict[int, Any]], Awaitable[None]]


class Client:
    """Eine Verbindung. :meth:`run` läuft, bis die Verbindung abbricht (dann Ausnahme) oder abgebrochen wird."""

    def __init__(self, host: str, port: int, client_id: str, user: str = "", password: str = "",
                 keepalive: int = 60) -> None:
        self.host, self.port, self.client_id = host, port, client_id
        self.user, self.password, self.keepalive = user, password, keepalive
        self.writer: asyncio.StreamWriter | None = None
        self._pid = 0
        self._wlock = asyncio.Lock()

    def _next_pid(self) -> int:
        self._pid = self._pid % 65535 + 1
        return self._pid

    async def _send(self, data: bytes) -> None:
        if self.writer is None:
            raise MqttError("down")
        async with self._wlock:
            self.writer.write(data)
            await self.writer.drain()

    async def publish(self, topic: str, payload: bytes, props: dict[int, Any] | None = None) -> None:
        await self._send(publish_packet(topic, payload, props))

    async def run(self, topics: list[tuple[str, int]], on_message: OnMessage,
                  on_up: Callable[[], None] | None = None, timeout: float = 10) -> None:
        try:
            reader, writer = await asyncio.wait_for(asyncio.open_connection(self.host, self.port), timeout)
        except (OSError, asyncio.TimeoutError) as exc:
            raise MqttError("net", str(exc) or type(exc).__name__) from exc
        self.writer = writer
        ping: asyncio.Task[None] | None = None
        try:
            await self._send(connect_packet(self.client_id, self.user, self.password, self.keepalive))
            kind, _, body = await asyncio.wait_for(read_packet(reader), timeout)
            if kind != CONNACK or len(body) < 2:
                raise MqttError("protocol", "no CONNACK")
            if body[1]:
                raise MqttError(CONNACK_REASONS.get(body[1], "refused"), f"{body[1]:#x}")
            await self._send(subscribe_packet(self._next_pid(), topics))
            ping = asyncio.create_task(self._pinger())
            if on_up:
                on_up()
            while True:
                kind, flags, body = await asyncio.wait_for(read_packet(reader), self.keepalive * 2)
                if kind == PUBLISH:
                    topic, payload, props, qos, pid = parse_publish(flags, body)
                    if qos == 1:
                        await self._send(packet(PUBACK, struct.pack("!H", pid)))
                    await on_message(topic, payload, props)
                elif kind == SUBACK:
                    codes = body[2:]
                    try:
                        _, i = read_props(body, 2)
                        codes = body[i:]
                    except (MqttError, IndexError, struct.error):
                        pass
                    if codes and all(c >= 0x80 for c in codes):
                        raise MqttError("not authorized", "subscribe")
                elif kind == DISCONNECT:
                    raise MqttError("closed", f"{body[0]:#x}" if body else "")
        except (asyncio.IncompleteReadError, ConnectionError, asyncio.TimeoutError) as exc:
            raise MqttError("net", str(exc) or type(exc).__name__) from exc
        finally:
            if ping:
                ping.cancel()
            self.writer = None
            try:
                writer.close()
            except Exception:  # noqa: BLE001
                pass

    async def _pinger(self) -> None:
        while True:
            await asyncio.sleep(max(self.keepalive * 0.7, 1))
            try:
                await self._send(packet(PINGREQ, b""))
            except Exception:  # noqa: BLE001
                return
