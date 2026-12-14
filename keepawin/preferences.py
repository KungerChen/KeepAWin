from datetime import datetime, time, timedelta
from hashlib import sha256
from ipaddress import ip_address
import re
from uuid import uuid4

from .channels import Channels
from .db import _dpapi
from .notify import DeliveryFailed, Notifications, RELAY_CHANNELS, SMTPAdapter, WindowsToastAdapter, _recipient
from .weekly import _now, _stamp


_SCHEMA = """CREATE TABLE IF NOT EXISTS notification_preferences (
    id INTEGER PRIMARY KEY CHECK(id=1),
    daily INTEGER NOT NULL DEFAULT 0,
    remind_at TEXT NOT NULL DEFAULT '20:00',
    desktop INTEGER NOT NULL DEFAULT 0,
    email INTEGER NOT NULL DEFAULT 0,
    recipient TEXT NOT NULL DEFAULT '',
    host TEXT NOT NULL DEFAULT '',
    port INTEGER NOT NULL DEFAULT 587,
    username TEXT NOT NULL DEFAULT '',
    password BLOB,
    binding TEXT,
    generation INTEGER NOT NULL DEFAULT 0,
    test_state TEXT NOT NULL DEFAULT 'idle',
    test_token TEXT,
    test_until TEXT,
    test_receipt TEXT
)"""
_FIELDS = {"daily", "time", "desktop", "email", "recipient", "host", "port", "username", "password"}
_SERVER_FIELDS = {"configured", "verified"}


def _server(value):
    if not isinstance(value, str):
        raise ValueError("bad_settings")
    host = value.strip().lower()
    if not host:
        return ""
    try:
        address = ip_address(host)
    except ValueError:
        if not re.fullmatch(r"(?=.{1,253}$)[a-z0-9-]+(?:\.[a-z0-9-]+)*\.?", host):
            raise ValueError("bad_settings") from None
        return host.removesuffix(".")
    if getattr(address, "scope_id", None):
        raise ValueError("bad_settings")
    return address.compressed


def _reminder_time(value):
    if not isinstance(value, str) or not re.fullmatch(r"[0-9]{2}:[0-9]{2}", value):
        raise ValueError("bad_settings")
    try:
        time.fromisoformat(value)
    except ValueError:
        raise ValueError("bad_settings") from None
    return value


def _clean_address(value):
    if value == "":
        return value
    try:
        return _recipient("smtp", value)
    except ValueError:
        raise ValueError("invalid_email") from None


class Preferences:
    def __init__(self, db, copy: dict, base_url: str, *, demo=False):
        self.db = db
        self.copy = copy
        self.base_url = base_url.rstrip("/")
        self.demo = demo
        self.notifications = Notifications(db)
        self.channels = Channels(db, demo=demo)

    def _binding(self):
        # Restore wraps the archive key anew. A copied preferences row has the old binding.
        return sha256(self.db.key_path.read_bytes()).hexdigest()

    @staticmethod
    def _get(conn):
        return dict(conn.execute("SELECT * FROM notification_preferences WHERE id=1").fetchone())

    @staticmethod
    def _cancel(conn, clause, *, code="disabled"):
        conn.execute(
            f"""UPDATE weekly_notifications SET state='cancelled',next_at=NULL,error_code=?
                WHERE state IN ('queued','failed') AND {clause}""", (code,),
        )

    def _reset_restored(self, conn, row, binding):
        if row["binding"] is None or row["binding"] == binding:
            return row
        self._cancel(conn, "channel='smtp'", code="restored_receipt_unverified")
        conn.execute(
            """UPDATE notification_preferences SET password=NULL,binding=NULL,email=0,generation=generation+1,
                       test_state='idle',test_token=NULL,test_until=NULL,test_receipt=NULL WHERE id=1"""
        )
        return self._get(conn)

    def initialize(self):
        self.notifications.initialize()
        self.channels.initialize()
        binding = self._binding()
        with self.db.transaction(write=True) as conn:
            conn.execute(_SCHEMA)
            conn.execute("INSERT OR IGNORE INTO notification_preferences(id) VALUES(1)")
            self._reset_restored(conn, self._get(conn), binding)

    @staticmethod
    def _configured(row, binding):
        return bool(
            row["binding"] == binding and row["host"] and row["recipient"]
            and (not row["username"] or row["password"] is not None)
        )

    def _view(self, row, binding):
        configured = self._configured(row, binding)
        verified = configured and row["test_state"] == "sent"
        return {
            "daily": bool(row["daily"]), "time": row["remind_at"],
            "desktop": bool(row["desktop"]), "email": bool(row["email"] and verified),
            "recipient": row["recipient"], "host": row["host"], "port": row["port"],
            "username": row["username"], "configured": configured, "verified": verified,
        }

    def read(self):
        binding = self._binding()
        with self.db.transaction() as conn:
            return self._view(self._get(conn), binding)

    def save(self, **options):
        if options.keys() - _FIELDS - _SERVER_FIELDS:
            raise ValueError("bad_settings")
        for field in ("daily", "desktop", "email"):
            if field in options and type(options[field]) is not bool:
                raise ValueError("bad_settings")
        binding = self._binding()
        with self.db.transaction(write=True) as conn:
            row = self._reset_restored(conn, self._get(conn), binding)
            daily = options.get("daily", bool(row["daily"]))
            desktop = options.get("desktop", bool(row["desktop"]))
            remind_at = _reminder_time(options.get("time", row["remind_at"]))
            host = _server(options.get("host", row["host"]))
            port = options.get("port", row["port"])
            if type(port) is not int or not 1 <= port <= 65535:
                raise ValueError("bad_settings")
            username = options.get("username", row["username"])
            if not isinstance(username, str) or len(username) > 320 or any(c in username for c in "\r\n\x00"):
                raise ValueError("bad_settings")
            username = username.strip()
            recipient = _clean_address(options.get("recipient", row["recipient"]))

            transport_changed = (host, port, username) != (row["host"], row["port"], row["username"])
            password_value = options.get("password", "")
            password = None if transport_changed else row["password"]
            if password_value is None or not host:
                password = None
            elif not isinstance(password_value, str) or len(password_value) > 4096 or "\x00" in password_value:
                raise ValueError("bad_settings")
            elif password_value:
                try:
                    password = _dpapi(password_value.encode("utf-8"))
                except OSError:
                    raise ValueError("bad_settings") from None

            destination_changed = transport_changed or recipient != row["recipient"] or password != row["password"]
            smtp_options = {"host", "port", "username", "recipient", "password"}
            saved_binding = binding if host and (row["binding"] == binding or options.keys() & smtp_options) else None
            test_state = "idle" if destination_changed else row["test_state"]
            verified = test_state == "sent" and saved_binding == binding
            email = options.get("email", bool(row["email"])) and verified
            if not daily or remind_at != row["remind_at"]:
                self._cancel(conn, "kind='daily'")
            if not desktop:
                self._cancel(conn, "channel='windows'")
            if destination_changed or not email:
                self._cancel(conn, "channel='smtp'")
            if destination_changed:
                conn.execute(
                    """UPDATE notification_preferences SET generation=generation+1,test_state='idle',
                               test_token=NULL,test_until=NULL,test_receipt=NULL WHERE id=1"""
                )
            conn.execute(
                """UPDATE notification_preferences SET daily=?,remind_at=?,desktop=?,email=?,
                           recipient=?,host=?,port=?,username=?,password=?,binding=? WHERE id=1""",
                (daily, remind_at, desktop, email, recipient, host, port, username, password, saved_binding),
            )
            return self._view(self._get(conn), binding)

    @staticmethod
    def _smtp(row):
        username = row["username"]
        try:
            sender = _recipient("smtp", username) if username else row["recipient"]
        except ValueError:
            sender = row["recipient"]
        try:
            password = _dpapi(row["password"], unwrap=True).decode("utf-8") if username else None
        except (OSError, UnicodeError):
            raise DeliveryFailed("smtp_not_configured") from None
        return SMTPAdapter(
            row["host"], sender=sender, verified_recipients=(row["recipient"],), enabled=True,
            port=row["port"], security="ssl" if row["port"] == 465 else "starttls",
            username=username or None, password=password,
        )

    @staticmethod
    def _test_result(state, *, error_code=None, receipt=None):
        return {"ok": state == "sent", "state": state, "error_code": error_code, "receipt": receipt}

    def test_email(self):
        if self.demo:
            return self._test_result("disabled", error_code="demo_no_send")
        binding = self._binding()
        now = _now()
        stamp = _stamp(now)
        with self.db.transaction(write=True) as conn:
            row = self._reset_restored(conn, self._get(conn), binding)
            state = row["test_state"]
            if not self._configured(row, binding):
                return self._test_result("failed", error_code="bad_settings")
            if state == "sent":
                return self._test_result("sent", receipt=row["test_receipt"])
            if state == "sending" and row["test_until"] <= stamp:
                conn.execute(
                    """UPDATE notification_preferences SET test_state='unknown',test_until=NULL,
                               test_token=NULL WHERE id=1"""
                )
                state = "unknown"
            if state in {"sending", "unknown"}:
                return self._test_result(state, error_code="receipt_unknown")
            token = uuid4().hex
            conn.execute(
                """UPDATE notification_preferences SET test_state='sending',test_until=?,test_token=?
                   WHERE id=1""", (_stamp(now + timedelta(minutes=2)), token),
            )
        receipt = None
        try:
            adapter = self._smtp(row)
            adapter(row["recipient"], {
                "title": self.copy["notificationTitle"], "body": self.copy["test_mail_body"],
            })
        except DeliveryFailed:
            state, code = "failed", "delivery_failed"
        except Exception:
            state, code = "unknown", "receipt_unknown"
        else:
            state, code, receipt = "sent", None, "smtp_accepted"
        with self.db.transaction(write=True) as conn:
            changed = conn.execute(
                """UPDATE notification_preferences SET test_state=?,test_until=NULL,test_token=NULL,
                           test_receipt=? WHERE id=1 AND test_token=? AND generation=? AND binding=?""",
                (state, receipt, token, row["generation"], binding),
            ).rowcount
            if not changed:
                return self._test_result("unknown", error_code="receipt_unknown")
        return self._test_result(state, error_code=code, receipt=receipt)

    @staticmethod
    def _channels(options):
        channels = {}
        if options["desktop"]:
            channels["windows"] = "local"
        if options["email"]:
            channels["smtp"] = options["recipient"]
        return channels

    def _on_report_published(self, conn, report_id, kind, table):
        if self.demo:
            return []
        channels = self._channels(self._view(self._get(conn), self._binding()))
        relay = self.channels.routes(conn)
        if not channels and not relay:
            return []
        report = conn.execute(
            f"SELECT id,state,period,start,end,signature FROM {table} WHERE id=?", (report_id,),
        ).fetchone()
        if report is None:
            raise KeyError(report_id)
        if report["state"] != "published":
            raise ValueError("report_not_published")
        period, target = report["period"], str(report["id"])
        tasks = [
            self.notifications._enqueue(conn, kind, target, channel, recipient, None, report=report)
            for channel, recipient in channels.items()
        ]
        tasks.extend(
            self.notifications._enqueue(
                conn, kind, target, channel, recipient, None, relay=(generation, period), report=report,
            )
            for channel, (recipient, generation) in self.channels.routes(conn, period).items()
        )
        return tasks

    def on_published(self, conn, report_id):
        return self._on_report_published(conn, report_id, "report", "weekly_reports")

    def on_period_published(self, conn, report_id):
        return self._on_report_published(conn, report_id, "period_report", "period_reports")

    def report(self, report_id):
        if self.demo:
            return []
        with self.db.transaction(write=True) as conn:
            return self.on_published(conn, report_id)

    def _message(self, task):
        kind = task["kind"]
        body_key = {"daily": "dailyReminder", "report": "reportReady", "period_report": "periodReportReady"}[kind]
        message = {"title": self.copy["notificationTitle"], "body": self.copy[body_key]}
        if task["channel"] == "windows":
            if kind == "daily":
                path = "/"
            else:
                page = "periods" if kind == "period_report" else "weekly"
                path = f"/#/{page}?id={task['target']}"
            message["url"] = self.base_url + path
        return message

    def _send_windows(self, recipient, message):
        if not self.read()["desktop"]:
            raise DeliveryFailed("channel_unavailable")
        return WindowsToastAdapter()(recipient, message)

    def _send_smtp(self, recipient, message):
        binding = self._binding()
        with self.db.transaction() as conn:
            row = self._get(conn)
        options = self._view(row, binding)
        if not options["email"] or options["recipient"] != recipient:
            raise DeliveryFailed("channel_unavailable")
        return self._smtp(row)(recipient, message)

    def _delivery_rejection(self, task, now):
        local = datetime.now().astimezone() if now is None else now
        today = local.date().isoformat()
        binding = self._binding()
        with self.db.transaction() as conn:
            if task["channel"] in RELAY_CHANNELS:
                return self.channels.rejection(conn, task)
            options = self._view(self._get(conn), binding)
            if self._channels(options).get(task["channel"]) != task["recipient"]:
                return "disabled"
            if task["kind"] == "daily":
                if task["target"] != today:
                    return "reminder_expired"
                if not options["daily"] or local.strftime("%H:%M") < options["time"]:
                    return "disabled"
                if self.notifications._recorded(conn, today):
                    return "already_recorded"
        return None

    def tick(self, now=None):
        if self.demo:
            return {}
        local = datetime.now().astimezone() if now is None else now
        _now(local)
        today = local.date().isoformat()
        binding = self._binding()
        with self.db.transaction(write=True) as conn:
            options = self._view(self._get(conn), binding)
            channels = self._channels(options)
            relay_channels = self.channels.routes(conn)
            if (
                options["daily"] and channels and local.strftime("%H:%M") >= options["time"]
                and not self.notifications._recorded(conn, today)
            ):
                for channel, recipient in channels.items():
                    task = self.notifications._enqueue(conn, "daily", today, channel, recipient, local, True)
                    if task["state"] == "cancelled" and task["error_code"] == "disabled" and not task["attempts"]:
                        conn.execute(
                            """UPDATE weekly_notifications SET state='queued',next_at=?,error_code=NULL
                               WHERE id=?""", (_stamp(_now(local)), task["id"]),
                        )
        adapters = {"windows": self._send_windows, "smtp": self._send_smtp}
        enabled = {channel: adapters[channel] for channel in channels}
        enabled.update({channel: self.channels.send for channel in relay_channels})
        return self.notifications.deliver(
            enabled, self._message, now=local, today=today,
            before_send=lambda task: self._delivery_rejection(task, now),
        )
