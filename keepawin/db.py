"""Windows user-bound SQLCipher storage. Backups open independently with a passphrase."""
from contextlib import closing, contextmanager
import ctypes as ct
from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import secrets
from tempfile import TemporaryDirectory
from uuid import uuid4

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
import sqlcipher3 as sql


class _Blob(ct.Structure):
    _fields_ = [("length", ct.c_uint32), ("data", ct.c_void_p)]


def _dpapi(data: bytes, *, unwrap=False):
    buf = ct.create_string_buffer(data)
    src = _Blob(len(data), ct.addressof(buf))
    out = _Blob()
    api = ct.WinDLL("crypt32", use_last_error=True)
    fn = api.CryptUnprotectData if unwrap else api.CryptProtectData
    # CRYPTPROTECT_UI_FORBIDDEN, current user only
    if not fn(ct.byref(src), None, None, None, None, 1, ct.byref(out)):
        raise OSError("Windows 用户密钥不可用")
    try:
        return ct.string_at(out.data, out.length)
    finally:
        ct.memset(out.data, 0, out.length)
        ct.windll.kernel32.LocalFree(ct.c_void_p(out.data))


def _publish(path, data):
    # Windows rename does not replace existing files. Publish only after flushing.
    temp = path.with_name(f".{uuid4().hex}.tmp")
    try:
        with temp.open("xb") as f:
            f.write(data)
            f.flush()
            os.fsync(f.fileno())
        temp.rename(path)
    finally:
        temp.unlink(missing_ok=True)


def _wrapping_key(recovery, salt):
    if not isinstance(recovery, str) or len(recovery.strip()) < 12:
        raise ValueError("恢复口令至少 12 个字符")
    return hashlib.scrypt(recovery.encode(), salt=salt, n=2**16, r=8, p=1,
                          dklen=32, maxmem=128 * 1024 * 1024)


def _v1(c):
    c.execute("""CREATE TABLE entries(
        id TEXT PRIMARY KEY NOT NULL, revision INTEGER NOT NULL CHECK(revision>=1),
        day TEXT NOT NULL, text TEXT NOT NULL CHECK(length(trim(text))>0),
        best INTEGER NOT NULL CHECK(best IN(0,1)), deleted INTEGER NOT NULL CHECK(deleted IN(0,1)),
        created_at TEXT NOT NULL, updated_at TEXT NOT NULL, timezone TEXT NOT NULL,
        source TEXT NOT NULL, request_id TEXT NOT NULL UNIQUE, CHECK(NOT(deleted AND best)))""")
    c.execute("CREATE UNIQUE INDEX best_per_day ON entries(day) WHERE best=1 AND deleted=0")
    c.execute("CREATE INDEX by_day ON entries(day,created_at) WHERE deleted=0")
    c.execute("""CREATE TABLE entry_versions(
        entry_id TEXT REFERENCES entries(id) NOT NULL, revision INTEGER NOT NULL,
        day TEXT NOT NULL, text TEXT NOT NULL, best INTEGER NOT NULL, deleted INTEGER NOT NULL,
        created_at TEXT NOT NULL, PRIMARY KEY(entry_id,revision))""")
    c.execute("""CREATE TABLE jobs(
        id INTEGER PRIMARY KEY, kind TEXT NOT NULL, entry_id TEXT NOT NULL,
        revision INTEGER NOT NULL, state TEXT NOT NULL DEFAULT 'pending',
        attempts INTEGER NOT NULL DEFAULT 0, available_at REAL NOT NULL DEFAULT 0,
        started_at REAL, error TEXT, FOREIGN KEY(entry_id,revision)
        REFERENCES entry_versions(entry_id,revision))""")
    c.execute("CREATE INDEX job_queue ON jobs(kind,state,available_at)")
    c.execute("""CREATE TABLE drafts(
        key TEXT PRIMARY KEY, day TEXT NOT NULL, text TEXT NOT NULL, updated_at TEXT NOT NULL)""")
    c.execute("""CREATE TABLE best_history(
        id INTEGER PRIMARY KEY, day TEXT NOT NULL, entry_id TEXT REFERENCES entries(id),
        best INTEGER NOT NULL, changed_at TEXT NOT NULL)""")


def _v2(c):
    from .archive import DEFAULT_CATEGORIES
    c.execute("""CREATE TABLE categories(
        id TEXT PRIMARY KEY, name TEXT NOT NULL CHECK(length(trim(name))>0),
        parent_id TEXT REFERENCES categories(id),
        active INTEGER NOT NULL DEFAULT 1 CHECK(active IN(0,1)),
        merged_into TEXT REFERENCES categories(id),
        CHECK(merged_into IS NULL OR (active=0 AND merged_into<>id)))""")
    c.execute("CREATE UNIQUE INDEX unique_category ON categories(IFNULL(parent_id,''),name)")
    c.execute("""CREATE TABLE category_history(
        id INTEGER PRIMARY KEY, category_id TEXT NOT NULL REFERENCES categories(id),
        name TEXT NOT NULL,parent_id TEXT,active INTEGER NOT NULL,merged_into TEXT,
        changed_at TEXT NOT NULL)""")
    c.execute("""CREATE TABLE field_locks(
        entry_id TEXT NOT NULL, field TEXT NOT NULL, value_json TEXT NOT NULL,
        revision INTEGER NOT NULL, PRIMARY KEY(entry_id,field),
        FOREIGN KEY(entry_id,revision) REFERENCES entry_versions(entry_id,revision))""")
    for name, children in DEFAULT_CATEGORIES.items():
        root = uuid4().hex
        c.execute("INSERT INTO categories(id,name) VALUES(?,?)", (root, name))
        c.executemany("INSERT INTO categories(id,name,parent_id) VALUES(?,?,?)",
                      [(uuid4().hex, sub, root) for sub in children])


def _demo_seed(c):
    if not c.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='weekly_scheduler'").fetchone():
        return False
    return bool(c.execute("SELECT 1 FROM weekly_scheduler WHERE key='demo_seed' AND value='1'").fetchone())


def _v3(c):
    from .archive import _migrate_subcategories
    c.execute("ALTER TABLE field_locks ADD COLUMN subcategory_id TEXT REFERENCES categories(id)")
    _migrate_subcategories(c)
    c.execute("""CREATE TABLE archive_meta(
        id INTEGER PRIMARY KEY CHECK(id=1), demo INTEGER NOT NULL CHECK(demo IN (0,1)))""")
    folder = Path(c.execute("PRAGMA database_list").fetchone()[2]).parent
    demo = (folder / "demo-only").exists() or _demo_seed(c)
    c.execute("INSERT INTO archive_meta(id,demo) VALUES(1,?)", (int(demo),))


MIGRATIONS = (_v1, _v2, _v3)
_MAGIC = b"KAW1"


class Database:
    def __init__(self, data_dir: Path):
        self.data_dir = Path(data_dir)
        self.path = self.data_dir / "archive.db"
        self.key_path = self.data_dir / "archive.key"
        self._key = None

    def _open(self):
        if self._key is None or len(self._key) != 32:
            raise ValueError("档案尚未解锁")
        c = sql.connect(str(self.path), timeout=15, isolation_level=None)
        try:
            c.row_factory = sql.Row
            c.execute("PRAGMA cipher_log_level = NONE")
            c.execute(f"""PRAGMA key = "x'{self._key.hex()}'" """)
            if not c.execute("PRAGMA cipher_version").fetchone():
                raise RuntimeError("SQLCipher 不可用")
            c.execute("PRAGMA temp_store=MEMORY")
            c.execute("PRAGMA foreign_keys=ON")
            c.execute("PRAGMA synchronous=FULL")
            if c.execute("PRAGMA journal_mode").fetchone()[0] != "delete":
                raise RuntimeError("仅允许 DELETE 日志模式")
            c.execute("SELECT count(*) FROM sqlite_master").fetchone()
            return c
        except BaseException:
            c.close()
            raise

    @contextmanager
    def transaction(self, write=False):
        with closing(self._open()) as c:
            if not write:
                c.execute("PRAGMA query_only=ON")
            c.execute("BEGIN IMMEDIATE" if write else "BEGIN")
            try:
                yield c
                c.commit()
            except BaseException:
                c.rollback()
                raise

    def initialize(self):
        self.data_dir.mkdir(parents=True, exist_ok=True)
        if not self.key_path.exists():
            if self.path.exists():
                raise ValueError("现有档案缺少本机密钥")
            try:
                _publish(self.key_path, _dpapi(secrets.token_bytes(32)))
            except FileExistsError:
                pass
        self._key = _dpapi(self.key_path.read_bytes(), unwrap=True)
        with self.transaction(write=True) as c:
            version = c.execute("PRAGMA user_version").fetchone()[0]
            if not 0 <= version <= len(MIGRATIONS):
                raise ValueError("不支持此档案版本")
            if 0 < version < len(MIGRATIONS):
                # BEGIN IMMEDIATE + DELETE journal, before any writes. This is an
                # exact copy of the last commit with no outstanding WAL pages.
                checkpoint = self.data_dir / f"before-v{version+1}-{uuid4().hex}"
                checkpoint.mkdir()
                _publish(checkpoint / self.key_path.name, self.key_path.read_bytes())
                _publish(checkpoint / self.path.name, self.path.read_bytes())
                if self._demo(c):
                    (checkpoint / "demo-only").touch()
                Database(checkpoint)._inspect()
            for number in range(version + 1, len(MIGRATIONS) + 1):
                MIGRATIONS[number - 1](c)
                c.execute(f"PRAGMA user_version={number}")
            if version < len(MIGRATIONS):
                self._verify(c)

    @staticmethod
    def _verify(c):
        if (c.execute("PRAGMA integrity_check").fetchone()[0] != "ok"
                or c.execute("PRAGMA foreign_key_check").fetchone()
                or c.execute("""SELECT 1 FROM entries e LEFT JOIN entry_versions v
                ON e.id=v.entry_id AND e.revision=v.revision
                WHERE v.entry_id IS NULL OR e.text<>v.text OR e.day<>v.day
                OR e.deleted<>v.deleted LIMIT 1""").fetchone()):
            raise ValueError("档案完整性检查失败")

        if c.execute("""SELECT 1 FROM entries e WHERE e.revision <> (
                SELECT count(*) FROM entry_versions v WHERE v.entry_id=e.id) LIMIT 1""").fetchone():
            raise ValueError("修订历史不完整")
        tables = {r[0] for r in c.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        if "analyses" in tables and c.execute("""SELECT 1 FROM analyses a LEFT JOIN entry_versions v
                ON a.entry_id=v.entry_id AND a.revision=v.revision WHERE v.entry_id IS NULL LIMIT 1""").fetchone():
            raise ValueError("分析引用缺失")
        if {"period_reports","period_facts"} & tables:
            from .periods import verify_periods
            verify_periods(c)
        if "weekly_reports" in tables:
            for report in c.execute("SELECT signature,snapshot_json FROM weekly_reports"):
                encoded = report["snapshot_json"]
                if hashlib.sha256(encoded.encode()).hexdigest() != report["signature"]:
                    raise ValueError("报告校验失败")
                for fact in json.loads(encoded)["facts"]:
                    source = (fact["entry_id"], fact["revision"])
                    version = c.execute("SELECT day,text FROM entry_versions WHERE entry_id=? AND revision=?",
                                        source).fetchone()
                    if not version or version["day"] != fact["day"] or version["text"] != fact["text"]:
                        raise ValueError("报告原文引用不匹配")
                    analysis_id = fact["analysis_id"]
                    if analysis_id is not None and ("analyses" not in tables or not c.execute(
                            "SELECT 1 FROM analyses WHERE entry_id=? AND revision=? AND id=?",
                            (*source, analysis_id)).fetchone()):
                        raise ValueError("报告分析引用不匹配")

    def _demo(self, c):
        if _demo_seed(c):
            return True
        if c.execute("PRAGMA user_version").fetchone()[0] < 3:
            return (self.data_dir / "demo-only").exists()
        return bool(c.execute("SELECT demo FROM archive_meta WHERE id=1").fetchone()[0])

    def is_demo(self):
        with self.transaction() as c:
            return self._demo(c)

    def _inspect(self):
        self._key = _dpapi(self.key_path.read_bytes(), unwrap=True)
        return self.verify()

    def verify(self):
        with self.transaction() as c:
            self._verify(c)
            counts = dict(c.execute("""SELECT count(*) AS entries,count(distinct day) AS days,
                min(day) AS first_day,max(day) AS last_day FROM entries WHERE deleted=0""").fetchone())
            for table in ("entry_versions", "field_locks", "weekly_reports", "period_reports", "analyses", "rules", "weekly_notifications", "projects", "personal_rules", "project_links"):
                if c.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name=?", (table,)).fetchone():
                    counts[table] = c.execute(f"SELECT count(*) FROM {table}").fetchone()[0]
            counts["reports"] = counts.pop("weekly_reports", 0) + counts.get("period_reports", 0)
            counts["deleted"] = c.execute("SELECT count(*) FROM entries WHERE deleted=1").fetchone()[0]
            counts["schema"] = c.execute("PRAGMA user_version").fetchone()[0]
            counts["demo"] = self._demo(c)
            return counts


    def backup(self, path: Path, recovery: str):
        salt, nonce = secrets.token_bytes(16), secrets.token_bytes(12)
        wrap = AESGCM(_wrapping_key(recovery, salt))
        with self.transaction(write=True) as c:
            self._verify(c)
            schema = c.execute("PRAGMA user_version").fetchone()[0]
            demo = self._demo(c)
            snapshot = self.path.read_bytes()
            created = datetime.now(timezone.utc).isoformat()
        meta = {"schema": schema, "demo": demo, "created_at": created,
                "sha256": hashlib.sha256(snapshot).hexdigest()}
        header = _MAGIC + salt + nonce + json.dumps(meta).encode() + b"\n"
        wrapped = wrap.encrypt(nonce, self._key, header)
        _publish(Path(path), header + wrapped + snapshot)
        return meta

    @classmethod
    def _stage(cls, path, recovery, stage):
        with Path(path).open("rb") as f:
            prefix = f.read(32)
            info = f.readline(1024)
            wrapped = f.read(48)
            if prefix[:4] != _MAGIC or len(prefix) != 32 or not info.endswith(b"\n"):
                raise ValueError("备份格式错误")
            try:
                key = AESGCM(_wrapping_key(recovery, prefix[4:20])).decrypt(
                    prefix[20:], wrapped, prefix + info)
            except InvalidTag:
                raise ValueError("backup_auth_failed") from None
            meta = json.loads(info)
            snapshot = f.read()
        if hashlib.sha256(snapshot).hexdigest() != meta["sha256"]:
            raise ValueError("备份校验失败")
        db = cls(stage)
        _publish(db.path, snapshot)
        _publish(db.key_path, _dpapi(key))
        counts = db._inspect()
        counts["demo"] = counts["demo"] or bool(meta.get("demo"))
        if counts["demo"]:
            (db.data_dir / "demo-only").touch()
        if counts["schema"] != meta["schema"] or not 1 <= counts["schema"] <= len(MIGRATIONS):
            raise ValueError("备份版本不兼容")
        return {**meta, **counts}

    @classmethod
    def preview(cls, path: Path, recovery: str):
        with TemporaryDirectory() as stage:
            return cls._stage(path, recovery, stage)

    @classmethod
    def restore(cls, path: Path, recovery: str, target_dir: Path):
        target = Path(target_dir)
        if target.exists():
            raise FileExistsError("恢复目录已存在")
        with TemporaryDirectory(dir=target.parent) as tmp:
            stage = Path(tmp) / "restore"
            stage.mkdir()
            counts = cls._stage(path, recovery, stage)
            restored = cls(stage)
            restored.initialize()
            if counts["demo"]:
                with restored.transaction(write=True) as c:
                    c.execute("UPDATE archive_meta SET demo=1 WHERE id=1 AND demo=0")
            if "weekly_notifications" in counts:
                from .notify import Notifications
                counts["paused_notifications"] = Notifications(restored).pause_unverified()
            restored.verify()
            stage.rename(target)
            return counts
