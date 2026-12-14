"""Offline exports use only a single report view and its selected quotations."""
from html import escape
import json
from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory


def _copy():
    path = Path(__file__).with_name("report-copy.json")
    labels = json.loads(path.read_text(encoding="utf-8-sig")) if path.is_file() else {}
    return lambda key: labels.get(key, key)


def _title(report, label):
    return (f"{label(report['period'])}  #{report['id']} · {label('version')} {report['version']}  "
            f"{label('as_of')} {report['as_of']}")


def _sections(report, label):
    view = report["view"]
    yield "h1", _title(report, label)
    for scope in ("period", "cumulative"):
        block = view[scope]
        stats = block["stats"]
        yield "h2", f"{label(scope)}   {block['start'] or '—'} → {block['end']}"
        yield "p", "   ·   ".join(f"{label(key)} {stats[key]}" for key in
                                  ("items", "record_days", "best", "unreviewed", "disputed"))
        for key in ("by_status", "by_category", "by_tag"):
            values = "   /   ".join(f"{name or label('unknown')} {value}" for name, value in stats[key].items())
            if values:
                yield "p", f"{label(key)}   {values}"
    projects = view.get("projects", [])
    if projects:
        yield "h2", label("projects")
        for project in projects:
            yield "p", (f"{project['name']}   {project['start']} → {project['end']}   "
                        f"{label('days')} {project['days']}   {label('items')} {len(project['entry_ids'])}")
    yield "h2", label("sources")
    if not view["period"]["conclusions"]:
        yield "p", label("empty")
    facts = {f["entry_id"]: f for f in view["period"]["facts"]}
    for number, source in enumerate(view["period"]["conclusions"], 1):
        fact = facts[source["entry_id"]]
        if (source["revision"] != fact["revision"] or source["day"] != fact["day"]
                or source["quote"] not in fact["text"]):
            raise ValueError("invalid_evidence")
        yield "h3", (f"[{number}] {fact['day']}  ·  {fact['fields']['status']}  ·  "
                     f"{fact['entry_id']} / v{fact['revision']}")
        yield "blockquote", source["quote"] + ("…" if source.get("truncated") else "")


def _chart(report, label):
    rows = []
    for key in ("items", "record_days", "best", "unreviewed", "disputed"):
        pair = [report["view"][scope]["stats"][key] for scope in ("period", "cumulative")]
        for scope, value, color in zip(("period", "cumulative"), pair, ("#007866", "#34508f")):
            y = 113 + 39 * len(rows) + 12 * (len(rows) // 2)
            width = 390 * value / max(1, *pair)
            rows.append(
                f'<text x="30" y="{y}">{escape(label(scope))} · {escape(label(key))}</text>'
                f'<rect x="267" y="{y-16}" width="{width:.2f}" height="18" rx="3" fill="{color}"/>'
                f'<text x="748" y="{y}" text-anchor="end">{value}</text>'
            )
    title = escape(_title(report, label))
    return (f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 780 565" width="780" height="565">'
            f'<title>{title}</title><rect width="780" height="565" fill="#faf9f5"/>'
            f'<g font-family="Microsoft YaHei, sans-serif" font-size="16" fill="#173433">'
            f'<text x="30" y="39" font-size="21">{title}</text>'
            f'<text x="30" y="72">{escape(label("period"))} {report["start"]} → {report["as_of"]}  '
            f' ·  {escape(label("cumulative"))} {report["view"]["cumulative"]["start"] or "—"} → '
            f'{report["as_of"]}</text>{"".join(rows)}</g></svg>')


def _markdown(sections):
    lines = []
    for tag, text in sections:
        if tag in ("h1", "h2", "h3"):
            lines.append(f"{'#' * int(tag[-1])} {escape(text)}")
        else:
            # Indented literal blocks keep user Markdown links and HTML inert.
            lines.append("\n".join("    " + line for line in text.splitlines()))
    return "\n\n".join(lines) + "\n"


def _pdf(sections, chart):
    browser = next((path for path in (
        Path(r"C:\Program Files\Google\Chrome\Application\chrome.exe"),
        Path(r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe"),
        Path(r"C:\Program Files\Microsoft\Edge\Application\msedge.exe"),
    ) if path.is_file()), None)
    if browser is None:
        raise RuntimeError("pdf_browser_unavailable")
    html = """<!doctype html><html lang="zh"><meta charset="utf-8">
    <meta http-equiv="Content-Security-Policy" content="default-src 'none'; style-src 'unsafe-inline'">
    <title>KeepAWin</title><style>
    @page {size:A4; margin:17mm}
    body {font:10pt/1.6 'Microsoft YaHei',sans-serif; color:#193632; overflow-wrap:anywhere}
    h1 {font-size:16pt} h2 {font-size:13pt; color:#006653}
    h3 {font-size:9pt; margin-bottom:0} h1,h2,h3 {break-after:avoid}
    p,blockquote {white-space:pre-wrap; margin:4pt 0 9pt}
    blockquote {border-left:2pt solid #187b73; padding-left:9pt}
    svg {width:100%;height:auto;break-inside:avoid}
    </style><body>"""
    for tag, text in sections:
        html += chart if tag == "h1" else f"<{tag}>{escape(text)}</{tag}>"
    with TemporaryDirectory(ignore_cleanup_errors=True) as temp:
        source = Path(temp) / "report.html"
        target = Path(temp) / "report.pdf"
        source.write_text(html + "</body></html>", encoding="utf-8")
        try:
            result = subprocess.run([
                str(browser), "--headless", f"--user-data-dir={temp}/profile", "--disable-extensions",
                "--no-first-run", "--disable-sync", "--disable-background-networking",
                "--host-resolver-rules=MAP * ~NOTFOUND", "--disable-component-update",
                "--disable-javascript", "--no-pdf-header-footer", f"--print-to-pdf={target}",
                source.as_uri(),
            ], timeout=60, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                creationflags=subprocess.CREATE_NO_WINDOW)
            if result.returncode or not target.is_file():
                raise RuntimeError("pdf_render_failed")
            return target.read_bytes()
        except (OSError, subprocess.TimeoutExpired) as exc:
            raise RuntimeError("pdf_render_failed") from exc
        finally:
            source.unlink(missing_ok=True)
            target.unlink(missing_ok=True)


def export_report(report, fmt):
    label = _copy()
    if fmt == "md":
        return _markdown(_sections(report, label)).encode("utf-8")
    if fmt == "svg":
        return _chart(report, label).encode("utf-8")
    if fmt == "pdf":
        return _pdf(_sections(report, label), _chart(report, label))
    raise ValueError("invalid_report_format")
