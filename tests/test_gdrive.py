"""Backup nach Google Drive: Verschlüsselung, Anmeldung per Code, Hochladen, Aufräumen, Glocke (gegen einen Google-Ersatz).

Aufruf: python -m pytest tests
"""

import asyncio
import re
import sys
import tempfile
import zipfile
from pathlib import Path

import aiohttp
import pytest
from aiohttp import web

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from app import archive, gdrive  # noqa: E402
from app.db import Store  # noqa: E402
from app.i18n import t  # noqa: E402


def _setup():
    data = Path(tempfile.mkdtemp())
    images = data / "images"
    images.mkdir()
    store = Store(data / "printlog.db")
    store.save_customer(None, "Testkunde", None, None)
    (images / "job_1.jpg").write_bytes(b"\xff\xd8jpeg")
    return data, images, store


# ---- Verschlüsselung ----------------------------------------------------------------

def test_encrypt_roundtrip(tmp_path: Path) -> None:
    src = tmp_path / "a.zip"
    payload = bytes(range(256)) * 10000 + b"ende"  # > 2 Stücke
    src.write_bytes(payload)
    enc, out = tmp_path / "a.zip.enc", tmp_path / "b.zip"
    gdrive.encrypt_file(src, enc, "geheim123")
    assert gdrive.is_encrypted(enc) and not gdrive.is_encrypted(src)
    assert payload[:50] not in enc.read_bytes()
    gdrive.decrypt_file(enc, out, "geheim123")
    assert out.read_bytes() == payload


def test_encrypt_empty_and_exact_chunk(tmp_path: Path) -> None:
    for size in (0, gdrive.ENC_CHUNK, gdrive.ENC_CHUNK * 2):
        src, enc, out = tmp_path / "s", tmp_path / "s.enc", tmp_path / "o"
        src.write_bytes(b"x" * size)
        gdrive.encrypt_file(src, enc, "geheim123")
        gdrive.decrypt_file(enc, out, "geheim123")
        assert out.read_bytes() == b"x" * size


def test_wrong_password_and_truncation(tmp_path: Path) -> None:
    src, enc, out = tmp_path / "a", tmp_path / "a.enc", tmp_path / "o"
    src.write_bytes(b"y" * (gdrive.ENC_CHUNK * 2 + 5))
    gdrive.encrypt_file(src, enc, "geheim123")
    with pytest.raises(gdrive.GDriveError) as ei:
        gdrive.decrypt_file(enc, out, "falsch")
    assert ei.value.key == "badpw" and not out.exists()
    raw = enc.read_bytes()
    cut = tmp_path / "cut.enc"
    cut.write_bytes(raw[: len(raw) - (gdrive.ENC_CHUNK + 16)])  # letztes Stück fehlt
    with pytest.raises(gdrive.GDriveError):
        gdrive.decrypt_file(cut, out, "geheim123")
    with pytest.raises(gdrive.GDriveError) as ei:
        gdrive.decrypt_file(src, out, "geheim123")
    assert ei.value.key == "notenc"


# ---- Google-Ersatz ---------------------------------------------------------------------

class FakeGoogle:
    def __init__(self) -> None:
        self.polls = 0
        self.files: dict[str, dict] = {}
        self.content: dict[str, bytes] = {}
        self.sessions: dict[str, dict] = {}
        self.n = 0
        self.fail_chunk_once = False
        self.token_error: str | None = None
        self.deleted: list[str] = []

    def _id(self) -> str:
        self.n += 1
        return f"id{self.n}"

    async def device(self, request: web.Request) -> web.Response:
        d = await request.post()
        assert d["client_id"] == "cid" and d["scope"].endswith("drive.file")
        return web.json_response({"device_code": "dev", "user_code": "ABCD-EFGH", "verification_url": "https://www.google.com/device",
                                  "expires_in": 900, "interval": 5})

    async def token(self, request: web.Request) -> web.Response:
        d = await request.post()
        assert d["client_secret"] == "sec"
        if d["grant_type"] == "refresh_token":
            if self.token_error:
                return web.json_response({"error": self.token_error}, status=400)
            return web.json_response({"access_token": "AT", "expires_in": 3600})
        self.polls += 1
        if self.polls < 3:
            return web.json_response({"error": "authorization_pending"}, status=428)
        return web.json_response({"access_token": "AT", "refresh_token": "RT"})

    async def revoke(self, request: web.Request) -> web.Response:
        return web.json_response({})

    def _auth(self, request: web.Request) -> None:
        assert request.headers["Authorization"] == "Bearer AT"

    async def list_files(self, request: web.Request) -> web.Response:
        self._auth(request)
        q = request.query["q"]
        if "mimeType" in q:
            res = [{"id": i} for i, f in self.files.items() if f["mimeType"].endswith("folder") and not f.get("trashed")]
            return web.json_response({"files": res})
        m = re.search(r"'(\w+)' in parents", q)
        res = [{"id": i, "name": f["name"], "createdTime": f["created"]} for i, f in self.files.items() if m and m.group(1) in f.get("parents", [])]
        res.sort(key=lambda f: f["createdTime"], reverse=True)
        return web.json_response({"files": res})

    async def create_folder(self, request: web.Request) -> web.Response:
        self._auth(request)
        body = await request.json()
        i = self._id()
        self.files[i] = {"name": body["name"], "mimeType": body["mimeType"], "created": f"{self.n:05d}"}
        return web.json_response({"id": i})

    async def get_file(self, request: web.Request) -> web.Response:
        f = self.files.get(request.match_info["fid"])
        if not f:
            return web.json_response({"error": {"message": "nf"}}, status=404)
        return web.json_response({"id": request.match_info["fid"], "trashed": bool(f.get("trashed"))})

    async def delete_file(self, request: web.Request) -> web.Response:
        self._auth(request)
        fid = request.match_info["fid"]
        self.deleted.append(self.files.pop(fid)["name"])
        return web.Response(status=204)

    async def init_upload(self, request: web.Request) -> web.Response:
        self._auth(request)
        meta = await request.json()
        sid = self._id()
        self.sessions[sid] = {"meta": meta, "data": b"", "size": int(request.headers["X-Upload-Content-Length"])}
        return web.Response(headers={"Location": f"{request.scheme}://{request.host}/session/{sid}"})

    async def put_chunk(self, request: web.Request) -> web.Response:
        s = self.sessions[request.match_info["sid"]]
        rng = request.headers["Content-Range"]
        body = await request.read()
        if rng.startswith("bytes */"):  # Statusabfrage
            if s["data"]:
                return web.Response(status=308, headers={"Range": f"bytes=0-{len(s['data']) - 1}"})
            return web.Response(status=308)
        if self.fail_chunk_once and s["data"]:
            self.fail_chunk_once = False
            return web.Response(status=503)
        m = re.fullmatch(r"bytes (\d+)-(\d+)/(\d+)", rng)
        assert int(m.group(1)) == len(s["data"]), rng
        s["data"] += body
        if len(s["data"]) >= s["size"]:
            i = self._id()
            self.files[i] = {"name": s["meta"]["name"], "mimeType": "application/zip", "parents": s["meta"]["parents"],
                             "created": f"{self.n:05d}"}
            self.content[i] = s["data"]
            return web.json_response({"id": i})
        return web.Response(status=308, headers={"Range": f"bytes=0-{len(s['data']) - 1}"})


async def _with_google(monkeypatch, fn):
    g = FakeGoogle()
    app = web.Application(client_max_size=1 << 30)
    app.add_routes([
        web.post("/device/code", g.device), web.post("/token", g.token), web.post("/revoke", g.revoke),
        web.get("/files", g.list_files), web.post("/files", g.create_folder),
        web.get("/files/{fid}", g.get_file), web.delete("/files/{fid}", g.delete_file),
        web.post("/upload", g.init_upload), web.put("/session/{sid}", g.put_chunk),
    ])
    runner = web.AppRunner(app)
    await runner.setup()
    site = web.TCPSite(runner, "127.0.0.1", 0)
    await site.start()
    base = f"http://127.0.0.1:{site._server.sockets[0].getsockname()[1]}"
    for name, path in (("DEVICE_URL", "/device/code"), ("TOKEN_URL", "/token"), ("REVOKE_URL", "/revoke"),
                       ("FILES_URL", "/files"), ("UPLOAD_URL", "/upload")):
        monkeypatch.setattr(gdrive, name, base + path)
    monkeypatch.setattr(gdrive, "CHUNK", 256 * 1024)
    try:
        return await fn(g)
    finally:
        await runner.cleanup()


def _configured(store: Store, data: Path) -> None:
    store.set_setting("gd_client_id", "cid")
    gdrive.save_creds(data, client_secret="sec")


def test_login_flow(monkeypatch) -> None:
    data, images, store = _setup()
    _configured(store, data)

    async def run(g: FakeGoogle) -> None:
        async with aiohttp.ClientSession() as s:
            p = await gdrive.start_login(s, store, data)
            assert p["user_code"] == "ABCD-EFGH" and gdrive.pending()
            assert await gdrive.poll_login(s, store, data) == "pending"
            assert await gdrive.poll_login(s, store, data) == "pending"
            assert not gdrive.connected(data)
            assert await gdrive.poll_login(s, store, data) == "ok"
            assert gdrive.connected(data) and gdrive.pending() is None
            assert await gdrive.poll_login(s, store, data) == "none"
            await gdrive.disconnect(s, store, data)
            assert not gdrive.connected(data)

    asyncio.run(_with_google(monkeypatch, run))


def test_login_needs_client(monkeypatch) -> None:
    data, images, store = _setup()

    async def run(g: FakeGoogle) -> None:
        async with aiohttp.ClientSession() as s:
            with pytest.raises(gdrive.GDriveError) as ei:
                await gdrive.start_login(s, store, data)
            assert ei.value.key == "noclient"

    asyncio.run(_with_google(monkeypatch, run))


def test_backup_upload_prune_and_bell(monkeypatch) -> None:
    data, images, store = _setup()
    _configured(store, data)
    gdrive.save_creds(data, refresh_token="RT")
    # eine größere Datei, damit mehrere Stücke hochgeladen werden
    (images / "job_2.jpg").write_bytes(b"\xff\xd8" + bytes(range(256)) * 4000)
    store.set_setting("gd_keep", "2")

    async def run(g: FakeGoogle) -> None:
        async with aiohttp.ClientSession() as s:
            g.fail_chunk_once = True  # ein Netzfehler mitten im Upload wird überbrückt
            for _ in range(3):
                assert await gdrive.backup(store, images, s)
                await asyncio.sleep(0)
            folders = [i for i, f in g.files.items() if f["mimeType"].endswith("folder")]
            assert len(folders) == 1 and store.settings()["gd_folder"] == folders[0]
            zips = [f["name"] for f in g.files.values() if not f["mimeType"].endswith("folder")]
            assert len(zips) == 2 and all(gdrive.NAME_RE.fullmatch(n) for n in zips)  # die älteste ist weg
            assert len(g.deleted) == 1
            last = gdrive.last(store)
            assert last and last[1] and gdrive.count(store) == 0
            newest = max((i for i, f in g.files.items() if f["mimeType"] == "application/zip"), key=lambda i: g.files[i]["created"])
            zp = data / "got.zip"
            zp.write_bytes(g.content[newest])
            with zipfile.ZipFile(zp) as z:
                assert "images/job_2.jpg" in z.namelist()
            assert not list(archive.stage_dir(data).glob("gd-*"))  # Zwischendateien sind weg

    asyncio.run(_with_google(monkeypatch, run))


def test_backup_encrypted(monkeypatch) -> None:
    data, images, store = _setup()
    _configured(store, data)
    gdrive.save_creds(data, refresh_token="RT", enc_pw="geheim123")
    store.set_setting("gd_enc", "1")
    assert gdrive.encrypting(store, data)

    async def run(g: FakeGoogle) -> None:
        async with aiohttp.ClientSession() as s:
            assert await gdrive.backup(store, images, s)
            (fid, f), = [(i, f) for i, f in g.files.items() if not f["mimeType"].endswith("folder")]
            assert f["name"].endswith(".zip.enc") and g.content[fid].startswith(gdrive.MAGIC)
            enc, out = data / "x.enc", data / "x.zip"
            enc.write_bytes(g.content[fid])
            gdrive.decrypt_file(enc, out, "geheim123")
            with zipfile.ZipFile(out) as z:
                assert "images/job_1.jpg" in z.namelist()

    asyncio.run(_with_google(monkeypatch, run))


def test_failure_goes_to_bell(monkeypatch) -> None:
    data, images, store = _setup()
    _configured(store, data)
    gdrive.save_creds(data, refresh_token="RT")

    async def run(g: FakeGoogle) -> None:
        g.token_error = "invalid_grant"
        async with aiohttp.ClientSession() as s:
            assert not await gdrive.backup(store, images, s)
        r = gdrive.last(store)
        assert r and not r[1] and r[2] == "expired"
        assert gdrive.count(store) == 1
        from app import models

        assert models.hint_count(store) >= 1
        html = gdrive.card(store)
        assert "gdrive/ack" in html and t("Verbindung zu Google") in html
        store.set_setting("gd_ack", "99999999999")
        assert gdrive.count(store) == 0 and gdrive.card(store) == ""

    asyncio.run(_with_google(monkeypatch, run))


def test_folder_recreated_when_deleted(monkeypatch) -> None:
    data, images, store = _setup()
    _configured(store, data)
    gdrive.save_creds(data, refresh_token="RT")
    store.set_setting("gd_folder", "gone")

    async def run(g: FakeGoogle) -> None:
        async with aiohttp.ClientSession() as s:
            assert await gdrive.backup(store, images, s)
        assert store.settings()["gd_folder"] != "gone"

    asyncio.run(_with_google(monkeypatch, run))


def test_save_form_and_secrets(tmp_path: Path) -> None:
    store = Store(tmp_path / "p.db")
    err = gdrive.save_form(store, tmp_path, {"gd_form": "1", "gd_client_id": " cid ", "gd_secret": "sec", "gd_enc": "1", "gd_enc_pw": "kurz"})
    assert err == "pw" and store.settings().get("gd_enc") is None
    assert gdrive.client(store, tmp_path) == ("cid", "sec")
    assert gdrive.save_form(store, tmp_path, {"gd_form": "1", "gd_enc": "1", "gd_enc_pw": "langgenug1"}) is None
    assert gdrive.encrypting(store, tmp_path)
    # leeres Secret-Feld lässt das gespeicherte stehen; Passwort wird nie in die Datenbank geschrieben
    gdrive.save_form(store, tmp_path, {"gd_form": "1", "gd_client_id": "cid", "gd_secret": "", "gd_enc": "1"})
    assert gdrive.client(store, tmp_path)[1] == "sec"
    assert "sec" not in str(store.settings()) and "langgenug1" not in str(store.settings())
    # anderer Client: alter Token ungültig
    gdrive.save_creds(tmp_path, refresh_token="RT")
    gdrive.save_form(store, tmp_path, {"gd_form": "1", "gd_client_id": "neu"})
    assert not gdrive.connected(tmp_path)
    import stat
    assert (tmp_path / gdrive.CRED_FILE).stat().st_mode & 0o077 == 0 or sys.platform == "win32" or stat


def test_settings_html_states(tmp_path: Path) -> None:
    store = Store(tmp_path / "p.db")
    html = gdrive.settings_html(store, tmp_path)
    assert "gdrive/connect" in html and "drive.file" in html and "<details" in html
    gdrive.save_creds(tmp_path, refresh_token="RT0K", client_secret="S3CR3T", enc_pw="pw-geheim-1")
    store.set_setting("gd_client_id", "cid")
    html = gdrive.settings_html(store, tmp_path)
    assert "gdrive/disconnect" in html and 'action' not in html.split("gdrive/disconnect")[0][-5:]
    assert "S3CR3T" not in html and "RT0K" not in html and "pw-geheim-1" not in html  # Geheimnisse werden nie ausgegeben
