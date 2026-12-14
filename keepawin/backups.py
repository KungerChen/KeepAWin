"""Desktop-only backup policy. The auto-backup credential never enters the database."""
from contextlib import contextmanager
from datetime import date, datetime, timezone
import hashlib
import hmac
import json
import os
from pathlib import Path
import secrets
import shutil
import stat
from tempfile import TemporaryDirectory
from threading import RLock
from uuid import uuid4

from .db import Database, _dpapi


def _linked(info):
    return bool(info.st_file_attributes & stat.FILE_ATTRIBUTE_REPARSE_POINT)


def _regular(path):
    info = path.lstat()
    if _linked(info) or not stat.S_ISREG(info.st_mode) or info.st_nlink != 1:
        raise ValueError("不支持链接或特殊文件")
    return info


def _digest(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def _identity(path):
    info = _regular(path)
    return [info.st_dev, info.st_ino, info.st_birthtime_ns]


def _retained(records):
    keep = set()
    days, weeks, months = set(), set(), set()
    for name, record in sorted(records.items(), key=lambda pair: pair[1]["day"], reverse=True):
        day = date.fromisoformat(record["day"])
        for seen, bucket, limit in (
                (days, day, 7), (weeks, day.isocalendar()[:2], 4), (months, (day.year, day.month), 12)):
            if len(seen) < limit and bucket not in seen:
                seen.add(bucket)
                keep.add(name)
    return keep


class Backups:
    def __init__(self, db: Database):
        self.db = db
        self.root = db.data_dir.absolute() / "backups"
        self.state_path = self.root.parent / "backup-policy.dpapi"
        self._lock = RLock()
        self._proof_key = secrets.token_bytes(32)
        self._preview = None

    def _check_root(self):
        for directory in reversed(self.root.parents):
            if _linked(directory.lstat()):
                raise ValueError("备份目录不允许链接")
        self.root.mkdir(exist_ok=True)
        info = self.root.lstat()
        if not stat.S_ISDIR(info.st_mode) or _linked(info):
            raise ValueError("备份目录不允许链接")

    def _path(self, name):
        if (not isinstance(name, str) or not name.endswith(".kaw") or name.startswith(".")
                or "/" in name or "\\" in name or ":" in name or os.path.isreserved(name)):
            raise ValueError("备份文件名无效")
        path = self.root / name
        _regular(path)
        return path

    def _state(self):
        self._check_root()
        try:
            _regular(self.state_path)
        except FileNotFoundError:
            return {"auto_files": {}}
        policy = json.loads(_dpapi(self.state_path.read_bytes(), unwrap=True))
        if policy.get("format") != "KeepAWin-backup-policy-1":
            raise ValueError("备份配置无效")
        return policy

    def _save_state(self, policy):
        policy["format"] = "KeepAWin-backup-policy-1"
        sealed = _dpapi(json.dumps(policy).encode())
        with TemporaryDirectory(dir=self.root.parent) as tmp:
            temp = Path(tmp) / "policy"
            with temp.open("xb") as stream:
                stream.write(sealed)
                stream.flush()
                os.fsync(stream.fileno())
            temp.replace(self.state_path)

    @staticmethod
    def _describe(path):
        info = _regular(path)
        return {"name": path.name, "size": info.st_size,
                "created_at": datetime.fromtimestamp(info.st_birthtime, timezone.utc).isoformat()}

    def list(self):
        with self._lock:
            self._check_root()
            items = []
            for path in self.root.iterdir():
                try:
                    items.append(self._describe(self._path(path.name)))
                except (ValueError, FileNotFoundError):
                    continue
            return sorted(items, key=lambda item: item["created_at"], reverse=True)

    def enabled(self):
        with self._lock:
            return "recovery" in self._state()

    def disable(self):
        with self._lock:
            policy = self._state()
            if "recovery" in policy:
                del policy["recovery"]
                self._save_state(policy)

    def _create(self, recovery, day, kind):
        path = self.root / f"KeepAWin-{kind}-{day.isoformat()}-{uuid4().hex}.kaw"
        meta = self.db.backup(path, recovery)
        return {**self._describe(path), **meta}

    def create(self, recovery: str, *, auto=False):
        if type(auto) is not bool:
            raise ValueError("自动备份选项无效")
        with self._lock:
            policy = self._state()
            result = self._create(recovery, date.today(), "manual")
            if auto:
                policy.update(recovery=recovery, last_hash=result["sha256"])
                self._save_state(policy)
            return {**result, "auto": "recovery" in policy}

    def tick(self, today: date):
        if type(today) is not date:
            raise ValueError("备份日期无效")
        with self._lock:
            policy = self._state()
            if "recovery" not in policy or policy.get("last_day", "") >= today.isoformat():
                return None
            with self.db.transaction(write=True):
                if _digest(self.db.path) == policy.get("last_hash"):
                    return None
            result = self._create(policy["recovery"], today, "auto")
            name = result["name"]
            records = policy["auto_files"]
            path = self._path(name)
            records[name] = {"day": today.isoformat(), "digest": _digest(path), "identity": _identity(path)}
            policy.update(last_day=today.isoformat(), last_hash=result["sha256"])
            # Persist ownership of this snapshot before pruning older copies.
            self._save_state(policy)
            removed = self._prune(records)
            if removed:
                self._save_state(policy)
            return {**result, "auto": True, "removed": removed}

    def _prune(self, records):
        # Filenames alone never establish ownership. Ignore manually added copies.
        valid = {}
        for name, record in records.items():
            try:
                path = self._path(name)
                if (name.startswith("KeepAWin-auto-") and _identity(path) == record.get("identity")
                        and _digest(path) == record["digest"]):
                    valid[name] = record
            except (ValueError, FileNotFoundError):
                continue
        removed = 0
        for name in valid.keys() - _retained(valid):
            path = self._path(name)
            if _digest(path) == valid[name]["digest"] and _identity(path) == valid[name]["identity"]:
                path.unlink()
                del records[name]
                removed += 1
        return removed

    @contextmanager
    def _snapshot(self, name, recovery):
        self._check_root()
        path = self._path(name)
        if not isinstance(recovery, str):
            raise ValueError("无效恢复口令")
        with TemporaryDirectory(dir=self.root.parent) as tmp:
            copy = Path(tmp) / "snapshot.kaw"
            info = _regular(path)
            with path.open("rb") as src, copy.open("xb") as dest:
                if not os.path.samestat(info, os.fstat(src.fileno())):
                    raise ValueError("备份文件已变化")
                shutil.copyfileobj(src, dest)
            binding = json.dumps([name, _digest(copy), recovery]).encode()
            yield copy, hmac.digest(self._proof_key, binding, "sha256")

    def preview(self, name, recovery):
        with self._lock:
            self._preview = None
            with self._snapshot(name, recovery) as (copy, proof):
                result = Database.preview(copy, recovery)
                self._preview = proof
                return result

    def restore(self, name, recovery, confirmed: bool):
        with self._lock:
            if confirmed is not True or self._preview is None:
                raise ValueError("请先预览并确认独立恢复")
            with self._snapshot(name, recovery) as (copy, proof):
                if not hmac.compare_digest(self._preview, proof):
                    raise ValueError("备份文件或凭据已变化，请重新预览")
                target = self.root.parent.parent / f"KeepAWin-restored-{uuid4().hex}"
                counts = Database.restore(copy, recovery, target)
                self._preview = None
                return {**counts, "path": str(target)}
