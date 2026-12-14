from collections import deque
from datetime import UTC, datetime, timedelta
import json

import pytest

from keepawin.analysis import Analysis
from keepawin.archive import Archive
from keepawin.channels import RELAY_PATH, LoopbackRelay
from keepawin.db import Database
from keepawin.periods import Periods
from keepawin.preferences import Preferences
from keepawin.projects import Projects
from keepawin.weekly import Weekly


BASE = "http://127.0.0.1:8765"
CLOCK = datetime(2030, 1, 10, 20, tzinfo=UTC)
TOKEN = "synthetic_relay_bearer_token"
HANDLE = "device-fixture"
PORT = 19210
PRIVATE = "这是只能留在隔离档案里的原文"
COPY = {
    "notificationTitle": "fixture-title", "dailyReminder": "fixture-daily",
    "reportReady": "fixture-week", "periodReportReady": "fixture-period",
    "test_mail_body": "fixture-test",
}


@pytest.fixture(autouse=True)
def forbid_unmocked_transport(monkeypatch):
    def forbidden(*args, **kwargs):
        pytest.fail("real transport must never run in this test")

    monkeypatch.setattr("keepawin.channels.HTTPConnection", forbidden)
    monkeypatch.setattr("keepawin.preferences.WindowsToastAdapter", forbidden)
    monkeypatch.setattr("keepawin.preferences.SMTPAdapter", forbidden)


def open_profile(db):
    db.initialize()
    Analysis(db, None).initialize()
    Projects(db).initialize()
    preferences = Preferences(db, COPY, BASE)
    preferences.initialize()
    weekly = Weekly(db, on_published=preferences.on_published)
    weekly.initialize()
    periods = Periods(db, weekly, on_published=preferences.on_period_published)
    periods.initialize()
    return preferences, weekly, periods


@pytest.fixture
def profile(tmp_path):
    db = Database(tmp_path / "isolated")
    prefs, weekly, periods = open_profile(db)
    Archive(db).create(PRIVATE, "2026-12-31")
    return db, prefs, weekly, periods


class StubHTTP:
    def __init__(self, monkeypatch, *outcomes):
        self.outcomes = deque(outcomes)
        self.requests = []
        monkeypatch.setattr("keepawin.channels.HTTPConnection", self.connection)

    def connection(self, host, port, *, timeout):
        assert (host, port, timeout) == ("127.0.0.1", PORT, 5)
        assert self.outcomes, "unexpected local call"
        status, body = self.outcomes.popleft()
        requests = self.requests

        class Response:
            def read(self, size):
                assert size == 4097
                return json.dumps(body, ensure_ascii=False).encode("utf-8")[:size]

        class Connection:
            def connect(self):
                if isinstance(status, ConnectionRefusedError):
                    raise status

            def request(self, method, path, *, body, headers):
                assert method == "POST"
                assert path == RELAY_PATH
                assert headers["Authorization"] == f"Bearer {TOKEN}"
                requests.append(json.loads(body))

            def getresponse(self):
                if isinstance(status, Exception):
                    raise status
                response = Response()
                response.status = status
                return response

            def close(self):
                pass

        return Connection()


def opt_in(prefs, channel="webpush", *, authorized=True, fee_confirmed=False, periods=None):
    return prefs.channels.configure(
        channel, port=PORT, recipient=HANDLE, token=TOKEN,
        authorized=authorized, fee_confirmed=fee_confirmed, periods=periods,
    )


def month(periods):
    return periods.generate_report("month", "2026-12-31", publish=True, now=CLOCK)


def test_default_denied_unconfigured_and_fee_unconfirmed_have_zero_traffic(profile):
    _, prefs, weekly, periods = profile
    assert set(prefs.channels.read()) == {"webpush", "wechat", "sms"}
    assert all(value["state"] == "unavailable" for value in prefs.channels.read().values())
    assert prefs.channels.check("webpush") == {"state": "unavailable"}
    assert opt_in(prefs, "webpush", authorized=False)["state"] == "disabled"
    assert opt_in(prefs, "wechat")["state"] == "fee_unconfirmed"
    assert opt_in(prefs, "sms")["state"] == "fee_unconfirmed"
    assert prefs.channels.check("sms") == {"state": "fee_unconfirmed"}
    with pytest.raises(ValueError, match="invalid_relay_port"):
        prefs.channels.configure("webpush", port="http://example.test/notify", recipient=HANDLE)
    with pytest.raises(ValueError, match="invalid_notification_recipient"):
        prefs.channels.configure("webpush", port=PORT, recipient="https://example.test/private")
    weekly.generate_report("2026-12-28", "2027-01-03", now=CLOCK)
    month(periods)
    assert prefs.tick(CLOCK) == {}
    assert prefs.notifications.list_notifications() == []


def test_week_and_period_ids_can_match_with_independent_mobile_selection(profile, monkeypatch):
    _, prefs, weekly, periods = profile
    relay = StubHTTP(monkeypatch, (200, {"state": "accepted", "receipt": "period-ack"}))
    windows, emails = [], []
    monkeypatch.setattr(
        "keepawin.preferences.WindowsToastAdapter",
        lambda: lambda recipient, message: windows.append(message) or "windows_submitted",
    )
    monkeypatch.setattr(
        "keepawin.preferences.SMTPAdapter",
        lambda *args, **kwargs: lambda recipient, message: emails.append(message) or "smtp_accepted",
    )
    prefs.save(desktop=True, host="smtp.invalid", recipient="fixture@example.test")
    assert prefs.test_email()["ok"]
    prefs.save(email=True)
    assert opt_in(prefs, periods=["month"])["state"] == "configured"
    week = weekly.generate_report("2026-12-28", "2027-01-03", now=CLOCK)
    long = month(periods)
    assert week["id"] == long["id"] == 1
    assert month(periods)["id"] == long["id"]
    assert weekly.publish_report(week["id"], now=CLOCK)["id"] == week["id"]
    assert prefs.tick(CLOCK) == {"sent": 5}
    assert prefs.tick(CLOCK) == {}
    assert {item["url"] for item in windows} == {BASE + "/#/weekly?id=1", BASE + "/#/periods?id=1"}
    assert emails[1:] == [
        {"title": COPY["notificationTitle"], "body": COPY["reportReady"]},
        {"title": COPY["notificationTitle"], "body": COPY["periodReportReady"]},
    ]
    request, = relay.requests
    assert set(request) == {"version", "action", "channel", "recipient", "idempotency_key", "message"}
    assert request["message"] == {"title": COPY["notificationTitle"], "body": COPY["periodReportReady"]}
    assert request["recipient"] == HANDLE and len(request["idempotency_key"]) == 32
    assert PRIVATE not in str((windows, emails, relay.requests))
    notifications = prefs.notifications.list_notifications()
    assert sum(row["kind"] == "report" for row in notifications) == 2
    assert sum(row["kind"] == "period_report" for row in notifications) == 3


@pytest.mark.parametrize("status, body, reason", [
    (403, {}, "permission_denied"),
    (410, {}, "revoked"),
    (402, {}, "fee_unconfirmed"),
    (200, {"state": "unavailable"}, "unavailable"),
    (ConnectionRefusedError(), {}, "unavailable"),
])
def test_relay_known_failure_has_no_automatic_retry(profile, monkeypatch, status, body, reason):
    _, prefs, _, periods = profile
    relay = StubHTTP(monkeypatch, (status, body))
    opt_in(prefs, "wechat", fee_confirmed=True, periods=["month"])
    month(periods)
    assert prefs.tick(CLOCK) == {"failed": 1}
    row, = prefs.notifications.list_notifications()
    assert (row["state"], row["error_code"], row["next_at"]) == ("failed", reason, None)
    assert prefs.tick(CLOCK + timedelta(days=7)) == {}
    assert len(relay.outcomes) == 0


@pytest.mark.parametrize("status_receipt", ["accepted", "not_found"])
def test_timeout_reconciles_before_retry_with_stable_opaque_key(profile, monkeypatch, status_receipt):
    db, prefs, _, periods = profile
    outcomes = [(TimeoutError(), None), (200, {"state": status_receipt, "receipt": "relay-result"})]
    if status_receipt == "not_found":
        outcomes.append((200, {"state": "accepted", "receipt": "retry-result"}))
    relay = StubHTTP(monkeypatch, *outcomes)
    opt_in(prefs, periods=["month"])
    report = month(periods)
    assert prefs.tick(CLOCK) == {"unknown": 1}
    pending, = prefs.notifications.list_notifications()
    fresh, _, reopened = open_profile(db)
    assert month(reopened)["id"] == report["id"]
    assert fresh.tick(CLOCK + timedelta(days=2)) == {}
    with pytest.raises(ValueError, match="receipt_check_required"):
        fresh.notifications.retry_or_confirm(pending["id"], "retry", now=CLOCK)
    outcome = fresh.channels.reconcile(pending["id"], now=CLOCK)
    assert outcome["state"] == status_receipt
    assert relay.requests[0]["idempotency_key"] == relay.requests[1]["idempotency_key"]
    assert "message" not in relay.requests[1] and relay.requests[1]["action"] == "status"
    if status_receipt == "accepted":
        assert outcome["notification"]["state"] == "sent"
        assert fresh.tick(CLOCK + timedelta(days=3)) == {}
    else:
        assert outcome["notification"]["state"] == "failed"
        assert fresh.tick(CLOCK + timedelta(days=3)) == {}
        assert fresh.notifications.retry_or_confirm(pending["id"], "retry", now=CLOCK)["state"] == "queued"
        assert fresh.tick(CLOCK) == {"sent": 1}
        assert [request["idempotency_key"] for request in relay.requests] == [relay.requests[0]["idempotency_key"]] * 3


def test_revoke_after_claim_blocks_adapter_and_demo_never_sends(profile, monkeypatch):
    db, prefs, _, periods = profile
    opt_in(prefs, "sms", fee_confirmed=True, periods=["month"])
    report = month(periods)
    demo = Preferences(db, COPY, BASE, demo=True)
    assert demo.tick(CLOCK) == {}
    assert demo.channels.read()["sms"]["state"] == "unavailable"
    with db.transaction(write=True) as conn:
        assert demo.on_period_published(conn, report["id"]) == []
    original = prefs._message

    def revoke(task):
        assert prefs.notifications.list_notifications()[0]["state"] == "sending"
        assert prefs.channels.revoke("sms")["state"] == "unavailable"
        return original(task)

    monkeypatch.setattr(prefs, "_message", revoke)
    assert prefs.tick(CLOCK) == {"cancelled": 1}
    row, = prefs.notifications.list_notifications()
    assert (row["state"], row["attempts"]) == ("cancelled", 0)


def test_relay_refuses_redirection_never_follows_or_includes_app_route(monkeypatch):
    fake = StubHTTP(monkeypatch, (307, {"state": "accepted", "url": "https://example.test/"}))
    relay = LoopbackRelay(PORT, TOKEN)
    result = relay.request(
        "send", "webpush", HANDLE, request_id="opaque",
        message={"title": "generic", "body": "generic", "url": "http://localhost/private", "extra": PRIVATE},
    )
    assert result == {"state": "unknown"}
    request, = fake.requests
    assert request["message"] == {"title": "generic", "body": "generic"}


def test_real_backup_restore_pauses_old_period_jobs_and_revokes_old_relay(profile, tmp_path):
    db, prefs, _, periods = profile
    opt_in(prefs, periods=["month"])
    issued = month(periods)
    assert prefs.notifications.list_notifications()[0]["state"] == "queued"
    path = tmp_path / "test.kaw"
    secret = "isolated synthetic recovery secret"
    db.backup(path, secret)
    restored = tmp_path / "restored"
    Database.restore(path, secret, restored)
    recovered_db = Database(restored)
    recovered, _, old_periods = open_profile(recovered_db)
    assert recovered.channels.read()["webpush"]["state"] == "unavailable"
    assert month(old_periods)["id"] == issued["id"]
    assert recovered.notifications.list_notifications()[0]["state"] == "paused"
    assert recovered.tick(CLOCK) == {}
    opt_in(recovered, periods=["month"])
    assert recovered.tick(CLOCK) == {}
    assert recovered.channels.reconcile(recovered.notifications.list_notifications()[0]["id"])["state"] == "unavailable"
    backfilled = old_periods.generate_report("month", "2026-11-30", publish=True, now=CLOCK)
    paused = [task for task in recovered.notifications.list_notifications() if task["target"] == str(backfilled["id"])]
    assert paused[0]["state"] == "paused"
    assert recovered.channels.reconcile(paused[0]["id"])["state"] == "unavailable"
    with pytest.raises(ValueError, match="receipt_check_required"):
        recovered.notifications.retry_or_confirm(paused[0]["id"], "retry", now=CLOCK)
    assert TOKEN.encode() not in recovered_db.path.read_bytes()


def test_period_report_and_its_notification_rollback_together(profile):
    _, prefs, _, periods = profile
    opt_in(prefs, periods=["month"])

    def interrupted(conn, report_id):
        tasks = prefs.on_period_published(conn, report_id)
        assert len(tasks) == 1 and tasks[0]["state"] == "queued"
        raise RuntimeError("fixture-crash")

    periods.on_published = interrupted
    with pytest.raises(RuntimeError, match="fixture-crash"):
        month(periods)
    assert periods.list_reports() == []
    assert prefs.notifications.list_notifications() == []
    periods.on_published = prefs.on_period_published
    report = month(periods)
    assert month(periods)["id"] == report["id"]
    assert len(prefs.notifications.list_notifications()) == 1


def test_channel_check_records_only_relay_capability_and_does_not_send(profile, monkeypatch):
    _, prefs, _, _ = profile
    relay = StubHTTP(monkeypatch, (200, {"state": "available", "provider": PRIVATE}))
    assert opt_in(prefs)["state"] == "configured"
    assert prefs.channels.check("webpush") == {"state": "available"}
    assert prefs.channels.read()["webpush"]["state"] == "configured"
    assert relay.requests == [
        {"version": 1, "action": "capabilities", "channel": "webpush", "recipient": HANDLE}
    ]
    assert prefs.notifications.list_notifications() == []


def test_restoring_before_automatic_weekly_catchup_does_not_resend(profile, monkeypatch, tmp_path):
    db, prefs, weekly, _ = profile
    toasts = []
    monkeypatch.setattr(
        "keepawin.preferences.WindowsToastAdapter",
        lambda: lambda recipient, message: toasts.append(message) or "windows_submitted",
    )
    Archive(db).create("historical week before backup", "2025-12-31")
    prefs.save(desktop=True)
    backup = tmp_path / "before-weekly.kaw"
    secret = "weekly catchup fixture recovery"
    db.backup(backup, secret)

    def catch_up(target):
        windows = target.schedule_due("2026-01-05", now=CLOCK)["reports"]
        assert len(windows) == 1
        return target.generate_report(**windows[0], now=CLOCK)

    catch_up(weekly)
    assert prefs.tick(CLOCK) == {"sent": 1}
    restored_dir = tmp_path / "after-restore"
    Database.restore(backup, secret, restored_dir)
    restored, old_weeks, _ = open_profile(Database(restored_dir))
    catch_up(old_weeks)
    task, = restored.notifications.list_notifications()
    assert (task["kind"], task["state"]) == ("report", "paused")
    assert restored.tick(CLOCK) == {}
    assert len(toasts) == 1


def test_revoke_during_relay_preparation_prevents_request(profile, monkeypatch):
    _, prefs, _, periods = profile
    opt_in(prefs, periods=["month"])
    month(periods)
    relay = StubHTTP(monkeypatch, (200, {"state": "accepted"}))
    prepare = prefs.channels._relay

    def revoke_before_transport(row):
        assert prefs.channels.revoke("webpush")["state"] == "unavailable"
        return prepare(row)

    monkeypatch.setattr(prefs.channels, "_relay", revoke_before_transport)
    assert prefs.tick(CLOCK) == {"cancelled": 1}
    assert relay.requests == []
    assert len(relay.outcomes) == 1


@pytest.mark.parametrize("kind", ["report", "period_report"])
@pytest.mark.parametrize("original_state", ["queued", "sent", "cancelled"])
def test_same_signature_reappearing_under_distinct_report_ids_is_not_sent_twice(
    profile, monkeypatch, kind, original_state,
):
    db, prefs, weekly, periods = profile
    monkeypatch.setattr("keepawin.preferences.WindowsToastAdapter", lambda: lambda *_: "windows_submitted")
    prefs.save(desktop=True)
    if kind == "report":
        first = weekly.generate_report("2026-12-28", "2027-01-03", publish=True, now=CLOCK)
        table, hook = "weekly_reports", prefs.on_published
    else:
        first = month(periods)
        table, hook = "period_reports", prefs.on_period_published
    if original_state == "sent":
        assert prefs.tick(CLOCK) == {"sent": 1}
    elif original_state == "cancelled":
        prefs.save(desktop=False)
        prefs.save(desktop=True)
    original, = prefs.notifications.list_notifications()
    assert original["state"] == original_state

    # Older report writers could publish a fresh ID for a previously seen signature.
    with db.transaction(write=True) as conn:
        fields = [row["name"] for row in conn.execute(f"PRAGMA table_info({table})") if row["name"] != "id"]
        columns = ", ".join(fields)
        source = ", ".join("version+1" if field == "version" else field for field in fields)
        duplicate = conn.execute(
            f"INSERT INTO {table}({columns}) SELECT {source} FROM {table} WHERE id=?", (first["id"],),
        ).lastrowid
        assert duplicate != first["id"]
        hook(conn, duplicate)

    tasks = prefs.notifications.list_notifications()
    expected = {str(first["id"]), str(duplicate)} if original_state == "cancelled" else {str(first["id"])}
    assert {row["target"] for row in tasks} == expected
    assert prefs.tick(CLOCK) == ({} if original_state == "sent" else {"sent": 1})


def test_concurrent_revocation_waits_for_submission_but_not_for_receipt(profile, monkeypatch):
    from concurrent.futures import ThreadPoolExecutor
    from threading import Event

    db, prefs, _, periods = profile
    opt_in(prefs, periods=["month"])
    month(periods)
    reopened = Preferences(Database(db.data_dir), COPY, BASE)
    reopened.db.initialize()
    reopened.initialize()
    writing, release_write, awaiting_reply, release_reply = (Event() for _ in range(4))
    revoke_started, revoke_finished = Event(), Event()

    class Reply:
        status = 200

        @staticmethod
        def read(size):
            return b'{"state":"accepted","receipt":"already-submitted"}'

    class Connection:
        def __init__(self, host, port, *, timeout):
            assert (host, port, timeout) == ("127.0.0.1", PORT, 5)

        def connect(self):
            pass

        def request(self, method, path, *, body, headers):
            writing.set()
            assert release_write.wait(5)

        def getresponse(self):
            awaiting_reply.set()
            assert release_reply.wait(5)
            return Reply()

        def close(self):
            pass

    def revoke():
        revoke_started.set()
        answer = reopened.channels.revoke("webpush")
        revoke_finished.set()
        return answer

    monkeypatch.setattr("keepawin.channels.HTTPConnection", Connection)
    with ThreadPoolExecutor(max_workers=2) as pool:
        sending = pool.submit(prefs.tick, CLOCK)
        try:
            assert writing.wait(5)
            revoking = pool.submit(revoke)
            assert revoke_started.wait(5)
            assert not revoke_finished.wait(0.15)
            release_write.set()
            assert awaiting_reply.wait(5)
            assert revoking.result(timeout=5)["state"] == "unavailable"
            assert not sending.done()
        finally:
            release_write.set()
            release_reply.set()
        assert sending.result(timeout=5) == {"sent": 1}
    task, = prefs.notifications.list_notifications()
    assert (task["state"], task["receipt"]) == ("sent", "already-submitted")
