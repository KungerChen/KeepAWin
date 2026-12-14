"""Verify an offline KeepAWin source release and stage it beside the old installation."""
import argparse
from hashlib import sha256 as digest
from io import BytesIO
import json
import ntpath
import os
from pathlib import Path
import re
import stat
import sys
from tempfile import TemporaryDirectory
import unicodedata
from zipfile import BadZipFile, ZIP_DEFLATED, ZIP_STORED, ZipFile
import zlib


PREFIX = "KeepAWin/"
MANIFEST = "SHA256SUMS.txt"
REQUIRED = {"KeepAWin.cmd", "keepawin/__main__.py", "web/dist/index.html", "requirements.txt"}
BLOCKED = {".local", ".git", ".venv", "node_modules", "__pycache__", ".ssh", ".aws", ".gnupg",
           "id_rsa", "id_ed25519", "id_ecdsa", "credentials", "secrets", ".npmrc"}
SOURCE_TYPES = {".py", ".json", ".md", ".docx", ".txt", ".cmd", ".css", ".html", ".ts",
                ".js", ".vue", ".svg", ".png", ".jpg", ".webp", ".ico", ".woff2", ".mjs",
                ".webmanifest", ".pdf"}
LIMIT = 128 * 1024 * 1024


def _parts(name):
    parts = name.split("/")
    if len(parts) > 64 or len(name) > 4096:
        raise ValueError("目录层级或文件名超限")
    for part in parts:
        key = unicodedata.normalize("NFKC", part).casefold()
        if (not part or key in BLOCKED or key in {".", ".."} or ntpath.isreserved(key)
                or ":" in key or any(ch in key for ch in "/\\~") or key.startswith((".env", "secrets.", "credentials."))
                or set(key.split(".")[1:]) & {"key", "pem", "pfx", "p12", "kaw", "db", "sqlite", "sqlite3"}
                or part != part.strip() or any(ch in part for ch in "\r\n\x00")):
            raise ValueError(f"非法路径或私有内容 {name!r}")
    return parts


def _index(package):
    files, seen, spellings, directories = {}, set(), {}, set()
    size = 0
    if len(package.infolist()) > 10000:
        raise ValueError("交付包条目过多")
    for info in package.infolist():
        raw = info.orig_filename
        if raw != info.filename or not raw.startswith(PREFIX):
            raise ValueError("交付包目录应为 KeepAWin/")
        if raw in seen:
            raise ValueError(f"重复条目 {raw!r}")
        seen.add(raw)
        directory = info.is_dir()
        mode = stat.S_IFMT(info.external_attr >> 16)
        if (mode not in (0, stat.S_IFDIR if directory else stat.S_IFREG)
                or info.external_attr & stat.FILE_ATTRIBUTE_REPARSE_POINT
                or (info.external_attr & stat.FILE_ATTRIBUTE_DIRECTORY and not directory)
                or info.flag_bits & 1 or info.compress_type not in (ZIP_STORED, ZIP_DEFLATED)
                or directory and info.file_size):
            raise ValueError(f"只允许普通文件和目录 {raw!r}")
        if raw == PREFIX:
            continue
        name = raw[len(PREFIX):].removesuffix("/")
        parts = _parts(name)
        for index in range(1, len(parts) + 1):
            path = "/".join(parts[:index])
            key = unicodedata.normalize("NFKC", path).casefold()
            if spellings.setdefault(key, path) != path:
                raise ValueError(f"文件名大小写或规范化冲突 {name!r}")
            if directory or index < len(parts):
                if path in files:
                    raise ValueError("文件和目录冲突")
                directories.add(path)
        if directory:
            continue
        if name in directories:
            raise ValueError("文件和目录冲突")
        if name != ".gitignore" and Path(name).suffix.lower() not in SOURCE_TYPES:
            raise ValueError(f"超出源码交付范围 {name!r}")
        size += info.file_size
        if size > LIMIT:
            raise ValueError("交付包解压后过大")
        files[name] = info
    if REQUIRED.union({MANIFEST}) - files.keys():
        raise ValueError("缺少启动入口、源码、依赖清单、前端构建或校验清单")
    return files


def _verified(archive, sha256):
    if not isinstance(sha256, str) or not re.fullmatch("[0-9a-fA-F]{64}", sha256):
        raise ValueError("请单独提供完整 ZIP SHA-256")
    with Path(archive).open("rb") as stream:
        data = stream.read(LIMIT + 1)
    if len(data) > LIMIT or digest(data).hexdigest() != sha256.lower():
        raise ValueError("ZIP 大小超限或 SHA-256 不匹配")
    try:
        with ZipFile(BytesIO(data)) as package:
            files = _index(package)
            content = {name: package.read(info) for name, info in files.items()}
    except (BadZipFile, EOFError, RuntimeError, zlib.error) as exc:
        raise ValueError("ZIP 文件损坏或格式不支持") from exc
    expected = {}
    for line in content[MANIFEST].decode("utf-8-sig").splitlines():
        match = re.fullmatch(r"([a-fA-F0-9]{64})  (.+)", line)
        if not match or match[2] in expected:
            raise ValueError("校验清单有重复项目或格式错误")
        expected[match[2]] = match[1].lower()
    if expected.keys() != content.keys() - {MANIFEST}:
        raise ValueError("文件与校验清单不一致")
    for name, fingerprint in expected.items():
        if digest(content[name]).hexdigest() != fingerprint:
            raise ValueError(f"文件校验失败 {name!r}")
    return content, dict(sha256=sha256.lower(), files=len(expected), bytes=sum(map(len, content.values())))


def inspect_package(archive, sha256):
    """Verify the entire ZIP, including every listed file, without extracting."""
    return _verified(archive, sha256)[1]


def _destination(target):
    target = Path(target).absolute()
    if not target.name or target.drive.startswith("\\\\"):
        raise ValueError("请指定本地全新目录")
    _parts("/".join(target.parts[1:]))
    for parent in target.parents:
        if getattr(parent.lstat(), "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT or parent.is_symlink():
            raise ValueError("目标上级目录不能是链接")
    if os.path.lexists(target):
        raise FileExistsError("目标已存在，请保留旧版本并选择全新目录")
    return target


def extract_package(archive, sha256, target):
    """Publish a fresh Windows directory only after checking all written files."""
    content, result = _verified(archive, sha256)
    target = _destination(target)
    with TemporaryDirectory(prefix=".kaw-stage-", dir=target.parent) as temp:
        staged = Path(temp) / "KeepAWin"
        staged.mkdir()
        for name, payload in content.items():
            file = staged / name
            if not file.is_relative_to(staged):
                raise ValueError("文件超出临时目录")
            file.parent.mkdir(parents=True, exist_ok=True)
            with file.open("xb") as output:
                output.write(payload)
            if file.read_bytes() != payload:
                raise OSError(f"写入校验失败 {name!r}")
        # On Windows rename refuses an existing destination, including an empty directory.
        staged.rename(_destination(target))
    return dict(result, target=str(target))


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    actions = parser.add_subparsers(dest="action", required=True)
    for action in ("inspect", "extract"):
        command = actions.add_parser(action)
        command.add_argument("archive", type=Path)
        if action == "extract":
            command.add_argument("target", type=Path)
        command.add_argument("--sha256", required=True)
    args = parser.parse_args(argv)
    try:
        if args.action == "inspect":
            result = inspect_package(args.archive, args.sha256)
        else:
            result = extract_package(args.archive, args.sha256, args.target)
    except (ValueError, OSError) as exc:
        print(f"校验或安装失败，保留旧目录。{exc}", file=sys.stderr)
        return 1
    print(json.dumps(result, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
