import csv
import io
import json
from pathlib import Path
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor

import pytest

from keepawin.archive import Archive
from keepawin.db import Database, sql
from keepawin import db as storage


DAY = "2026-12-31"
SECRET = "synthetic recovery passphrase"
MARK = "仅限合成测试-KAW-secret-019242"


@pytest.fixture
def archive(tmp_path):
    db = Database(tmp_path / "data")
    db.initialize()
    return Archive(db)


def reopen(path):
    db = Database(path)
    db.initialize()
    return Archive(db)


def count(db, table):
    with db.transaction() as conn:
        return conn.execute(f"SELECT count(*) FROM {table}").fetchone()[0]


def test_offline_revisions_and_best(archive):
    a = archive
    with pytest.raises(ValueError):
        a.create(" \t\n", DAY)
    one = a.create(" 第一条 \n", DAY, True)
    two = a.create("第二条", DAY)
    a.set_best(two["id"])
    assert not a.get(one["id"])["best"]
    assert sum(r["best"] for r in a.search()) == 1
    a.create("另一日", "2027-01-01", True)
    a.edit(one["id"], 1, "修改后的原文", "2027-01-01", True)
    a = reopen(a.db.data_dir)
    assert len(a.search()) == 3
    assert sum(r["best"] for r in a.search()) == 2
    assert [x["text"] for x in a.history(one["id"])] == [" 第一条 \n", "修改后的原文"]
    with pytest.raises(ValueError):
        a.edit(one["id"], 1, "过期覆盖", DAY)
    with a.db.transaction() as conn:
        assert [row[0] for row in conn.execute(
            "SELECT revision FROM jobs WHERE entry_id=? ORDER BY id", (one["id"],))] == [1, 2]
    assert a.get(one["id"])["revision"] == 2


def test_year_boundary_filter_and_sync(archive):
    a = archive
    examples = [
        ("2026-12-28", "完成共模电感原因分析，验证留到下周", "工作事业"),
        ("2026-12-29", "完成 PMP 模拟题并复盘", "学习成长"),
        (DAY, "跑步五公里", "健康运动"),
        (DAY, "完成 KeepAWin 记录页原型", "兴趣创造"),
        ("2027-01-01", "陪家人散步", "人际关系"),
        ("2027-01-02", "准备明天验证电感，今天尚未开始", "工作事业"),
        ("2027-01-03", "记录页联调完成一半", "兴趣创造"),
    ]
    for i, (day, text, category) in enumerate(examples):
        entry = a.create(text, day, i == 2, str(i))
        a.lock(entry["id"], "category", category)
    for _ in range(3):
        a.create("陪家人散步", "2027-01-01", request_id="4")
    with pytest.raises(ValueError):
        a.create("不同的原文", "2027-01-01", request_id="4")
    assert (len(a.search()), len({x["day"] for x in a.search()})) == (7, 6)
    assert len(a.search(end="2027-01-01")) == 4 and len(a.search(start="2027-01-01")) == 3
    assert not a.search("2026-12-30", DAY)
    assert len(a.search(q="电感", category="工作事业")) == 2
    assert len(a.search(q="keepawin")) == 1
    a.edit(entry["id"], 1, entry["text"], DAY)
    assert (len(a.search(end="2027-01-01")), len(a.search(start="2027-01-01"))) == (5, 2)


def test_queue_concurrent_requests(archive):
    a = archive
    with ThreadPoolExecutor(4) as pool:
        ids = list(pool.map(lambda i: a.create(str(i), DAY, True, str(i))["id"], list(range(10))*2))
    assert ids[:10] == ids[10:]
    assert count(a.db, "jobs") == count(a.db, "entry_versions") == len(a.search()) == 10
    assert sum(r["best"] for r in a.search()) == 1


def test_locks_taxonomy(archive):
    a = archive
    assert len([r for r in a.categories() if not r["parent_id"]]) == 8
    new = a.add_category("新增")
    child = a.add_category("子类别", new["id"])
    with pytest.raises(ValueError):
        a.add_category("无效层级", child["id"])
    entry_id = a.create("一条内容", DAY)["id"]
    a.lock(entry_id, "tags", ["合成"])
    a.lock(entry_id, "category", "新增")
    with pytest.raises(ValueError):
        a.lock(entry_id, "subcategory", "运动")
    a.lock(entry_id, "subcategory", "子类别")
    with pytest.raises(ValueError):
        a.unlock(entry_id, "category")
    a.edit(entry_id, 1, "新的内容", DAY)
    assert set(a.get(entry_id)["stale_locks"]) == {"tags", "category", "subcategory"}
    assert a.get(entry_id)["locks"]["tags"] == ["合成"]
    a.unlock(entry_id, "tags")
    assert "tags" not in a.get(entry_id)["locks"]
    a.update_category(new["id"], name="新类别")
    root = a.add_category("目标")
    a.update_category(new["id"], merge_into=root["id"])
    by_id = {r["id"]: r for r in a.categories()}
    assert a.search(category="目标")[0]["id"] == entry_id
    assert by_id[child["id"]]["parent_id"] == root["id"]
    assert by_id[new["id"]]["merged_into"] == root["id"] and not by_id[new["id"]]["active"]
    a.update_category(root["id"], active=False)
    assert not next(r for r in a.categories() if r["id"] == child["id"])["active"]
    assert a.get(entry_id)["locks"]["category"] == "新增"
    assert count(a.db, "category_history") >= 3


def test_disk_full_draft_recovery(archive, monkeypatch):
    a = archive
    a.save_draft(MARK, DAY)
    original = a.db._open

    def constrained():
        c = original()
        pages = c.execute("PRAGMA page_count").fetchone()[0]
        c.execute(f"PRAGMA max_page_count={pages}")
        return c

    monkeypatch.setattr(a.db, "_open", constrained)
    with pytest.raises(sql.OperationalError, match="full"):
        a.create(MARK * 50000, DAY, True)
    a = reopen(a.db.data_dir)
    assert not a.search() and count(a.db, "entry_versions") == count(a.db, "jobs") == 0
    assert a.draft()["text"] == MARK
    a.create(a.draft()["text"], DAY)
    a.clear_draft()
    assert not a.draft() and a.search()[0]["text"] == MARK


@pytest.mark.parametrize("phase", ["before", "after"])
def test_forced_exit(archive, phase):
    archive.save_draft(MARK, DAY)
    first = archive.create("之前确认", DAY, True)
    script = """
import os, sys
from keepawin.archive import Archive
from keepawin.db import Database
db = Database(sys.argv[1])
db.initialize()
a = Archive(db)
if sys.argv[2] == 'before':
    from contextlib import contextmanager
    original = db.transaction
    @contextmanager
    def interrupt(write=False):
        with original(write) as c:
            if write:
                c.execute("PRAGMA cache_size=8")
            yield c
            if write:
                os._exit(79)
    db.transaction = interrupt
a.create(a.draft()['text'] * 5000, '2026-12-31', True)
os._exit(80)
"""
    proc = subprocess.run([sys.executable, "-c", script, str(archive.db.data_dir), phase],
                          cwd=Path(__file__).resolve().parents[1], timeout=30)
    assert proc.returncode == (79 if phase == "before" else 80)
    a = reopen(archive.db.data_dir)
    assert a.draft()["text"] == MARK
    assert len(a.search()) == count(a.db, "jobs") == count(a.db, "entry_versions") == 1 + int(phase == "after")
    assert a.get(first["id"])["text"] == first["text"]
    assert a.get(first["id"])["best"] == int(phase == "before")
    if phase == "after":
        assert a.search()[0]["text"] == MARK * 5000 and a.search()[0]["best"]


def test_encryption(archive, tmp_path, capfd):
    a = archive
    a.save_draft(MARK, DAY)
    a.create(MARK, DAY)
    assert not a.db.path.read_bytes().startswith(b"SQLite format 3")
    wrong_db = Database(a.db.data_dir)
    wrong_db._key = b"\x01" * 32
    with pytest.raises(sql.DatabaseError):
        with wrong_db.transaction() as c:
            c.execute("SELECT * FROM entries").fetchall()
    with a.db.transaction(write=True) as c:
        c.execute("UPDATE entries SET text=?", (MARK * 200,))
        assert c.execute("PRAGMA temp_store").fetchone()[0] == 2
        for f in tmp_path.rglob("*"):
            if f.is_file():
                assert MARK.encode() not in f.read_bytes()
        c.rollback()
    assert MARK not in "".join(capfd.readouterr())


def test_recovery_deleted_and_tampered(archive, tmp_path):
    a = archive
    entry_id = a.create(MARK, DAY, True)["id"]
    a.edit(entry_id, 1, MARK + "v2", DAY)
    a.lock(entry_id, "category", "工作事业")
    snapshot, versions = a.search(), a.history(entry_id)
    backup = tmp_path / "backup.kaw"
    meta = a.db.backup(backup, SECRET)
    assert MARK.encode() not in backup.read_bytes() and SECRET.encode() not in backup.read_bytes()
    a.delete(entry_id, 2)
    assert not a.search() and not a.search(q=MARK)
    before = a.db.path.read_bytes()
    preview = Database.preview(backup, SECRET)
    assert preview["entries"] == 1 and preview["entry_versions"] == 2
    assert preview["sha256"] == meta["sha256"]
    target = tmp_path / "separate"
    with pytest.raises(FileExistsError):
        Database.restore(backup, SECRET, a.db.data_dir)
    with pytest.raises(ValueError):
        Database.restore(backup, SECRET + "!", target)
    assert not target.exists()
    corrupt = tmp_path / "corrupt"
    corrupt.write_bytes(backup.read_bytes()[:-1])
    with pytest.raises(ValueError):
        Database.restore(corrupt, SECRET, target)
    assert not target.exists()
    Database.restore(backup, SECRET, target)
    restored = reopen(target)
    assert restored.search() == snapshot and restored.history(entry_id) == versions
    assert before == a.db.path.read_bytes()
    assert not a.search() and backup.exists()


def test_migration_rollback(archive, monkeypatch):
    a = archive
    a.create(MARK, DAY)
    before = a.db.path.read_bytes()
    original = storage.MIGRATIONS

    def failed(c):
        c.execute("ALTER TABLE entries ADD COLUMN extra TEXT")
        c.execute("DELETE FROM jobs")
        raise InterruptedError

    monkeypatch.setattr(storage, "MIGRATIONS", (*original, failed))
    with pytest.raises(InterruptedError):
        reopen(a.db.data_dir)
    checkpoint, = a.db.data_dir.glob("before-v*")
    assert (checkpoint / a.db.path.name).read_bytes() == before
    monkeypatch.setattr(storage, "MIGRATIONS", original)
    rolled_back = reopen(checkpoint)
    assert rolled_back.search() == reopen(a.db.data_dir).search()
    assert count(a.db, "jobs") == count(rolled_back.db, "jobs") == 1
    with a.db.transaction() as c:
        assert "extra" not in [r[1] for r in c.execute("PRAGMA table_info(entries)")]


def test_export(archive):
    a = archive
    sample = '完成，"引号"\n第二行'
    entry_id = a.create(sample, DAY, True)["id"]
    a.lock(entry_id, "category", "工作事业")
    with pytest.raises(ValueError):
        a.export("json")
    record, = json.loads(a.export("json", True))
    assert record["text"] == sample and record["locks"] == {"category": "工作事业"}
    row, = csv.DictReader(io.StringIO(a.export("csv", True).decode("utf-8-sig")))
    assert row["day"] == DAY and row["text"] == sample and set(row) == set(record)
    md = a.export("md", True).decode()
    assert DAY in md and sample.replace("\n", "\n    ") in md and "今日最佳" in md
    a.delete(entry_id, 1)
    assert json.loads(a.export("json", True)) == []



def test_preview_rejects_invalid_envelope(archive, tmp_path, capfd):
    a = archive
    a.create(MARK, DAY)
    file = tmp_path / "good.kaw"
    a.db.backup(file, SECRET)
    before = a.db.path.read_bytes()
    with pytest.raises(ValueError):
        Database.preview(file, SECRET + "wrong")
    with pytest.raises(FileExistsError):
        a.db.backup(file, SECRET)
    original = file.read_bytes()
    for cut in (0, 20, 100, len(original)-17):
        malformed = tmp_path / f"broken{cut}.kaw"
        malformed.write_bytes(original[:cut])
        with pytest.raises(ValueError):
            Database.preview(malformed, SECRET)
    tampered = tmp_path / "modified.kaw"
    tampered.write_bytes(original.replace(b'"demo": false', b'"demo": true', 1))
    with pytest.raises(ValueError):
        Database.preview(tampered, SECRET)
    assert before == a.db.path.read_bytes() and a.search()[0]["text"] == MARK
    output = "".join(capfd.readouterr())
    assert SECRET not in output and MARK not in output
    for path in tmp_path.rglob("*"):
        if path.is_file():
            assert SECRET.encode() not in path.read_bytes()


def test_backup_weekly_references_and_pause(archive, tmp_path):
    from keepawin.weekly import Weekly
    from keepawin.notify import Notifications
    a = archive
    entry = a.create(MARK, DAY)
    with a.db.transaction(write=True) as c:
        c.execute("""CREATE TABLE analyses(id INTEGER PRIMARY KEY,entry_id TEXT,revision INTEGER,
                     result_json TEXT,active INTEGER)""")
        c.execute("INSERT INTO analyses VALUES(1,?,1,'{}',1)", (entry["id"],))
    weekly = Weekly(a.db)
    weekly.initialize()
    report = weekly.generate_report("2026-12-28", "2027-01-03", publish=True)
    queue = Notifications(a.db)
    queue.initialize()
    queue.enqueue_report(report["id"], "windows")
    a.edit(entry["id"], 1, "新版原文", DAY)
    backup = tmp_path / "weekly.kaw"
    a.db.backup(backup, SECRET)
    preview = Database.preview(backup, SECRET)
    assert preview["reports"] == 1 and preview["analyses"] == 1 and preview["entry_versions"] == 2
    target = tmp_path / "restored"
    Database.restore(backup, SECRET, target)
    restored = reopen(target)
    assert restored.db.verify()["reports"] == 1
    with restored.db.transaction() as c:
        assert c.execute("SELECT state FROM weekly_notifications").fetchone()[0] == "paused"
    with a.db.transaction(write=True) as c:
        assert c.execute("SELECT state FROM weekly_notifications").fetchone()[0] == "queued"
        c.execute("DELETE FROM analyses")
    with pytest.raises(ValueError):
        a.db.verify()



def test_real_v1_upgrade_and_checkpoint(tmp_path, monkeypatch):
    original = storage.MIGRATIONS
    with monkeypatch.context() as scoped:
        scoped.setattr(storage, "MIGRATIONS", original[:1])
        db = Database(tmp_path / "v1")
        db.initialize()
        with db.transaction(write=True) as c:
            c.execute("INSERT INTO drafts VALUES ('new',?,?,?)", (DAY, MARK, "2026-12-31"))
        assert db.verify()["schema"] == 1
        saved = db.path.read_bytes()
    new = reopen(db.data_dir)
    checkpoint, = db.data_dir.glob("before-v2-*")
    assert (checkpoint / db.path.name).read_bytes() == saved
    assert new.draft()["text"] == MARK
    assert new.db.verify()["schema"] == 3 and len(new.categories()) == 24


def test_incomplete_key_and_version_fails_closed(archive, tmp_path):
    entry = archive.create(MARK, DAY)
    broken = Database(tmp_path / "isolated")
    broken.data_dir.mkdir()
    broken.path.write_bytes(archive.db.path.read_bytes())
    before = broken.path.read_bytes()
    with pytest.raises(ValueError):
        broken.initialize()
    assert not broken.key_path.exists() and before == broken.path.read_bytes()
    broken.key_path.write_bytes(b"not a key")
    with pytest.raises(OSError):
        broken.initialize()
    assert before == broken.path.read_bytes()
    with archive.db.transaction(write=True) as c:
        c.execute("PRAGMA user_version=9999")
    with pytest.raises(ValueError):
        reopen(archive.db.data_dir)
    assert archive.get(entry["id"])["text"] == MARK



def test_worker_late_result_and_restart(archive):
    from keepawin.analysis import Analysis
    a = archive
    entry = a.create("已完成旧版分析", DAY)
    a.lock(entry["id"], "tags", ["人工选择"])
    for i in range(9):
        a.create(f"已完成合成任务{i}", DAY)

    class Delayed:
        def analyze(self, text, cats, cfg):
            if text == entry["text"]:
                a.edit(entry["id"], 1, "已完成新版分析", DAY)
            return dict(title="合成", category="工作事业", subcategory="项目推进", tags=[],
                        status="已完成", kind="任务", value="完成分析", evidence=text, uncertainty="")

    worker = Analysis(a.db, Delayed())
    worker.initialize()
    assert worker.run_one()
    assert worker.history(entry["id"]) == []
    assert worker.entries(q="新版")[0]["analysis"] is None
    worker.initialize()
    worker.initialize()
    for _ in range(10):
        assert worker.run_one()
    assert not worker.run_one()
    with a.db.transaction() as c:
        assert c.execute("SELECT count(*) FROM analyses WHERE active=1").fetchone()[0] == 10
        assert c.execute("SELECT count(*) FROM jobs WHERE state='superseded'").fetchone()[0] == 1
    current, = worker.entries(q="新版", category="工作事业")
    assert current["locks"]["tags"] == ["人工选择"] and current["analysis"]["evidence"] == current["text"]



def test_subcategory_lock_tracks_identity_and_renames(archive):
    a = archive
    entry_id = a.create("阅读", DAY)["id"]
    with a.db.transaction(write=True) as c:
        c.execute("""CREATE TABLE analyses(id INTEGER PRIMARY KEY,entry_id TEXT,revision INTEGER,
                     result_json TEXT,active INTEGER)""")
        c.execute("INSERT INTO analyses VALUES(1,?,1,?,1)", (entry_id, json.dumps(
            {"category": "学习成长", "subcategory": "阅读"})))
    a.lock(entry_id, "subcategory", "阅读")
    child = next(r for r in a.categories() if r["name"] == "阅读")
    a.update_category(child["id"], name="读书")
    a.lock(entry_id, "category", "学习成长")
    from keepawin.archive import effective_categories
    with a.db.transaction() as c:
        locks = a.get(entry_id)["locks"]
        assert locks["subcategory"] == "阅读"
        assert effective_categories(c, "学习成长", "阅读", locks=locks, entry_id=entry_id) == ("学习成长", "读书")


def test_demo_mode_survives_backup(tmp_path):
    source = tmp_path / "synthetic-demo"
    source.mkdir()
    (source / "demo-only").touch()
    archive = reopen(source)
    path = tmp_path / "demo.kaw"
    archive.db.backup(path, SECRET)
    target = tmp_path / "demo-restored"
    Database.restore(path, SECRET, target)
    marker = target / "demo-only"
    assert marker.exists()
    marker.unlink()
    assert reopen(target).db.is_demo()



def test_effective_parent_and_child_merges(archive):
    from keepawin.archive import effective_categories

    a = archive
    root = next(r for r in a.categories() if r["name"] == "学习成长")
    child = next(r for r in a.categories() if r["name"] == "阅读")
    other = a.add_category("试用主类")
    same = a.add_category("阅读", other["id"])
    dest = a.add_category("归并子类", other["id"])

    def project(locks=None):
        with a.db.transaction() as c:
            return effective_categories(c, "学习成长", "阅读", locks=locks)

    assert project({"category": "试用主类"}) == ("试用主类", None)
    a.update_category(child["id"], name="读书")
    a.update_category(root["id"], name="学习类")
    assert project() == ("学习类", "读书")
    a.update_category(root["id"], merge_into=other["id"])
    assert project() == ("试用主类", "读书")
    a.update_category(child["id"], merge_into=dest["id"])
    assert project() == ("试用主类", "归并子类")
    a.update_category(dest["id"], active=False)
    assert project() == ("试用主类", None)
    with a.db.transaction() as c:
        assert effective_categories(c, "试用主类", "阅读") == ("试用主类", same["name"])
    a.update_category(other["id"], active=False)
    assert project() == (None, None)


def test_subcategory_lock_resists_same_name_in_other_group(archive):
    from keepawin.analysis import Analysis

    a = archive
    analysis = Analysis(a.db, None)
    analysis.initialize()
    dest = a.add_category("另一个主类")
    a.add_category("阅读", dest["id"])
    entry = a.create("完成阅读", DAY)
    key = entry["id"]
    with a.db.transaction(write=True) as c:
        c.execute("""INSERT INTO analyses(entry_id,revision,result_json,active,config_id,created_at)
            VALUES (?,1,?,1,'9b',?)""",
            (key, json.dumps({"category": "学习成长", "subcategory": "阅读"}), DAY))
    a.lock(key, "category", "另一个主类")
    assert not analysis.entries()[0]["analysis"]["subcategory"]
    a.unlock(key, "category")
    a.lock(key, "subcategory", "阅读")
    with a.db.transaction(write=True) as c:
        c.execute("UPDATE analyses SET active=0")
        c.execute("""INSERT INTO analyses(entry_id,revision,result_json,active,config_id,created_at)
            VALUES (?,1,?,1,'9b',?)""",
            (key, json.dumps({"category": "另一个主类", "subcategory": "阅读"}), DAY))
    assert analysis.entries(category="学习成长")[0]["analysis"]["category"] == "学习成长"
    assert not analysis.entries(category="另一个主类")
    with pytest.raises(ValueError):
        a.lock(key, "category", "另一个主类")
    child = next(r for r in a.categories() if r["name"] == "阅读" and r["parent_id"] != dest["id"])
    a.update_category(child["id"], name="书籍")
    assert analysis.entries()[0]["locks"]["subcategory"] == "书籍"
    assert a.get(key)["locks"]["subcategory"] == "阅读"
    assert analysis.history(key)[0]["result"]["category"] == "另一个主类"


def test_legacy_backup_demo_and_locked_child(tmp_path, monkeypatch):
    from keepawin.archive import effective_categories
    from keepawin.weekly import Weekly
    from cryptography.hazmat.primitives.ciphers.aead import AESGCM
    import hashlib

    old = tmp_path / "old"
    with monkeypatch.context() as scoped:
        scoped.setattr(storage, "MIGRATIONS", storage.MIGRATIONS[:2])
        a = reopen(old)
        Weekly(a.db).initialize()
        key = a.create("隔离样例", DAY)["id"]
        with a.db.transaction(write=True) as c:
            c.execute("INSERT INTO weekly_scheduler(key,value) VALUES('demo_seed','1')")
            c.executemany("INSERT INTO field_locks VALUES(?,?,?,1)", [
                (key, "category", json.dumps("学习成长")),
                (key, "subcategory", json.dumps("阅读")),
            ])
        child = next(r for r in a.categories() if r["name"] == "阅读")
        a.update_category(child["id"], name="书籍")
        snapshot = a.db.path.read_bytes()
        header = storage._MAGIC + b"a" * 16 + b"b" * 12
        header += json.dumps({"sha256": hashlib.sha256(snapshot).hexdigest(),
                              "schema": 2, "created_at": DAY}).encode() + b"\n"
        cipher = AESGCM(storage._wrapping_key(SECRET, b"a" * 16))
        backup = tmp_path / "legacy.kaw"
        backup.write_bytes(header + cipher.encrypt(b"b" * 12, a.db._key, header) + snapshot)
    assert Database.preview(backup, SECRET)["demo"] is True
    target = tmp_path / "new"
    Database.restore(backup, SECRET, target)
    assert (target / "demo-only").exists()
    recovered = reopen(target)
    assert recovered.db.verify()["schema"] == 3 and recovered.db.is_demo()
    locks = recovered.get(key)["locks"]
    with recovered.db.transaction() as c:
        assert effective_categories(c, None, None, locks=locks, entry_id=key) == ("学习成长", "书籍")
    assert a.db.path.read_bytes() == snapshot



def test_http_demo_backup_cannot_open_as_live(tmp_path):
    from fastapi.testclient import TestClient
    from keepawin.app import create_app

    def client(path, demo):
        return TestClient(create_app(data_dir=path, demo=demo, worker=False),
                          base_url="http://127.0.0.1:8789", client=("127.0.0.1", 50001))

    with client(tmp_path / "demo", True) as c:
        session = c.get("/api/session").json()
        assert session["demo"]
        c.headers.update({"X-KeepAWin": session["token"]})
        backup = c.post("/api/backup", json={"recovery": SECRET}).json()
        params = {"name": backup["name"], "recovery": SECRET}
        assert c.post("/api/preview", json=params).json()["demo"] is True
        restored = c.post("/api/restore", json={**params, "confirmed": True}).json()
        target = Path(restored["path"])
        assert restored["demo"] and (target / "demo-only").exists()
    with client(target, True) as c:
        assert c.get("/api/session").json()["demo"]
    (target / "demo-only").unlink()
    with pytest.raises(RuntimeError, match="archive_mode_mismatch"):
        with client(target, False):
            pass
    formal = tmp_path / "formal"
    with client(formal, False) as c:
        assert not c.get("/api/session").json()["demo"]
    (formal / "demo-only").touch()
    with pytest.raises(RuntimeError, match="archive_mode_mismatch"):
        with client(formal, True):
            pass



def test_legacy_ambiguous_child_is_preserved_for_manual_review(tmp_path, monkeypatch):
    from keepawin.archive import effective_categories
    directory = tmp_path / "ambiguous"
    with monkeypatch.context() as scoped:
        scoped.setattr(storage, "MIGRATIONS", storage.MIGRATIONS[:2])
        a = reopen(directory)
        key = a.create("阅读", DAY)["id"]
        extra = a.add_category("另一个主类")
        a.add_category("阅读", extra["id"])
        with a.db.transaction(write=True) as c:
            c.execute("INSERT INTO field_locks VALUES(?,?,?,1)", (key, "subcategory", json.dumps("阅读")))
            c.execute("CREATE TABLE analyses(entry_id TEXT,revision INTEGER,result_json TEXT)")
            c.executemany("INSERT INTO analyses VALUES(?,1,?)", [
                (key, json.dumps({"category": name})) for name in ["学习成长", "另一个主类"]])
    a = reopen(directory)
    entry = a.get(key)
    assert entry["locks"]["subcategory"] == "阅读" and "subcategory" in entry["stale_locks"]
    with a.db.transaction() as c:
        assert effective_categories(c, "学习成长", "阅读", locks=entry["locks"],
                                    entry_id=key) == ("学习成长", None)


def test_failed_create_restores_its_versioned_draft(archive, monkeypatch):
    from keepawin import archive as source
    draft = archive.save_draft(MARK, DAY, expected=None)
    def fail_write(*args):
        raise OSError("interrupted")
    monkeypatch.setattr(source, "_version", fail_write)
    with pytest.raises(OSError, match="interrupted"):
        archive.create(MARK, DAY, request_id="aborted", draft_version=draft["version"])
    assert archive.draft() == draft
    assert not archive.search()
