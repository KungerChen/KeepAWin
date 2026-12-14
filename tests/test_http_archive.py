"""Isolated, in-process HTTP boundary and archive workflows. No service or model starts."""
from contextlib import contextmanager
import csv
from datetime import date
import io
import json
from pathlib import Path

from fastapi.testclient import TestClient
import pytest

from keepawin.app import create_app


BASE = "http://127.0.0.1:8789"
DAY = "2026-12-31"
RECOVERY = "synthetic http recovery phrase"
TEXT = '隔离测试，"引号"\n第二行'


@contextmanager
def _client(directory, host="127.0.0.1"):
    app = create_app(data_dir=directory, port=8789, worker=False)
    with TestClient(app, base_url=BASE, client=(host, 50001)) as client:
        yield client


def _request(client, action, **params):
    response = client.post("/api/" + action, json=params)
    assert response.status_code == 200, (action, response.status_code)
    assert response.headers["cache-control"] == "no-store"
    return response.json()


def _authorize(client):
    session = client.get("/api/session")
    assert session.status_code == 200
    data = session.json()
    assert data["token"] and data["demo"] is False and date.fromisoformat(data["today"])
    assert session.headers["cache-control"] == "no-store"
    assert session.headers["x-frame-options"] == "DENY"
    client.headers.update({"X-KeepAWin": data["token"], "Origin": BASE})


@pytest.fixture
def client(tmp_path):
    with _client(tmp_path / "data") as client:
        _authorize(client)
        yield client


def test_loopback_session_boundary(tmp_path):
    with _client(tmp_path / "other", "192.0.2.1") as outside:
        assert outside.get("/api/session").status_code == 403
    with _client(tmp_path / "data") as client:
        assert client.get("/api/session", headers={"Host": "elsewhere.invalid:8789"}).status_code == 403
        assert client.post("/api/create", json={"text": TEXT}).status_code == 403
        _authorize(client)
        for headers in ({"Origin": "http://elsewhere.invalid"}, {"Sec-Fetch-Site": "cross-site"},
                        {"X-KeepAWin": "not-the-session"}, {"Content-Type": "text/plain"}):
            response = client.post("/api/create", json={"text": TEXT}, headers=headers)
            assert response.status_code == 403 and response.json()["code"] == "forbidden"
        assert client.post("/api/create", json={"text": "x" * 1048576}).status_code == 413
        assert client.post("/api/create", json=["invalid"]).status_code == 400
        assert client.post("/api/create", json={"text": TEXT, "best": 1}).status_code == 400
        assert client.post("/api/unknown", json={}).status_code == 404
        assert not _request(client, "entries")


def test_archive_round_trip_and_reopen(tmp_path):
    data_dir = tmp_path / "data"
    with _client(data_dir) as c:
        _authorize(c)
        _request(c, "save_draft", text=TEXT, day=DAY)
        assert _request(c, "draft")["text"] == TEXT
        assert c.post("/api/create", json={"text": "\n ", "day": DAY}).status_code == 400
        assert _request(c, "draft")["text"] == TEXT
        args = dict(text=TEXT, day=DAY, request_id="http-test-1", best=True)
        first = _request(c, "create", **args)
        assert _request(c, "create", **args)["id"] == first["id"]
        _request(c, "clear_draft")
        assert not (_request(c, "draft") or {}).get("text")
        second = _request(c, "create", text="另一条", day=DAY)
        _request(c, "best", entry_id=second["id"])
        rows = _request(c, "entries", start=DAY, end=DAY)
        assert len(rows) == 2 and [r["id"] for r in rows if r["best"]] == [second["id"]]
        assert all(r["job"] == "pending" and r["analysis"] is None for r in rows)
        updated = _request(c, "edit", entry_id=first["id"], revision=1,
                           text="新版原文", day="2027-01-01")
        assert updated["revision"] == 2
        stale = c.post("/api/delete", json={"entry_id": first["id"], "revision": 1})
        assert stale.status_code == 409 and stale.json()["code"] == "conflict"
        assert len(_request(c, "entries", end=DAY)) == 1
        assert _request(c, "entries", q="新版")[0]["id"] == first["id"]
    with _client(data_dir) as c:
        _authorize(c)
        assert _request(c, "entry", entry_id=first["id"])["text"] == "新版原文"
        versions = _request(c, "history", entry_id=first["id"])
        assert [v["text"] for v in versions] == [TEXT, "新版原文"]
        _request(c, "delete", entry_id=first["id"], revision=2)
        assert [r["id"] for r in _request(c, "entries")] == [second["id"]]


def test_taxonomy_and_manual_locks(client):
    c = client
    roots = [r for r in _request(c, "categories") if r["parent_id"] is None]
    assert len(roots) == 8
    parent = _request(c, "add_category", name="试用主类")
    child = _request(c, "add_category", name="试用子类", parent_id=parent["id"])
    bad = c.post("/api/add_category", json={"name": "三级", "parent_id": child["id"]})
    assert bad.status_code == 400
    entry_id = _request(c, "create", text=TEXT, day=DAY)["id"]
    for key, value in (("category", "试用主类"), ("subcategory", "试用子类"), ("tags", ["合成"])):
        row = _request(c, "lock", entry_id=entry_id, field=key, value=value)
        assert row["locks"][key] == value
    _request(c, "category", category_id=parent["id"], name="改名主类")
    matched, = _request(c, "entries", category="改名主类")
    assert matched["locks"]["category"] == "改名主类"
    assert matched["locks"]["tags"] == ["合成"]
    _request(c, "unlock", entry_id=entry_id, field="tags")
    assert "tags" not in _request(c, "entry", entry_id=entry_id)["locks"]
    merged = _request(c, "category", category_id=parent["id"], merge_into=roots[0]["id"])
    assert not merged["active"] and merged["merged_into"] == roots[0]["id"]
    assert _request(c, "entries", category=roots[0]["name"])[0]["id"] == entry_id
    assert not _request(c, "category", category_id=child["id"], active=False)["active"]


def test_manual_backup_preview_and_restore(client, tmp_path):
    c = client
    _request(c, "create", text=TEXT, day=DAY)
    assert not _request(c, "auto_backup")
    invalid = c.post("/api/backup", json={"recovery": "short"})
    assert invalid.status_code == 400 and not _request(c, "backups")
    backup = _request(c, "backup", recovery=RECOVERY, auto=True)
    assert _request(c, "auto_backup") is True
    copies = _request(c, "backups")
    assert [r["name"] for r in copies] == [backup["name"]]
    assert RECOVERY not in json.dumps(copies)
    params = {"name": backup["name"], "recovery": RECOVERY}
    before = c.post("/api/restore", json={**params, "confirmed": True})
    assert before.status_code == 400
    wrong = c.post("/api/preview", json={**params, "recovery": RECOVERY + "!"})
    assert wrong.status_code == 400 and RECOVERY not in wrong.text and TEXT not in wrong.text
    assert wrong.json()["code"] == "backup_auth_failed"
    preview = _request(c, "preview", **params)
    assert preview["entries"] == 1 and preview["sha256"] == backup["sha256"]
    assert c.post("/api/restore", json={**params, "confirmed": False}).status_code == 400
    _request(c, "create", text="快照后的内容", day=DAY)
    restored = _request(c, "restore", **params, confirmed=True)
    target = Path(restored["path"])
    assert target.parent == tmp_path and target != tmp_path / "data"
    assert restored["entries"] == 1 and len(_request(c, "entries")) == 2
    with _client(target) as other:
        _authorize(other)
        assert not _request(other, "auto_backup")
        record, = _request(other, "entries")
        assert record["text"] == TEXT
    _request(c, "auto_backup_off")
    assert not _request(c, "auto_backup")


@pytest.mark.parametrize("fmt", ["json", "csv", "markdown"])
def test_export_requires_confirmation(client, fmt):
    _request(client, "create", text=TEXT, day=DAY)
    declined = client.post("/api/export", json={"fmt": fmt})
    assert declined.status_code == 400 and "content-disposition" not in declined.headers
    response = client.post("/api/export", json={"fmt": fmt, "confirmed": True})
    assert response.status_code == 200 and response.headers["cache-control"] == "no-store"
    assert response.headers["content-type"] == "application/octet-stream"
    filename = response.headers["content-disposition"]
    assert filename.startswith("attachment;") and filename.endswith("." + ("md" if fmt == "markdown" else fmt) + '"')
    if fmt == "markdown":
        assert DAY in response.text and TEXT.replace("\n", "\n    ") in response.text
    else:
        records = json.loads(response.content) if fmt == "json" else csv.DictReader(
            io.StringIO(response.content.decode("utf-8-sig")))
        row, = records
        assert row["text"] == TEXT and row["day"] == DAY


def test_stale_draft_cannot_replace_clear_or_submit_another_windows_text(client):
    first = _request(client, "save_draft", day=DAY, text="甲", expected=None)
    assert first["version"] == _request(client, "draft")["version"]
    current = _request(client, "save_draft", day=DAY, text="乙", expected=first["version"])
    assert current["version"] != first["version"]
    for version in (None, first["version"]):
        for action, payload in (
            ("clear_draft", dict(expected=version)),
            ("save_draft", dict(day=DAY, text="丙", expected=version)),
            ("create", dict(day=DAY, text="丙", best=True, draft_key="new", draft_version=version)),
        ):
            r = client.post("/api/" + action, json=payload)
            assert r.status_code == 409 and r.json()["code"] == "draft_conflict"
            assert _request(client, "draft") == current
            assert _request(client, "entries") == []
    accepted = dict(day=DAY, text="丙", draft_key="new", draft_version=current["version"], request_id="cas-retry")
    row = _request(client, "create", **accepted)
    assert _request(client, "draft") is None
    newer = _request(client, "save_draft", day=DAY, text="下一条", expected=None)
    assert _request(client, "create", **accepted)["id"] == row["id"]
    assert _request(client, "draft") == newer
    assert len(_request(client, "entries")) == 1


def test_backfill_has_an_independent_draft_and_empty_version_guard(client):
    today = _request(client, "save_draft", text="保留今天的草稿", day=DAY, expected=None)
    key, day = "day:2026-11-30", "2026-11-30"
    note = _request(client, "save_draft", text="补充", day=day, key=key, expected=None)
    _request(client, "create", text=note["text"], day=day, draft_key=key, draft_version=note["version"])
    assert _request(client, "draft", key=key) is None
    assert _request(client, "draft") == today
    stale = client.post('/api/save_draft', json=dict(key=key,day=day,text="旧副本",expected=note['version']))
    assert stale.status_code == 409
    assert _request(client, "draft", key=key) is None
