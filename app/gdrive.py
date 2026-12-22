"""Backup nach Google Drive (eigene Zugangsdaten, Anmeldung per Code).

Jeder Nutzer legt in der Google Cloud Console einen OAuth-Client vom Typ „TVs and Limited Input devices“ an und
trägt Client-ID und -Schlüssel in printlog ein (Anleitung in den Einstellungen). Angemeldet wird per Device Flow:
printlog zeigt einen Code, den man bei Google eingibt. printlog braucht dafür keine Adresse von außen.

* Scope ``drive.file``: printlog sieht in Drive nur Dateien, die es selbst angelegt hat.
* Ablage im Ordner „printlog-backup“, Dateiname ``printlog-JJJJ-MM-TT_HHMM.zip`` (oder ``….zip.enc``).
* Zeitplan wie beim Ordner-Backup (siehe ``backup.py``); danach bleiben nur die letzten ``gd_keep`` Sicherungen.
* Optional verschlüsselt (AES-256-GCM, Schlüssel per scrypt aus dem Passwort). Ohne Passwort ist die Datei wertlos.
* Geheimnisse (Client-Schlüssel, Refresh-Token, Passwort) liegen in ``gdrive.json`` im Datenordner, nie in der
  Datenbank und damit nie in einer Sicherung.
* Schlägt eine Sicherung fehl, steht in der Glocke eine Karte (``count``/``card``).

Entschlüsseln ohne printlog: ``python -m app.gdrive decrypt datei.zip.enc datei.zip`` (fragt nach dem Passwort).
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import logging
import os
import re
import struct
import sys
import time
from datetime import datetime
from pathlib import Path
from typing import Any

import aiohttp

from .db import Store
from .i18n import N_, t

log = logging.getLogger("printlog.gdrive")

SCOPE = "https://www.googleapis.com/auth/drive.file"
DEVICE_URL = "https://oauth2.googleapis.com/device/code"
TOKEN_URL = "https://oauth2.googleapis.com/token"
REVOKE_URL = "https://oauth2.googleapis.com/revoke"
FILES_URL = "https://www.googleapis.com/drive/v3/files"
UPLOAD_URL = "https://www.googleapis.com/upload/drive/v3/files"
CONSOLE_URL = "https://console.cloud.google.com/"

FOLDER_NAME = "printlog-backup"
CRED_FILE = "gdrive.json"
CHUNK = 8 * 1024 * 1024  # Vielfaches von 256 KiB, verlangt Google
DEFAULT_KEEP = int(os.environ.get("GDRIVE_KEEP", "5"))
NAME_RE = re.compile(r"printlog-\d{4}-\d{2}-\d{2}_\d{4}\.zip(\.enc)?")
MIN_PW = 8


class GDriveError(Exception):
    """``key``: kurzer Code (siehe ``explain``), ``detail``: Text von Google."""

    def __init__(self, key: str, detail: str = "") -> None:
        super().__init__(f"{key}: {detail}")
        self.key, self.detail = key, detail


# ---- Zugangsdaten (Datei im Datenordner) -------------------------------------------

def creds(data_dir: Path | None) -> dict[str, str]:
    if data_dir is None:
        return {}
    try:
        d = json.loads((data_dir / CRED_FILE).read_text(encoding="utf-8"))
        return {k: str(v) for k, v in d.items() if v} if isinstance(d, dict) else {}
    except (OSError, ValueError):
        return {}


def save_creds(data_dir: Path, **changes: str | None) -> None:
    d = creds(data_dir)
    for k, v in changes.items():
        if v:
            d[k] = v
        else:
            d.pop(k, None)
    p = data_dir / CRED_FILE
    if not d:
        p.unlink(missing_ok=True)
        return
    tmp = p.with_name(p.name + ".tmp")
    tmp.write_text(json.dumps(d), encoding="utf-8")
    try:
        os.chmod(tmp, 0o600)
    except OSError:
        pass
    tmp.replace(p)


def client(store: Store, data_dir: Path | None) -> tuple[str, str]:
    cid = os.environ.get("GDRIVE_CLIENT_ID", "").strip() or (store.settings().get("gd_client_id") or "").strip()
    secret = os.environ.get("GDRIVE_CLIENT_SECRET", "").strip() or creds(data_dir).get("client_secret", "")
    return cid, secret


def connected(data_dir: Path | None) -> bool:
    return bool(creds(data_dir).get("refresh_token"))


def keep(store: Store) -> int:
    try:
        n = int(store.settings().get("gd_keep") or DEFAULT_KEEP)
    except ValueError:
        return DEFAULT_KEEP
    return n if 1 <= n <= 100 else DEFAULT_KEEP


def encrypting(store: Store, data_dir: Path | None) -> bool:
    return store.settings().get("gd_enc") == "1" and len(creds(data_dir).get("enc_pw", "")) >= MIN_PW


def save_form(store: Store, data_dir: Path, form: Any) -> str | None:
    """Speichert den Bereich Google Drive. Gibt einen Fehlercode zurück (``pw``) oder None."""
    before = client(store, data_dir)
    if "gd_client_id" in form:
        store.set_setting("gd_client_id", str(form.get("gd_client_id") or "").strip()[:200] or None)
    secret = str(form.get("gd_secret") or "").strip()
    if secret:
        save_creds(data_dir, client_secret=secret[:200])
    if form.get("gd_keep"):
        k = str(form["gd_keep"]).strip()
        store.set_setting("gd_keep", k if k.isdigit() and 1 <= int(k) <= 100 else None)
    err = None
    pw = str(form.get("gd_enc_pw") or "")
    if pw:
        if len(pw) < MIN_PW:
            err = "pw"
        else:
            save_creds(data_dir, enc_pw=pw)
    store.set_setting("gd_enc", "1" if form.get("gd_enc") else None)
    if form.get("gd_enc") and len(creds(data_dir).get("enc_pw", "")) < MIN_PW:
        store.set_setting("gd_enc", None)
        err = err or "pw"
    if client(store, data_dir) != before and connected(data_dir):
        # Anderer Client: der alte Token passt nicht mehr
        save_creds(data_dir, refresh_token=None)
    return err


# ---- Verschlüsselung -----------------------------------------------------------------

MAGIC = b"PLENC1\n"
ENC_CHUNK = 1024 * 1024


def is_encrypted(path: Path) -> bool:
    try:
        with open(path, "rb") as fh:
            return fh.read(len(MAGIC)) == MAGIC
    except OSError:
        return False


def _key(pw: str, salt: bytes) -> bytes:
    return hashlib.scrypt(pw.encode("utf-8"), salt=salt, n=2 ** 15, r=8, p=1, dklen=32, maxmem=128 * 1024 * 1024)


def encrypt_file(src: Path, dst: Path, pw: str) -> None:
    """Datei in Stücken zu 1 MiB mit AES-256-GCM verschlüsseln. Das letzte Stück ist markiert (Schutz vor Abschneiden)."""
    from cryptography.hazmat.primitives.ciphers.aead import AESGCM

    salt, base = os.urandom(16), os.urandom(8)
    aes = AESGCM(_key(pw, salt))
    with open(src, "rb") as fi, open(dst, "wb") as fo:
        fo.write(MAGIC + salt + base)
        n = 0
        chunk = fi.read(ENC_CHUNK)
        while True:
            nxt = fi.read(ENC_CHUNK)
            last = not nxt
            fo.write(aes.encrypt(base + struct.pack(">I", n), chunk, struct.pack(">IB", n, 1 if last else 0)))
            if last:
                break
            chunk, n = nxt, n + 1


def decrypt_file(src: Path, dst: Path, pw: str) -> None:
    from cryptography.exceptions import InvalidTag
    from cryptography.hazmat.primitives.ciphers.aead import AESGCM

    head = len(MAGIC) + 16 + 8
    try:
        with open(src, "rb") as fi, open(dst, "wb") as fo:
            h = fi.read(head)
            if len(h) < head or not h.startswith(MAGIC):
                raise GDriveError("notenc")
            salt, base = h[len(MAGIC):len(MAGIC) + 16], h[len(MAGIC) + 16:]
            aes = AESGCM(_key(pw, salt))
            n = 0
            chunk = fi.read(ENC_CHUNK + 16)
            while True:
                nxt = fi.read(ENC_CHUNK + 16)
                last = not nxt
                fo.write(aes.decrypt(base + struct.pack(">I", n), chunk, struct.pack(">IB", n, 1 if last else 0)))
                if last:
                    break
                chunk, n = nxt, n + 1
    except InvalidTag as exc:
        dst.unlink(missing_ok=True)
        raise GDriveError("badpw") from exc
    except Exception:
        dst.unlink(missing_ok=True)
        raise


# ---- Anmeldung (Device Flow) ---------------------------------------------------------

_pending: dict[str, Any] = {}


def pending() -> dict[str, Any] | None:
    if _pending and _pending.get("expires", 0) > time.time():
        return _pending
    _pending.clear()
    return None


async def _form_post(session: aiohttp.ClientSession, url: str, data: dict[str, str]) -> tuple[int, dict[str, Any]]:
    try:
        async with session.post(url, data=data, timeout=aiohttp.ClientTimeout(total=30)) as r:
            try:
                body = await r.json(content_type=None)
            except ValueError:
                body = {}
            return r.status, body if isinstance(body, dict) else {}
    except (aiohttp.ClientError, asyncio.TimeoutError) as exc:
        raise GDriveError("net", str(exc)[:120]) from exc


async def start_login(session: aiohttp.ClientSession, store: Store, data_dir: Path) -> dict[str, Any]:
    cid, secret = client(store, data_dir)
    if not cid or not secret:
        raise GDriveError("noclient")
    status, body = await _form_post(session, DEVICE_URL, {"client_id": cid, "scope": SCOPE})
    if status != 200 or "device_code" not in body:
        raise GDriveError("badclient", str(body.get("error_description") or body.get("error") or status)[:160])
    _pending.clear()
    _pending.update({
        "device_code": body["device_code"], "user_code": body.get("user_code", ""),
        "url": body.get("verification_url") or body.get("verification_uri") or "https://www.google.com/device",
        "expires": time.time() + float(body.get("expires_in") or 900), "interval": float(body.get("interval") or 5),
    })
    return _pending


async def poll_login(session: aiohttp.ClientSession, store: Store, data_dir: Path) -> str:
    """Fragt einmal bei Google nach. ``pending`` | ``slow`` | ``ok`` | ``denied`` | ``expired`` | ``none``."""
    p = pending()
    if not p:
        return "none"
    cid, secret = client(store, data_dir)
    status, body = await _form_post(session, TOKEN_URL, {
        "client_id": cid, "client_secret": secret, "device_code": p["device_code"],
        "grant_type": "urn:ietf:params:oauth:grant-type:device_code"})
    err = body.get("error")
    if status == 200 and body.get("refresh_token"):
        save_creds(data_dir, refresh_token=str(body["refresh_token"]))
        _pending.clear()
        store.set_setting("gd_last", None)
        store.set_setting("gd_folder", None)
        return "ok"
    if err == "authorization_pending":
        return "pending"
    if err == "slow_down":
        p["interval"] = p["interval"] + 5
        return "slow"
    _pending.clear()
    return "denied" if err == "access_denied" else "expired"


async def disconnect(session: aiohttp.ClientSession | None, store: Store, data_dir: Path) -> None:
    tok = creds(data_dir).get("refresh_token")
    save_creds(data_dir, refresh_token=None)
    store.set_setting("gd_folder", None)
    store.set_setting("gd_last", None)
    _pending.clear()
    if tok and session is not None:
        try:
            await _form_post(session, REVOKE_URL, {"token": tok})
        except GDriveError:
            pass  # Token ist lokal schon weg; widerrufen lässt er sich auch unter myaccount.google.com


# ---- Drive-Zugriff -------------------------------------------------------------------

async def access_token(session: aiohttp.ClientSession, store: Store, data_dir: Path) -> str:
    cid, secret = client(store, data_dir)
    refresh = creds(data_dir).get("refresh_token")
    if not refresh or not cid or not secret:
        raise GDriveError("expired")
    status, body = await _form_post(session, TOKEN_URL, {
        "client_id": cid, "client_secret": secret, "refresh_token": refresh, "grant_type": "refresh_token"})
    if status == 200 and body.get("access_token"):
        return str(body["access_token"])
    if body.get("error") in ("invalid_grant", "invalid_client", "unauthorized_client"):
        raise GDriveError("expired", str(body.get("error_description") or body["error"])[:160])
    raise GDriveError("api", str(body.get("error_description") or body.get("error") or status)[:160])


async def _api(session: aiohttp.ClientSession, method: str, url: str, token: str, **kw: Any) -> tuple[int, dict[str, Any]]:
    try:
        async with session.request(method, url, headers={"Authorization": f"Bearer {token}"},
                                   timeout=aiohttp.ClientTimeout(total=60), **kw) as r:
            try:
                body = await r.json(content_type=None) if r.content_length != 0 else {}
            except ValueError:
                body = {}
            return r.status, body if isinstance(body, dict) else {}
    except (aiohttp.ClientError, asyncio.TimeoutError) as exc:
        raise GDriveError("net", str(exc)[:120]) from exc


def _api_error(status: int, body: dict[str, Any]) -> GDriveError:
    err = body.get("error")
    msg = (err.get("message") if isinstance(err, dict) else err) or status
    if "quota" in str(msg).lower() or "storageQuotaExceeded" in str(body):
        return GDriveError("full", str(msg)[:160])
    if status == 401:
        return GDriveError("expired", str(msg)[:160])
    return GDriveError("api", f"{status}: {msg}"[:160])


async def folder_id(session: aiohttp.ClientSession, store: Store, token: str) -> str:
    known = store.settings().get("gd_folder")
    if known:
        status, body = await _api(session, "GET", f"{FILES_URL}/{known}", token, params={"fields": "id,trashed"})
        if status == 200 and not body.get("trashed"):
            return known
        if status not in (200, 404):
            raise _api_error(status, body)
    status, body = await _api(session, "GET", FILES_URL, token, params={
        "q": f"name = '{FOLDER_NAME}' and mimeType = 'application/vnd.google-apps.folder' and trashed = false",
        "fields": "files(id)", "pageSize": "1"})
    if status != 200:
        raise _api_error(status, body)
    files = body.get("files") or []
    if files:
        fid = str(files[0]["id"])
    else:
        status, body = await _api(session, "POST", FILES_URL, token, params={"fields": "id"},
                                  json={"name": FOLDER_NAME, "mimeType": "application/vnd.google-apps.folder"})
        if status != 200 or "id" not in body:
            raise _api_error(status, body)
        fid = str(body["id"])
    store.set_setting("gd_folder", fid)
    return fid


async def upload(session: aiohttp.ClientSession, token: str, path: Path, name: str, folder: str) -> str:
    """Resumable Upload in Stücken; kurze Netzausfälle werden über den Upload-Status überbrückt."""
    size = path.stat().st_size
    try:
        async with session.post(UPLOAD_URL, params={"uploadType": "resumable", "fields": "id"}, json={"name": name, "parents": [folder]},
                                headers={"Authorization": f"Bearer {token}", "X-Upload-Content-Length": str(size)},
                                timeout=aiohttp.ClientTimeout(total=60)) as r:
            if r.status != 200 or not r.headers.get("Location"):
                try:
                    body = await r.json(content_type=None)
                except ValueError:
                    body = {}
                raise _api_error(r.status, body if isinstance(body, dict) else {})
            loc = r.headers["Location"]
    except (aiohttp.ClientError, asyncio.TimeoutError) as exc:
        raise GDriveError("net", str(exc)[:120]) from exc

    sent, fails = 0, 0
    with open(path, "rb") as fh:
        while True:
            fh.seek(sent)
            data = fh.read(CHUNK)
            rng = f"bytes {sent}-{sent + len(data) - 1}/{size}" if data else f"bytes */{size}"
            try:
                async with session.put(loc, data=data, headers={"Content-Range": rng},
                                       timeout=aiohttp.ClientTimeout(total=300)) as r:
                    if r.status in (200, 201):
                        body = await r.json(content_type=None)
                        return str(body.get("id") or "")
                    if r.status == 308:
                        got = r.headers.get("Range", "")
                        m = re.fullmatch(r"bytes=0-(\d+)", got)
                        sent = int(m.group(1)) + 1 if m else 0
                        fails = 0
                        continue
                    if r.status in (500, 502, 503, 504):
                        raise aiohttp.ClientError(f"HTTP {r.status}")
                    try:
                        body = await r.json(content_type=None)
                    except ValueError:
                        body = {}
                    raise _api_error(r.status, body if isinstance(body, dict) else {})
            except (aiohttp.ClientError, asyncio.TimeoutError) as exc:
                fails += 1
                if fails > 3:
                    raise GDriveError("net", str(exc)[:120]) from exc
                await asyncio.sleep(2 * fails)
                try:  # wie weit ist Google gekommen?
                    async with session.put(loc, data=b"", headers={"Content-Range": f"bytes */{size}"},
                                           timeout=aiohttp.ClientTimeout(total=60)) as r2:
                        if r2.status in (200, 201):
                            return str((await r2.json(content_type=None)).get("id") or "")
                        m = re.fullmatch(r"bytes=0-(\d+)", r2.headers.get("Range", ""))
                        sent = int(m.group(1)) + 1 if m else 0
                except (aiohttp.ClientError, asyncio.TimeoutError):
                    pass


async def prune(session: aiohttp.ClientSession, token: str, folder: str, n: int) -> int:
    """Löscht alles außer den neuesten ``n`` Sicherungen im Ordner (nur Dateien nach dem Namensmuster)."""
    status, body = await _api(session, "GET", FILES_URL, token, params={
        "q": f"'{folder}' in parents and trashed = false", "fields": "files(id,name,createdTime)",
        "orderBy": "createdTime desc", "pageSize": "200"})
    if status != 200:
        raise _api_error(status, body)
    files = [f for f in body.get("files") or [] if NAME_RE.fullmatch(str(f.get("name") or ""))]
    removed = 0
    for f in files[n:]:
        status, _ = await _api(session, "DELETE", f"{FILES_URL}/{f['id']}", token)
        if status in (200, 204, 404):
            removed += 1
    return removed


_lock = asyncio.Lock()


async def backup(store: Store, image_dir: Path, session: aiohttp.ClientSession | None = None) -> bool:
    """Sicherung nach Drive. Das Ergebnis steht in ``gd_last`` (``ts|ok|Name|MB`` oder ``ts|fehler|Code|Text``).
    Gibt True zurück, wenn es geklappt hat."""
    from . import archive

    data_dir = image_dir.parent
    if not connected(data_dir):
        return False
    async with _lock:
        own = session is None
        session = session or aiohttp.ClientSession()
        stage = archive.stage_dir(data_dir)
        stamp = datetime.now().strftime("%Y-%m-%d_%H%M")
        zpath = stage / f"gd-{archive.new_token()}.zip"
        epath = zpath.with_name(zpath.name + ".enc")
        loop = asyncio.get_running_loop()
        try:
            token = await access_token(session, store, data_dir)
            await loop.run_in_executor(None, archive.build_zip, store, image_dir, zpath)
            src, name = zpath, f"printlog-{stamp}.zip"
            if encrypting(store, data_dir):
                await loop.run_in_executor(None, encrypt_file, zpath, epath, creds(data_dir)["enc_pw"])
                src, name = epath, name + ".enc"
            fid = await folder_id(session, store, token)
            await upload(session, token, src, name, fid)
            size = src.stat().st_size
            try:
                await prune(session, token, fid, keep(store))
            except GDriveError as exc:  # Aufräumen darf eine gelungene Sicherung nicht kippen
                log.warning("Alte Sicherungen in Drive nicht gelöscht: %s", exc)
            store.set_setting("gd_last", f"{time.time():.0f}|ok|{name}|{size / 1048576:.1f}")
            log.info("Drive-Backup %s (%.1f MB)", name, size / 1048576)
            return True
        except GDriveError as exc:
            store.set_setting("gd_last", f"{time.time():.0f}|fehler|{exc.key}|{exc.detail}")
            log.warning("Drive-Backup fehlgeschlagen: %s", exc)
        except Exception as exc:  # noqa: BLE001
            store.set_setting("gd_last", f"{time.time():.0f}|fehler|api|{str(exc)[:160]}")
            log.exception("Drive-Backup fehlgeschlagen")
        finally:
            zpath.unlink(missing_ok=True)
            epath.unlink(missing_ok=True)
            if own:
                await session.close()
    return False


# ---- Anzeige: Einstellungen und Glocke -------------------------------------------------

def last(store: Store) -> tuple[float, bool, str, str] | None:
    parts = (store.settings().get("gd_last") or "").split("|", 3)
    if len(parts) < 3:
        return None
    try:
        return float(parts[0]), parts[1] == "ok", parts[2], parts[3] if len(parts) > 3 else ""
    except ValueError:
        return None


def explain(key: str, detail: str = "") -> str:
    base = {
        "expired": t("Die Verbindung zu Google ist abgelaufen oder wurde widerrufen. Bitte neu verbinden."),
        "net": t("Google Drive war nicht erreichbar."),
        "full": t("Im Google-Konto ist kein Speicherplatz mehr frei."),
        "noclient": t("Client-ID und Client-Schlüssel fehlen."),
        "badclient": t("Google hat die Zugangsdaten abgelehnt. Prüfe Client-ID und Schlüssel und ob der Typ „Fernseher und Geräte mit begrenzter Eingabe“ ist."),
        "denied": t("Der Zugriff wurde bei Google abgelehnt."),
        "pw": t("Das Passwort braucht mindestens {n} Zeichen.", n=MIN_PW),
        "api": t("Google meldet einen Fehler."),
    }.get(key, t("Google meldet einen Fehler."))
    return f"{base} ({detail})" if detail and key in ("net", "api", "full", "badclient") else base


def count(store: Store) -> int:
    """Eine offene Meldung, wenn die letzte Sicherung nach Drive fehlschlug und noch nicht quittiert ist."""
    r = last(store)
    if not r or r[1]:
        return 0
    try:
        ack = float(store.settings().get("gd_ack") or 0)
    except ValueError:
        ack = 0
    return 1 if r[0] > ack else 0


def card(store: Store, back: str = "hints") -> str:
    from .ui import e, fmt_ts

    if not count(store):
        return ""
    ts, _, key, detail = last(store)  # type: ignore[misc]
    return (f'<div class="mhint ord" id="gdbk"><div class="mhq"><div class="mhh"><b>☁ {e(t("Backup nach Google Drive fehlgeschlagen"))}</b></div>'
            f'<p class="muted" style="margin:4px 0 6px">{e(fmt_ts(ts))}: {e(explain(key, detail))}</p>'
            f'<form method="post" action="gdrive/ack" class="row"><input type="hidden" name="back" value="{e(back)}">'
            f'<button class="btn sm" name="act" value="retry">{e(t("Jetzt noch einmal"))}</button>'
            + (f'<a class="btn sm" href="settings#backup">{e(t("Einstellungen"))}</a>' if key in ("expired", "badclient", "noclient") else "")
            + f'<button class="btn sm" name="act" value="ok">{e(t("Verstanden"))}</button></form></div></div>')


STEPS = [
    N_("Öffne die Google Cloud Console und melde dich mit dem Konto an, in dessen Drive die Sicherungen landen sollen."),
    N_("Lege ein neues Projekt an (Name z. B. „printlog“) und wähle es oben aus."),
    N_("APIs & Dienste → Bibliothek → „Google Drive API“ → Aktivieren."),
    N_("APIs & Dienste → OAuth-Zustimmungsbildschirm: App-Name „printlog“, Zielgruppe „Extern“, deine E-Mail-Adresse als Kontakt."),
    N_("Unter Datenzugriff den Bereich „…/auth/drive.file“ hinzufügen."),
    N_("Unter Zielgruppe die App auf „In Produktion“ stellen (Veröffentlichen). Bleibt sie im Status „Test“, läuft die Anmeldung alle 7 Tage ab."),
    N_("Clients → Client erstellen → Anwendungstyp „Fernseher und Geräte mit begrenzter Eingabe“. Client-ID und Schlüssel hier eintragen."),
    N_("„Mit Google verbinden“ klicken, den angezeigten Code auf der Google-Seite eingeben und den Zugriff erlauben. Bei „Nicht bestätigte App“ auf „Erweitert → Weiter zu printlog“."),
]

JS = """<script>(()=>{const b=document.getElementById('gdpoll');if(!b)return;let ms=(+b.dataset.iv||5)*1000,n=0;
const out=document.getElementById('gdpollmsg');const tick=()=>{if(++n>200)return;
fetch('gdrive/poll',{method:'POST',cache:'no-store'}).then(r=>r.json()).then(j=>{
if(j.state==='ok'){location.href='settings#backup';location.reload();return}
if(j.state==='denied'||j.state==='expired'||j.state==='none'){out.textContent=j.msg;return}
if(j.state==='slow')ms+=5000;setTimeout(tick,ms)}).catch(()=>setTimeout(tick,ms))};setTimeout(tick,ms)})()</script>"""


def settings_html(store: Store, data_dir: Path | None, msg: str | None = None) -> str:
    from .ui import e, fmt_ts

    cfg = store.settings()
    cid, secret = client(store, data_dir)
    env = bool(os.environ.get("GDRIVE_CLIENT_ID") and os.environ.get("GDRIVE_CLIENT_SECRET"))
    on = connected(data_dir)
    pend = pending()
    head = (f'<h2>☁ Google Drive</h2><p class="muted">'
            f'{e(t("Sichert die Komplett-ZIP in dein Google Drive, nach dem Zeitplan oben und zusätzlich zum Ordner-Backup. printlog sieht dort nur Dateien, die es selbst angelegt hat."))}</p>')
    banner = f'<div class="banner bad">⚠ {e(explain(msg))}</div>' if msg else ""
    steps = "".join(f"<li>{e(t(s))}</li>" for s in STEPS)
    help_ = (f'<details class="gdhelp"{"" if cid and secret else " open"}><summary>{e(t("Einrichtung bei Google (einmalig, ca. 10 Minuten, kostenlos)"))}</summary>'
             f'<ol>{steps}</ol><p><a class="btn sm" href="{CONSOLE_URL}" target="_blank" rel="noopener">{e(t("Google Cloud Console öffnen"))} ↗</a></p></details>')
    if env:
        ids = (f'<div class="frow"><span class="flbl">{e(t("Zugangsdaten"))}</span>'
               f'<small class="muted">{e(t("Kommen aus den Stack-Variablen GDRIVE_CLIENT_ID und GDRIVE_CLIENT_SECRET."))}</small></div>')
    else:
        ids = (f'<div class="frow"><label class="flbl" for="s_gdid">{e(t("Client-ID"))}</label>'
               f'<input id="s_gdid" name="gd_client_id" value="{e(cid)}" maxlength="200" autocomplete="off" spellcheck="false"></div>'
               f'<div class="frow"><label class="flbl" for="s_gdsec">{e(t("Client-Schlüssel"))}</label>'
               f'<span class="fctl"><input id="s_gdsec" name="gd_secret" type="password" autocomplete="new-password" maxlength="200" '
               f'placeholder="{e(t("Gespeichert") if secret else "")}" style="flex:1 1 200px;max-width:340px"></span>'
               f'<small class="fhint muted">{e(t("Steht in einer eigenen Datei im Datenordner, nicht in der Datenbank und nie im Backup."))}</small></div>')
    has_pw = len(creds(data_dir).get("enc_pw", "")) >= MIN_PW
    enc = (f'<div class="frow"><span class="flbl">{e(t("Verschlüsseln"))}</span><span class="fctl">'
           f'<label class="mwork" style="margin-left:0"><input type="checkbox" name="gd_enc" value="1"{" checked" if cfg.get("gd_enc") == "1" and has_pw else ""}> {e(t("Sicherungen in Drive mit Passwort verschlüsseln"))}</label></span></div>'
           f'<div class="frow"><label class="flbl" for="s_gdpw">{e(t("Passwort"))}</label>'
           f'<span class="fctl"><input id="s_gdpw" name="gd_enc_pw" type="password" autocomplete="new-password" maxlength="200" '
           f'placeholder="{e(t("Gespeichert") if has_pw else t("mindestens {n} Zeichen", n=MIN_PW))}" style="flex:1 1 200px;max-width:340px"></span>'
           f'<small class="fhint muted">{e(t("Die Sicherung enthält auch Kundenadressen und Fotos. Ohne das Passwort lässt sich eine verschlüsselte Sicherung nie wieder öffnen, also gut aufheben. Eine neue Sicherung nutzt immer das aktuelle Passwort."))}</small></div>')
    keep_row = (f'<div class="frow"><label class="flbl" for="s_gdkeep">{e(t("Aufbewahren"))}</label><span class="fctl">'
                f'<span class="ig"><input class="num" id="s_gdkeep" name="gd_keep" inputmode="numeric" value="{keep(store)}"><i>{e(t("Sicherungen"))}</i></span></span>'
                f'<small class="fhint muted">{e(t("Ältere Sicherungen im Drive-Ordner „printlog-backup“ löscht printlog nach jeder neuen."))}</small></div>')
    if on:
        r = last(store)
        state = (f'<span class="muted">{e(t("noch keine"))}</span>' if not r else
                 f'{e(fmt_ts(r[0]))}: ✓ {e(r[2])} ({r[3]} MB)' if r[1] else f'{e(fmt_ts(r[0]))}: ⚠ {e(explain(r[2], r[3]))}')
        conn = (f'<div class="frow"><span class="flbl">{e(t("Verbindung"))}</span><span class="fctl">✓ {e(t("Mit Google verbunden"))} '
                f'<button class="btn sm" type="submit" formaction="gdrive/disconnect" formmethod="post">{e(t("Trennen"))}</button></span></div>'
                f'<div class="frow"><span class="flbl">{e(t("Letzte Sicherung"))}</span><span>{state}</span></div>')
    elif pend:
        conn = (f'<div class="frow"><span class="flbl">{e(t("Verbindung"))}</span><span id="gdpoll" data-iv="{pend["interval"]:.0f}">'
                f'{e(t("Öffne"))} <a href="{e(pend["url"])}" target="_blank" rel="noopener">{e(pend["url"])}</a> {e(t("und gib diesen Code ein:"))} '
                f'<b style="font-size:20px;letter-spacing:2px">{e(pend["user_code"])}</b><br>'
                f'<small class="muted" id="gdpollmsg">{e(t("Warte auf Google … diese Seite aktualisiert sich selbst."))}</small></span></div>{JS}')
    else:
        conn = (f'<div class="frow"><span class="flbl">{e(t("Verbindung"))}</span><span class="fctl">'
                f'<button class="btn primary" type="submit" formaction="gdrive/connect" formmethod="post">{e(t("Mit Google verbinden"))}</button>'
                f'<small class="muted">{e(t("Erst Client-ID und Schlüssel eintragen."))}</small></span></div>')
    now = ""
    if on:
        now = (f'<p><button type="submit" class="btn" formaction="backup" formmethod="post">{e(t("Jetzt sichern"))}</button> '
               f'<small class="muted">{e(t("Sichert nach Zeitplan und in Drive."))}</small></p>')
    return (f'{head}{banner}<input type="hidden" name="gd_form" value="1">{help_}<div class="fbox">{ids}{conn}{keep_row if on else ""}{enc}</div>{now}'
            '<style>.gdhelp{margin:6px 0 12px}.gdhelp summary{cursor:pointer;font-weight:600}.gdhelp ol{margin:8px 0;padding-left:22px;max-width:76ch}.gdhelp li{margin:4px 0}</style>')


# ---- Kommandozeile: Sicherung ohne printlog entschlüsseln --------------------------------

def _cli(argv: list[str]) -> int:
    if len(argv) != 4 or argv[1] != "decrypt":
        print("Aufruf: python -m app.gdrive decrypt <datei.zip.enc> <datei.zip>", file=sys.stderr)
        return 2
    import getpass

    try:
        decrypt_file(Path(argv[2]), Path(argv[3]), getpass.getpass("Passwort: "))
    except GDriveError as exc:
        print("Falsches Passwort." if exc.key == "badpw" else "Keine verschlüsselte printlog-Sicherung.", file=sys.stderr)
        return 1
    print("Fertig:", argv[3])
    return 0


if __name__ == "__main__":
    sys.exit(_cli(sys.argv))
