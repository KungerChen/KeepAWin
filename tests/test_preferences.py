from datetime import UTC, datetime, timedelta
import json
from pathlib import Path

import pytest

from keepawin.archive import Archive
from keepawin.db import Database
from keepawin.notify import DeliveryFailed, Notifications, ReceiptUnknown
from keepawin.preferences import Preferences
from keepawin.weekly import Weekly


BASE = "http://127.0.0.1:8765"
DAY = "2027-01-04"
NIGHT = datetime(2027, 1, 4, 20, 1, tzinfo=UTC)
SECRET = "synthetic password only"
OPTIONS = {
    "host": "smtp.example.test", "port": 465, "recipient": "reader@example.test",
    "username": "sender@example.test", "password": SECRET,
}
COPY = json.loads((Path(__file__).parents[1] / "keepawin" / "messages.json").read_text(encoding="utf-8"))


@pytest.fixture
def profile(tmp_path):
    db = Database(tmp_path / "private")
    db.initialize()
    with db.transaction(write=True) as conn:
        conn.execute(
            """CREATE TABLE IF NOT EXISTS analyses(
                id INTEGER PRIMARY KEY,entry_id TEXT,revision INTEGER,result_json TEXT,active INTEGER)"""
        )
    Weekly(db).initialize()
    preferences = Preferences(db, COPY, BASE)
    preferences.initialize()
    return db, preferences


def fail_outbound(*args, **kwargs):
    pytest.fail("attempted real or unauthorized delivery")


def test_default_disabled_and_client_verification_flags_are_ignored(profile, monkeypatch):
    db, preferences = profile
    monkeypatch.setattr("keepawin.preferences.WindowsToastAdapter", fail_outbound)
    monkeypatch.setattr("keepawin.preferences.SMTPAdapter", fail_outbound)
    assert preferences.read() == {
        "daily": False, "time": "20:00", "desktop": False, "email": False, "recipient": "",
        "host": "", "port": 587, "username": "", "configured": False, "verified": False,
    }
    state = preferences.save(**OPTIONS, configured=True, verified=True, email=True)
    assert state["configured"] and not state["verified"] and not state["email"]
    assert "password" not in state
    assert preferences.tick(NIGHT) == {}
    assert preferences.report(999) == []
    with pytest.raises(ValueError, match="invalid_email"):
        preferences.save(recipient="person@example.test\nBcc: hidden@example.test")
    with pytest.raises(ValueError, match="bad_settings"):
        preferences.save(host="smtp://wrong.example.test")
    with pytest.raises(ValueError, match="bad_settings"):
        preferences.save(time="24:00")
    with db.transaction() as conn:
        sealed = conn.execute("SELECT password FROM notification_preferences").fetchone()[0]
        assert isinstance(sealed, bytes) and SECRET.encode() not in sealed
    assert SECRET.encode() not in db.path.read_bytes()


def test_explicit_test_then_enable_uses_only_generic_notice(profile, monkeypatch):
    db, preferences = profile
    deliveries = []

    def smtp(host, **settings):
        assert host == OPTIONS["host"]
        assert settings["security"] == "ssl"
        assert settings["password"] == SECRET
        assert settings["sender"] == "sender@example.test"
        assert settings["verified_recipients"] == ("reader@example.test",)

        def send(recipient, message):
            deliveries.append((recipient, message))
            return "smtp_accepted"

        return send

    monkeypatch.setattr("keepawin.preferences.SMTPAdapter", smtp)
    private = "合成机密正文不进入通知"
    Archive(db).create(private, "2027-01-03")
    report = Weekly(db).generate_report("2026-12-28", "2027-01-03", now=NIGHT)
    assert preferences.report(report["id"]) == []
    preferences.save(**OPTIONS)
    assert preferences.test_email()["ok"]
    assert preferences.test_email()["ok"]
    assert len(deliveries) == 1
    assert deliveries[0][1]["body"] == COPY["test_mail_body"]
    assert preferences.read()["verified"] and not preferences.read()["email"]
    assert preferences.save(email=True)["email"]
    first = preferences.report(report["id"])
    assert [row["id"] for row in preferences.report(report["id"])] == [first[0]["id"]]
    assert preferences.tick(NIGHT) == {"sent": 1}
    assert preferences.tick(NIGHT) == {}
    assert deliveries[1][1] == {"title": COPY["notificationTitle"], "body": COPY["reportReady"]}
    assert private not in str(deliveries)


@pytest.mark.parametrize("change", [
    {"host": "other.example.test"}, {"port": 587}, {"username": "different@example.test"},
])
def test_transport_change_discards_password_and_cancels_old_delivery(profile, monkeypatch, change):
    db, preferences = profile
    monkeypatch.setattr("keepawin.preferences.SMTPAdapter", lambda *args, **kwargs: lambda *a: "smtp_accepted")
    preferences.save(**OPTIONS)
    assert preferences.test_email()["ok"]
    assert preferences.save(email=True)["email"]
    assert preferences.save(password="")["verified"]
    report = Weekly(db).generate_report("2026-12-28", "2027-01-03")
    assert preferences.report(report["id"])
    state = preferences.save(**change, password="", email=True, configured=True, verified=True)
    assert not state["configured"] and not state["verified"] and not state["email"]
    assert Notifications(db).list_notifications()[0]["state"] == "cancelled"
    monkeypatch.setattr("keepawin.preferences.SMTPAdapter", fail_outbound)
    assert preferences.test_email()["error_code"] == "bad_settings"
    assert preferences.tick(NIGHT) == {}
    with db.transaction() as conn:
        assert conn.execute("SELECT password FROM notification_preferences").fetchone()[0] is None


def test_unknown_test_receipt_persists_across_restart(profile, monkeypatch):
    db, preferences = profile
    calls = []

    def smtp(*args, **kwargs):
        def uncertain(recipient, message):
            calls.append(recipient)
            raise ReceiptUnknown("private error suppressed")

        return uncertain

    monkeypatch.setattr("keepawin.preferences.SMTPAdapter", smtp)
    preferences.save(**OPTIONS)
    outcome = preferences.test_email()
    assert outcome == {"ok": False, "state": "unknown", "error_code": "receipt_unknown", "receipt": None}
    fresh = Preferences(db, COPY, BASE)
    fresh.initialize()
    assert fresh.test_email() == outcome
    assert not fresh.save(email=True)["email"]
    assert calls == [OPTIONS["recipient"]]


def test_failed_test_can_retry_explicitly_and_inflight_change_does_not_verify_new_recipient(profile, monkeypatch):
    db, preferences = profile
    preferences.save(**OPTIONS)

    def fail(*args):
        raise DeliveryFailed("recipient_refused")

    monkeypatch.setattr("keepawin.preferences.SMTPAdapter", lambda *args, **kwargs: fail)
    assert preferences.test_email()["state"] == "failed"

    def raced(recipient, message):
        assert recipient == OPTIONS["recipient"]
        assert preferences.test_email()["state"] == "sending"
        preferences.save(recipient="replacement@example.test")
        return "smtp_accepted"

    monkeypatch.setattr("keepawin.preferences.SMTPAdapter", lambda *args, **kwargs: raced)
    assert preferences.test_email()["state"] == "unknown"
    state = preferences.read()
    assert state["configured"] and not state["verified"] and not state["email"]


def test_windows_reminders_schedule_skip_and_snapshot_link(profile, monkeypatch):
    db, preferences = profile
    toasts = []

    def windows():
        def send(recipient, message):
            toasts.append(message)
            return "windows_submitted"

        return send

    monkeypatch.setattr("keepawin.preferences.WindowsToastAdapter", windows)
    preferences.save(desktop=True, daily=True, time="20:00")
    assert preferences.tick(NIGHT - timedelta(minutes=2)) == {}
    assert preferences.tick(NIGHT) == {"sent": 1}
    assert preferences.tick(NIGHT + timedelta(minutes=1)) == {}
    assert toasts[0]["body"] == COPY["dailyReminder"]
    Archive(db).create("合成通知记录", "2027-01-05")
    assert preferences.tick(NIGHT + timedelta(days=1)) == {}
    report = Weekly(db).generate_report("2026-12-28", "2027-01-03")
    preferences.report(report["id"])
    assert preferences.tick(NIGHT + timedelta(days=1)) == {"sent": 1}
    assert toasts[1] == {
        "title": COPY["notificationTitle"], "body": COPY["reportReady"],
        "url": BASE + "/#/weekly?id=" + str(report["id"]),
    }


def test_demo_cannot_send_even_with_existing_verified_settings(profile, monkeypatch):
    db, preferences = profile
    monkeypatch.setattr("keepawin.preferences.SMTPAdapter", lambda *args, **kwargs: lambda *a: "smtp_accepted")
    preferences.save(**OPTIONS, desktop=True, daily=True)
    assert preferences.test_email()["ok"]
    assert preferences.save(email=True)["email"]
    report = Weekly(db).generate_report("2026-12-28", "2027-01-03")
    preferences.report(report["id"])
    demo = Preferences(db, COPY, BASE, demo=True)
    demo.initialize()
    monkeypatch.setattr("keepawin.preferences.SMTPAdapter", fail_outbound)
    monkeypatch.setattr("keepawin.preferences.WindowsToastAdapter", fail_outbound)
    assert demo.test_email()["error_code"] == "demo_no_send"
    assert demo.report(report["id"]) == []
    assert demo.tick(NIGHT) == {}
    assert all(task["state"] == "queued" for task in Notifications(db).list_notifications())


def test_backup_restores_preference_without_active_password_or_verification(profile, monkeypatch, tmp_path):
    db, preferences = profile
    monkeypatch.setattr("keepawin.preferences.SMTPAdapter", lambda *args, **kwargs: lambda *a: "smtp_accepted")
    preferences.save(**OPTIONS)
    assert preferences.test_email()["ok"]
    assert preferences.save(email=True)["email"]
    bundle = tmp_path / "settings.kaw"
    key = "isolated backup key with enough entropy"
    db.backup(bundle, key)
    restored_dir = tmp_path / "restored"
    Database.restore(bundle, key, restored_dir)
    restored_db = Database(restored_dir)
    restored_db.initialize()
    restored = Preferences(restored_db, COPY, BASE)
    restored.initialize()
    state = restored.read()
    assert state["recipient"] == OPTIONS["recipient"]
    assert state["host"] == OPTIONS["host"]
    assert not state["configured"] and not state["verified"] and not state["email"]
    assert not restored.save(host=OPTIONS["host"], password="")["configured"]
    monkeypatch.setattr("keepawin.preferences.SMTPAdapter", fail_outbound)
    assert restored.test_email()["error_code"] == "bad_settings"
    assert restored.tick(NIGHT) == {}
    with restored_db.transaction() as conn:
        assert conn.execute("SELECT password FROM notification_preferences").fetchone()[0] is None
    assert preferences.read()["email"]


def test_clearing_password_or_disabling_delivery_does_not_send_old_report(profile, monkeypatch):
    db, preferences = profile
    monkeypatch.setattr("keepawin.preferences.SMTPAdapter", lambda *args, **kwargs: lambda *a: "smtp_accepted")
    preferences.save(**OPTIONS)
    assert preferences.test_email()["ok"]
    assert preferences.save(email=True)["email"]
    report = Weekly(db).generate_report("2026-12-28", "2027-01-03")
    task = preferences.report(report["id"])[0]
    assert not preferences.save(email=False)["email"]
    assert preferences.save(email=True)["email"]
    monkeypatch.setattr("keepawin.preferences.SMTPAdapter", fail_outbound)
    assert preferences.tick(NIGHT) == {}
    assert preferences.report(report["id"])[0]["id"] == task["id"]
    assert Notifications(db).list_notifications()[0]["state"] == "cancelled"
    assert not preferences.save(password=None)["verified"]
    assert not preferences.read()["configured"]


def test_notification_settings_via_authorized_loopback_api(monkeypatch, tmp_path):
    from fastapi.testclient import TestClient
    from keepawin.app import create_app

    calls = []

    def smtp(*args, **kwargs):
        def send(recipient, message):
            calls.append((recipient, message))
            return "smtp_accepted"

        return send

    monkeypatch.setattr("keepawin.preferences.SMTPAdapter", smtp)
    application = create_app(data_dir=tmp_path / "http", port=8765, worker=False)
    with TestClient(application, base_url=BASE, client=("127.0.0.1", 50001)) as http:
        assert http.post("/api/test_email", json={}).status_code == 403
        session = http.get("/api/session").json()
        http.headers.update({"X-KeepAWin": session["token"], "Origin": BASE})
        assert not http.post("/api/settings", json={}).json()["desktop"]
        response = http.post(
            "/api/settings_save", json={**OPTIONS, "configured": True, "verified": True, "email": True},
        )
        assert response.status_code == 200
        assert response.json()["configured"] and not response.json()["verified"]
        assert calls == []
        result = http.post("/api/test_email", json={})
        assert result.status_code == 200 and result.json()["ok"]
        assert http.post("/api/settings_save", json={"email": True}).json()["email"]
        assert calls == [
            (OPTIONS["recipient"], {"title": COPY["notificationTitle"], "body": COPY["test_mail_body"]})
        ]


def test_publish_enqueues_in_same_transaction_and_hooks_only_real_transitions(profile):
    db, preferences = profile
    weekly = Weekly(db)
    preferences.save(desktop=True)
    calls = []

    def post_publish(conn, report_id):
        calls.append(report_id)
        assert preferences.on_published(conn, report_id)[0]["state"] == "queued"

    def fail_after_enqueue(conn, report_id):
        post_publish(conn, report_id)
        raise RuntimeError("synthetic interruption before commit")

    start, end = "2026-12-28", "2027-01-03"
    weekly.on_published = fail_after_enqueue
    with pytest.raises(RuntimeError, match="interruption before commit"):
        weekly.generate_report(start, end, now=NIGHT)
    assert weekly.list_reports() == []
    assert preferences.notifications.list_notifications() == []

    weekly.on_published = post_publish
    first = weekly.generate_report(start, end, now=NIGHT)
    assert len(calls) == 2
    assert weekly.generate_report(start, end, now=NIGHT)["id"] == first["id"]
    assert weekly.publish_report(first["id"], now=NIGHT)["id"] == first["id"]
    assert weekly.get_report(first["id"])["id"] == first["id"]
    assert len(calls) == 2

    Archive(db).create("新快照保留原文和投递分开", start)
    draft = weekly.generate_report(start, end, now=NIGHT)
    assert draft["state"] == "draft"
    weekly.on_published = fail_after_enqueue
    with pytest.raises(RuntimeError, match="interruption before commit"):
        weekly.publish_report(draft["id"], now=NIGHT)
    assert weekly.get_report(draft["id"])["state"] == "draft"
    assert [row["target"] for row in preferences.notifications.list_notifications()] == [str(first["id"])]

    weekly.on_published = post_publish
    published = weekly.publish_report(draft["id"], now=NIGHT)
    assert published["state"] == "published"
    assert sorted(row["target"] for row in preferences.notifications.list_notifications()) == [
        str(first["id"]), str(draft["id"]),
    ]


def test_same_published_snapshot_does_not_enqueue_for_later_enabled_channel(profile):
    db, preferences = profile
    weekly = Weekly(db)
    weekly.on_published = preferences.on_published
    start, end = "2026-12-28", "2027-01-03"
    first = weekly.generate_report(start, end, now=NIGHT)
    assert preferences.notifications.list_notifications() == []
    preferences.save(desktop=True)
    assert weekly.generate_report(start, end, now=NIGHT, publish=True)["id"] == first["id"]
    assert weekly.publish_report(first["id"], now=NIGHT)["id"] == first["id"]
    assert preferences.notifications.list_notifications() == []


@pytest.mark.parametrize("change, reason", [
    ("turn_off", "disabled"),
    ("record", "already_recorded"),
])
def test_daily_is_rechecked_after_claim_before_using_windows_adapter(profile, monkeypatch, change, reason):
    db, preferences = profile
    preferences.save(desktop=True, daily=True)
    factory = preferences._message
    deliveries = []

    def change_policy(task):
        assert preferences.notifications.list_notifications()[0]["state"] == "sending"
        if change == "turn_off":
            preferences.save(daily=False)
        else:
            Archive(db).create("投递前刚写下的事项", DAY)
        return factory(task)

    monkeypatch.setattr(preferences, "_message", change_policy)
    monkeypatch.setattr(
        "keepawin.preferences.WindowsToastAdapter",
        lambda: lambda recipient, message: deliveries.append(message) or "windows_submitted",
    )
    assert preferences.tick(NIGHT) == {"cancelled": 1}
    assert deliveries == []
    task, = preferences.notifications.list_notifications()
    assert (task["state"], task["error_code"], task["attempts"]) == ("cancelled", reason, 0)
    if change == "turn_off":
        monkeypatch.setattr(preferences, "_message", factory)
        preferences.save(daily=True)
        assert preferences.tick(NIGHT) == {"sent": 1}
        assert len(deliveries) == 1


def test_smtp_recipient_rechecked_after_claim(profile, monkeypatch):
    db, preferences = profile
    deliveries = []

    def smtp(*args, **kwargs):
        def send(recipient, message):
            deliveries.append((recipient, message))
            return "smtp_accepted"

        return send

    monkeypatch.setattr("keepawin.preferences.SMTPAdapter", smtp)
    preferences.save(**OPTIONS)
    assert preferences.test_email()["ok"]
    preferences.save(email=True)
    weekly = Weekly(db, on_published=preferences.on_published)
    report = weekly.generate_report("2026-12-28", "2027-01-03", now=NIGHT)
    factory = preferences._message

    def change_recipient(task):
        assert preferences.notifications.list_notifications()[0]["state"] == "sending"
        preferences.save(recipient="new-reader@example.test")
        return factory(task)

    monkeypatch.setattr(preferences, "_message", change_recipient)
    assert preferences.tick(NIGHT) == {"cancelled": 1}
    assert deliveries == [
        (OPTIONS["recipient"], {"title": COPY["notificationTitle"], "body": COPY["test_mail_body"]})
    ]
    queued, = preferences.notifications.list_notifications()
    assert (queued["target"], queued["state"], queued["attempts"]) == (str(report["id"]), "cancelled", 0)


def test_previous_day_reminder_is_cancelled_if_local_midnight_passes_after_claim(profile, monkeypatch):
    _, preferences = profile
    preferences.save(desktop=True, daily=True)
    clock = [datetime(2027, 1, 4, 23, 59).astimezone()]

    class LocalClock(datetime):
        @classmethod
        def now(cls, tz=None):
            return clock[0].astimezone(tz) if tz else clock[0]

    monkeypatch.setattr("keepawin.preferences.datetime", LocalClock)
    monkeypatch.setattr("keepawin.preferences.WindowsToastAdapter", fail_outbound)
    factory = preferences._message

    def midnight(task):
        assert preferences.notifications.list_notifications()[0]["state"] == "sending"
        clock[0] += timedelta(minutes=2)
        return factory(task)

    monkeypatch.setattr(preferences, "_message", midnight)
    assert preferences.tick() == {"cancelled": 1}
    task, = preferences.notifications.list_notifications()
    assert (task["target"], task["state"], task["error_code"]) == (DAY, "cancelled", "reminder_expired")
