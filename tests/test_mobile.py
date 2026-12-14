"""A5 server checks. Only synthetic SQLCipher archives and loopback transports."""
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from datetime import date, timedelta
from http.client import HTTPConnection
import json
import socket
import time
from uuid import uuid4

from fastapi.testclient import TestClient
import pytest

from keepawin.mobile import ASSETS, Mobile
from keepawin.service import Journal

DESKTOP = "http://127.0.0.1:8790"
PHONE = "http://127.0.0.1:8791"
PRIVATE = "https://test.example.ts.net"
START = "2026-12-28"
END = "2027-01-03"


@pytest.fixture
def journal(tmp_path):
    j = Journal(tmp_path / "demo", DESKTOP, demo=True)
    j.initialize()
    yield j
    j.close()


@pytest.fixture
def hub(journal):
    mobile = Mobile(journal, origin=PHONE)
    mobile.initialize()
    yield mobile
    mobile.stop()


def client(hub, peer="127.0.0.1"):
    return TestClient(hub.app, base_url=hub.origin or PHONE, client=(peer, 37000),
                      headers={"Origin": hub.origin or PHONE})


def post(c, action, status=200, **params):
    r = c.post("/api/" + action, json=params)
    assert r.status_code == status, (action, r.status_code, r.json().get("code") if not r.is_success else "")
    return r.json()


def authorize(hub, c, write=True):
    issued = hub.routes()["mobile_pair"](write=write)
    info = post(c, "pair", code=issued["code"], name="测试手机")
    c.headers["X-KeepAWin"] = info["token"]
    return info


def item(index=0):
    return dict(request_id=str(uuid4()), text=f"条目 {index}",
                day=(date.fromisoformat(START) + timedelta(days=index)).isoformat(),
                timezone="Asia/Shanghai" if index % 2 else "America/Los_Angeles")


def change(entry):
    return dict(entry_id=entry["id"], stamp=entry["stamp"], revision=entry["revision"])


def test_default_disabled_no_listener_tables_or_api(journal):
    h = Mobile(journal)
    h.start()
    assert h.thread is None and h.routes()["mobile_status"]()["enabled"] is False
    with journal.db.transaction() as conn:
        assert not conn.execute("SELECT 1 FROM sqlite_master WHERE name LIKE 'mobile_%'").fetchone()
    with pytest.raises(ValueError, match="disabled"):
        h.issue(True)
    with client(h) as c:
        assert c.get("/").status_code == 403
    regular = Journal(journal.db.data_dir.parent / "unused", DESKTOP)
    with pytest.raises(ValueError):
        Mobile(regular, origin=PHONE)
    for invalid in ["http://test.example.ts.net", "https://localhost", PRIVATE + "/",
                    PRIVATE + ":65536", PRIVATE + ".invalid", PHONE + "0", "http://0.0.0.0:8791"]:
        with pytest.raises(ValueError):
            Mobile(journal, origin=invalid)


def test_only_loopback_serve_identity_and_exact_origin(journal):
    h = Mobile(journal, origin=PRIVATE)
    h.initialize()
    with client(h, "192.0.2.50") as remote:
        remote.headers["Tailscale-User-Login"] = "fixture@example.invalid"
        post(remote, "session", 403)
    with client(h) as c:
        post(c, "session", 403)
        c.headers["Tailscale-User-Login"] = "fixture@example.invalid"
        for key, value in [("Origin", "null"), ("Host", "localhost"), ("Origin", PRIVATE + ":8080"),
                           ("Sec-Fetch-Site", "cross-site"), ("Content-Type", "text/plain")]:
            assert c.post("/api/session", json={}, headers={key: value}).status_code == 403
        del c.headers["Origin"]
        post(c, "session", 403)
        c.headers["Origin"] = PRIVATE
        post(c, "session", 401)
        res = c.post("/api/pair", json=dict(name="手机", code=h.issue(True)["code"]))
        assert res.status_code == 200
        value = res.headers["set-cookie"].lower()
        assert value.startswith("__host-") and all(k in value for k in ("secure", "httponly", "samesite=strict"))
        c.headers["X-KeepAWin"] = res.json()["token"]
        assert post(c, "entries") == []
        c.headers["Tailscale-User-Login"] = "different@example.invalid"
        post(c, "session", 401)
        post(c, "entries", 401)
    h.stop()


def test_pair_code_single_use_expires_and_limits_retries(hub):
    with client(hub) as c:
        issued = hub.issue(True)
        assert issued["origin"] == PHONE and issued["expires_in"] == 300
        hub.pairing["expires"] = time.monotonic() - 1
        post(c, "pair", 401, code=issued["code"], name="过期")
        code = hub.issue()["code"]
        for _ in range(5):
            post(c, "pair", 401, code="wrong", name="错误")
        post(c, "pair", 401, code=code, name="尝试耗尽")
        code = hub.issue()["code"]
        newer = hub.issue()["code"]
        post(c, "pair", 401, code=code, name="旧码")
        assert post(c, "pair", code=newer, name="手机")["write"] is False
        post(c, "pair", 401, code=newer, name="复用")
    with pytest.raises(ValueError):
        hub.issue("false")


def test_device_bound_session_permissions_revocation_and_restart(hub):
    with client(hub) as a, client(hub) as b:
        first = authorize(hub, a)
        second = authorize(hub, b, False)
        assert first["device_id"] != second["device_id"]
        assert "credential" not in json.dumps(hub.status())
        for action in ("sync", "edit", "best"):
            assert post(b, action, 403)["code"] == "read_only"
        b.headers["X-KeepAWin"] = first["token"]
        post(b, "entries", 401)
        del a.headers["X-KeepAWin"]
        post(a, "sync", 401, items=[item()])
        a.headers["X-KeepAWin"] = hub._token(first["device_id"], int(time.time()) - 1)
        post(a, "entries", 401)
        a.headers["X-KeepAWin"] = first["token"]
        assert post(a, "entries") == []
        hub.stop()
        hub.initialize()
        post(a, "entries", 401)
        a.headers["X-KeepAWin"] = post(a, "session")["token"]
        assert post(a, "entries") == []
        disabled = Mobile(hub.journal)
        assert disabled.status()["enabled"] is False
        assert disabled.routes()["mobile_revoke"](first["device_id"]) == {"ok": True}
        assert any(d["revoked"] for d in hub.status()["devices"])
        post(a, "session", 401)
        post(a, "sync", 401, items=[item()])
        assert post(b, "session")["write"] is False
        assert hub.journal.archive.search() == []


def test_restored_backup_cannot_reactivate_revoked_cookie(hub, tmp_path):
    archive = tmp_path / "test.kaw"
    db = hub.journal.db
    restore_path = tmp_path / "restored"
    with client(hub) as c:
        first = authorize(hub, c)
        db.backup(archive, "temporary fixture phrase")
        hub.revoke(first["device_id"])
        db.restore(archive, "temporary fixture phrase", restore_path)
        copy = Journal(restore_path, DESKTOP, demo=True)
        copy.initialize()
        restored = Mobile(copy, origin=PHONE)
        restored.initialize()
        with client(restored) as other:
            other.cookies.update(c.cookies)
            post(other, "session", 401)
        restored.stop()
        copy.close()


def test_interrupted_upload_replay_and_restarts_preserve_all_ten(hub):
    items = [item(i) for i in range(10)]
    with client(hub) as c:
        authorize(hub, c)
        first = post(c, "sync", items=items[:4])["results"]
        all_items = post(c, "sync", items=items)["results"]
        assert len(all_items) == 10 and all(r["ok"] for r in all_items)
        assert first == all_items[:4]
        hub.stop()
        hub.initialize()
        c.headers["X-KeepAWin"] = post(c, "session")["token"]
        for _ in range(3):
            assert post(c, "sync", items=items)["results"] == all_items
    db = hub.journal.db
    assert db.verify()["entries"] == 10
    with db.transaction() as conn:
        assert conn.execute("SELECT COUNT(*) FROM jobs WHERE kind='analyze'").fetchone()[0] == 10
        assert conn.execute("SELECT COUNT(*) FROM mobile_receipts").fetchone()[0] == 10
    for original, receipt in zip(items, all_items):
        entry = hub.journal.archive.get(receipt["id"])
        assert entry["source"] == "mobile"
        assert receipt["revision"] == entry["revision"] == 1
        assert all(entry[k] == original[k] for k in ("day", "timezone", "text"))


def test_concurrent_retries_and_distinct_devices(hub):
    data = item()
    with client(hub) as c, client(hub) as other:
        authorize(hub, c)
        authorize(hub, other)
        def send(_):
            return post(c, "sync", items=[data])["results"][0]["id"]
        with ThreadPoolExecutor(max_workers=4) as pool:
            ids = set(pool.map(send, range(8)))
        assert len(ids) == 1
        assert post(other, "sync", items=[data])["results"][0]["id"] not in ids
        assert len(hub.journal.archive.search()) == 2


def test_invalid_batch_and_receipt_write_failure_roll_back(hub):
    good = item()
    with client(hub) as c:
        authorize(hub, c)
        for batch in ([], [good] * 21, {"a": "b"}, True):
            post(c, "sync", 400, items=batch)
        with hub.journal.db.transaction(write=True) as conn:
            conn.execute("""CREATE TRIGGER receipt_failure BEFORE INSERT ON mobile_receipts
                         BEGIN SELECT RAISE(ABORT,'fixture'); END""")
        post(c, "sync", 503, items=[good])
        assert not hub.journal.archive.search()
        with hub.journal.db.transaction(write=True) as conn:
            conn.execute("DROP TRIGGER receipt_failure")
        bad = [dict(good, day="2026-02-29"), dict(good, timezone="Not/AZone"),
               dict(good, request_id=None), dict(good, best=True), dict(good, text=" "),
               dict(good, text="\ud800"), dict(good, timezone="../x"), dict(good, text=1), None]
        # json= rejects invalid Unicode locally, send ASCII JSON to exercise server validation.
        raw = json.dumps({"items": bad + [good]})
        r = c.post("/api/sync", content=raw, headers={"Content-Type": "application/json"})
        assert r.status_code == 200
        results = r.json()["results"]
        assert all(not row["ok"] and row["code"] == "invalid_request" for row in results[:-1])
        assert results[-1]["ok"]
        assert len(hub.journal.archive.search()) == 1


@pytest.mark.parametrize("action", ["edit", "best"])
def test_lost_change_receipts_replay_only_for_same_device_and_unchanged_result(hub, action):
    store = hub.journal.archive
    original = store.create("更改前", START)
    with client(hub) as c, client(hub) as other:
        device = authorize(hub, c)
        authorize(hub, other)
        entry, = post(c, "entries")
        data = change(entry)
        data.update({"text": "更改后", "day": END} if action == "edit" else {"best": True})
        first = post(c, action, **data)
        assert post(c, action, **dict(reversed(data.items()))) == first
        hub.stop()
        hub.initialize()
        c.headers["X-KeepAWin"] = post(c, "session")["token"]
        other.headers["X-KeepAWin"] = post(other, "session")["token"]
        for _ in range(3):
            assert post(c, action, **data) == first
        assert len(store.history(original["id"])) == (2 if action == "edit" else 1)
        with hub.journal.db.transaction() as conn:
            assert conn.execute("SELECT COUNT(*) FROM best_history").fetchone()[0] == int(action == "best")
            assert conn.execute("SELECT COUNT(*) FROM jobs").fetchone()[0] == (2 if action == "edit" else 1)
            assert conn.execute("SELECT COUNT(*) FROM mobile_conflicts").fetchone()[0] == 0
        changed = dict(data, text="不同载荷") if action == "edit" else dict(data, best=False)
        assert post(c, action, 409, **changed)["current"] == first
        assert post(other, action, 409, **data)["current"] == first
        if action == "edit":
            store.edit(original["id"], 2, "电脑另行修改", END)
        else:
            store.set_best(original["id"], False)
            store.set_best(original["id"], True)
        current, = post(c, "entries")
        assert post(c, action, 409, **data)["current"] == current
        store.delete(current["id"], current["revision"])
        deleted = post(c, action, 409, **data)
        assert deleted["code"] == "deleted" and deleted["current"] is None
        hub.revoke(device["device_id"])
        post(c, action, 401, **data)


def test_change_request_ids_and_concurrent_retries(hub):
    data = item()
    with client(hub) as c:
        authorize(hub, c)
        post(c, "sync", items=[data])
        row, = post(c, "entries")
        payload = dict(change(row), text="同一项更新", day=END)
        for invalid in ("", None, True, "n/a", "a" * 97):
            post(c, "edit", 400, request_id=invalid, **payload)
        duplicate = post(c, "edit", 409, request_id=data["request_id"], **payload)
        assert duplicate["code"] == "request_mismatch" and duplicate["current"] == row
        rid = str(uuid4())
        def send(_):
            return post(c, "edit", request_id=rid, **payload)
        with ThreadPoolExecutor(max_workers=4) as pool:
            responses = list(pool.map(send, range(8)))
        assert all(r == responses[0] and r["revision"] == 2 for r in responses)
        assert len(hub.journal.archive.history(row["id"])) == 2
        changed = dict(payload, text="同号不同内容")
        assert post(c, "edit", 409, request_id=rid, **changed)["code"] == "request_mismatch"
        best = dict(change(responses[0]), best=True)
        assert post(c, "best", 409, request_id=rid, **best)["code"] == "request_mismatch"
        reuse = post(c, "sync", items=[dict(data, request_id=rid)])["results"][0]
        assert reuse["code"] == "request_mismatch" and reuse["current"] == responses[0]
        rid2 = str(uuid4())
        chosen = post(c, "best", request_id=rid2, **best)
        assert chosen["best"] and post(c, "best", request_id=rid2, **best) == chosen
        assert post(c, "edit", 409, request_id=rid, **payload)["current"] == chosen
        with hub.journal.db.transaction() as conn:
            assert conn.execute("SELECT COUNT(*) FROM mobile_change_receipts").fetchone()[0] == 2
            assert conn.execute("SELECT COUNT(*) FROM entries").fetchone()[0] == 1


def test_change_receipt_failure_rolls_back_edit_and_best(hub):
    j = hub.journal
    j.archive.create("保留旧版", START)
    with client(hub) as c:
        authorize(hub, c)
        row, = post(c, "entries")
        with j.db.transaction(write=True) as conn:
            conn.execute("""CREATE TRIGGER change_failure BEFORE INSERT ON mobile_change_receipts
                         BEGIN SELECT RAISE(ABORT,'fixture'); END""")
        post(c, "edit", 503, **change(row), text="不得留下", day=END)
        post(c, "best", 503, **change(row), best=True)
        assert post(c, "entries") == [row]
        assert len(j.archive.history(row["id"])) == 1
        with j.db.transaction() as conn:
            assert conn.execute("SELECT COUNT(*) FROM jobs").fetchone()[0] == 1
            assert conn.execute("SELECT COUNT(*) FROM best_history").fetchone()[0] == 0
            assert conn.execute("SELECT COUNT(*) FROM mobile_change_receipts").fetchone()[0] == 0


def test_conflicts_best_locks_replay_deletion_and_trace(hub):
    store = hub.journal.archive
    data = item()
    with client(hub) as c:
        authorize(hub, c)
        receipt = post(c, "sync", items=[data])["results"][0]
        a, = post(c, "entries", day=START)
        b = store.create("第二条", START)
        store.set_best(b["id"])
        stale = post(c, "best", 409, **change(a), best=True)
        assert stale["code"] == "conflict" and store.get(b["id"])["best"]
        chosen = post(c, "best", **change(stale["current"]), best=True)
        assert chosen["best"] and not store.get(b["id"])["best"]
        store.lock(a["id"], "category", "学习成长")
        stale = post(c, "edit", 409, **change(chosen), text="更新", day=START)
        assert stale["current"]["text"] == data["text"]
        updated = post(c, "edit", **change(stale["current"]), text="更新", day=END)
        assert updated["revision"] == 2 and not updated["best"] and updated["timezone"] == data["timezone"]
        assert store.get(a["id"])["locks"]["category"] == "学习成长"
        store.edit(a["id"], 2, "电脑的新版本", END)
        stale = post(c, "edit", 409, **change(updated), text="手机的新版本", day=END)
        assert stale["current"]["text"] == "电脑的新版本"
        altered = [dict(data, text="同号的另一个内容"), dict(data, timezone="UTC"), dict(data, day=END)]
        results = post(c, "sync", items=altered + [data])["results"]
        assert results[-1] == receipt
        assert all(r["code"] == "request_mismatch" and r["current"] == stale["current"] for r in results[:-1])
        assert len(store.search()) == 2
        store.delete(a["id"], 3)
        assert post(c, "edit", 409, **change(stale["current"]), text="旧请求", day=END)["current"] is None
        assert post(c, "best", 409, **change(updated), best=True)["code"] == "deleted"
        tombstone = post(c, "sync", items=[data])["results"][0]
        assert tombstone == dict(ok=False, request_id=data["request_id"], code="deleted", current=None)
        assert len(store.search()) == 1
        with hub.journal.db.transaction() as conn:
            trace = [dict(r) for r in conn.execute("SELECT * FROM mobile_conflicts ORDER BY id")]
            assert trace[-1]["reference"] == data["request_id"]
            assert {r["reason"] for r in trace} == {"conflict", "deleted", "request_mismatch"}
            assert "电脑的新版本" not in json.dumps(trace, ensure_ascii=False)


def test_bounded_reads_report_and_differences_no_private_state(hub):
    j = hub.journal
    for i in range(32):
        j.archive.create(f"更早的内容 {i}", "2026-12-01")
    text = "核对过文档"
    entry = j.archive.create(text, START, True)
    result = dict(title=text, category="工作事业", subcategory="", tags=[], status="计划",
                  kind="测试", value="", evidence=text, uncertainty="")
    with j.db.transaction(write=True) as conn:
        conn.execute("""INSERT INTO analyses(entry_id,revision,result_json,config_id,created_at,provenance,active)
                        VALUES(?,1,?,'9b',?,'private-configuration',1)""",
                     (entry["id"], json.dumps(result), START))
    j.weekly.enqueue_review(START, END)
    assert j.weekly.run_reviews(lambda _: dict(result, status="已完成")) == {"reviewed": 1}
    published = j.weekly.generate_report(START, END)
    j.archive.lock(entry["id"], "status", "部分完成")
    draft = j.weekly.generate_report(START, END, publish=False)
    with client(hub) as c:
        assert authorize(hub, c, False)["pending_count"] == 1
        rows = post(c, "entries")
        assert len(rows) == 30 and set(rows[0]) == {"day", "text", "revision", "id", "timezone", "best", "stamp"}
        assert len(post(c, "entries", q="核对")) == 1
        post(c, "entries", 400, limit=10000)
        listing = post(c, "reports")
        assert len(listing) == 1 and listing[0]["id"] == published["id"]
        assert set(listing[0]) == {"id", "period", "start", "end", "as_of", "version", "state"}
        post(c, "report", 404, report_id=draft["id"])
        report = post(c, "report", report_id=published["id"])
        assert report["stats"]["items"] == 1 and report["facts"][0]["text"] == text
        assert "更早的内容" not in json.dumps(report, ensure_ascii=False)
        assert "private-configuration" not in json.dumps(report)
        diff, = post(c, "differences")
        assert diff["source"] == text and diff["state"] == "locked"
        assert diff["old_value"] == "计划" and diff["new_value"] == "已完成"
        assert set(diff) == {"id", "day", "entry_id", "field", "source", "old_value", "new_value", "state", "evidence"}
        j.archive.edit(entry["id"], 1, "修订后", START)
        assert not post(c, "report", report_id=published["id"])["facts"]
        j.archive.delete(entry["id"], 2)
        assert post(c, "differences") == []
        assert post(c, "session")["pending_count"] == 0
        report = post(c, "report", report_id=published["id"])
        assert report["truncated"] and not report["facts"]


def test_static_allowlist_no_desktop_and_no_model_access(hub, tmp_path):
    path = tmp_path / "phone"
    path.mkdir()
    for name in ASSETS:
        (path / name).write_text(name)
    (path / "desktop.js").write_text("not for phone")
    hub.web_dir = path
    with client(hub) as c:
        assert c.get("/").text == "index.html"
        for name in ASSETS:
            assert c.get("/" + name).text == name
        for url in ("/desktop.js", "/docs", "/openapi.json", "/api/session", "/archive.key",
                    "/%2e%2e%2farchive.db", "/settings", "/api/models"):
            assert c.get(url).status_code in (404, 405)
        authorize(hub, c)
        for action in ("models", "model_route", "model_add", "profile", "settings", "settings_save",
                       "backups", "backup", "restore", "draft", "export", "hardware", "capabilities",
                       "mobile_status", "mobile_pair", "mobile_revoke", "delete", "resolve", "publish",
                       "evidence", "arbitrate", "review", "lock", "history", "analysis_history"):
            post(c, action, 404)
        response = c.post("/api/entries", json={})
        assert response.headers["Cache-Control"] == "no-store"
        assert "access-control-allow-origin" not in response.headers
        assert "frame-ancestors 'none'" in response.headers["Content-Security-Policy"]
        assert c.post("/api/entries", json={"q": "a" * (1024 * 1024)}).status_code == 413


def test_published_years_only_bounded_current_monthly_sources(hub, monkeypatch):
    from keepawin.periods import Periods

    j = hub.journal
    monkeypatch.setattr(j, "periods", None, raising=False)
    with client(hub) as c:
        post(c, "years", 401)
        device = authorize(hub, c, write=False)
        post(c, "years", 404)
        post(c, "year", 404, report_id=1)
        j.periods = Periods(j.db, j.weekly)
        j.periods.initialize()
        j.archive.create("非本年内容", "2025-12-31")
        months = [j.archive.create(f"{month} 月原文", f"2026-{month:02d}-01")
                  for month in range(1, 13)]
        best = j.archive.create("一月最佳", "2026-01-15", True)
        j.archive.lock(best["id"], "category", "兴趣创造")
        report = j.periods.generate_report("year", "2026-12-31", publish=True)
        other = j.periods.generate_report("quarter", "2026-12-31", publish=True)
        j.archive.create("未发布的新版本", "2026-02-12")
        draft = j.periods.generate_report("year", "2026-12-31", publish=False)
        row, = post(c, "years")
        assert row == dict(id=report["id"], start="2026-01-01", end="2026-12-31",
                           as_of="2026-12-31", year=2026, version=1)
        for denied in (other["id"], draft["id"]):
            post(c, "year", 404, report_id=denied)
        post(c, "year", 400, report_id=True)
        post(c, "years", 400, period="quarter")
        view = post(c, "year", report_id=row["id"])
        assert set(view) == set(row) | {"slides", "filtered", "truncated", "stats"}
        assert view["stats"] == {"items": 13, "record_days": 13, "best": 1}
        assert view["truncated"] and not view["filtered"]
        assert len(view["slides"]) == 12
        assert view["slides"][0] == dict(day="2026-01-15", text="一月最佳", best=True,
                                         entry_id=best["id"], revision=1, category="兴趣创造")
        assert [int(s["day"][5:7]) for s in view["slides"]] == list(range(1, 13))
        j.archive.delete(best["id"], 1)
        j.archive.edit(months[1]["id"], 1, "二月改写", "2026-02-01")
        filtered = post(c, "year", report_id=row["id"])
        assert filtered["filtered"] and filtered["truncated"] and filtered["stats"] == view["stats"]
        assert len(filtered["slides"]) == 11
        assert filtered["slides"][0]["entry_id"] == months[0]["id"]
        assert all(s["day"][5:7] != "02" for s in filtered["slides"])
        del c.headers["X-KeepAWin"]
        post(c, "year", 401, report_id=row["id"])
        c.headers["X-KeepAWin"] = device["token"]
        hub.revoke(device["device_id"])
        post(c, "years", 401)
        post(c, "year", 401, report_id=row["id"])


def test_real_loopback_listener_and_release(journal, tmp_path, monkeypatch):
    # This only opens a new, ephemeral loopback port, without DNS or a proxy.
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as listener:
        listener.bind(("127.0.0.1", 0))
        port = listener.getsockname()[1]
        origin = f"http://127.0.0.1:{port}"
        h = Mobile(journal, origin=origin, port=port, web_dir=tmp_path)
        with pytest.raises(OSError):
            h.start()
        assert not h.ready
    (tmp_path / "index.html").write_text("fixture")
    h.start()
    try:
        # An interrupted transfer should not leave a permanently blocked reader.
        with monkeypatch.context() as m, closing(HTTPConnection("127.0.0.1", port, timeout=3)) as stalled:
            m.setattr("keepawin.mobile.BODY_SECONDS", 0.1)
            stalled.request("POST", "/api/session", body=b"{", headers={
                "Origin": origin, "Content-Type": "application/json", "Content-Length": "5"})
            assert stalled.getresponse().status == 408
        with closing(HTTPConnection("127.0.0.1", port, timeout=5)) as c:
            def send(action, body, **headers):
                c.request("POST", "/api/" + action, body=json.dumps(body),
                          headers={"Origin": origin, "Content-Type": "application/json", **headers})
                response = c.getresponse()
                data = json.loads(response.read())
                return response, data
            c.request("GET", "/")
            assert c.getresponse().read() == b"fixture"
            response, info = send("pair", {"name": "loopback", "code": h.issue(True)["code"]})
            assert response.status == 200
            headers = {"Cookie": response.headers["set-cookie"].split(";")[0], "X-KeepAWin": info["token"]}
            sample = item()
            response, receipt = send("sync", {"items": [sample]}, **headers)
            assert response.status == 200 and receipt["results"][0]["ok"]
            assert send("sync", {"items": [sample]}, **headers)[1] == receipt
            assert send("entries", {}, **headers)[1][0]["text"] == sample["text"]
            h.revoke(info["device_id"])
            assert send("entries", {}, **headers)[0].status == 401
        with closing(HTTPConnection("127.0.0.1", port, timeout=3)) as interrupted:
            interrupted.request("POST", "/api/session", body=b"{", headers={
                "Origin": origin, "Content-Type": "application/json", "Content-Length": "5"})
            deadline = time.monotonic() + 2
            while not h.readers and time.monotonic() < deadline:
                time.sleep(0.01)
            assert h.readers
            with ThreadPoolExecutor(max_workers=1) as pool:
                pool.submit(h.stop).result(timeout=3)
            assert not h.readers
            assert interrupted.getresponse().status == 408
    finally:
        h.stop()
    assert not h.ready and h.thread is None
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        assert s.connect_ex(("127.0.0.1", port)) != 0
