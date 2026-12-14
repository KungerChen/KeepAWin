"""Optional notification relays. The only transport destination is the local bridge."""

from contextlib import contextmanager, nullcontext
from hashlib import sha256
from http.client import HTTPConnection, HTTPException
import json
import re
from uuid import uuid4

from .db import _dpapi
from .notify import (
    DeliveryCancelled, DeliveryFailed, Notifications, RELAY_CHANNELS, ReceiptUnknown, _message_parts, _recipient,
)
from .weekly import _now, _stamp


RELAY_PATH = "/v1/keepawin/notifications"
DEFAULT_PERIODS = ("week", "month", "quarter", "half", "year")
PERIODS = (*DEFAULT_PERIODS, "custom", "project", "cumulative")
_MAX_REPLY = 4096
_TOKEN = re.compile(r"[A-Za-z0-9._~+/=-]{16,256}")
_STATES = {"accepted", "available", "not_found", "unavailable", "permission_denied", "revoked", "fee_unconfirmed"}
_HTTP_REJECTIONS = {401: "permission_denied", 402: "fee_unconfirmed", 403: "permission_denied", 410: "revoked"}
_SCHEMA = """CREATE TABLE IF NOT EXISTS notification_channels (
    channel TEXT PRIMARY KEY, port INTEGER NOT NULL, recipient TEXT NOT NULL,
    credential BLOB, binding TEXT NOT NULL, authorized INTEGER NOT NULL,
    fee_confirmed INTEGER NOT NULL, periods_json TEXT NOT NULL, generation TEXT NOT NULL
)"""


def _channel(channel):
    if channel not in RELAY_CHANNELS:
        raise ValueError("invalid_notification_channel")
    return channel


def _port(port):
    if type(port) is not int or not 1 <= port <= 65535:
        raise ValueError("invalid_relay_port")
    return port


class LoopbackRelay:
    def __init__(self, port, token):
        self.port = _port(port)
        if not isinstance(token, str) or not _TOKEN.fullmatch(token):
            raise ValueError("invalid_relay_token")
        self.token = token

    def request(self, action, channel, recipient, *, request_id=None, message=None, submission=None):
        data = {"version": 1, "action": action, "channel": channel, "recipient": recipient}
        if request_id is not None:
            data["idempotency_key"] = request_id
        if message is not None:
            title, body = _message_parts(message)
            data["message"] = {"title": title, "body": body}
        encoded = json.dumps(data, ensure_ascii=False).encode("utf-8")
        connection = None
        try:
            with submission if submission is not None else nullcontext():
                connection = HTTPConnection("127.0.0.1", self.port, timeout=5)
                try:
                    connection.connect()
                except TimeoutError:
                    return {"state": "unknown"}
                except OSError:
                    return {"state": "unavailable"}
                connection.request(
                    "POST", RELAY_PATH, body=encoded,
                    headers={
                        "Authorization": f"Bearer {self.token}",
                        "Content-Type": "application/json",
                        "Accept": "application/json",
                    },
                )
            response = connection.getresponse()
            if response.status in _HTTP_REJECTIONS:
                return {"state": _HTTP_REJECTIONS[response.status]}
            if not 200 <= response.status < 300:
                return {"state": "unknown"}
            content = response.read(_MAX_REPLY + 1)
            if len(content) > _MAX_REPLY:
                return {"state": "unknown"}
            result = json.loads(content)
        except (OSError, HTTPException, ValueError):
            return {"state": "unknown"}
        finally:
            try:
                if connection is not None:
                    connection.close()
            except OSError:
                pass
        state = result.get("state") if isinstance(result, dict) else None
        if not isinstance(state, str) or state not in _STATES:
            return {"state": "unknown"}
        clean = {"state": state}
        receipt = result.get("receipt")
        if isinstance(receipt, str) and receipt != self.token and re.fullmatch(r"[A-Za-z0-9._~-]{1,120}", receipt):
            clean["receipt"] = receipt
        return clean


class Channels:
    def __init__(self, db, *, demo=False):
        self.db = db
        self.demo = demo

    def _binding(self):
        return sha256(self.db.key_path.read_bytes()).hexdigest()

    @staticmethod
    def _get(conn, channel):
        return conn.execute("SELECT * FROM notification_channels WHERE channel=?", (channel,)).fetchone()

    @staticmethod
    def _cancel(conn, channel, reason):
        conn.execute(
            """UPDATE weekly_notifications SET state='cancelled',next_at=NULL,error_code=?
               WHERE channel=? AND state IN ('queued','failed')""", (reason, channel),
        )

    def initialize(self):
        binding = self._binding()
        with self.db.transaction(write=True) as conn:
            conn.execute(_SCHEMA)
            restored = conn.execute(
                "SELECT channel FROM notification_channels WHERE binding<>? AND credential IS NOT NULL",
                (binding,),
            ).fetchall()
            for row in restored:
                self._cancel(conn, row["channel"], "restored_receipt_unverified")
            conn.execute(
                """UPDATE notification_channels SET credential=NULL,authorized=0,fee_confirmed=0
                   WHERE binding<>?""", (binding,),
            )

    def _view(self, row, binding):
        configured = bool(not self.demo and row and row["credential"] and row["binding"] == binding)
        authorized = bool(configured and row["authorized"])
        fee_confirmed = bool(configured and row["fee_confirmed"])
        if not configured:
            state = "unavailable"
        elif not authorized:
            state = "disabled"
        elif row["channel"] in {"wechat", "sms"} and not fee_confirmed:
            state = "fee_unconfirmed"
        else:
            state = "configured"
        return {
            "state": state, "configured": configured, "authorized": authorized,
            "fee_confirmed": fee_confirmed, "port": row["port"] if row else None,
            "recipient": row["recipient"] if row else "",
            "periods": json.loads(row["periods_json"]) if row else list(DEFAULT_PERIODS),
        }

    def read(self):
        binding = self._binding()
        with self.db.transaction() as conn:
            return {channel: self._view(self._get(conn, channel), binding) for channel in RELAY_CHANNELS}

    def configure(self, channel, *, port, recipient, token=None, authorized=False, fee_confirmed=False, periods=None):
        _channel(channel)
        port = _port(port)
        recipient = _recipient(channel, recipient)
        if type(authorized) is not bool or type(fee_confirmed) is not bool:
            raise ValueError("bad_settings")
        if periods is None:
            periods = list(DEFAULT_PERIODS)
        if not isinstance(periods, list) or any(not isinstance(period, str) or period not in PERIODS for period in periods):
            raise ValueError("invalid_notification_periods")
        enabled = json.dumps([period for period in PERIODS if period in periods])
        binding = self._binding()
        with self.db.transaction(write=True) as conn:
            old = self._get(conn, channel)
            credential = None
            if token is not None:
                if not isinstance(token, str) or not _TOKEN.fullmatch(token):
                    raise ValueError("invalid_relay_token")
                try:
                    credential = _dpapi(token.encode("ascii"))
                except OSError:
                    raise ValueError("invalid_relay_token") from None
            elif old and old["port"] == port and old["binding"] == binding:
                credential = old["credential"]
            authorized = bool(credential and authorized and not self.demo)
            fee_confirmed = bool(credential and fee_confirmed and not self.demo)
            values = (port, recipient, credential, binding, authorized, fee_confirmed, enabled)
            keys = ("port", "recipient", "credential", "binding", "authorized", "fee_confirmed", "periods_json")
            if old and values == tuple(old[key] for key in keys):
                return self._view(old, binding)
            self._cancel(conn, channel, "disabled")
            conn.execute(
                """INSERT INTO notification_channels(channel,port,recipient,credential,binding,authorized,
                       fee_confirmed,periods_json,generation) VALUES(?,?,?,?,?,?,?,?,?)
                   ON CONFLICT(channel) DO UPDATE SET port=excluded.port,recipient=excluded.recipient,
                       credential=excluded.credential,binding=excluded.binding,authorized=excluded.authorized,
                       fee_confirmed=excluded.fee_confirmed,periods_json=excluded.periods_json,
                       generation=excluded.generation""",
                (channel, *values, uuid4().hex),
            )
            return self._view(self._get(conn, channel), binding)

    def revoke(self, channel):
        _channel(channel)
        with self.db.transaction(write=True) as conn:
            self._cancel(conn, channel, "revoked")
            conn.execute(
                """UPDATE notification_channels SET credential=NULL,authorized=0,fee_confirmed=0,
                       generation=? WHERE channel=?""", (uuid4().hex, channel),
            )
            return self._view(self._get(conn, channel), self._binding())

    def routes(self, conn, period=None):
        if self.demo:
            return {}
        binding = self._binding()
        result = {}
        for row in conn.execute("SELECT * FROM notification_channels"):
            view = self._view(row, binding)
            if view["state"] == "configured" and (period is None or period in view["periods"]):
                result[row["channel"]] = (row["recipient"], row["generation"])
        return result

    def _eligible(self, conn, task):
        row = self._get(conn, task["channel"])
        view = self._view(row, self._binding())
        return row if (
            row and view["state"] == "configured" and row["generation"] == task.get("generation")
            and row["recipient"] == task["recipient"] and task.get("period") in view["periods"]
        ) else None

    def rejection(self, conn, task):
        return None if task.get("request_id") and self._eligible(conn, task) else "disabled"

    @staticmethod
    def _relay(row):
        try:
            token = _dpapi(row["credential"], unwrap=True).decode("ascii")
            return LoopbackRelay(row["port"], token)
        except (OSError, ValueError):
            raise DeliveryFailed("unavailable") from None

    @contextmanager
    def _submission(self, row, *, task=None, expected_state=None):
        # Revocation and route changes use the same write lock. It is released before any reply.
        with self.db.transaction(write=True) as conn:
            current = self._eligible(conn, task) if task else self._get(conn, row["channel"])
            if (
                not current or current["generation"] != row["generation"]
                or self._view(current, self._binding())["state"] != "configured"
            ):
                raise DeliveryCancelled()
            if task:
                queued = conn.execute(
                    "SELECT state,lease FROM weekly_notifications WHERE id=?", (task["id"],),
                ).fetchone()
                if (
                    not queued or queued["state"] != expected_state
                    or (expected_state == "sending" and queued["lease"] != task.get("lease"))
                ):
                    raise DeliveryCancelled()
            yield

    def _block(self, row, state):
        if state not in {"revoked", "permission_denied", "fee_unconfirmed"}:
            return
        with self.db.transaction(write=True) as conn:
            changed = conn.execute(
                """UPDATE notification_channels
                   SET authorized=CASE WHEN ?='fee_unconfirmed' AND channel IN ('wechat','sms')
                                       THEN authorized ELSE 0 END,
                       fee_confirmed=CASE WHEN ?='fee_unconfirmed' THEN 0 ELSE fee_confirmed END
                   WHERE channel=? AND generation=?""",
                (state, state, row["channel"], row["generation"]),
            ).rowcount
            if changed:
                self._cancel(conn, row["channel"], state)

    def check(self, channel):
        _channel(channel)
        with self.db.transaction() as conn:
            row = self._get(conn, channel)
            view = self._view(row, self._binding())
        if view["state"] != "configured":
            return {"state": view["state"]}
        try:
            result = self._relay(row).request(
                "capabilities", channel, row["recipient"], submission=self._submission(row),
            )
        except (DeliveryCancelled, DeliveryFailed):
            return {"state": "unavailable"}
        self._block(row, result["state"])
        return result

    def send(self, task, message):
        with self.db.transaction() as conn:
            row = self._eligible(conn, task)
        if not row or not task.get("request_id"):
            raise DeliveryCancelled()
        result = self._relay(row).request(
            "send", row["channel"], row["recipient"], request_id=task["request_id"], message=message,
            submission=self._submission(row, task=task, expected_state="sending"),
        )
        state = result["state"]
        if state == "accepted":
            return result.get("receipt", "relay_accepted")
        self._block(row, state)
        if state in {"permission_denied", "revoked", "fee_unconfirmed", "unavailable"}:
            raise DeliveryFailed(state)
        raise ReceiptUnknown("receipt_unknown")

    def reconcile(self, notification_id, *, now=None):
        with self.db.transaction() as conn:
            task = conn.execute(
                """SELECT n.*,q.request_id,q.generation,q.period
                   FROM weekly_notifications n JOIN notification_relay_queue q ON q.notification_id=n.id
                   WHERE n.id=?""", (notification_id,),
            ).fetchone()
            if task is None:
                raise KeyError(notification_id)
            if task["state"] not in {"unknown", "paused"}:
                raise ValueError("notification_not_actionable")
            task = dict(task)
            # A restore can create a new local delivery key for a previously sent report.
            authorized = self._eligible(conn, task) if task["state"] == "unknown" else None
        if not authorized:
            return {"state": "unavailable", "notification": Notifications._view(task)}

        try:
            result = self._relay(authorized).request(
                "status", task["channel"], task["recipient"], request_id=task["request_id"],
                submission=self._submission(authorized, task=task, expected_state="unknown"),
            )
        except (DeliveryCancelled, DeliveryFailed):
            return {"state": "unavailable", "notification": Notifications._view(task)}
        state = result["state"]
        self._block(authorized, state)
        stamp = _stamp(_now(now))
        with self.db.transaction(write=True) as conn:
            if state in {"accepted", "not_found"} and self._eligible(conn, task):
                accepted = state == "accepted"
                conn.execute(
                    """UPDATE weekly_notifications SET state=?,next_at=NULL,receipt=?,error_code=?,completed_at=?
                       WHERE id=? AND state IN ('unknown','paused')""",
                    (
                        "sent" if accepted else "failed",
                        result.get("receipt", "relay_accepted") if accepted else None,
                        None if accepted else "receipt_not_found", stamp, notification_id,
                    ),
                )
            current = conn.execute("SELECT * FROM weekly_notifications WHERE id=?", (notification_id,)).fetchone()
        return {"state": state, "notification": Notifications._view(current)}
