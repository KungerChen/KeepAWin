"""Local ZIP tests. No release code or launchers from a ZIP are executed."""
from hashlib import sha256
import json
from pathlib import Path
import stat
from zipfile import ZipFile, ZipInfo

import pytest

from checks.release import extract_package, inspect_package, main


BASE = {
    "KeepAWin.cmd": b"synthetic launcher",
    "requirements.txt": b"synthetic dependencies",
    "keepawin/db.py": b"# storage",
    "keepawin/__main__.py": b"# synthetic main",
    "web/dist/index.html": b"<main>demo</main>",
    "web/dist/mobile.webmanifest": b"{}",
    "docs/example.pdf": b"synthetic sample",
    "docs/操作.md": b"synthetic manual",
}


def make(tmp_path, *, files=None, extra=None, manifest=None, mode=None, version="demo"):
    path = tmp_path / f"{version}.zip"
    files = files or BASE
    if manifest is None:
        manifest = "".join(f"{sha256(data).hexdigest()}  {name}\n" for name, data in files.items())
    with ZipFile(path, "w") as archive:
        archive.mkdir("KeepAWin/")
        archive.mkdir("KeepAWin/web/")
        for name, data in files.items():
            archive.writestr("KeepAWin/" + name, data)
        archive.writestr("KeepAWin/SHA256SUMS.txt", manifest)
        if extra:
            info = ZipInfo(extra)
            if mode is not None:
                info.external_attr = mode
            archive.writestr(info, b"extra")
    return path, sha256(path.read_bytes()).hexdigest()


def test_offline_install_upgrade_and_rollback(tmp_path, capsys):
    old = tmp_path / "original"
    new = tmp_path / "升级副本"
    archive, sha = make(tmp_path)
    assert main(["inspect", str(archive), "--sha256", sha.upper()]) == 0
    report = json.loads(capsys.readouterr().out)
    assert report["files"] == len(BASE) and report["sha256"] == sha
    assert not old.exists()
    assert main(["extract", str(archive), str(old), "--sha256", sha]) == 0
    assert json.loads(capsys.readouterr().out)["target"] == str(old)
    private = old / ".local" / "data"
    private.mkdir(parents=True)
    (private / "archive.db").write_bytes(b"synthetic only")
    upgraded = {**BASE, "web/dist/index.html": b"v2"}
    source, sha2 = make(tmp_path, files=upgraded, version="v2")
    assert main(["extract", str(source), str(old), "--sha256", sha2]) == 1
    assert extract_package(source, sha2, new)["target"] == str(new)
    assert (new / "web/dist/index.html").read_bytes() == b"v2"
    assert not (new / ".local").exists()
    assert (private / "archive.db").read_bytes() == b"synthetic only"
    assert all((old / name).read_bytes() == data for name, data in BASE.items())
    assert inspect_package(archive, sha) == report


@pytest.mark.parametrize("bad", [
    ".local/data/x.json", ".git/x.txt", "a/.VENV/entry.py", "archive.key", "cache/archive.db",
    "archive.key.txt", "db/archive.db.json", "id_rsa", "secret.pem", ".env.local", "client.pfx", "a/../escape.py", "x/./x.txt",
    "a//b.py", "/absolute.py", "C:/root.py", "a\\b.txt", "name.txt:stream.txt", "nul.txt",
    "a./b.py", "a /b.py", "web/DIST/a.js", "KEEPawin/a.py", "docs/操作.MD",
    "web/dist/index.html/inside.py", "a~1/b.py", "a.lnk",
])
def test_reject_bad_names_even_with_matching_checksums(tmp_path, bad):
    package, sha = make(tmp_path, files={**BASE, bad: b"unwanted"})
    with pytest.raises(ValueError):
        inspect_package(package, sha)
    assert list(tmp_path.iterdir()) == [package]


@pytest.mark.parametrize("mode", [stat.S_IFLNK << 16, stat.FILE_ATTRIBUTE_REPARSE_POINT, stat.S_IFIFO << 16])
def test_link_or_special_file_rejected(tmp_path, mode):
    package, sha = make(tmp_path, extra="KeepAWin/link.txt", mode=mode)
    with pytest.raises(ValueError, match="普通文件"):
        inspect_package(package, sha)


def test_duplicate_or_unlisted_members_and_manifest(tmp_path):
    with pytest.warns(UserWarning):
        package, sha = make(tmp_path, extra="KeepAWin/KeepAWin.cmd")
    with pytest.raises(ValueError, match="重复条目"):
        inspect_package(package, sha)
    for extra in ("KeepAWin/new.txt", "foreign/x.txt"):
        package, sha = make(tmp_path, extra=extra)
        with pytest.raises(ValueError):
            inspect_package(package, sha)
    line = "0" * 64 + "  KeepAWin.cmd\n"
    for manifest in ("", "broken", line, line * 2):
        with pytest.raises(ValueError):
            inspect_package(*make(tmp_path, manifest=manifest))


def test_tamper_outer_and_inner_digest(tmp_path):
    package, sha = make(tmp_path)
    target = tmp_path / "never"
    for wrong in ("", "0" * 64, sha[:-1]):
        assert main(["extract", str(package), str(target), "--sha256", wrong]) == 1
    package.write_bytes(package.read_bytes()[:-22])
    with pytest.raises(ValueError, match="损坏"):
        inspect_package(package, sha256(package.read_bytes()).hexdigest())
    lines = "".join(f"{'f'*64}  {name}\n" for name in BASE)
    with pytest.raises(ValueError, match="文件校验失败"):
        extract_package(*make(tmp_path, manifest=lines), target)
    assert not target.exists()


def test_interruption_cleanup_and_existing_target_race(tmp_path, monkeypatch):
    package, sha = make(tmp_path)
    original = tmp_path / "old"
    target = tmp_path / "new"
    extract_package(package, sha, original)
    real_open = Path.open

    def fail(self, mode="r", *args, **kwargs):
        if self.name == "index.html" and mode == "xb":
            raise OSError("simulated disk full")
        return real_open(self, mode, *args, **kwargs)

    with monkeypatch.context() as patch:
        patch.setattr(Path, "open", fail)
        assert main(["extract", str(package), str(target), "--sha256", sha]) == 1
    assert not target.exists() and not list(tmp_path.glob(".kaw-stage-*"))
    real_rename = Path.rename

    def race(self, dst):
        dst.mkdir()
        (dst / "keep.txt").write_bytes(b"keep")
        return real_rename(self, dst)

    with monkeypatch.context() as patch:
        patch.setattr(Path, "rename", race)
        with pytest.raises(OSError):
            extract_package(package, sha, target)
    assert (target / "keep.txt").read_bytes() == b"keep"
    assert not list(tmp_path.glob(".kaw-stage-*"))
    assert all((original / name).read_bytes() == data for name, data in BASE.items())
    with pytest.raises(ValueError):
        extract_package(package, sha, original / ".local")

def test_recordings_excluded_from_package(tmp_path):
    clip = b'not an application asset'
    for name in ('web/public/tour-28.mp4', 'web/dist/tour-28.mp4', 'web/public/other.mp4', 'docs/tour-28.mp4'):
        with pytest.raises(ValueError):
            inspect_package(*make(tmp_path, files={**BASE, name: clip}))
