from concurrent.futures import ThreadPoolExecutor
from datetime import date, timedelta
from pathlib import Path
import os

import pytest

from keepawin.archive import Archive
from keepawin.backups import Backups, _retained
from keepawin.db import Database, _dpapi


SECRET = "isolated test phrase 4593"
TODAY = date(2026, 12, 31)


@pytest.fixture
def service(tmp_path):
    db = Database(tmp_path / "data")
    db.initialize()
    Archive(db).create("隔离备份测试数据", TODAY.isoformat(), True)
    return Backups(db)


def test_auto_disabled_then_restart_and_disable(service):
    b = service
    assert not b.enabled() and not b.list() and b.tick(TODAY) is None
    manual = b.create(SECRET)
    assert not b.enabled() and not manual["auto"]
    assert b.list()[0]["name"] == manual["name"]
    assert b.list()[0]["size"] == manual["size"]
    enabled = b.create(SECRET, auto=True)
    b = Backups(b.db)
    assert enabled["auto"] and b.enabled() and b.tick(TODAY) is None
    a = Archive(b.db)
    a.create("第二条")
    with ThreadPoolExecutor(max_workers=3) as pool:
        records = list(pool.map(b.tick, [TODAY] * 3))
    assert sum(r is not None for r in records) == 1
    assert len(b.list()) == 3
    a.create("第三条")
    assert b.tick(TODAY) is None
    daily = b.tick(TODAY + timedelta(days=1))
    assert b.preview(daily["name"], SECRET)["entries"] == 3
    assert b.tick(TODAY + timedelta(days=2)) is None
    assert SECRET.encode() not in b.state_path.read_bytes()
    assert all(SECRET.encode() not in p.read_bytes() for p in b.root.iterdir())
    b.disable()
    assert SECRET.encode() not in _dpapi(b.state_path.read_bytes(), unwrap=True)
    a.create("第四条")
    assert not Backups(b.db).enabled() and b.tick(TODAY + timedelta(days=3)) is None


def test_preview_proof_and_independent_restore(service):
    b = service
    first = b.create(SECRET, auto=True)
    name = first["name"]
    other = b.create(SECRET)["name"]
    with pytest.raises(ValueError):
        b.restore(name, SECRET, True)
    assert b.preview(name, SECRET)["entries"] == 1
    with pytest.raises(ValueError):
        b.restore(name, SECRET, False)
    with pytest.raises(ValueError):
        b.restore(other, SECRET, True)
    with pytest.raises(ValueError):
        b.restore(name, SECRET + "!", True)
    original = b.root / name
    content = original.read_bytes()
    original.write_bytes((b.root / other).read_bytes())
    with pytest.raises(ValueError):
        b.restore(name, SECRET, True)
    original.write_bytes(content)
    with pytest.raises(ValueError):
        b.preview(name, SECRET + "!")
    with pytest.raises(ValueError):
        b.restore(name, SECRET, True)
    b.preview(name, SECRET)
    Archive(b.db).create("快照之后的记录")
    result = b.restore(name, SECRET, True)
    target = Path(result["path"])
    assert target.parent == b.db.data_dir.parent and target != b.db.data_dir
    restored = Database(target)
    restored.initialize()
    assert result["entries"] == restored.verify()["entries"] == 1
    assert not Backups(restored).enabled() and b.enabled()
    assert b.db.verify()["entries"] == 2
    with pytest.raises(ValueError):
        b.restore(name, SECRET, True)


def test_reject_path_and_links(service):
    b = service
    b.list()
    outside = b.root.parent / "private.kaw"
    outside.write_bytes(b"private")
    link = b.root / "linked.kaw"
    os.link(outside, link)
    for invalid in ("../private.kaw", r"..\private.kaw", str(outside), "NUL.kaw",
                    r"C:private.kaw", "archive.db:private.kaw", link.name, "plain.txt"):
        with pytest.raises(ValueError):
            b.preview(invalid, SECRET)
    assert not b.list() and outside.read_bytes() == b"private"


def test_retention_uses_calendar_and_iso_weeks():
    end = date(2027, 1, 3)
    days = [end - timedelta(days=i) for i in range(450)]
    files = {d.isoformat(): {"day": d.isoformat()} for d in days}
    kept = {date.fromisoformat(day) for day in _retained(files)}
    assert kept == set(days[:7]) | {date(2026, 12, n) for n in (27, 20, 13)} | {
        date(2026, month, 1) - timedelta(days=1) for month in range(3, 13)
    }


def test_prune_preserves_manual_imports_and_modified_files(service):
    b = service
    manual = b.create(SECRET, auto=True)["name"]
    imported = b.root / "KeepAWin-auto-2000-01-01-unmanaged.kaw"
    imported.write_bytes(b"unmanaged")
    day = date(2026, 7, 6)
    a = Archive(b.db)
    autos = []
    for i in range(11):
        a.create(str(i))
        result = b.tick(day + timedelta(days=i))
        autos.append(b.root / result["name"])
        if i == 0:
            autos[0].write_bytes(b"changed by user")
        if i == 1:
            # Same name and identical bytes but copied by the user to a different file.
            replacement = b.root / "replacement"
            replacement.write_bytes(autos[1].read_bytes())
            replacement.replace(autos[1])
    assert (b.root / manual).exists() and imported.read_bytes() == b"unmanaged"
    assert autos[0].read_bytes() == b"changed by user"
    assert autos[1].exists() and not autos[2].exists() and not autos[3].exists()
    assert all(f.exists() for f in autos[-7:])


def test_policy_and_credential_fail_closed(service):
    b = service
    with pytest.raises(ValueError):
        b.create("short", auto=True)
    assert not b.enabled() and not b.list()
    b.state_path.write_bytes(b"user file")
    with pytest.raises(OSError):
        b.tick(TODAY)
    with pytest.raises(OSError):
        b.create(SECRET, auto=True)
    assert b.state_path.read_bytes() == b"user file"



def test_tick_failure_can_retry_without_pruning(service, monkeypatch):
    b = service
    b.create(SECRET, auto=True)
    Archive(b.db).create("新内容")
    policy = b.state_path.read_bytes()
    files = b.list()

    def no_space(*args):
        raise OSError("full")

    with monkeypatch.context() as context:
        context.setattr(b.db, "backup", no_space)
        with pytest.raises(OSError):
            b.tick(TODAY)
    assert b.state_path.read_bytes() == policy and b.list() == files
    assert b.tick(TODAY)["auto"]
