"""Barcode-Scanner per MQTT: Codes erkennen, Gegenstand → Ziel, Probelauf/Scharf, Rückgängig, Fehler, MQTT-Ende-zu-Ende.

Aufruf: python -m pytest tests
"""

import asyncio
import json
import struct
import sys
import tempfile
import time
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from aiohttp import web  # noqa: E402
from aiohttp.test_utils import TestClient, TestServer  # noqa: E402

from app import extras as zk  # noqa: E402
from app import filametrics as fm  # noqa: E402
from app import mqtt  # noqa: E402
from app import scanner as scn  # noqa: E402
from app import storage as lg  # noqa: E402
from app.db import Store, code_label  # noqa: E402
from app.web import setup_routes  # noqa: E402

ROLL = "11111111-1111-4111-8111-111111111111"
SPOOL = "22222222-2222-4222-8222-222222222222"
EMPTY = "55555555-5555-4555-8555-555555555555"
SHELF = "33333333-3333-4333-8333-333333333333"
H2S = "44444444-4444-4444-8444-444444444444"
QR = {  # QR-UUID → (Typ, ID)
    "aaaaaaaa-0000-4000-8000-000000000001": ("filaments", ROLL),
    "aaaaaaaa-0000-4000-8000-000000000002": ("spools", SPOOL),
    "aaaaaaaa-0000-4000-8000-000000000003": ("locations", SHELF),
    "aaaaaaaa-0000-4000-8000-000000000004": ("locations", H2S),
    "aaaaaaaa-0000-4000-8000-000000000005": ("spools", EMPTY),
}


def qr(n: int) -> str:
    return f"https://app.myfilametrics.com/qrcodes/aaaaaaaa-0000-4000-8000-00000000000{n}"


class FakeFm:
    """Filametrics-API im Speicher."""

    def __init__(self) -> None:
        self.loc = {ROLL: SHELF}
        self.names = {SHELF: "Regal", H2S: "H2S"}
        self.calls: list[tuple[str, str, Any]] = []
        self.fail: Exception | None = None
        self.on_empty: Any = None

    async def get(self, path: str, params: Any = None) -> Any:
        self.calls.append(("GET", path, None))
        parts = path.strip("/").split("/")
        if parts[1] == "qr-codes":
            if parts[2] not in QR:
                raise fm.ApiError(404, "Not found")
            kind, did = QR[parts[2]]
            return {"data_type": kind, "data_id": did}
        if parts[1] == "locations":
            return {"id": parts[2], "name": self.names[parts[2]], "printer": {"model": "H2S"} if parts[2] == H2S else None}
        if parts[1] == "spools":
            if parts[2] == EMPTY:
                return {"id": parts[2], "name": "Leer", "filament": self.on_empty}
            return {"id": parts[2], "name": "Spule 1", "filament": {"id": ROLL}}
        if parts[1] == "filaments":
            lid = self.loc.get(parts[2])
            return {"id": parts[2], "location_id": lid, "location": {"id": lid, "name": self.names.get(lid, "")} if lid else None,
                    "material": {"name": "PLA Basic", "brand": {"name": "BrandA"}, "color_name": "Red"}, "weight": 800}
        raise fm.ApiError(404, "Not found")

    async def request(self, method: str, path: str, params: Any = None, json_body: Any = None) -> Any:
        self.calls.append((method, path, json_body))
        if self.fail:
            raise self.fail
        if path.endswith("/swap-filament"):
            self.on_empty = {"id": json_body["new_filament_id"]}
            return {}
        self.loc[path.strip("/").split("/")[2]] = (json_body or {}).get("location_id")
        return {}


def _setup(mode: str = "dry") -> tuple[Store, Path, scn.Scanner, FakeFm]:
    tmp = Path(tempfile.mkdtemp())
    (tmp / "img").mkdir()
    store = Store(tmp / "t.db")
    store.set_setting("language", "de")
    store.set_setting("sc_mode", mode)
    fm.save_rolls(store, [{"id": ROLL, "brand": "BrandA", "name": "PLA Basic", "loc": "Regal", "g": 800}])
    sc = scn.Scanner(store, tmp)
    sc.fm_client = FakeFm()
    return store, tmp, sc, sc.fm_client


def run(coro: Any) -> Any:
    return asyncio.run(coro)


def _pl(store: Store) -> tuple[int, int, int, str, str]:
    a = lg.location_by_name(store, "Kiste A")
    b = lg.location_by_name(store, "Kiste B")
    ring = zk.save_accessory(store, None, name="Ring", stock=5, location_id=a)
    return a, b, ring, lg.location(store, b)["code"], zk.accessory(store, ring)["code"]


# ---- Codes ---------------------------------------------------------------------------

def test_codes_erkennen() -> None:
    assert scn.parse(qr(1)) == ("fmqr", "aaaaaaaa-0000-4000-8000-000000000001")
    u = "005726c2-893d-4a52-a2a1-2d72e2f7df11"
    assert scn.parse(f"https://api.myfilametrics.com/api/qr-codes/by-resource/spools/{u}") == ("fmres", f"spools:{u}")
    assert scn.parse(f"https://api.myfilametrics.com/api/qr-codes/by-resource/locations/{u.upper()}") == ("fmres", f"locations:{u}")
    assert scn.parse("L-7K3Q") == ("L", "7K3Q")
    assert scn.parse("http://printlog.local:8095/go?q=L-7K3Q&s=1") == ("L", "7K3Q")
    assert scn.parse("a-2hxp") == ("A", "2HXP")
    assert scn.parse("PL-7K3Q") == ("PL", "PL-7K3Q")
    assert scn.parse("4006381333931") is None and scn.parse("") is None


# ---- printlog: Zubehör / Druck → Lagerort -----------------------------------------------

def test_probelauf_verschiebt_nichts() -> None:
    store, _, sc, _ = _setup("dry")
    a, b, ring, lcode, acode = _pl(store)
    v = run(sc.handle("dev1", f"A-{acode}"))
    assert v["result"] == "wait"
    v = run(sc.handle("dev1", f"http://x/go?q=L-{lcode}&s=1"))
    assert v == {**v, "result": "ok", "reason": "dry", "dry": True}
    assert zk.accessory(store, ring)["location_id"] == a
    e = scn.entries(store)[0]
    assert e["item"]["label"].startswith("Ring") and e["prev"]["label"] == "Kiste A"


def test_scharf_verschiebt_und_rueckgaengig() -> None:
    store, _, sc, _ = _setup("live")
    a, b, ring, lcode, acode = _pl(store)
    job = store.insert(printer="p1s", task_name="Halter", state="done", status="fertig", start_ts=1, end_ts=2, created_at=1)
    jcode = store._conn.execute("SELECT code FROM jobs WHERE id = ?", (job,)).fetchone()[0]
    run(sc.handle("dev1", f"A-{acode}"))
    v = run(sc.handle("dev1", f"L-{lcode}"))
    assert v["result"] == "ok" and v["reason"] == "moved" and not v["dry"]
    assert zk.accessory(store, ring)["location_id"] == b
    # Druck per PL-Nummer
    if jcode:
        run(sc.handle("dev1", code_label(jcode)))
        assert run(sc.handle("dev1", f"L-{lcode}"))["reason"] == "moved"
        assert store._conn.execute("SELECT location_id FROM jobs WHERE id = ?", (job,)).fetchone()[0] == b
    # Rückgängig: Ring wieder in Kiste A, nur einmal
    lid = next(x["id"] for x in scn.entries(store) if x["item"] and x["item"]["type"] == "acc" and x["result"] == "ok")
    assert run(sc.undo(lid)) == ""
    assert zk.accessory(store, ring)["location_id"] == a
    assert run(sc.undo(lid)) == "not_found"
    # zweimal dasselbe Ziel: liegt schon dort
    run(sc.handle("dev1", f"A-{acode}"))
    run(sc.handle("dev1", f"L-{lcode}"))
    run(sc.handle("dev1", f"A-{acode}"))
    assert run(sc.handle("dev1", f"L-{lcode}"))["reason"] == "same"


def test_fehler_werden_abgelehnt() -> None:
    store, _, sc, fake = _setup("live")
    a, b, ring, lcode, acode = _pl(store)
    assert run(sc.handle("d", "4006381333931"))["reason"] == "unknown"
    assert run(sc.handle("d", "L-ZZZZ"))["reason"] == "not_found"
    assert run(sc.handle("d", f"L-{lcode}"))["reason"] == "no_item"
    # Zeit abgelaufen
    t0 = time.time()
    run(sc.handle("d", f"A-{acode}", now=t0))
    assert run(sc.handle("d", f"L-{lcode}", now=t0 + 61))["reason"] == "timeout"
    assert zk.accessory(store, ring)["location_id"] == a
    # Systeme nicht mischen
    run(sc.handle("d", qr(1)))
    assert run(sc.handle("d", f"L-{lcode}"))["reason"] == "fm_target"
    run(sc.handle("d", f"A-{acode}"))
    assert run(sc.handle("d", qr(3)))["reason"] == "pl_target"
    # Geräte getrennt: Gegenstand an Gerät 1, Ziel an Gerät 2
    run(sc.handle("d1", f"A-{acode}"))
    assert run(sc.handle("d2", f"L-{lcode}"))["reason"] == "no_item"
    assert all(x["result"] in ("error", "wait") for x in scn.entries(store))
    assert not [c for c in fake.calls if c[0] == "PATCH"]


# ---- Filametrics: Rolle/Spule → Lagerort/Drucker ------------------------------------------

def test_filametrics_rolle_in_drucker() -> None:
    store, _, sc, fake = _setup("live")
    assert run(sc.handle("d", qr(1)))["result"] == "wait"
    v = run(sc.handle("d", qr(4)))
    assert v["reason"] == "moved" and fake.loc[ROLL] == H2S
    assert ("PATCH", f"/api/filaments/{ROLL}", {"location_id": H2S}) in fake.calls
    e = scn.entries(store)[0]
    assert e["prev"] == {"id": SHELF, "label": "Regal"} and "H2S" in e["target"]["label"]
    assert fm.rolls(store)[0]["loc"] == "H2S"  # gespeicherter Stand gleich mitgezogen
    # QR-Auflösung wird gemerkt
    n = len([c for c in fake.calls if "qr-codes" in c[1]])
    run(sc.handle("d", qr(1)))
    assert len([c for c in fake.calls if "qr-codes" in c[1]]) == n
    # Spule → Rolle darauf, zurück ins Regal
    sc.pending.clear()
    run(sc.handle("d", qr(2)))
    assert sc.pending["d"]["item"]["id"] == ROLL
    assert run(sc.handle("d", qr(3)))["reason"] == "moved" and fake.loc[ROLL] == SHELF
    # Rückgängig der ersten Buchung → wieder ins Regal (alter Ort)
    first = [x for x in scn.entries(store) if x["reason"] == "moved"][-1]
    fake.loc[ROLL] = H2S
    assert run(sc.undo(first["id"])) == "" and fake.loc[ROLL] == SHELF


def test_filametrics_probelauf_und_ablehnung() -> None:
    store, _, sc, fake = _setup("dry")
    run(sc.handle("d", qr(1)))
    assert run(sc.handle("d", qr(4)))["reason"] == "dry"
    assert fake.loc[ROLL] == SHELF and not [c for c in fake.calls if c[0] == "PATCH"]
    store.set_setting("sc_mode", "live")
    fake.fail = fm.ApiError(409, "Printer is full")
    run(sc.handle("d", qr(1)))
    v = run(sc.handle("d", qr(4)))
    assert v["result"] == "error" and v["reason"] == "fm_api"
    assert "full" in scn.entries(store)[0]["detail"] and fake.loc[ROLL] == SHELF
    # Filametrics weg: ablehnen, nicht nachbuchen
    fake.fail = None
    sc.fm_client = None  # kein Schlüssel
    assert run(sc.handle("d", qr(1)))["reason"] == "fm_nokey"


def test_verdict_allgemein_plus_led() -> None:
    v = scn.verdict({"result": "error", "reason": "timeout", "dry": False}, 7)
    assert v["seq"] == 7 and v["result"] == "error" and v["reason"] == "timeout" and v["color"] == "#ff0000"
    assert scn.verdict({"result": "wait", "reason": "wait"})["sustain"] == 60000
    assert scn.verdict({"result": "error", "reason": "timeout"})["beep"] == "error"
    assert "beep" not in scn.verdict({"result": "ok", "reason": "moved"})
    assert "beep" not in scn.verdict({"result": "wait", "reason": "wait"})


# ---- MQTT Ende zu Ende mit kleinem Test-Broker ---------------------------------------------

class Broker:
    """Nimmt genau einen Client an, merkt sich Abos und leitet PUBLISH vom Test an ihn weiter."""

    def __init__(self) -> None:
        self.subs: list[str] = []
        self.got: asyncio.Queue = asyncio.Queue()
        self.writer: asyncio.StreamWriter | None = None
        self.subscribed = asyncio.Event()
        self.login: tuple[str, str] = ("", "")

    async def serve(self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        self.writer = writer
        try:
            while True:
                kind, flags, body = await mqtt.read_packet(reader)
                if kind == mqtt.CONNECT:
                    i = 6 + 1 + 1 + 2
                    _, i = mqtt.read_props(body, i)
                    vals = []
                    while i < len(body):
                        n = struct.unpack_from("!H", body, i)[0]
                        vals.append(body[i + 2:i + 2 + n].decode())
                        i += 2 + n
                    self.login = (vals[1] if len(vals) > 1 else "", vals[2] if len(vals) > 2 else "")
                    writer.write(mqtt.packet(mqtt.CONNACK, b"\x00\x00\x00"))
                elif kind == mqtt.SUBSCRIBE:
                    pid = body[:2]
                    _, i = mqtt.read_props(body, 2)
                    while i < len(body):
                        n = struct.unpack_from("!H", body, i)[0]
                        self.subs.append(body[i + 2:i + 2 + n].decode())
                        i += 3 + n
                    writer.write(mqtt.packet(mqtt.SUBACK, pid + b"\x00" + b"\x01" * len(self.subs)))
                    self.subscribed.set()
                elif kind == mqtt.PUBLISH:
                    await self.got.put(mqtt.parse_publish(flags, body))
                elif kind == mqtt.PINGREQ:
                    writer.write(mqtt.packet(mqtt.PINGRESP, b""))
                await writer.drain()
        except (asyncio.IncompleteReadError, ConnectionError):
            return

    async def send(self, topic: str, payload: dict, props: dict | None = None, qos: int = 1, pid: int = 1) -> None:
        assert self.writer
        self.writer.write(mqtt.publish_packet(topic, json.dumps(payload).encode(), props, qos=qos, pid=pid))
        await self.writer.drain()


def test_mqtt_ende_zu_ende() -> None:
    async def go() -> None:
        store, tmp, sc, _ = _setup("live")
        a, b, ring, lcode, acode = _pl(store)
        broker = Broker()
        server = await asyncio.start_server(broker.serve, "127.0.0.1", 0)
        port = server.sockets[0].getsockname()[1]
        store.set_setting("sc_host", "127.0.0.1")
        store.set_setting("sc_port", str(port))
        store.set_setting("sc_user", "printlog")
        scn.set_password(tmp, "geheim")
        task = asyncio.create_task(sc.loop())
        await asyncio.wait_for(broker.subscribed.wait(), 10)
        assert set(broker.subs) == {"scanbridge/+/scan", "scanbridge/+/health"}
        assert broker.login == ("printlog", "geheim") and sc.state["up"]
        corr = struct.pack("!I", 41)
        await broker.send("scanbridge/esp1/scan", {"seq": 41, "id": "esp1", "code": f"A-{acode}"},
                          {mqtt.RESPONSE_TOPIC: "scanbridge/esp1/verdict", mqtt.CORRELATION: corr})
        topic, payload, props, _, _ = await asyncio.wait_for(broker.got.get(), 5)
        v = json.loads(payload)
        assert topic == "scanbridge/esp1/verdict" and props[mqtt.CORRELATION] == corr
        assert v["result"] == "wait" and v["seq"] == 41
        # doppelt zugestellt (QoS 1): wird ignoriert; ohne Antwort-Topic (mosquitto_pub) → <präfix>/<id>/verdict
        await broker.send("scanbridge/esp1/scan", {"seq": 41, "id": "esp1", "code": f"A-{acode}"}, pid=2)
        await broker.send("scanbridge/esp1/scan", {"seq": 42, "id": "esp1", "code": f"L-{lcode}"}, qos=0)
        topic, payload, _, _, _ = await asyncio.wait_for(broker.got.get(), 5)
        v = json.loads(payload)
        assert topic == "scanbridge/esp1/verdict" and v["result"] == "ok" and v["reason"] == "moved"
        assert zk.accessory(store, ring)["location_id"] == b
        assert len([x for x in scn.entries(store) if x["result"] == "wait"]) == 1
        # Akku aus health
        await broker.send("scanbridge/esp1/health", {"battery_pct": 61, "bridge_mv": 3964}, qos=0)
        for _ in range(50):
            if "esp1" in sc.health:
                break
            await asyncio.sleep(0.02)
        assert sc.health["esp1"]["battery_pct"] == 61
        assert "61 %" in scn.devices_html(sc)
        # Modus aus → trennt
        store.set_setting("sc_mode", "off")
        sc.reload()
        for _ in range(50):
            if not sc.state["up"]:
                break
            await asyncio.sleep(0.02)
        assert not sc.state["up"]
        task.cancel()
        await asyncio.gather(task, return_exceptions=True)
        server.close()

    run(go())


def test_mqtt_kodierung_rundlauf() -> None:
    raw = mqtt.publish_packet("a/b", b"xy", {mqtt.RESPONSE_TOPIC: "r/t", mqtt.CORRELATION: b"\x00\x01", 0x02: 3600,
                                             0x01: 1}, qos=1, pid=9)
    flags = raw[0] & 0x0F
    _, i = mqtt.read_varint(raw, 1)
    topic, payload, props, qos, pid = mqtt.parse_publish(flags, raw[i:])
    assert (topic, payload, qos, pid) == ("a/b", b"xy", 1, 9)
    assert props[mqtt.RESPONSE_TOPIC] == "r/t" and props[mqtt.CORRELATION] == b"\x00\x01" and props[0x02] == 3600
    assert mqtt.read_varint(mqtt.varint(321), 0) == (321, 2)


# ---- Oberfläche ------------------------------------------------------------------------

def test_einstellungen_und_protokollseite() -> None:
    async def go() -> None:
        store, tmp, _, _ = _setup("dry")
        a, b, ring, lcode, acode = _pl(store)
        app = web.Application()
        setup_routes(app, store, tmp / "img", None)
        async with TestClient(TestServer(app)) as client:
            html = await (await client.get("/settings")).text()
            assert 'data-pane="scanner"' in html and 'name="sc_host"' in html and "Probelauf" in html
            r = await client.post("/settings", data={"tab": "scanner", "sc_form": "1", "sc_mode": "live", "sc_host": "broker.lan",
                                                     "sc_port": "1884", "sc_user": "pl", "sc_pw": "pw1", "sc_prefix": "scan"},
                                  allow_redirects=False)
            assert r.status == 303
            cfg = scn.config(store)
            assert cfg == {"mode": "live", "host": "broker.lan", "port": 1884, "user": "pl", "prefix": "scan", "refill": True}
            assert scn.get_password(tmp) == "pw1" and "pw1" not in json.dumps(store.settings())
            # Testscan über die Protokollseite
            await client.post("/scanner/test", data={"code": f"A-{acode}"})
            await client.post("/scanner/test", data={"code": f"L-{lcode}"})
            assert zk.accessory(store, ring)["location_id"] == b
            html = await (await client.get("/scanner")).text()
            assert "Scanner-Protokoll" in html and "Ring" in html and "Rückgängig" in html
            lid = scn.entries(store)[0]["id"]
            r = await client.post(f"/scanner/undo/{lid}", allow_redirects=False)
            assert r.headers["Location"].endswith("msg=undone")
            assert zk.accessory(store, ring)["location_id"] == a

    run(go())


def test_speichern_rechnet_nur_bei_kostenaenderung() -> None:
    async def go() -> None:
        store, tmp, _, _ = _setup("dry")
        store.insert(printer="p1s", task_name="Teil", state="done", status="fertig", start_ts=1, end_ts=3601, created_at=1)
        app = web.Application()
        setup_routes(app, store, tmp / "img", None)
        async with TestClient(TestServer(app)) as client:
            await client.post("/settings", data={"tab": "ansicht"})  # legt beim ersten Mal die Druckerliste an
            r = await client.post("/settings", data={"tab": "scanner", "sc_form": "1", "sc_mode": "dry", "sc_host": "b.lan"},
                                  allow_redirects=False)
            assert "saved=ok" in r.headers["Location"]
            html = await (await client.get("/" + r.headers["Location"].lstrip("/"))).text()
            assert "Gespeichert." in html and "neu berechnet." not in html
            r = await client.post("/settings", data={"tab": "margen", "margin1_name": "Gewinn", "margin1_pct": "20"},
                                  allow_redirects=False)
            assert "saved=1" in r.headers["Location"]
            j = await (await client.get("/api/scanner/status")).json()
            assert "Verbindet" in j["state"] and "devices" in j

    run(go())


def test_drucker_voll_lehnt_ab() -> None:
    store, _, sc, fake = _setup("live")
    fake.fail = fm.ApiError(400, "Printer has no available slots for filaments")
    run(sc.handle("d", qr(1)))
    v = run(sc.handle("d", qr(4)))
    assert v["result"] == "error" and v["reason"] == "printer_full"
    assert scn.verdict(v)["color"] == "#ff0000"
    assert fake.loc[ROLL] == SHELF and "Drucker voll" in scn.reason_text("printer_full")


# ---- Leere Spule + Nachfüll-Filament ---------------------------------------------------

def test_leere_spule_bekommt_refill() -> None:
    for first, second in ((5, 1), (1, 5)):  # beide Reihenfolgen
        store, _, sc, fake = _setup("live")
        a = run(sc.handle("d", qr(first)))
        if first == 5:
            assert a["reason"] == "wait_refill" and scn.verdict(a)["beep"] == "info"
        b = run(sc.handle("d", qr(second)))
        assert b["result"] == "ok" and b["reason"] == "loaded", b
        assert ("PATCH", f"/api/spools/{EMPTY}/swap-filament", {"new_filament_id": ROLL}) in fake.calls
        # Die Spule ist jetzt belegt: sie zählt wieder als Rolle, nichts wird überschrieben
        assert run(sc.handle("d", qr(5)))["reason"] == "wait"


def test_leere_spule_probelauf_aus_und_ort() -> None:
    store, _, sc, fake = _setup("dry")
    run(sc.handle("d", qr(5)))
    assert run(sc.handle("d", qr(1)))["reason"] == "dry_load"
    assert not [c for c in fake.calls if c[0] == "PATCH"]
    # leere Spule dann Lagerort: abgelehnt
    run(sc.handle("d", qr(5)))
    assert run(sc.handle("d", qr(3)))["reason"] == "empty_spool"
    # Schalter aus: wie bisher abgelehnt
    store.set_setting("sc_refill", "0")
    assert run(sc.handle("d", qr(5)))["reason"] == "empty_spool"
