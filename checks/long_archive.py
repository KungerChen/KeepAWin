"""Offline catch-up trial using only disposable SQLCipher archives."""
import base64
from bisect import bisect_left, bisect_right
from collections import Counter
from datetime import UTC, date, datetime, timedelta
import json
from pathlib import Path
from secrets import token_urlsafe
from tempfile import TemporaryDirectory
from time import perf_counter
import zlib

import psutil

from keepawin.analysis import Analysis
from keepawin.db import Database
from keepawin.periods import Periods, verify_periods
from keepawin.weekly import Weekly


START = date(2015, 1, 1)
DAY = timedelta(days=1)
MIB = 1024 ** 2
OUTPUT = Path(__file__).resolve().parents[1] / "docs" / "evidence" / "long-archive.json"


def _open(directory):
    db = Database(directory)
    db.initialize()
    Analysis(db, None).initialize()
    weekly = Weekly(db)
    weekly.initialize()
    periods = Periods(db, weekly)
    periods.initialize()
    return db, weekly, periods


def _seed(db, days):
    with db.transaction(write=True) as c:
        assert c.execute("PRAGMA cipher_version").fetchone()[0]
        assert c.execute("SELECT COUNT(*) FROM entries").fetchone()[0] == 0
        c.executemany(
            """INSERT INTO entries(id,revision,day,text,best,deleted,created_at,updated_at,
               timezone,source,request_id) VALUES(?,1,?,?,0,0,?,?,'UTC','demo',?)""",
            ((f"{i:032x}", day, f"sample {i}", day, day, str(i)) for i, day in enumerate(days)),
        )
        c.execute("""INSERT INTO entry_versions
                  SELECT id,revision,day,text,best,deleted,created_at FROM entries""")
    with db.path.open("rb") as handle:
        assert not handle.read(16).startswith(b"SQLite format")


def _expected(today):
    weeks = []
    periods = set()
    day = START
    while day < today:
        if day.weekday() == 6:
            weeks.append((str(day - 6 * DAY), str(day)))
        if (day + DAY).month != day.month:
            for kind, size in (("month", 1), ("quarter", 3), ("half", 6), ("year", 12)):
                if day.month % size == 0:
                    periods.add((kind, str(day.replace(month=day.month - size + 1, day=1)), str(day)))
        day += DAY
    return weeks, periods


def _check_report(report, days):
    for scope in ("period", "cumulative"):
        block = report["view"][scope]
        start = report["start"] if scope == "period" else str(START)
        expected = [(f"{i:032x}", day) for i, day in enumerate(days)
                    if start <= day <= report["end"]]
        actual = [(f["entry_id"], f["day"]) for f in block["facts"]]
        assert actual == expected
        assert block["stats"]["items"] == len(expected)
        assert block["stats"]["record_days"] == len({day for _, day in expected})
        assert block["stats"]["unreviewed"] == len(expected)
    assert not report["stale"] and report["version"] == 1


def _check_periods(db, periods, calendar, days):
    metadata = periods.list_reports()
    assert len(metadata) == len(calendar)
    assert {(r["period"], r["start"], r["end"]) for r in metadata} == calendar
    assert all(not r["stale"] and r["version"] == 1 for r in metadata)
    with db.transaction() as c:
        verify_periods(c)
        refs = {}
        for row in c.execute("SELECT id,fact_json FROM period_facts"):
            fact = json.loads(row["fact_json"])
            ordinal = int(fact["entry_id"], 16)
            assert fact["day"] == days[ordinal] and fact["revision"] == 1
            refs[row["id"]] = ordinal
        assert len(set(refs.values())) == len(days)
        for row in c.execute("SELECT refs,as_of,end FROM period_reports"):
            assert row["as_of"] == row["end"]
            expected = bisect_right(days, row["end"])
            actual = json.loads(zlib.decompress(row["refs"]))
            assert len(actual) == expected and all(refs[key] == i for i, key in enumerate(actual))
    for kind in {item[0] for item in calendar}:
        report_id = next(r["id"] for r in metadata if r["period"] == kind)
        _check_report(periods.get_report(report_id), days)
    return dict(Counter(item[0] for item in calendar))


def _check_weeks(db, weekly, weeks, days):
    metadata = weekly.list_reports(metadata_only=True)
    assert len(metadata) == len(weeks)
    assert [(r["start"], r["end"]) for r in reversed(metadata)] == weeks
    assert all(not r["stale"] and r["version"] == 1 and "view" not in r for r in metadata)
    with db.transaction() as c:
        refs = {}
        for row in c.execute("SELECT id,fact_json FROM period_facts"):
            fact = json.loads(row["fact_json"])
            ordinal = int(fact["entry_id"], 16)
            assert fact["day"] == days[ordinal] and fact["revision"] == 1
            refs[row["id"]] = ordinal
        for row in c.execute("SELECT start,end,snapshot_json FROM weekly_reports"):
            snapshot = json.loads(row["snapshot_json"])
            assert snapshot["schema"] == 2 and snapshot["as_of"] == row["end"]
            first, last = bisect_left(days, row["start"]), bisect_right(days, row["end"])
            prior = json.loads(zlib.decompress(base64.b64decode(snapshot["before"], validate=True)))
            assert len(prior) == first and all(refs[key] == i for i, key in enumerate(prior))
            facts = snapshot["facts"]
            assert len(facts) == last - first
            for i, fact in enumerate(facts, first):
                assert fact["entry_id"] == f"{i:032x}" and fact["day"] == days[i]
                assert fact["revision"] == 1
    for report in (metadata[0], metadata[len(metadata) // 2], metadata[-1]):
        _check_report(weekly.get_report(report["id"]), days)


def _review_counts(db):
    with db.transaction() as c:
        span = c.execute("SELECT max(julianday(end)-julianday(start)+1) FROM weekly_jobs").fetchone()[0]
        assert span <= 7
        counts = dict(c.execute("SELECT state,count(*) FROM weekly_reviews GROUP BY state").fetchall())
        assert c.execute("""SELECT count(*) FROM (SELECT entry_id,revision FROM weekly_reviews
                          GROUP BY entry_id,revision HAVING count(*)>1)""").fetchone()[0] == 0
        return {"max_days": int(span), "states": counts,
                "jobs": c.execute("SELECT count(*) FROM weekly_jobs").fetchone()[0]}


def trial(years=10, entries=10000, *, log=False):
    today = START.replace(year=START.year + years)
    span = (today - START).days
    if entries < span:
        raise ValueError("one_row_per_day_required")
    days = sorted(str(START + i % span * DAY) for i in range(entries))
    weeks, calendar = _expected(today)
    references = sum(bisect_right(days, end) for _, end in weeks)
    estimate = round(references * 1784353 / 5115 / MIB, 2)
    result = {"started_utc": datetime.now(UTC).isoformat(), "entries": entries, "days": span,
              "calendar_through": str(today - DAY), "weekly_due": len(weeks),
              "legacy_weekly_estimate_mib": estimate, "legacy_reference_count": references,
              "legacy_probe": {"entries": 500, "weeks": 22, "bytes": 1784353, "refs": 5115},
              "stages": []}
    process = psutil.Process()
    with TemporaryDirectory(prefix="keepawin-trial-") as tmp:
        directory = Path(tmp)
        timer = perf_counter()

        def mark(stage):
            nonlocal timer
            memory = process.memory_info()
            row = {"step": stage, "seconds": round(perf_counter() - timer, 3),
                   "directory_mib": round(sum(p.stat().st_size for p in directory.rglob("*")
                                               if p.is_file()) / MIB, 2),
                   "rss_mib": round(memory.rss / MIB, 2),
                   "peak_rss_mib": round(getattr(memory, "peak_wset", memory.rss) / MIB, 2)}
            result["stages"].append(row)
            if log:
                print(json.dumps(row), flush=True)
                if row["peak_rss_mib"] > 250 or row["directory_mib"] > 760:
                    raise RuntimeError("trial_resource_budget")
            timer = perf_counter()

        db, weekly, periods = _open(directory)
        _seed(db, days)
        mark("seed")
        created = periods.due(today)
        assert len(created) == len(calendar)
        mark("calendar_catch_up")
        result["period_reports"] = _check_periods(db, periods, calendar, days)
        mark("calendar_verify")
        scheduled = weekly.schedule_due(today)
        assert [(r["start"], r["end"]) for r in scheduled["reports"]] == weeks
        result["review_queue"] = _review_counts(db)
        assert result["review_queue"]["states"] == {"queued": entries}
        mark("schedule_weekly")
        ids = weekly.generate_due_many(scheduled["reports"])
        assert len(set(ids)) == len(ids) == len(weeks)
        result["weekly_generated"] = len(ids)
        mark("weekly_generate")
        _check_weeks(db, weekly, weeks, days)
        assert weekly.generate_due_many(scheduled["reports"]) == ids
        result["weekly_complete"] = True
        mark("weekly_verify_and_retry")
        db.verify()
        mark("database_verify")
        for boot in range(2):
            db, weekly, periods = _open(directory)
            assert not periods.due(today)
            pending = weekly.schedule_due(today)
            assert not pending["review_jobs"]
            assert not pending["reports"]
            assert _review_counts(db) == result["review_queue"]
            with db.transaction() as c:
                assert c.execute("SELECT count(*) FROM period_reports").fetchone()[0] == len(calendar)
                assert c.execute("SELECT count(*) FROM weekly_reports").fetchone()[0] == len(weeks)
            mark(f"reopen_{boot + 1}")
        backup = directory / "trial.kaw"
        phrase = token_urlsafe(24)
        db.backup(backup, phrase)
        mark("backup")
        restored = directory / "restored"
        restored_counts = Database.restore(backup, phrase, restored)
        assert restored_counts["reports"] == len(weeks) + len(calendar)
        mark("restore")
        db, weekly, periods = _open(restored)
        assert not periods.due(today) and not weekly.schedule_due(today)["reports"]
        _check_weeks(db, weekly, weeks, days)
        assert _check_periods(db, periods, calendar, days) == result["period_reports"]
        result["restored_reports"] = restored_counts["reports"]
        result["verified_weekly_references"] = references
        result["verified_period_references"] = sum(bisect_right(days, end) for _, _, end in calendar)
        mark("restore_verify")
        result["reopens"] = 2
        result["weekly_pending"] = len(pending["reports"])
        result["total_seconds"] = round(sum(item["seconds"] for item in result["stages"]), 3)
    return result


if __name__ == "__main__":
    if not __debug__:
        raise RuntimeError("enable_assertions")
    evidence = trial(log=True)
    OUTPUT.parent.mkdir(exist_ok=True, parents=True)
    OUTPUT.write_text(json.dumps(evidence, indent=2, sort_keys=True) + "\n", encoding="utf8")
