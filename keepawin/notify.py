from datetime import timedelta
from email.message import EmailMessage
from email.utils import parseaddr
import json
import os
from pathlib import Path
import re
import smtplib
import ssl
import subprocess
from urllib.parse import urlsplit
from uuid import uuid4

from .weekly import _date, _now, _stamp


_SCHEMA = """CREATE TABLE IF NOT EXISTS weekly_notifications (
    id INTEGER PRIMARY KEY, kind TEXT NOT NULL, channel TEXT NOT NULL, recipient TEXT NOT NULL,
    target TEXT NOT NULL, skip_if_recorded INTEGER NOT NULL DEFAULT 0, state TEXT NOT NULL,
    attempts INTEGER NOT NULL DEFAULT 0, next_at TEXT, lease TEXT, lease_until TEXT,
    error_code TEXT, receipt TEXT, created_at TEXT NOT NULL, completed_at TEXT,
    UNIQUE(kind,channel,recipient,target)
)"""
_RESTORE_SCHEMA = """CREATE TABLE IF NOT EXISTS weekly_notification_restore (
    id INTEGER PRIMARY KEY CHECK(id=1), last_report_id INTEGER NOT NULL, local_day TEXT NOT NULL
)"""
RELAY_CHANNELS = ("webpush", "wechat", "sms")
_REPORT_TABLES = {"report": "weekly_reports", "period_report": "period_reports"}
_RELAY_QUEUE_SCHEMA = """CREATE TABLE IF NOT EXISTS notification_relay_queue (
    notification_id INTEGER PRIMARY KEY REFERENCES weekly_notifications(id),
    request_id TEXT NOT NULL UNIQUE, generation TEXT NOT NULL, period TEXT NOT NULL
)"""
_PERIOD_RESTORE_SCHEMA = """CREATE TABLE IF NOT EXISTS notification_period_restore (
    id INTEGER PRIMARY KEY CHECK(id=1), last_report_id INTEGER NOT NULL
)"""
_FAILURE_CODES = {
    "message_invalid", "channel_unavailable", "windows_unavailable", "windows_disabled",
    "smtp_not_configured", "recipient_refused", "smtp_rejected", "smtp_connect_failed",
    "delivery_failed", "permission_denied", "revoked", "fee_unconfirmed", "unavailable",
}
_UNKNOWN_CODES = {"smtp_receipt_unknown", "windows_receipt_unknown", "receipt_unknown"}


class DeliveryFailed(Exception):
    pass


class ReceiptUnknown(Exception):
    pass


class DeliveryCancelled(Exception):
    pass


def _recipient(channel, recipient):
    if channel == "windows" and recipient == "local":
        return recipient
    if channel in RELAY_CHANNELS and isinstance(recipient, str) and re.fullmatch(r"[A-Za-z0-9._~-]{1,128}", recipient):
        return recipient
    if channel == "smtp" and isinstance(recipient, str) and "\r" not in recipient and "\n" not in recipient:
        clean = recipient.strip()
        name, address = parseaddr(clean)
        if not name and address == clean and "@" in address:
            return clean
    raise ValueError("invalid_notification_recipient")


class Notifications:
    def __init__(self, db):
        self.db = db

    def initialize(self):
        with self.db.transaction(write=True) as conn:
            conn.execute(_SCHEMA)
            conn.execute(_RESTORE_SCHEMA)
            conn.execute(_PERIOD_RESTORE_SCHEMA)
            conn.execute(_RELAY_QUEUE_SCHEMA)
            conn.execute(
                """CREATE INDEX IF NOT EXISTS weekly_notification_queue
                   ON weekly_notifications(state,next_at,channel)"""
            )

    @staticmethod
    def _view(row):
        result = dict(row)
        result.pop("lease")
        result.pop("lease_until")
        result.pop("request_id", None)
        result.pop("generation", None)
        result.pop("period", None)
        result["skip_if_recorded"] = bool(result["skip_if_recorded"])
        return result

    def _enqueue(
        self, conn, kind, target, channel, recipient, now, skip_if_recorded=False, *, relay=None, report=None,
    ):
        recipient = _recipient(channel, recipient)
        if channel in RELAY_CHANNELS and relay is None:
            raise ValueError("relay_authorization_required")
        table = _REPORT_TABLES.get(kind)
        if table:
            if report is None:
                report = conn.execute(
                    f"SELECT id,state,period,start,end,signature FROM {table} WHERE id=?", (target,),
                ).fetchone()
            if report is None:
                raise KeyError(target)
            if report["state"] != "published":
                raise ValueError("report_not_published")
            target = str(report["id"])
            prior = conn.execute(
                f"""SELECT n.* FROM {table} r JOIN weekly_notifications n
                       ON n.kind=? AND n.channel=? AND n.recipient=? AND n.target=CAST(r.id AS TEXT)
                   WHERE r.period=? AND r.start=? AND r.end=? AND r.signature=? AND n.state<>'cancelled'
                   ORDER BY n.id LIMIT 1""",
                (kind, channel, recipient, report["period"], report["start"], report["end"], report["signature"]),
            ).fetchone()
            if prior is not None:
                return self._view(prior)
        stamp = _stamp(_now(now))
        restore = conn.execute(
            "SELECT last_report_id,local_day FROM weekly_notification_restore WHERE id=1"
        ).fetchone()
        restored_target = False
        if restore is not None:
            if table:
                watermark = restore["last_report_id"]
                if kind == "period_report":
                    period_restore = conn.execute(
                        "SELECT last_report_id FROM notification_period_restore WHERE id=1"
                    ).fetchone()
                    watermark = period_restore["last_report_id"] if period_restore else 0
                restored_target = report["id"] <= watermark or report["end"] <= restore["local_day"]
            else:
                restored_target = target <= restore["local_day"]
        state, next_at, error_code = (
            ("paused", None, "restored_receipt_unverified") if restored_target
            else ("queued", stamp, None)
        )
        conn.execute(
            """INSERT OR IGNORE INTO weekly_notifications(
                kind,channel,recipient,target,skip_if_recorded,state,next_at,created_at,error_code)
               VALUES(?,?,?,?,?,?,?,?,?)""",
            (kind, channel, recipient, target, int(skip_if_recorded), state, next_at, stamp, error_code),
        )
        row = conn.execute(
            """SELECT * FROM weekly_notifications WHERE kind=? AND channel=? AND recipient=? AND target=?""",
            (kind, channel, recipient, target),
        ).fetchone()
        if relay is not None:
            generation, period = relay
            conn.execute(
                """INSERT OR IGNORE INTO notification_relay_queue(notification_id,request_id,generation,period)
                   VALUES(?,?,?,?)""", (row["id"], uuid4().hex, generation, period),
            )
        return self._view(row)

    def enqueue_report(self, report_id, channel, recipient="local", *, now=None):
        with self.db.transaction(write=True) as conn:
            return self._enqueue(conn, "report", report_id, channel, recipient, now)

    def enqueue_reminder(
        self, today, channel, recipient="local", *, enabled=False, skip_if_recorded=True, now=None,
    ):
        target = _date(today).isoformat()
        recipient = _recipient(channel, recipient)
        with self.db.transaction(write=True) as conn:
            if not enabled:
                conn.execute(
                    """UPDATE weekly_notifications SET state='cancelled',next_at=NULL,
                               error_code='disabled'
                       WHERE kind='daily' AND target=? AND channel=? AND recipient=?
                               AND state IN ('queued','failed')""", (target, channel, recipient),
                )
                return None
            if skip_if_recorded and self._recorded(conn, target):
                return None
            row = self._enqueue(conn, "daily", target, channel, recipient, now, skip_if_recorded)
            if row["state"] == "cancelled" and row["error_code"] == "disabled":
                conn.execute(
                    """UPDATE weekly_notifications SET state='queued',next_at=?,error_code=NULL
                       WHERE id=?""", (_stamp(_now(now)), row["id"]),
                )
                return self._view(conn.execute(
                    "SELECT * FROM weekly_notifications WHERE id=?", (row["id"],)
                ).fetchone())
            return row

    @staticmethod
    def _recorded(conn, day):
        return conn.execute(
            "SELECT 1 FROM entries WHERE deleted=0 AND day=? LIMIT 1", (day,)
        ).fetchone() is not None

    def _claim(self, now, today, channels):
        stamp = _stamp(now)
        with self.db.transaction(write=True) as conn:
            conn.execute(
                """UPDATE weekly_notifications SET state='unknown',lease=NULL,lease_until=NULL,
                           next_at=NULL,error_code='receipt_unknown'
                   WHERE state='sending' AND lease_until <= ?""", (stamp,),
            )
            conn.execute(
                """UPDATE weekly_notifications SET state='cancelled',next_at=NULL,
                           error_code='reminder_expired'
                   WHERE kind='daily' AND target < ? AND state IN ('queued','failed')""", (today,),
            )
            conn.execute(
                """UPDATE weekly_notifications SET state='cancelled',next_at=NULL,
                           error_code='already_recorded'
                   WHERE kind='daily' AND target=? AND skip_if_recorded=1 AND state IN ('queued','failed')
                       AND EXISTS(SELECT 1 FROM entries e WHERE e.deleted=0 AND e.day=?)""",
                (today, today),
            )
            if not channels:
                return None
            placeholders = ",".join("?" for _ in channels)
            row = conn.execute(
                f"""SELECT * FROM weekly_notifications
                    WHERE state IN ('queued','failed') AND next_at<=?
                        AND (kind!='daily' OR target=?) AND channel IN ({placeholders})
                    ORDER BY next_at,id LIMIT 1""", (stamp, today, *channels),
            ).fetchone()
            if row is None:
                return None
            lease = uuid4().hex
            conn.execute(
                """UPDATE weekly_notifications SET state='sending',lease=?,lease_until=?,
                       attempts=attempts+1,error_code=NULL WHERE id=?""",
                (lease, _stamp(now + timedelta(minutes=5)), row["id"]),
            )
            claimed = {**dict(row), "lease": lease, "attempts": row["attempts"] + 1}
            if row["channel"] in RELAY_CHANNELS:
                relay = conn.execute(
                    "SELECT request_id,generation,period FROM notification_relay_queue WHERE notification_id=?",
                    (row["id"],),
                ).fetchone()
                if relay:
                    claimed.update(dict(relay))
            return claimed

    def _result(self, row, state, now, *, error_code=None, receipt=None, attempted=True):
        next_at = None
        if state == "failed" and row["channel"] not in RELAY_CHANNELS and row["attempts"] < 3:
            next_at = _stamp(now + timedelta(minutes=5 * 3 ** (row["attempts"] - 1)))
        with self.db.transaction(write=True) as conn:
            conn.execute(
                """UPDATE weekly_notifications SET state=?,next_at=?,error_code=?,receipt=?,
                       completed_at=?,attempts=attempts-?,lease=NULL,lease_until=NULL
                   WHERE id=? AND state='sending' AND lease=?""",
                (
                    state, next_at, error_code, receipt, _stamp(now), int(not attempted),
                    row["id"], row["lease"],
                ),
            )

    def deliver(self, adapters, message_factory, *, now=None, limit=20, today=None, before_send=None):
        if not isinstance(limit, int) or isinstance(limit, bool) or limit < 1:
            raise ValueError("invalid_limit")
        instant = _now(now)
        day = _date(today).isoformat() if today is not None else instant.astimezone().date().isoformat()
        counts = {}
        for _ in range(limit):
            row = self._claim(instant, day, tuple(adapters))
            if row is None:
                break
            channel = row["channel"]
            safe = {key: row[key] for key in ("kind", "channel", "target", "id")}
            delivery = {**safe, "recipient": row["recipient"]}
            if channel in RELAY_CHANNELS:
                delivery.update({key: row.get(key) for key in ("request_id", "generation", "period", "lease")})
            error_code = "message_invalid"
            try:
                message = message_factory(safe)
                error_code = "channel_unavailable"
                rejection = before_send(delivery) if before_send else None
            except Exception:
                self._result(row, "failed", _now(now), error_code=error_code)
                counts["failed"] = counts.get("failed", 0) + 1
                continue
            if rejection:
                self._result(row, "cancelled", _now(now), error_code=rejection, attempted=False)
                counts["cancelled"] = counts.get("cancelled", 0) + 1
                continue
            try:
                recipient = delivery if channel in RELAY_CHANNELS else row["recipient"]
                receipt = adapters[channel](recipient, message)
            except DeliveryCancelled:
                self._result(row, "cancelled", _now(now), error_code="disabled", attempted=False)
                counts["cancelled"] = counts.get("cancelled", 0) + 1
            except DeliveryFailed as exc:
                code = str(exc) if str(exc) in _FAILURE_CODES else "delivery_failed"
                self._result(row, "failed", _now(now), error_code=code)
                counts["failed"] = counts.get("failed", 0) + 1
            except Exception as exc:
                code = str(exc) if isinstance(exc, ReceiptUnknown) and str(exc) in _UNKNOWN_CODES else "receipt_unknown"
                self._result(row, "unknown", _now(now), error_code=code)
                counts["unknown"] = counts.get("unknown", 0) + 1
            else:
                receipt = receipt if isinstance(receipt, str) else "accepted"
                self._result(row, "sent", _now(now), receipt=receipt[:160])
                counts["sent"] = counts.get("sent", 0) + 1
        return counts

    def list_notifications(self):
        with self.db.transaction() as conn:
            return [
                self._view(row)
                for row in conn.execute("SELECT * FROM weekly_notifications ORDER BY id DESC")
            ]

    def retry_or_confirm(self, notification_id, action, *, now=None):
        if action not in {"retry", "confirm", "cancel"}:
            raise ValueError("invalid_notification_decision")
        stamp = _stamp(_now(now))
        with self.db.transaction(write=True) as conn:
            row = conn.execute(
                "SELECT * FROM weekly_notifications WHERE id=?", (notification_id,),
            ).fetchone()
            if row is None:
                raise KeyError(notification_id)
            if row["state"] not in {"failed", "unknown", "paused"}:
                raise ValueError("notification_not_actionable")
            if action == "retry":
                if row["channel"] in RELAY_CHANNELS and row["state"] in {"unknown", "paused"}:
                    raise ValueError("receipt_check_required")
                state, next_at, receipt = "queued", stamp, None
            elif action == "confirm":
                state, next_at, receipt = "sent", None, "user_confirmed"
            else:
                state, next_at, receipt = "cancelled", None, None
            conn.execute(
                """UPDATE weekly_notifications SET state=?,next_at=?,receipt=?,error_code=NULL,
                       completed_at=? WHERE id=?""",
                (state, next_at, receipt, None if next_at else stamp, notification_id),
            )
            return self._view(conn.execute(
                "SELECT * FROM weekly_notifications WHERE id=?", (notification_id,),
            ).fetchone())

    def pause_unverified(self, *, now=None, today=None):
        local_day = (
            _date(today).isoformat() if today is not None else _now(now).astimezone().date().isoformat()
        )
        with self.db.transaction(write=True) as conn:
            conn.execute(_RESTORE_SCHEMA)
            conn.execute(
                """INSERT INTO weekly_notification_restore(id,last_report_id,local_day)
                   SELECT 1,COALESCE(MAX(id),0),? FROM weekly_reports WHERE true
                   ON CONFLICT(id) DO UPDATE SET
                       last_report_id=MAX(last_report_id,excluded.last_report_id),
                       local_day=MAX(local_day,excluded.local_day)""", (local_day,),
            )
            conn.execute(_PERIOD_RESTORE_SCHEMA)
            if conn.execute(
                "SELECT 1 FROM sqlite_master WHERE type='table' AND name='period_reports'"
            ).fetchone():
                conn.execute(
                    """INSERT INTO notification_period_restore(id,last_report_id)
                       SELECT 1,COALESCE(MAX(id),0) FROM period_reports WHERE true
                       ON CONFLICT(id) DO UPDATE SET last_report_id=MAX(last_report_id,excluded.last_report_id)"""
                )
            return conn.execute(
                """UPDATE weekly_notifications SET state='paused',next_at=NULL,lease=NULL,
                       lease_until=NULL,error_code='restored_receipt_unverified'
                   WHERE state IN ('queued','sending','failed','unknown')"""
            ).rowcount


def _message_parts(message):
    if not isinstance(message, dict):
        raise DeliveryFailed("message_invalid")
    title, body = message.get("title"), message.get("body")
    if not isinstance(title, str) or not isinstance(body, str) or not title.strip() or not body.strip():
        raise DeliveryFailed("message_invalid")
    if "\r" in title or "\n" in title:
        raise DeliveryFailed("message_invalid")
    return title, body


class SMTPAdapter:
    def __init__(
        self, host, *, sender, verified_recipients=(), enabled=False, port=None, security="starttls",
        username=None, password=None, timeout=15,
    ):
        if security not in {"starttls", "ssl"}:
            raise ValueError("invalid_smtp_security")
        self.host = host
        self.sender = _recipient("smtp", sender)
        self.recipients = frozenset(_recipient("smtp", value) for value in verified_recipients)
        self.enabled = enabled
        self.port = port if port is not None else (465 if security == "ssl" else 587)
        self.security = security
        self.username = username
        self.password = password
        self.timeout = timeout

    def __call__(self, recipient, message):
        if not self.enabled or not self.host or recipient not in self.recipients:
            raise DeliveryFailed("smtp_not_configured")
        title, body = _message_parts(message)
        email = EmailMessage()
        email["From"] = self.sender
        email["To"] = recipient
        email["Subject"] = title
        email.set_content(body)
        context = ssl.create_default_context()
        client = None
        try:
            if self.security == "ssl":
                client = smtplib.SMTP_SSL(self.host, self.port, timeout=self.timeout, context=context)
            else:
                client = smtplib.SMTP(self.host, self.port, timeout=self.timeout)
                client.ehlo()
                client.starttls(context=context)
                client.ehlo()
            if self.username is not None:
                client.login(self.username, self.password)
        except (OSError, smtplib.SMTPException):
            if client is not None:
                try:
                    client.close()
                except OSError:
                    pass
            raise DeliveryFailed("smtp_connect_failed") from None
        try:
            refused = client.send_message(email)
            if refused:
                raise DeliveryFailed("recipient_refused")
        except smtplib.SMTPRecipientsRefused:
            raise DeliveryFailed("recipient_refused") from None
        except (smtplib.SMTPDataError, smtplib.SMTPSenderRefused, smtplib.SMTPHeloError):
            raise DeliveryFailed("smtp_rejected") from None
        except (OSError, smtplib.SMTPException):
            raise ReceiptUnknown("smtp_receipt_unknown") from None
        finally:
            try:
                client.close()
            except OSError:
                pass
        return "smtp_accepted"


_TOAST_SCRIPT = r"""
$ErrorActionPreference = 'Stop'
[Console]::InputEncoding = [System.Text.UTF8Encoding]::new($false)
$payload = [Console]::In.ReadToEnd() | ConvertFrom-Json
try {
  $null = [Windows.UI.Notifications.ToastNotificationManager, Windows.UI.Notifications, ContentType=WindowsRuntime]
  $null = [Windows.UI.Notifications.ToastNotification, Windows.UI.Notifications, ContentType=WindowsRuntime]
  $null = [Windows.Data.Xml.Dom.XmlDocument, Windows.Data.Xml.Dom, ContentType=WindowsRuntime]
  $xml = [Windows.Data.Xml.Dom.XmlDocument]::new()
  $xml.LoadXml('<toast><visual><binding template="ToastGeneric"><text/><text/></binding></visual></toast>')
  $xml.SelectNodes('//text').Item(0).InnerText = $payload.title
  $xml.SelectNodes('//text').Item(1).InnerText = $payload.body
  if ($payload.url) {
    $xml.DocumentElement.SetAttribute('activationType','protocol')
    $xml.DocumentElement.SetAttribute('launch',$payload.url)
  }
  $notifier = [Windows.UI.Notifications.ToastNotificationManager]::CreateToastNotifier($payload.app_id)
  if ($notifier.Setting.ToString() -ne 'Enabled') {
    [Console]::Out.Write('windows_disabled')
    exit 3
  }
  $toast = [Windows.UI.Notifications.ToastNotification]::new($xml)
} catch {
  [Console]::Out.Write('windows_unavailable')
  exit 3
}
try {
  $notifier.Show($toast)
  [Console]::Out.Write('windows_submitted')
} catch {
  [Console]::Out.Write('windows_receipt_unknown')
  exit 4
}
"""


class WindowsToastAdapter:
    def __init__(self, *, app_id="Microsoft.Windows.PowerShell"):
        self.app_id = app_id

    def __call__(self, recipient, message):
        if os.name != "nt" or recipient != "local":
            raise DeliveryFailed("windows_unavailable")
        title, body = _message_parts(message)
        url = message.get("url")
        if url is not None:
            try:
                parsed = urlsplit(url)
            except (TypeError, ValueError):
                raise DeliveryFailed("message_invalid") from None
            if (
                parsed.scheme != "http" or parsed.hostname not in {"localhost", "127.0.0.1", "::1"}
                or parsed.username is not None or parsed.password is not None or not parsed.path.startswith("/")
            ):
                raise DeliveryFailed("message_invalid")
        executable = Path(os.environ["SystemRoot"]) / "System32" / "WindowsPowerShell" / "v1.0" / "powershell.exe"
        try:
            result = subprocess.run(
                [os.fspath(executable), "-NoProfile", "-NonInteractive", "-Command", _TOAST_SCRIPT],
                input=json.dumps(
                    {"title": title, "body": body, "url": url, "app_id": self.app_id},
                    ensure_ascii=False,
                ).encode("utf-8"),
                capture_output=True, timeout=20, creationflags=subprocess.CREATE_NO_WINDOW, check=False,
            )
        except subprocess.TimeoutExpired:
            raise ReceiptUnknown("windows_receipt_unknown") from None
        except OSError:
            raise DeliveryFailed("windows_unavailable") from None
        status = result.stdout.strip().decode("ascii", errors="ignore")
        if result.returncode == 0 and status == "windows_submitted":
            return status
        if result.returncode == 3 and status in {"windows_unavailable", "windows_disabled"}:
            raise DeliveryFailed(status)
        raise ReceiptUnknown("windows_receipt_unknown")
