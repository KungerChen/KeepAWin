from datetime import UTC, date, datetime, timedelta
import json
import smtplib

import pytest

from keepawin.archive import Archive
from keepawin.db import Database
from keepawin.notify import DeliveryFailed, Notifications, ReceiptUnknown, SMTPAdapter
from keepawin.weekly import Weekly


START = "2026-12-28"
END = "2027-01-03"
NOW = datetime(2027, 1, 4, 8, tzinfo=UTC)


def archive_db(tmp_path):
    db = Database(tmp_path / "weekly-isolated")
    db.initialize()
    with db.transaction(write=True) as conn:
        conn.execute(
            """CREATE TABLE IF NOT EXISTS analyses(
                id INTEGER PRIMARY KEY, entry_id TEXT NOT NULL, revision INTEGER NOT NULL,
                result_json TEXT NOT NULL, active INTEGER NOT NULL DEFAULT 1,
                config_id TEXT NOT NULL, created_at TEXT NOT NULL)"""
        )
    return db


@pytest.fixture
def store(tmp_path):
    db = archive_db(tmp_path)
    weekly = Weekly(db)
    weekly.initialize()
    return Archive(db), weekly


def result(text, *, category="工作事业", status="已完成", tags=("样例",), title="样例"):
    return {
        "title": title, "category": category, "subcategory": "", "tags": list(tags),
        "status": status, "kind": "测试事项", "value": "", "evidence": text, "uncertainty": "",
    }


def set_initial(archive, entry, data):
    with archive.db.transaction(write=True) as conn:
        conn.execute("UPDATE analyses SET active=0 WHERE entry_id=?", (entry["id"],))
        conn.execute(
            """INSERT INTO analyses(entry_id,revision,result_json,config_id,created_at)
               VALUES(?,?,?,?,?)""",
            (entry["id"], entry["revision"], json.dumps(data, ensure_ascii=False), "fake", NOW.isoformat()),
        )


def add(archive, text, day, *, best=False, initial=True, **features):
    entry = archive.create(text, day, best)
    if initial:
        set_initial(archive, entry, result(text, **features))
    return entry


def test_review_windows_sixteen_day_catchup_and_version_deduplication(store):
    archive, weekly = store
    last_check = date(2026, 12, 19)
    weekly.schedule_due(last_check, now=NOW)
    missed = [
        add(archive, f"事项 {i}", (last_check + timedelta(days=i)).isoformat())
        for i in range(16)
    ]
    one = weekly.enqueue_review("2026-12-31", "2026-12-31", now=NOW)
    week = weekly.enqueue_review(START, END, now=NOW)
    assert one["counts"] == {"queued": 1}
    assert week["counts"] == {"queued": 7}
    with pytest.raises(ValueError, match="review_window_maximum_seven_days"):
        weekly.enqueue_review("2026-12-27", END, now=NOW)

    due = weekly.schedule_due("2027-01-04", now=NOW)
    windows = [(job["start"], job["end"]) for job in due["review_jobs"] if job["trigger"] == "week"]
    assert windows == [
        ("2026-12-14", "2026-12-20"), ("2026-12-21", "2026-12-27"), (START, END)
    ]
    assert all(
        (date.fromisoformat(job["end"]) - date.fromisoformat(job["start"])).days <= 6
        for job in due["review_jobs"]
    )
    assert sum(job["trigger"] == "milestone" for job in due["review_jobs"]) == 1
    assert len(due["reports"]) == 3
    calls = []
    assert weekly.run_reviews(lambda text: calls.append(text) or result(text), now=NOW) == {"reviewed": 16}
    assert set(calls) == {entry["text"] for entry in missed}
    reopened = Weekly(archive.db)
    reopened.initialize()
    assert reopened.schedule_due("2027-01-04", now=NOW)["review_jobs"] == []
    assert reopened.run_reviews(lambda text: pytest.fail(text), now=NOW) == {}
    edited = archive.edit(missed[0]["id"], 1, "旧日期的新版", missed[0]["day"])
    set_initial(archive, edited, result(edited["text"]))
    jobs = reopened.schedule_due("2027-01-04", now=NOW)["review_jobs"]
    assert [(job["start"], job["end"], job["counts"]) for job in jobs] == [
        (missed[0]["day"], missed[0]["day"], {"queued": 1})
    ]
    assert reopened.run_reviews(result, now=NOW) == {"reviewed": 1}


def test_blind_review_chooses_current_lock_and_late_revision_is_rejected(store):
    archive, weekly = store
    locked = add(archive, "明确来源的记录", START, status="计划", title="初判不应传入")
    raced = add(archive, "这条在盲审期间编辑", END)
    weekly.enqueue_review(START, END, now=NOW)
    inputs = []

    def reviewer(text):
        inputs.append(text)
        if text == raced["text"]:
            archive.edit(raced["id"], 1, "编辑后的记录", END)
        else:
            archive.lock(locked["id"], "status", "部分完成")
        return result(text, status="已完成", title="新标题")

    assert weekly.run_reviews(reviewer, now=NOW) == {"reviewed": 1, "superseded": 1}
    assert inputs == [locked["text"], raced["text"]]
    differences = weekly.list_differences()
    assert all(item["entry_id"] == locked["id"] for item in differences)
    status = next(item for item in differences if item["field"] == "status")
    assert (status["state"], status["old_value"], status["new_value"]) == ("locked", "部分完成", "已完成")
    with pytest.raises(ValueError, match="field_locked"):
        weekly.resolve(status["id"], "accept", now=NOW)
    arbitrate = weekly.arbitrate(status["id"], lambda text: result(text, status="计划"))
    assert arbitrate["arbitration"]["status"] == "计划"
    assert archive.get(locked["id"])["locks"]["status"] == "部分完成"
    assert archive.get(raced["id"])["text"] == "编辑后的记录"


def test_review_decisions_restore_lock_and_validate_evidence(store):
    archive, weekly = store
    entry = add(archive, "保存完整的原文", START, title="初判标题", status="计划", tags=("标签", "标签"))
    weekly.enqueue_review(START, END, now=NOW)
    assert weekly.run_reviews(
        lambda text: {**result(text), "evidence": "不存在的引用"}, now=NOW
    ) == {"retry": 1}
    assert weekly.list_differences() == []
    later = NOW + timedelta(minutes=1)
    assert weekly.run_reviews(
        lambda text: result(text, title="复核标题", tags=("标签",)), now=later
    ) == {"reviewed": 1}
    rows = {row["field"]: row for row in weekly.list_differences()}
    assert rows["tags_dedup"]["state"] == "automatic"
    assert rows["tags_dedup"]["history"][0]["actor"] == "rule"
    report = weekly.generate_report(START, END, now=later)
    assert report["view"]["period"]["facts"][0]["fields"]["tags"] == ["标签"]
    assert report["view"]["period"]["stats"]["disputed"] == 1
    title = rows["title"]["id"]
    assert weekly.resolve(title, "accept", now=later)["state"] == "accepted"
    assert archive.get(entry["id"])["locks"] == {"title": "复核标题"}
    assert weekly.resolve(title, "undo", now=later)["state"] == "pending"
    assert archive.get(entry["id"])["locks"] == {}
    status = rows["status"]["id"]
    assert weekly.resolve(status, "ignore", now=later)["state"] == "ignored"
    weekly.resolve(status, "undo", now=later)
    assert weekly.resolve(status, "correct", value="部分完成", now=later)["state"] == "corrected"
    archive.lock(entry["id"], "status", "已完成")
    with pytest.raises(ValueError, match="lock_changed"):
        weekly.resolve(status, "undo", now=later)
    status_difference = next(row for row in weekly.list_differences() if row["id"] == status)
    assert [event["action"] for event in status_difference["history"]] == ["ignore", "undo", "correct"]
    assert archive.get(entry["id"])["text"] == entry["text"]


def test_cross_year_fact_report_and_revision_history_do_not_require_model(store):
    archive, weekly = store
    rows = [
        (START, "完成共模电感原因分析，验证留到下周", "工作事业", "已完成"),
        ("2026-12-29", "完成 PMP 模拟题并复盘", "学习成长", "已完成"),
        ("2026-12-31", "跑步五公里", "健康运动", "已完成"),
        ("2026-12-31", "完成 KeepAWin 记录页原型", "兴趣创造", "已完成"),
        ("2027-01-01", "陪家人散步", "人际关系", "已完成"),
        ("2027-01-02", "准备明天验证电感，今天尚未开始", "工作事业", "计划"),
        (END, "记录页联调完成一半", "兴趣创造", "部分完成"),
    ]
    previous = add(archive, "上周记录", "2026-12-25", initial=False)
    current = []
    for i, (day, text, category, status) in enumerate(rows):
        entry = archive.create(text, day, i == 2, request_id=f"week-{i}")
        set_initial(archive, entry, result(text, category=category, status=status))
        current.append(entry)
    for _ in range(3):
        assert archive.create(rows[4][1], rows[4][0], request_id="week-4")["id"] == current[4]["id"]
    weekly.schedule_due("2027-01-04", now=NOW)
    assert weekly.run_reviews(None, now=NOW) == {}
    first = weekly.generate_report(START, END, now=NOW)
    stats = first["view"]["period"]["stats"]
    assert (stats["items"], stats["record_days"], stats["best"], stats["unreviewed"]) == (7, 6, 1, 7)
    assert stats["by_status"] == {"已完成": 5, "部分完成": 1, "计划": 1, "待确认": 0}
    assert stats["by_year"] == {"2026": 4, "2027": 3}
    assert stats["longest_streak"] == stats["ending_streak"] == 4
    assert first["view"]["cumulative"]["stats"]["items"] == 8
    assert first["view"]["cumulative"]["facts"][0]["entry_id"] == previous["id"]
    assert weekly.generate_report(START, END, now=NOW)["id"] == first["id"]
    for conclusion in first["view"]["period"]["conclusions"]:
        record = weekly.report_evidence(first["id"], conclusion["entry_id"], conclusion["revision"])
        assert conclusion["quote"] in record["text"]
    old = current[0]
    archive.edit(old["id"], old["revision"], "改写后的说明", START)
    assert weekly.get_report(first["id"])["stale"]
    second = weekly.generate_report(START, END, now=NOW)
    assert second["version"] == 2 and second["state"] == "draft"
    assert second["revision_diff"]["changed"] == [old["id"]]
    assert weekly.report_evidence(first["id"], old["id"], 1)["text"] == old["text"]
    with pytest.raises(KeyError):
        weekly.report_evidence(second["id"], old["id"], 1)
    with pytest.raises(ValueError, match="stale_report"):
        weekly.publish_report(first["id"], now=NOW)
    assert weekly.publish_report(second["id"], now=NOW)["state"] == "published"


def test_classification_locks_refresh_both_period_and_cumulative(store):
    archive, weekly = store
    entry = add(archive, "更早的一条事项", "2026-12-25")
    current = add(archive, "当前周期记录", END, category="待分类")
    first = weekly.generate_report(START, END, now=NOW)
    assert first["view"]["period"]["stats"]["by_category"] == {"": 1}
    archive.lock(entry["id"], "category", "兴趣创造")
    assert weekly.get_report(first["id"])["stale"]
    second = weekly.generate_report(START, END, now=NOW)
    assert second["view"]["cumulative"]["stats"]["by_category"] == {"兴趣创造": 1, "": 1}
    archive.lock(current["id"], "status", "计划")
    with pytest.raises(ValueError, match="stale_report"):
        weekly.publish_report(second["id"], now=NOW)
    assert weekly.generate_report(START, END, now=NOW)["view"]["period"]["stats"]["by_status"]["计划"] == 1


def test_recovery_refusal_uncertain_receipt_and_daily_skip(store):
    archive, weekly = store
    notifications = Notifications(archive.db)
    notifications.initialize()
    report = weekly.generate_report(START, END, now=NOW)
    report_id = report["id"]
    windows = notifications.enqueue_report(report_id, "windows", now=NOW)
    smtp = notifications.enqueue_report(report_id, "smtp", "reader@example.test", now=NOW)
    assert notifications.enqueue_report(report_id, "windows", now=NOW)["id"] == windows["id"]
    assert notifications.enqueue_reminder("2027-01-04", "windows", now=NOW) is None
    daily = notifications.enqueue_reminder("2027-01-04", "windows", enabled=True, now=NOW)
    add(archive, "私人的检测原文", "2027-01-04", initial=False)
    sent = []

    def factory(item):
        assert set(item) == {"kind", "channel", "target", "id"}
        return {"title": "KeepAWin", "body": "可查看报告"}

    def unknown(recipient, message):
        sent.append((recipient, message))
        raise ReceiptUnknown("windows_receipt_unknown")

    def refused(recipient, message):
        sent.append((recipient, message))
        raise DeliveryFailed("recipient_refused")

    adapters = {"windows": unknown, "smtp": refused}
    assert notifications.deliver(adapters, factory, today="2027-01-04", now=NOW) == {
        "unknown": 1, "failed": 1,
    }
    fresh = Notifications(archive.db)
    fresh.initialize()
    by_id = {row["id"]: row for row in fresh.list_notifications()}
    assert by_id[windows["id"]]["state"] == "unknown"
    assert by_id[smtp["id"]]["error_code"] == "recipient_refused"
    assert by_id[daily["id"]]["error_code"] == "already_recorded"
    assert all("私人的检测原文" not in str(message) for _, message in sent)
    for elapsed in (5, 20):
        assert fresh.deliver(
            adapters, factory, today="2027-01-04", now=NOW + timedelta(minutes=elapsed),
        ) == {"failed": 1}
    assert fresh.deliver(
        adapters, factory, today="2027-01-04", now=NOW + timedelta(days=1),
    ) == {}
    assert fresh.pause_unverified() == 2
    assert fresh.retry_or_confirm(windows["id"], "confirm", now=NOW)["receipt"] == "user_confirmed"
    assert {row["id"]: row for row in fresh.list_notifications()}[smtp["id"]]["state"] == "paused"


def test_interrupted_delivery_never_retries_automatically(store):
    archive, weekly = store
    notifications = Notifications(archive.db)
    notifications.initialize()
    report = weekly.generate_report(START, END, now=NOW)
    notification = notifications.enqueue_report(report["id"], "windows", now=NOW)
    assert notifications._claim(NOW, "2027-01-04", ("windows",))["id"] == notification["id"]
    rebooted = Notifications(archive.db)
    output = rebooted.deliver(
        {"windows": lambda *args: pytest.fail("would duplicate")},
        lambda item: pytest.fail("message would be regenerated"),
        today="2027-01-04", now=NOW + timedelta(minutes=6),
    )
    assert output == {}
    assert rebooted.list_notifications()[0]["state"] == "unknown"


def test_smtp_is_opt_in_and_splits_refusal_from_connection_loss(monkeypatch):
    made = []

    class SyntheticSMTP:
        error = smtplib.SMTPRecipientsRefused({"reader@example.test": (550, b"no recipient")})

        def __init__(self, host, port, **kwargs):
            made.append((host, port))

        def ehlo(self):
            return (250, b"ok")

        def starttls(self, **kwargs):
            return (220, b"ok")

        def send_message(self, email):
            assert email["To"] == "reader@example.test"
            assert "私密原文" not in email.get_content()
            if self.error:
                raise self.error
            return {}

        def close(self):
            return None

    monkeypatch.setattr(smtplib, "SMTP", SyntheticSMTP)
    message = {"title": "KeepAWin", "body": "可查看报告", "url": "http://localhost:8765/"}
    options = {
        "host": "smtp.example.test", "sender": "sender@example.test",
        "verified_recipients": ("reader@example.test",),
    }
    with pytest.raises(DeliveryFailed, match="smtp_not_configured"):
        SMTPAdapter(**options)("reader@example.test", message)
    client = SMTPAdapter(**options, enabled=True)
    with pytest.raises(DeliveryFailed, match="smtp_not_configured"):
        client("unverified@example.test", message)
    assert made == []
    with pytest.raises(DeliveryFailed, match="recipient_refused"):
        client("reader@example.test", message)
    SyntheticSMTP.error = smtplib.SMTPServerDisconnected()
    with pytest.raises(ReceiptUnknown, match="smtp_receipt_unknown"):
        client("reader@example.test", message)
    SyntheticSMTP.error = None
    assert client("reader@example.test", message) == "smtp_accepted"


def test_injected_errors_and_correct_controls_in_simulated_review(store):
    archive, weekly = store
    expected = {}
    locked = set()
    for i in range(100):
        text = f"已知标准样例 {i:02d}"
        item = add(archive, text, START, category="学习成长" if i < 20 else "工作事业")
        expected[item["id"]] = "工作事业"
        if i >= 20 and i % 7 == 0:
            archive.lock(item["id"], "category", "工作事业")
            locked.add(item["id"])
    weekly.enqueue_review(START, END, now=NOW)

    def blind(text):
        # Deliberately allow abstention and exercise a bad suggestion on a locked correct control.
        index = int(text[-2:])
        if index == 0:
            return result(text, category="待分类")
        return result(text, category="学习成长" if index == 21 else "工作事业")

    assert weekly.run_reviews(blind, now=NOW, limit=100) == {"reviewed": 100}
    diffs = weekly.list_differences()
    assert len(diffs) == 21
    assert len([diff for diff in diffs if diff["state"] == "locked"]) == 1
    adopted = corrections = erroneous = abstained = 0
    for diff in diffs:
        entry_id = diff["entry_id"]
        if diff["new_value"] == "待分类":
            abstained += 1
            continue
        if diff["state"] == "locked":
            assert entry_id in locked
            continue
        outcome = weekly.resolve(diff["id"], "accept", now=NOW)
        adopted += outcome["state"] == "accepted"
        corrections += diff["new_value"] == expected[entry_id]
        erroneous += diff["new_value"] != expected[entry_id]
    assert (adopted, corrections, abstained, erroneous, corrections - erroneous) == (19, 19, 1, 0, 19)
    assert all(archive.get(entry_id)["locks"]["category"] == "工作事业" for entry_id in locked)


def test_auto_dedup_can_be_disabled_and_batch_reverted(store):
    archive, weekly = store
    entry = add(archive, "确定性的标签", START, tags=("标签", "标签"))
    job = weekly.enqueue_review(START, START, now=NOW)
    assert weekly.run_reviews(lambda text: result(text, tags=("标签",)), now=NOW) == {"reviewed": 1}
    assert weekly.generate_report(START, END, now=NOW)["view"]["period"]["facts"][0]["fields"]["tags"] == ["标签"]
    assert weekly.undo_automatic(job["id"], now=NOW) == 1
    assert weekly.undo_automatic(job["id"], now=NOW) == 0
    tags = weekly.generate_report(START, END, now=NOW)["view"]["period"]["facts"][0]["fields"]["tags"]
    assert tags == ["标签", "标签"]
    assert archive.get(entry["id"])["locks"] == {}
    weekly.set_auto_dedup(False)
    add(archive, "后续重复标签", END, tags=("重复", "重复"))
    weekly.enqueue_review(END, END, now=NOW)
    assert weekly.run_reviews(lambda text: result(text, tags=("重复",)), now=NOW) == {"reviewed": 1}
    assert {diff["state"] for diff in weekly.list_differences()} == {"reverted"}


def test_windows_toast_passes_safe_message_without_shell_interpolation(monkeypatch):
    from types import SimpleNamespace
    from keepawin import notify

    submitted = []

    def invoke(argv, **kwargs):
        assert argv[-2] == "-Command"
        assert "不进入命令文本" not in argv[-1]
        payload = json.loads(kwargs["input"])
        submitted.append(payload)
        assert payload["url"] == "http://127.0.0.1:8765/#report/1"
        assert payload["body"] == "& <不进入命令文本>"
        return SimpleNamespace(returncode=0, stdout=b"windows_submitted")

    monkeypatch.setattr(notify.subprocess, "run", invoke)
    adapter = notify.WindowsToastAdapter()
    message = {
        "title": "KeepAWin", "body": "& <不进入命令文本>",
        "url": "http://127.0.0.1:8765/#report/1",
    }
    with pytest.raises(DeliveryFailed, match="message_invalid"):
        adapter("local", {**message, "url": "https://example.test/report"})
    assert submitted == []
    assert adapter("local", message) == "windows_submitted"
    assert len(submitted) == 1


def test_restore_pauses_report_notifications_that_were_missing_from_backup(store):
    archive, weekly = store
    notifications = Notifications(archive.db)
    notifications.initialize()
    first = weekly.generate_report(START, END, now=NOW)
    assert notifications.pause_unverified(today="2027-01-04") == 0
    old = notifications.enqueue_report(first["id"], "windows", now=NOW)
    assert (old["state"], old["error_code"]) == ("paused", "restored_receipt_unverified")
    missing = notifications.enqueue_reminder("2027-01-04", "windows", enabled=True, now=NOW)
    assert missing["state"] == "paused"
    new = notifications.enqueue_reminder("2027-01-05", "windows", enabled=True, now=NOW)
    assert new["state"] == "queued"


def test_taxonomy_rename_revises_current_report_and_retains_old_report_evidence(store):
    archive, weekly = store
    entry = add(archive, "已有主类的记录", START)
    archive.lock(entry["id"], "category", "工作事业")
    first = weekly.generate_report(START, END, now=NOW)
    category = next(row for row in archive.categories() if row["name"] == "工作事业")
    archive.update_category(category["id"], name="事业记录")
    assert weekly.get_report(first["id"])["stale"]
    revision = weekly.generate_report(START, END, now=NOW)
    assert revision["view"]["period"]["stats"]["by_category"] == {"事业记录": 1}
    assert weekly.report_evidence(first["id"], entry["id"], 1)["fields"]["category"] == "工作事业"
    assert archive.get(entry["id"])["locks"]["category"] == "工作事业"


def test_same_revision_can_be_reviewed_after_active_analysis_changes(store):
    archive, weekly = store
    entry = add(archive, "同一版本的原文内容", START, title="初判甲", status="计划")
    weekly.enqueue_review(START, END, now=NOW)
    assert weekly.run_reviews(lambda text: result(text, title="旧复核标题"), now=NOW) == {"reviewed": 1}
    old = {item["field"]: item for item in weekly.list_differences()}
    weekly.resolve(old["title"]["id"], "correct", value="人工锁定标题", now=NOW)
    before = weekly.generate_report(START, END, now=NOW)
    assert before["view"]["period"]["facts"][0]["fields"]["title"] == "人工锁定标题"

    set_initial(archive, entry, result(entry["text"], title="初判乙", status="待确认"))
    assert weekly.get_report(before["id"])["stale"]
    weekly.enqueue_review(START, END, now=NOW)
    assert weekly.run_reviews(
        lambda text: result(text, title="新复核标题", status="部分完成"), now=NOW,
    ) == {"reviewed": 1}
    weekly.enqueue_review(START, END, now=NOW)
    assert weekly.run_reviews(lambda text: pytest.fail("同一初判已经复核"), now=NOW) == {}

    diffs = weekly.list_differences()
    old_by_id = {item["id"]: item for item in diffs if item["review_id"] == old["status"]["review_id"]}
    assert len(old_by_id) == 2
    assert old_by_id[old["title"]["id"]]["history"][0]["action"] == "correct"
    assert {item["state"] for item in old_by_id.values()} == {"superseded"}
    with pytest.raises(ValueError, match="difference_superseded"):
        weekly.resolve(old["status"]["id"], "accept", now=NOW)
    latest = {item["field"]: item for item in diffs if item["review_id"] != old["status"]["review_id"]}
    assert latest["title"]["state"] == "locked"
    assert latest["title"]["old_value"] == "人工锁定标题"
    assert latest["status"]["old_value"] == "待确认"
    weekly.resolve(latest["status"]["id"], "accept", now=NOW)
    revised = weekly.generate_report(START, END, now=NOW)
    assert (revised["version"], revised["state"]) == (2, "draft")
    period, cumulative = revised["view"]["period"], revised["view"]["cumulative"]
    assert [fact["entry_id"] for fact in period["facts"]] == [entry["id"]]
    assert period["stats"]["items"] == cumulative["stats"]["items"] == 1
    assert period["stats"]["by_status"]["部分完成"] == 1
    assert period["facts"][0]["fields"]["title"] == "人工锁定标题"
    assert weekly.report_evidence(before["id"], entry["id"], 1)["fields"]["status"] == "计划"


def test_review_result_arriving_after_analysis_replacement_is_superseded(store):
    archive, weekly = store
    entry = add(archive, "模型复核正在处理的原文", START, status="计划")
    weekly.enqueue_review(START, END, now=NOW)

    def late_review(text):
        assert text == entry["text"]
        set_initial(archive, entry, result(text, status="待确认"))
        return result(text, status="已完成")

    assert weekly.run_reviews(late_review, now=NOW) == {"superseded": 1}
    assert weekly.list_differences() == []
    assert weekly.generate_report(START, END, now=NOW)["view"]["period"]["stats"]["unreviewed"] == 1
    weekly.enqueue_review(START, END, now=NOW)
    assert weekly.run_reviews(lambda text: result(text, status="部分完成"), now=NOW) == {"reviewed": 1}
    difference, = weekly.list_differences()
    assert (difference["old_value"], difference["new_value"]) == ("待确认", "部分完成")
    assert archive.get(entry["id"])["revision"] == 1


def test_review_schema_upgrade_keeps_ids_history_and_a_verified_encrypted_checkpoint(tmp_path, monkeypatch):
    from keepawin.weekly import _SCHEMA

    db = archive_db(tmp_path)
    archive, weekly = Archive(db), Weekly(db)
    with db.transaction(write=True) as conn:
        for sql in _SCHEMA:
            if "weekly_review_waiting_for_analysis" not in sql:
                conn.execute(sql.replace("UNIQUE(entry_id,revision,base_analysis_id)", "UNIQUE(entry_id,revision)"))

    reviewed = add(archive, "旧档案已审原文", START, status="计划")
    weekly.enqueue_review(START, START, now=NOW)
    assert weekly.run_reviews(result, now=NOW) == {"reviewed": 1}
    difference, = weekly.list_differences()
    weekly.resolve(difference["id"], "accept", now=NOW)
    weekly.resolve(difference["id"], "undo", now=NOW)
    weekly.resolve(difference["id"], "correct", value="部分完成", now=NOW)
    first = weekly.generate_report(START, END, now=NOW)

    waiting = add(archive, "刚发出复核请求的旧档案原文", END, initial=False)
    waiting_job = weekly.enqueue_review(END, END, now=NOW)
    with db.transaction(write=True) as conn:
        conn.execute(
            """UPDATE weekly_reviews SET state='running',lease='v1-review-lease',lease_until=?
               WHERE entry_id=?""", ((NOW + timedelta(minutes=30)).isoformat(), waiting["id"]),
        )
    tables = ("weekly_jobs", "weekly_reviews", "weekly_job_items", "weekly_differences", "weekly_decisions")

    def evidence(database):
        with database.transaction() as conn:
            assert not conn.execute("PRAGMA foreign_key_check").fetchall()
            return {table: [dict(row) for row in conn.execute(f"SELECT * FROM {table}")] for table in tables}

    before = evidence(db)

    def reject_checkpoint(database):
        raise ValueError("synthetic checkpoint verification failure")

    with monkeypatch.context() as patch:
        patch.setattr(Database, "_inspect", reject_checkpoint)
        with pytest.raises(ValueError, match="synthetic checkpoint verification failure"):
            weekly.initialize()
    assert evidence(db) == before
    assert list(db.data_dir.glob("before-weekly-review-scope-*")) == []

    weekly.initialize()
    weekly.initialize()
    checkpoint_path, = db.data_dir.glob("before-weekly-review-scope-*")
    checkpoint = Database(checkpoint_path)
    checkpoint.initialize()
    assert checkpoint.verify()["reports"] == 1
    assert evidence(checkpoint) == before
    assert reviewed["text"].encode("utf-8") not in checkpoint.path.read_bytes()
    after = evidence(db)
    for table in ("weekly_jobs", "weekly_job_items", "weekly_differences", "weekly_decisions"):
        assert after[table] == before[table]
    assert after["weekly_reviews"][0] == before["weekly_reviews"][0]
    assert after["weekly_reviews"][1]["id"] == before["weekly_reviews"][1]["id"]
    assert after["weekly_reviews"][1]["state"] == "retry"
    assert weekly.report_evidence(first["id"], reviewed["id"], 1)["fields"]["status"] == "部分完成"

    set_initial(archive, waiting, result(waiting["text"]))
    assert weekly.run_reviews(result, now=NOW) == {"reviewed": 1}
    assert next(job for job in weekly.list_reviews() if job["id"] == waiting_job["id"])["counts"] == {"reviewed": 1}
    set_initial(archive, reviewed, result(reviewed["text"], status="待确认"))
    weekly.enqueue_review(START, START, now=NOW)
    assert weekly.run_reviews(result, now=NOW) == {"reviewed": 1}
    assert weekly.get_report(first["id"])["stale"]
    assert weekly.get_report(first["id"])["view"]["period"]["facts"][0]["text"] == reviewed["text"]
    revised = weekly.generate_report(START, END, now=NOW)
    assert revised["view"]["period"]["stats"]["items"] == revised["view"]["cumulative"]["stats"]["items"] == 2
    assert revised["view"]["period"]["stats"]["by_status"]["部分完成"] == 1


def test_report_resolves_locked_and_model_subcategory_renames_preserving_old_snapshot(store):
    archive, weekly = store
    main = next(row for row in archive.categories() if row["name"] == "工作事业")
    child = next(row for row in archive.categories() if row["name"] == "项目推进")
    other = next(row for row in archive.categories() if row["name"] == "学习成长")
    archive.add_category("项目推进", parent_id=other["id"])
    locked, model, switched = [
        add(archive, f"同一分类原文 {i}", START, initial=False) for i in range(3)
    ]
    for entry in (locked, model, switched):
        set_initial(
            archive, entry, {**result(entry["text"]), "subcategory": "项目推进"},
        )
    archive.lock(locked["id"], "subcategory", "项目推进")
    archive.lock(switched["id"], "category", "学习成长")
    first = weekly.generate_report(START, END, now=NOW)
    assert weekly.report_evidence(first["id"], locked["id"], 1)["fields"]["subcategory"] == "项目推进"
    assert weekly.report_evidence(first["id"], switched["id"], 1)["fields"]["subcategory"] is None

    archive.update_category(child["id"], name="项目进展")
    assert weekly.get_report(first["id"])["stale"]
    second = weekly.generate_report(START, END, now=NOW)
    for entry in (locked, model):
        fields = weekly.report_evidence(second["id"], entry["id"], 1)["fields"]
        assert (fields["category"], fields["subcategory"]) == (main["name"], "项目进展")
        assert weekly.report_evidence(first["id"], entry["id"], 1)["fields"]["subcategory"] == "项目推进"
    assert weekly.report_evidence(second["id"], switched["id"], 1)["fields"]["subcategory"] is None
    assert archive.get(locked["id"])["locks"]["subcategory"] == "项目推进"
