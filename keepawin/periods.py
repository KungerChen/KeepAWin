"""Calendar reports. Facts are immutable and shared between encrypted snapshots."""
from bisect import bisect_left, bisect_right
import base64
from calendar import monthrange
from collections import Counter
from datetime import date, timedelta
from hashlib import sha256
import json
import zlib

from .projects import _project
from .weekly import _date, _dump, _now, _stamp


MONTHS = {"month": 1, "quarter": 3, "half": 6, "year": 12}
_SCHEMA = (
    """CREATE TABLE IF NOT EXISTS period_facts(
        id INTEGER PRIMARY KEY, digest TEXT UNIQUE NOT NULL, fact_json TEXT NOT NULL)""",
    """CREATE TABLE IF NOT EXISTS period_reports(
        id INTEGER PRIMARY KEY, period TEXT NOT NULL,start TEXT NOT NULL,end TEXT NOT NULL,
        project_id TEXT NOT NULL DEFAULT '', as_of TEXT NOT NULL, version INTEGER NOT NULL,
        signature TEXT NOT NULL, state TEXT NOT NULL, refs BLOB NOT NULL, selections TEXT NOT NULL,
        created_at TEXT NOT NULL,published_at TEXT,
        UNIQUE(period,start,end,project_id,version))""",
)
_META = "id,period,start,end,project_id,as_of,version,signature,state,created_at,published_at"


def calendar_window(period, anchor):
    anchor = _date(anchor)
    if period not in MONTHS:
        raise ValueError("invalid_report_period")
    size = MONTHS[period]
    first = ((anchor.month - 1) // size) * size + 1
    last = first + size - 1
    return (date(anchor.year, first, 1),
            date(anchor.year, last, monthrange(anchor.year, last)[1]))


def _projects(facts):
    timeline = {}
    for fact in facts:
        for link in fact["projects"]:
            group = timeline.setdefault(link["id"], {
                "id": link["id"], "name": link["name"], "entry_ids": [],
                "start": fact["day"], "days": 0,
            })
            if group.get("end") != fact["day"]:
                group["days"] += 1
            group["end"] = fact["day"]
            group["entry_ids"].append(fact["entry_id"])
    return list(timeline.values())


def _select(facts):
    # Select monthly representatives, every favourite, project transitions and rare categories.
    counts = Counter(f["fields"]["category"] for f in facts)
    selected = {}
    seen = set()
    for fact in facts:
        category = fact["fields"]["category"]
        groups = [("month", fact["day"][:7], fact["fields"]["status"])]
        groups.extend(("project", link["id"], link["stage"]) for link in fact["projects"])
        if category and counts[category] <= 2:
            groups.append(("category", category))
        if fact["best"] or any(key not in seen for key in groups):
            source = fact["evidence"] or fact["text"]
            chunks = (source[i:i + 280] for i in range(0, len(source), 280))
            quote = next((part for part in chunks if part.strip()), source[:280])
            selected[fact["entry_id"]] = {
                "entry_id": fact["entry_id"], "revision": fact["revision"], "day": fact["day"],
                "quote": quote, "truncated": len(source) > 280,
            }
        seen.update(groups)
    return list(selected.values())


def _scope(facts, project_id):
    if not project_id:
        return facts
    return [f for f in facts if any(link["id"] == project_id for link in f["projects"])]


def _signature(period, start, end, project_id, cutoff, prefix):
    header = _dump([period, start, end, project_id, cutoff])
    return sha256(header.encode() + prefix).hexdigest()


class _Index:
    """Hash once per source, share cumulative prefixes between all calendar windows."""

    def __init__(self, facts):
        self.facts = facts
        self.days = [f["day"] for f in facts]
        self.digests = []
        self.prefix = [b""]
        self.refs = []
        for fact in facts:
            digest = sha256(_dump(fact).encode()).digest()
            self.digests.append(digest.hex())
            self.prefix.append(sha256(self.prefix[-1] + digest).digest())

    def signature(self, period, start, end, project_id, cutoff):
        size = bisect_right(self.days, cutoff)
        return _signature(period, start, end, project_id, cutoff, self.prefix[size])

    def freeze(self, conn, count):
        for pos in range(len(self.refs), count):
            digest = self.digests[pos]
            match = conn.execute("SELECT id FROM period_facts WHERE digest=?", (digest,)).fetchone()
            if match:
                self.refs.append(match[0])
            else:
                self.refs.append(conn.execute(
                    "INSERT INTO period_facts(digest,fact_json) VALUES(?,?)",
                    (digest, _dump(self.facts[pos])),
                ).lastrowid)
        return zlib.compress(_dump(self.refs[:count]).encode())


def _thaw(conn, row):
    refs = json.loads(zlib.decompress(row["refs"]))
    facts = {}
    for offset in range(0, len(refs), 800):
        batch = refs[offset:offset + 800]
        marks = ",".join("?" for _ in batch)
        for item in conn.execute(f"SELECT * FROM period_facts WHERE id IN ({marks})", batch):
            facts[item["id"]] = json.loads(item["fact_json"])
    return [facts[key] for key in refs]


def _metadata(row, index):
    result = {key: row[key] for key in _META.split(",")}
    result["stale"] = result.pop("signature") != index.signature(
        row["period"], row["start"], row["end"], row["project_id"], row["as_of"],
    )
    return result


class Periods:
    def __init__(self, db, weekly, on_published=None):
        self.db = db
        self.weekly = weekly
        self.on_published = on_published

    def initialize(self):
        with self.db.transaction(write=True) as conn:
            for sql in _SCHEMA:
                conn.execute(sql)

    def _facts(self, conn, end):
        facts = self.weekly._facts(conn, _date(end))
        for fact in facts:
            fact.setdefault("projects", [])
        return facts

    def live_facts(self, end):
        with self.db.transaction() as conn:
            return self._facts(conn, end)

    def _publish(self, conn, report_id, stamp):
        if conn.execute(
            "UPDATE period_reports SET state='published',published_at=? WHERE id=? AND state='draft'",
            (stamp, report_id),
        ).rowcount and self.on_published:
            self.on_published(conn, report_id)

    def _save(self, conn, index, period, start, end, cutoff, project_id, stamp, publish):
        latest = conn.execute(
            f"""SELECT {_META} FROM period_reports WHERE period=? AND start=? AND end=?
                AND project_id=? ORDER BY version DESC LIMIT 1""", (period, start, end, project_id),
        ).fetchone()
        signature = index.signature(period, start, end, project_id, cutoff)
        created = not latest or latest["signature"] != signature
        if created:
            if latest:
                match = conn.execute("""SELECT id FROM period_reports WHERE period=? AND start=?
                    AND end=? AND project_id=? AND signature=? AND state='published'
                    ORDER BY version DESC LIMIT 1""",(period,start,end,project_id,signature)).fetchone()
                if match:
                    return match["id"],False
            size = bisect_right(index.days, cutoff)
            selected = _select(index.facts[bisect_left(index.days, start):size])
            selections = {"template": "extract-v1", "model": None, "conclusions": selected}
            report_id = conn.execute(
                """INSERT INTO period_reports(period,start,end,as_of,project_id,version,signature,
                   state,refs,selections,created_at) VALUES(?,?,?,?,?,?,?,'draft',?,?,?)""",
                (period, start, end, cutoff, project_id, latest["version"] + 1 if latest else 1,
                 signature, index.freeze(conn, size), _dump(selections), stamp),
            ).lastrowid
        else:
            report_id = latest["id"]
        if publish is True or (publish is None and not latest):
            self._publish(conn, report_id, stamp)
        return report_id, created

    def generate_report(self, period, end, *, start=None, as_of=None, project_id=None,
                        publish=None, now=None):
        anchor = _date(end)
        cutoff = _date(as_of) if as_of is not None else anchor
        if not isinstance(period, str):
            raise ValueError("invalid_report_period")
        if period in MONTHS:
            start, anchor = calendar_window(period, anchor)
        elif period not in ("custom", "project", "cumulative"):
            raise ValueError("invalid_report_period")
        elif period == "custom" and start is None:
            raise ValueError("start_required")
        if ((period == "project") != bool(project_id)
                or (project_id is not None and not isinstance(project_id, str))):
            raise ValueError("invalid_project_id")
        project_id = project_id or ""
        with self.db.transaction(write=True) as conn:
            if project_id:
                _project(conn, project_id)
            facts = _scope(self._facts(conn, cutoff), project_id)
            if period == "cumulative" or start is None:
                start = facts[0]["day"] if facts else cutoff
            if not _date(start) <= cutoff <= anchor:
                raise ValueError("invalid_report_period")
            index = _Index(facts)
            report_id, _ = self._save(conn, index, period, str(start), str(anchor), str(cutoff),
                                      project_id, _stamp(_now(now)), publish)
            return self._view(conn, self._row(conn, report_id), index)

    def due(self, today, *, now=None):
        today = _date(today)
        stamp = _stamp(_now(now))
        with self.db.transaction(write=True) as conn:
            first = conn.execute("SELECT MIN(day) FROM entries WHERE deleted=0").fetchone()[0]
            if not first or _date(first) >= today:
                return []
            windows = []
            for period in MONTHS:
                start, end = calendar_window(period, first)
                while end < today:
                    windows.append((str(end), str(start), period))
                    start, end = calendar_window(period, end + timedelta(days=1))
            if not windows:
                return []
            index = _Index(self._facts(conn, max(windows)[0]))
            ids = []
            for end, start, period in sorted(windows):
                report_id, created = self._save(conn, index, period, start, end, end, "", stamp, None)
                if created:
                    ids.append(report_id)
            return ids

    @staticmethod
    def _row(conn, report_id):
        row = conn.execute("SELECT * FROM period_reports WHERE id=?", (report_id,)).fetchone()
        if not row:
            raise KeyError(report_id)
        return row

    def _view(self, conn, row, index):
        report = _metadata(row, index)
        facts = _thaw(conn, row)
        previous = conn.execute(
            """SELECT refs FROM period_reports WHERE period=? AND start=? AND end=?
               AND project_id=? AND version=?""",
            (row["period"], row["start"], row["end"], row["project_id"], row["version"] - 1),
        ).fetchone()
        report["revision_diff"] = self.weekly._changes(
            {"facts": _thaw(conn, previous)} if previous else None, {"facts": facts},
        )
        cutoff = row["as_of"]
        current = [f for f in facts if f["day"] >= row["start"]]
        selections = json.loads(row["selections"])
        if row["project_id"]:
            projects = [p for p in _projects(facts) if p["id"] == row["project_id"]]
        else:
            projects = _projects(facts)
        report["view"] = {
            "period": {"start": row["start"], "end": cutoff, "facts": current,
                       "stats": self.weekly._stats(current, cutoff),
                       "conclusions": selections.pop("conclusions")},
            "cumulative": {"start": facts[0]["day"] if facts else None, "end": cutoff,
                           "facts": facts, "stats": self.weekly._stats(facts, cutoff)},
            "projects": projects, **selections,
        }
        return report

    def get_report(self, report_id):
        with self.db.transaction() as conn:
            row = self._row(conn, report_id)
            index = _Index(_scope(self._facts(conn, row["as_of"]), row["project_id"]))
            return self._view(conn, row, index)

    def list_reports(self, *, period=None):
        with self.db.transaction() as conn:
            rows = conn.execute(
                f"""SELECT {_META} FROM period_reports WHERE (? IS NULL OR period=?)
                    ORDER BY end DESC,id DESC""", (period, period),
            ).fetchall()
            if not rows:
                return []
            facts = self._facts(conn, max(row["as_of"] for row in rows))
            indexes = {pid: _Index(_scope(facts, pid)) for pid in {r["project_id"] for r in rows}}
            return [_metadata(row, indexes[row["project_id"]]) for row in rows]

    def publish_report(self, report_id, *, now=None):
        with self.db.transaction(write=True) as conn:
            row = self._row(conn, report_id)
            latest = conn.execute(
                """SELECT MAX(version) FROM period_reports WHERE period=? AND start=? AND end=?
                   AND project_id=?""", (row["period"], row["start"], row["end"], row["project_id"]),
            ).fetchone()[0]
            index = _Index(_scope(self._facts(conn, row["as_of"]), row["project_id"]))
            if row["version"] != latest or _metadata(row, index)["stale"]:
                raise ValueError("stale_report")
            self._publish(conn, report_id, _stamp(_now(now)))
            return self._view(conn, self._row(conn, report_id), index)

    def report_evidence(self, report_id, entry_id, revision):
        with self.db.transaction() as conn:
            for fact in _thaw(conn, self._row(conn, report_id)):
                if fact["entry_id"] == entry_id and fact["revision"] == revision:
                    return fact
        raise KeyError((entry_id, revision))


def verify_periods(conn):
    """Check each historical source once, then check the ordered refs and frozen excerpts."""
    tables = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    if not {"period_facts", "period_reports"} <= tables:
        raise ValueError("missing_period_tables")
    try:
        archive = {}
        for row in conn.execute("SELECT * FROM period_facts"):
            encoded = row["fact_json"]
            digest = sha256(encoded.encode()).digest()
            if digest.hex() != row["digest"]:
                raise ValueError("period_fact_digest")
            fact = json.loads(encoded)
            source = (fact["entry_id"], fact["revision"])
            entry = conn.execute(
                "SELECT day,text,deleted FROM entry_versions WHERE entry_id=? AND revision=?", source,
            ).fetchone()
            if (not entry or entry["deleted"] or entry["day"] != fact["day"]
                    or entry["text"] != fact["text"]):
                raise ValueError("period_entry_mismatch")
            if fact["analysis_id"] is not None and (
                "analyses" not in tables or not conn.execute(
                    "SELECT 1 FROM analyses WHERE entry_id=? AND revision=? AND id=?",
                    (*source, fact["analysis_id"]),
                ).fetchone()
            ):
                raise ValueError("period_analysis_mismatch")
            archive[row["id"]] = (digest, fact)
        if "weekly_reports" in tables:
            for row in conn.execute("SELECT snapshot_json,start,as_of FROM weekly_reports"):
                snapshot=json.loads(row["snapshot_json"])
                if snapshot.get("schema")==1:
                    continue
                if (snapshot.get("schema")!=2 or row["start"]!=snapshot["start"] or
                        row["as_of"]!=snapshot["as_of"]):
                    raise ValueError("weekly_bounds")
                refs=json.loads(zlib.decompress(base64.b64decode(snapshot["before"],validate=True)))
                chain=b""
                for ref in refs:
                    digest,fact=archive[ref]
                    if fact["day"]>=row["start"]:
                        raise ValueError("weekly_reference_scope")
                    chain=sha256(chain+digest).digest()
                for fact in snapshot["facts"]:
                    if not row["start"]<=fact["day"]<=row["as_of"]:
                        raise ValueError("weekly_reference_scope")
                    chain=sha256(chain+sha256(_dump(fact).encode()).digest()).digest()
                if chain.hex()!=snapshot["prefix"]:
                    raise ValueError("weekly_reference_digest")
        for row in conn.execute("SELECT * FROM period_reports"):
            chain = b""
            current = []
            refs = json.loads(zlib.decompress(row["refs"]))
            for ref in refs:
                digest, fact = archive[ref]
                chain = sha256(chain + digest).digest()
                if fact["day"] >= row["start"]:
                    current.append(fact)
            signature = _signature(row["period"], row["start"], row["end"], row["project_id"],
                                   row["as_of"], chain)
            if signature != row["signature"]:
                raise ValueError("period_report_digest")
            expected = {"template": "extract-v1", "model": None, "conclusions": _select(current)}
            if json.loads(row["selections"]) != expected:
                raise ValueError("period_report_excerpts")
    except (KeyError, TypeError, IndexError, zlib.error) as exc:
        raise ValueError("invalid_period_snapshot") from exc
