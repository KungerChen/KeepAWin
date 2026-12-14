"""Optional, independently served phone API. No desktop dispatch or model access."""
from __future__ import annotations

import asyncio
from contextlib import nullcontext
from datetime import date
from hashlib import sha256
import hmac
import json
from pathlib import Path
import re
import secrets
import socket
from threading import Lock, Thread
import time
from uuid import uuid4
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from fastapi import FastAPI, Request
from fastapi.responses import FileResponse, JSONResponse
from sqlcipher3 import Error as StorageError
from starlette.concurrency import run_in_threadpool
from starlette.requests import ClientDisconnect
import uvicorn

from .archive import Archive, _date, _now, _text
from .service import COPY, ROOT

PAIR_SECONDS = 300
SESSION_SECONDS = 1800
DEVICE_SECONDS = 90 * 86400
BODY_SECONDS = 20
WRITES = {"sync", "edit", "best"}
ASSETS = {
    "index.html": "text/html", "sw.js": "text/javascript", "mobile.js": "text/javascript",
    "mobile.css": "text/css", "icon.svg": "image/svg+xml", "copy.json": "application/json",
    "manifest.webmanifest": "application/manifest+json",
}
SCHEMA = (
    """CREATE TABLE IF NOT EXISTS mobile_devices(
        device_id TEXT PRIMARY KEY, name TEXT NOT NULL, credential TEXT NOT NULL UNIQUE,
        can_write INTEGER NOT NULL, created_at TEXT NOT NULL, expires_at INTEGER NOT NULL,
        revoked INTEGER NOT NULL DEFAULT 0)""",
    """CREATE TABLE IF NOT EXISTS mobile_receipts(
        device_id TEXT NOT NULL REFERENCES mobile_devices(device_id), request_id TEXT NOT NULL,
        fingerprint TEXT NOT NULL, entry_id TEXT UNIQUE NOT NULL REFERENCES entries(id),
        PRIMARY KEY(device_id,request_id))""",
    """CREATE TABLE IF NOT EXISTS mobile_change_receipts(
        device_id TEXT NOT NULL REFERENCES mobile_devices(device_id), request_id TEXT NOT NULL,
        fingerprint TEXT NOT NULL, entry_id TEXT NOT NULL REFERENCES entries(id),
        result_stamp TEXT NOT NULL, PRIMARY KEY(device_id,request_id))""",
    """CREATE TABLE IF NOT EXISTS mobile_conflicts(
        id INTEGER PRIMARY KEY, device_id TEXT NOT NULL, event_at TEXT NOT NULL,
        operation TEXT NOT NULL, reference TEXT NOT NULL, reason TEXT NOT NULL)""",
)
# The active analysis and source revision must still be those reviewed.
OPEN_DIFFS = """ FROM weekly_differences d JOIN weekly_reviews r ON r.id=d.review_id
    JOIN entries e ON e.id=r.entry_id AND e.revision=r.revision AND e.deleted=0
    LEFT JOIN analyses a ON a.entry_id=e.id AND a.revision=e.revision AND a.active=1
    WHERE d.state IN ('pending','locked') AND r.base_analysis_id IS a.id"""


def _digest(*fields):
    return sha256(json.dumps(fields, sort_keys=True, separators=(",", ":")).encode()).hexdigest()


def _error(code, status, **fields):
    key = {"deleted": "missing_entry", "request_mismatch": "conflict",
           "unauthorized": "verification_required"}.get(code, code)
    return JSONResponse({"code": code, "detail": COPY.get(key, COPY["invalid_request"]), **fields},
                        status_code=status)


def _require(condition):
    if not condition:
        raise ValueError("invalid_request")


def _string(value, maximum):
    _require(isinstance(value, str) and 0 < len(value) <= maximum and "\0" not in value)
    value.encode("utf-8")
    return value


def _validate(origin, port, demo):
    _require(type(port) is int and 1024 <= port <= 65535)
    if not origin or (demo and origin == f"http://127.0.0.1:{port}"):
        return
    host = r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?"
    match = re.fullmatch(rf"https://{host}\.{host}\.ts\.net(?::([1-9][0-9]{{0,4}}))?", origin)
    _require(match and (not match[1] or int(match[1]) <= 65535))


class _InTransaction:
    """Let Archive use the same transaction as authorization and the receipt."""
    def __init__(self, conn):
        self.conn = conn

    def transaction(self, write=False):
        return nullcontext(self.conn)


def _entry(conn, row):
    if not row or row["deleted"]:
        return None
    result = {key: row[key] for key in ("id", "revision", "day", "text", "timezone")}
    result["best"] = bool(row["best"])
    # Changing today's best or a user lock doesn't advance the text revision.
    changed = conn.execute("SELECT MAX(id) FROM best_history WHERE day=?", (row["day"],)).fetchone()[0]
    locks = [tuple(r) for r in conn.execute(
        "SELECT * FROM field_locks WHERE entry_id=? ORDER BY field", (row["id"],))]
    result["stamp"] = _digest(row["id"], row["revision"], row["updated_at"], changed, locks)
    return result


def _current(conn, entry_id):
    return _entry(conn, conn.execute("SELECT * FROM entries WHERE id=?", (entry_id,)).fetchone())


def _record(conn, device_id, action, reference, code):
    conn.execute("""INSERT INTO mobile_conflicts(device_id,event_at,operation,reference,reason)
                  VALUES(?,?,?,?,?)""", (device_id, _now(), action, reference, code))
    conn.execute("DELETE FROM mobile_conflicts WHERE id <= (SELECT MAX(id)-200 FROM mobile_conflicts)")


def _request_id(value):
    _require(re.fullmatch(r"[A-Za-z0-9_-]+", _string(value, 96)))
    return value


def _sync_item(conn, device_id, item):
    rid = None
    try:
        _require(isinstance(item, dict))
        rid = _request_id(item.get("request_id"))
        _require(set(item) == {"request_id", "day", "text", "timezone"})
        text = _text(_string(item["text"], 32768))
        day = _date(_string(item["day"], 10))
        zone = _string(item["timezone"], 96)
        _require(re.fullmatch(r"[A-Za-z0-9_+/-]+", zone))
        ZoneInfo(zone)
    except (ValueError, ZoneInfoNotFoundError):
        _record(conn, device_id, "sync", rid or "", "invalid_request")
        return dict(ok=False, request_id=rid, code="invalid_request", current=None)

    fingerprint = _digest(text, day, zone)
    previous = conn.execute("""SELECT * FROM mobile_receipts
        WHERE device_id=? AND request_id=?""", (device_id, rid)).fetchone()
    if previous:
        entry_id = previous["entry_id"]
        current = _current(conn, entry_id)
        if current is None or previous["fingerprint"] != fingerprint:
            code = "deleted" if current is None else "request_mismatch"
            _record(conn, device_id, "sync", rid, code)
            return dict(ok=False, request_id=rid, code=code, current=current)
    else:
        change = conn.execute("""SELECT entry_id FROM mobile_change_receipts
            WHERE device_id=? AND request_id=?""", (device_id, rid)).fetchone()
        if change:
            current = _current(conn, change["entry_id"])
            code = "request_mismatch" if current else "deleted"
            _record(conn, device_id, "sync", rid, code)
            return dict(ok=False, request_id=rid, code=code, current=current)
        # Keep desktop request IDs in their own namespace.
        row = Archive(_InTransaction(conn)).create(text, day)
        entry_id = row["id"]
        conn.execute("UPDATE entries SET source='mobile', timezone=? WHERE id=?", (zone, entry_id))
        conn.execute("INSERT INTO mobile_receipts VALUES(?,?,?,?)",
                     (device_id, rid, fingerprint, entry_id))
    return dict(ok=True, request_id=rid, id=entry_id, revision=1)


def _change(conn, device_id, action, data):
    data = data.copy()
    rid = _request_id(data.pop("request_id")) if "request_id" in data else None
    fields = {"entry_id", "revision", "stamp"}
    _require(set(data) == fields | ({"text", "day"} if action == "edit" else {"best"}))
    ident = _string(data["entry_id"], 32)
    _require(re.fullmatch(r"[0-9a-f]{32}", ident))
    _require(type(data["revision"]) is int and data["revision"] > 0)
    stamp = _string(data["stamp"], 64)
    current = _current(conn, ident)
    fingerprint = _digest(action, data)
    # Older phone clients send no request ID. Their immutable precondition and
    # canonical payload distinguish a replay from a subsequent intentional change.
    key = rid or "$" + fingerprint
    receipt = conn.execute("""SELECT fingerprint,result_stamp FROM mobile_change_receipts
        WHERE device_id=? AND request_id=?""", (device_id, key)).fetchone()
    code = None
    if not current:
        code = "deleted"
    elif receipt:
        if receipt["fingerprint"] != fingerprint:
            code = "request_mismatch"
        elif receipt["result_stamp"] != current["stamp"]:
            code = "conflict"
        else:
            return current
    elif rid and conn.execute("""SELECT 1 FROM mobile_receipts
            WHERE device_id=? AND request_id=?""", (device_id, rid)).fetchone():
        code = "request_mismatch"
    elif data["revision"] != current["revision"] or stamp != current["stamp"]:
        code = "conflict"
    if code:
        _record(conn, device_id, action, rid or ident, code)
        return _error(code, 409, current=current)
    archive = Archive(_InTransaction(conn))
    if action == "edit":
        archive.edit(ident, data["revision"], _string(data["text"], 32768), _string(data["day"], 10))
    else:
        archive.set_best(ident, data["best"])
    result = _current(conn, ident)
    conn.execute("""INSERT INTO mobile_change_receipts
        (device_id,request_id,fingerprint,entry_id,result_stamp) VALUES(?,?,?,?,?)""",
                 (device_id, key, fingerprint, ident, result["stamp"]))
    return result


def _entries(conn, day=None, q=None):
    _require((day is None or isinstance(day, str)) and (q is None or isinstance(q, str)))
    args = []
    query = "SELECT * FROM entries WHERE deleted=0"
    if day:
        query += " AND day=?"
        args.append(_date(_string(day, 10)))
    if q:
        query += " AND instr(lower(text), lower(?))>0"
        args.append(_string(q, 128))
    rows = conn.execute(query + " ORDER BY day DESC,created_at DESC LIMIT 30", args)
    return [_entry(conn, row) for row in rows]


def _reports(conn):
    return [dict(row) for row in conn.execute("""SELECT id,period,start,end,as_of,version,state
        FROM weekly_reports WHERE state='published' AND period='week'
        ORDER BY end DESC,version DESC LIMIT 12""")]


def _visible(conn, fact):
    return conn.execute("""SELECT 1 FROM entries WHERE id=? AND revision=? AND deleted=0""",
                        (fact["entry_id"], fact["revision"])).fetchone() is not None


def _report(conn, weekly, report_id):
    _require(type(report_id) is int)
    result = next((r for r in _reports(conn) if r["id"] == report_id), None)
    if not result:
        return _error("missing_entry", 404)
    row = conn.execute("SELECT snapshot_json FROM weekly_reports WHERE id=?", (report_id,)).fetchone()
    facts = [f for f in json.loads(row[0])["facts"] if result["start"] <= f["day"] <= result["as_of"]]
    stats = weekly._stats(facts, result["as_of"])
    result["stats"] = {k: stats[k] for k in ("items", "record_days", "best", "by_status",
                                             "by_category", "disputed", "unreviewed", "longest_streak")}
    result["facts"] = []
    for fact in facts[:30]:
        if _visible(conn, fact):
            item = {k: fact[k] for k in ("entry_id", "revision", "day", "text", "best")}
            result["facts"].append(dict(item, category=fact["fields"]["category"], status=fact["fields"]["status"]))
    result["truncated"] = len(result["facts"]) < len(facts)
    return result


def _years(conn):
    return [dict(row, year=int(row["start"][:4])) for row in conn.execute("""
        SELECT id,start,end,as_of,version FROM period_reports
        WHERE period='year' AND state='published' AND project_id=''
        ORDER BY end DESC,version DESC LIMIT 12""")]


def _year(conn, periods, report_id):
    from .periods import _thaw

    _require(type(report_id) is int)
    result = next((r for r in _years(conn) if r["id"] == report_id), None)
    if not result:
        return _error("missing_entry", 404)
    row = periods._row(conn, report_id)
    facts = [f for f in _thaw(conn, row) if row["start"] <= f["day"] <= row["as_of"]]
    stats = periods.weekly._stats(facts, row["as_of"])
    representatives = {}
    filtered = False
    for fact in facts:
        if not _visible(conn, fact):
            filtered = True
            continue
        month = fact["day"][:7]
        selected = representatives.get(month)
        if not selected or (fact["best"] and not selected["best"]):
            slide = {k: fact[k] for k in ("day", "text", "best", "entry_id", "revision")}
            representatives[month] = dict(slide, category=fact["fields"]["category"])
    slides = [representatives[m] for m in sorted(representatives)[:12]]
    return dict(result, slides=slides, filtered=filtered, truncated=len(slides) < len(facts),
                stats={k: stats[k] for k in ("items", "record_days", "best")})


def _differences(conn, weekly):
    result = []
    for (ident,) in conn.execute("SELECT d.id" + OPEN_DIFFS + " ORDER BY r.day DESC,d.id DESC LIMIT 30"):
        row = weekly._difference(conn, ident)
        item = {k: row[k] for k in ("id", "day", "entry_id", "field", "source", "evidence")}
        result.append(dict(item, old_value=json.loads(row["old_json"]), new_value=json.loads(row["new_json"]),
                           state=weekly._difference_state(conn, row)))
    return result


class Mobile:
    """One optional loopback listener, controlled only through desktop actions."""
    def __init__(self, journal, *, origin=None, port=8791, web_dir=None):
        _validate(origin, port, journal.demo)
        self.journal = journal
        self.origin = origin or None
        self.port = port
        self.web_dir = Path(web_dir or ROOT / "web" / "mobile").resolve()
        self.secure = bool(self.origin and self.origin.startswith("https://"))
        self.cookie = ("__Host-" if self.secure else "") + "KeepAWin-" + _digest(origin)[:12]
        self.lock = Lock()
        self.readers = set()
        self.pairing = None
        self.ready = False
        self.server = self.thread = None
        self.app = self._application()

    def initialize(self):
        if not self.origin:
            return
        with self.journal.db.transaction(write=True) as conn:
            for statement in SCHEMA:
                conn.execute(statement)
        # Restoring a backup creates a new DPAPI envelope. Old devices must pair again.
        self.envelope = sha256(self.journal.db.key_path.read_bytes()).hexdigest()
        self.signing_key = secrets.token_bytes(32)
        self.ready = True

    def start(self):
        if not self.origin:
            return
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as listener:
            if hasattr(socket, "SO_EXCLUSIVEADDRUSE"):
                listener.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
            listener.bind(("127.0.0.1", self.port))
            self.initialize()
            config = uvicorn.Config(self.app, host="127.0.0.1", port=self.port, proxy_headers=False,
                                    access_log=False, log_config=None, ws="none", lifespan="off",
                                    timeout_graceful_shutdown=20)
            self.server = uvicorn.Server(config)
            # Give the server its own handle. The caller keeps no bound socket after startup.
            self.thread = Thread(target=self.server.run, kwargs={"sockets": [listener.dup()]},
                                 name="KeepAWin-mobile", daemon=True)
            self.thread.start()
            deadline = time.monotonic() + 5
            while not self.server.started:
                if not self.thread.is_alive() or time.monotonic() > deadline:
                    self.stop()
                    raise RuntimeError("mobile_start_failed")
                time.sleep(0.01)

    def stop(self):
        with self.lock:
            self.ready = False
            self.pairing = None
            # Interrupt incomplete uploads only. Let any started transaction finish.
            for reader in self.readers:
                reader.get_loop().call_soon_threadsafe(reader.cancel)
        if self.server:
            self.server.should_exit = True
            self.thread.join()
            self.server = self.thread = None

    def routes(self):
        return {"mobile_status": self.status, "mobile_pair": self.issue, "mobile_revoke": self.revoke}

    def status(self):
        devices = []
        with self.journal.db.transaction() as conn:
            if conn.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='mobile_devices'").fetchone():
                for d in conn.execute("SELECT * FROM mobile_devices ORDER BY created_at DESC"):
                    devices.append(dict(device_id=d["device_id"], name=d["name"], write=bool(d["can_write"]),
                                        created_at=d["created_at"], revoked=bool(d["revoked"]),
                                        expired=d["expires_at"] <= time.time()))
        return dict(enabled=self.ready, origin=self.origin, port=self.port, devices=devices)

    def issue(self, write=False):
        if not self.ready:
            raise ValueError("disabled")
        _require(type(write) is bool)
        code = f"{secrets.randbelow(10**10):010d}"
        with self.lock:
            self.pairing = dict(digest=_digest(code), expires=time.monotonic() + PAIR_SECONDS,
                                write=write, attempts=5)
        return dict(code=code, expires_in=PAIR_SECONDS, origin=self.origin)

    def revoke(self, device_id):
        _string(device_id, 32)
        with self.journal.db.transaction(write=True) as conn:
            if not conn.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='mobile_devices'").fetchone():
                raise ValueError("disabled")
            changed = conn.execute("UPDATE mobile_devices SET revoked=1 WHERE device_id=?", (device_id,))
            _require(changed.rowcount == 1)
        return {"ok": True}

    def _credential(self, secret, user):
        return _digest(secret, user, self.origin, self.envelope)

    def _token(self, device_id, expires):
        msg = f"{device_id}.{expires}".encode()
        signature = hmac.new(self.signing_key, msg, sha256).hexdigest()
        return f"{expires}.{signature}"

    def _session(self, conn, device):
        return dict(token=self._token(device["device_id"], int(time.time()) + SESSION_SECONDS),
                    device_id=device["device_id"], write=bool(device["can_write"]), name=device["name"],
                    today=date.today().isoformat(), demo=self.journal.demo,
                    pending_count=conn.execute("SELECT COUNT(*)" + OPEN_DIFFS).fetchone()[0])

    def _pair(self, conn, user, code, name):
        name = _string(name, 48).strip()
        _require(name and isinstance(code, str))
        with self.lock:
            pair = self.pairing
            if not pair or pair["expires"] <= time.monotonic() or not pair["attempts"]:
                return _error("unauthorized", 401)
            pair["attempts"] -= 1
            if not secrets.compare_digest(_digest(code), pair["digest"]):
                return _error("unauthorized", 401)
            self.pairing = None
        secret = secrets.token_urlsafe(32)
        ident = uuid4().hex
        conn.execute("""INSERT INTO mobile_devices(device_id,name,credential,can_write,created_at,expires_at)
                      VALUES(?,?,?,?,?,?)""", (ident, name, self._credential(secret, user),
                                               pair["write"], _now(), int(time.time()) + DEVICE_SECONDS))
        device = conn.execute("SELECT * FROM mobile_devices WHERE device_id=?", (ident,)).fetchone()
        response = JSONResponse(self._session(conn, device))
        response.set_cookie(self.cookie, secret, max_age=DEVICE_SECONDS, secure=self.secure,
                            httponly=True, samesite="strict", path="/")
        return response

    def _authorized(self, device, token):
        if not device or not re.fullmatch(r"[0-9]{10}\.[a-f0-9]{64}", token):
            return False
        expires = int(token.split(".")[0])
        return expires > time.time() and secrets.compare_digest(token, self._token(device["device_id"], expires))

    async def _read(self, request):
        with self.lock:
            if not self.ready:
                raise ClientDisconnect()
            reader = asyncio.create_task(request.json())
            self.readers.add(reader)
        try:
            async with asyncio.timeout(BODY_SECONDS):
                return await reader
        except asyncio.CancelledError:
            if not self.ready:
                raise ClientDisconnect() from None
            raise
        finally:
            with self.lock:
                self.readers.discard(reader)

    def _dispatch(self, action, params, secret, token, user):
        write = action in WRITES
        with self.journal.db.transaction(write=write or action == "pair") as conn:
            if action == "pair":
                return self._pair(conn, user, **params)
            device = conn.execute("""SELECT * FROM mobile_devices
                WHERE credential=? AND revoked=0 AND expires_at>?""",
                                  (self._credential(secret, user), time.time())).fetchone()
            if not device:
                return _error("unauthorized", 401)
            if action == "session":
                _require(not params)
                return self._session(conn, device)
            if not self._authorized(device, token):
                return _error("unauthorized", 401)
            if write and not device["can_write"]:
                return _error("read_only", 403)
            ident = device["device_id"]
            if action == "sync":
                items = params.get("items")
                _require(len(params) == 1 and isinstance(items, list) and 1 <= len(items) <= 20)
                result = {"results": [_sync_item(conn, ident, item) for item in items]}
            elif action in {"edit", "best"}:
                result = _change(conn, ident, action, params)
            elif action == "entries":
                return _entries(conn, **params)
            elif action == "reports" and not params:
                return _reports(conn)
            elif action == "report":
                return _report(conn, self.journal.weekly, **params)
            elif action in {"years", "year"}:
                periods = getattr(self.journal, "periods", None)
                if periods is None or not conn.execute(
                        "SELECT 1 FROM sqlite_master WHERE type='table' AND name='period_reports'").fetchone():
                    return _error("not_available", 404)
                if action == "years":
                    _require(not params)
                    return _years(conn)
                return _year(conn, periods, **params)
            elif action == "differences" and not params:
                return _differences(conn, self.journal.weekly)
            else:
                return _error("invalid_request", 404)
        self.journal.wake.set()
        return result

    def _application(self):
        app = FastAPI(docs_url=None, redoc_url=None, openapi_url=None, redirect_slashes=False)

        @app.middleware("http")
        async def boundary(request: Request, call_next):
            h = request.headers
            post = request.method == "POST"
            if (not self.ready or not request.client or request.client.host != "127.0.0.1"
                    or h.getlist("host") != [self.origin.split("://")[1]]
                    or (post or "origin" in h) and h.getlist("origin") != [self.origin]
                    or h.get("sec-fetch-site", "same-origin") not in {"same-origin", "none"}
                    or self.secure and (len(h.getlist("tailscale-user-login")) != 1
                                        or not h["tailscale-user-login"].strip())):
                return _error("forbidden", 403)
            if post:
                if (h.get("content-type", "").split(";")[0].strip() != "application/json"
                        or "transfer-encoding" in h or len(h.getlist("content-length")) != 1):
                    return _error("forbidden", 403)
                length = h["content-length"]
                if not re.fullmatch(r"[0-9]{1,8}", length) or int(length) > 1024 * 1024:
                    return _error("entry_too_large", 413)
            response = await call_next(request)
            response.headers.update({
                "Cache-Control": "no-store",
                "Content-Security-Policy": "default-src 'self'; style-src 'self' 'unsafe-inline'; "
                                           "img-src 'self' data:; connect-src 'self'; object-src 'none'; "
                                           "base-uri 'none'; frame-ancestors 'none'; form-action 'none'",
                "Referrer-Policy": "no-referrer", "X-Content-Type-Options": "nosniff",
                "X-Frame-Options": "DENY", "Cross-Origin-Resource-Policy": "same-origin",
            })
            return response

        @app.post("/api/{action}")
        async def dispatch(action: str, request: Request):
            try:
                params = await self._read(request)
                if not self.ready:
                    return _error("disabled", 503)
                _require(isinstance(params, dict))
                h = request.headers
                return await run_in_threadpool(self._dispatch, action, params,
                                               request.cookies.get(self.cookie, ""), h.get("x-keepawin", ""),
                                               h.get("tailscale-user-login", "") if self.secure else "")
            except (ClientDisconnect, TimeoutError):
                return _error("invalid_request", 408)
            except (KeyError, TypeError, ValueError, RecursionError, OverflowError):
                return _error("invalid_request", 400)
            except (OSError, StorageError):
                return _error("storage_error", 503)

        @app.get("/")
        @app.get("/{asset}")
        def static(asset: str = "index.html"):
            if asset not in ASSETS:
                return _error("invalid_request", 404)
            path = (self.web_dir / asset).resolve()
            if path.parent != self.web_dir or not path.is_file():
                return _error("invalid_request", 404)
            return FileResponse(path, media_type=ASSETS[asset])

        return app
