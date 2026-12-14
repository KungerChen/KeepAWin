"""Verify the installed, local runtime only. This command performs zero downloads."""
from pathlib import Path
import hashlib
import json
from zipfile import ZipFile
import sys

ROOT=Path(__file__).resolve().parents[1]


def digest(stream):
    return hashlib.file_digest(stream,"sha256").hexdigest()


def main():
    files=json.loads((ROOT/'keepawin/files.json').read_text('utf8'))
    checked=set()
    for name,item in files.items():
        path=ROOT/'.local'/('models' if name.endswith(".gguf") else 'downloads')/name
        if not path.is_file() or path.stat().st_size!=item["bytes"]:
            sys.exit(f"Missing or truncated: {name}")
        with path.open('rb') as f:
            if digest(f)!=item["sha256"]:
                sys.exit(f"Content changed: {name}")
        print(f"OK {name} {item['bytes']}",flush=True)
        if name.endswith(".zip"):
            directory=ROOT/".local/engine"/item["revision"]
            with ZipFile(path) as z:
                for info in z.infolist():
                    part=Path(info.filename).name
                    if not part.lower().endswith(('.dll','.exe')):
                        continue
                    with z.open(info) as orig, (directory/part).open('rb') as local:
                        if digest(orig)!=digest(local):
                            sys.exit(f"Installed file mismatch: {part}")
                    checked.add(part)
    if not {'llama-server.exe','llama-server-impl.dll','ggml-cuda.dll'}<=checked:
        sys.exit("Incomplete local engine")
    print(f"OK {len(checked)} installed executables and libraries")


if __name__=="__main__":
    main()
