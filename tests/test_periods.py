from datetime import date, timedelta
from xml.etree import ElementTree

import pytest

from keepawin.analysis import Analysis
from keepawin.archive import Archive
from keepawin.db import Database
from keepawin.periods import Periods, calendar_window
from keepawin.projects import Projects
from keepawin.report_export import export_report
from keepawin.weekly import Weekly


@pytest.fixture
def store(tmp_path):
    db = Database(tmp_path / "period-isolated")
    db.initialize()
    Analysis(db, None).initialize()
    weekly = Weekly(db)
    weekly.initialize()
    projects = Projects(db)
    projects.initialize()
    reports = Periods(db, weekly)
    reports.initialize()
    return Archive(db), projects, reports


def test_calendar_and_assigned_dates(store):
    archive, _, reports = store
    for n in range(7):
        archive.create(f"跨年 {n}", str(date(2026, 12, 28) + timedelta(days=n)))
    week = reports.weekly.generate_report("2026-12-28", "2027-01-03")
    assert week["view"]["period"]["stats"]["by_year"] == {"2026": 4, "2027": 3}
    assert reports.generate_report("year", "2026-12-31")["view"]["period"]["stats"]["items"] == 4
    assert reports.generate_report("year", "2027-01-03")["view"]["period"]["stats"]["items"] == 3
    dates = ["2024-02-29", "2024-03-10", "2024-03-31", "2024-04-01", "2024-06-30",
             "2024-07-01", "2024-11-03"]
    for i, day in enumerate(dates):
        row = archive.create(day, day)
        with archive.db.transaction(write=True) as c:
            c.execute("UPDATE entries SET timezone=? WHERE id=?",
                      ("Asia/Tokyo" if i % 2 == 0 else "America/Los_Angeles", row["id"]))
    assert [f["day"] for f in reports.live_facts("2024-12-31")] == dates
    for kind, end, expected in (("month", dates[0], 1), ("quarter", dates[2], 3),
                                ("half", dates[4], 5), ("half", dates[-1], 2)):
        view = reports.generate_report(kind, end)["view"]
        assert view["period"]["stats"]["items"] == expected
        assert view["cumulative"]["stats"]["items"] == dates.index(end) + 1
    assert calendar_window("quarter", dates[3]) == (date(2024, 4, 1), date(2024, 6, 30))
    with pytest.raises(ValueError):
        reports.generate_report("custom", dates[0], start=dates[2])


def test_counts_and_traceable_monthly_project_nodes(store):
    archive, projects, reports = store
    pid = projects.save("计划甲")["projects"][0]["id"]
    entries = []
    for month in range(1, 13):
        day = f"2024-{month:02}-10"
        archive.create("同日事项", day)
        reports.generate_report("month", day)
        item = archive.create(f"最佳节点 {month}", day, True)
        archive.lock(item["id"], "tags", ["A", "B", "A"])
        archive.lock(item["id"], "category", "工作事业")
        projects.link(pid, item["id"], 1, f"阶段 {month}")
        entries.append(item["id"])
    full = reports.generate_report("year", "2024-12-31")
    for kind, start in [("year", None), ("cumulative", None), ("custom", "2024-01-01")]:
        view = reports.generate_report(kind, "2024-12-31", start=start)["view"]
        stats = view["period"]["stats"]
        assert stats["items"] == stats["unreviewed"] == 24
        assert stats["record_days"] == stats["best"] == 12
        assert stats["by_tag"] == {"A": 12, "B": 12}
        assert stats["by_category"]["工作事业"] == 12
        assert view["projects"][0]["entry_ids"] == entries
        assert set(entries) <= {f["entry_id"] for f in view["period"]["conclusions"]}
    for source in full["view"]["period"]["conclusions"]:
        evidence = reports.report_evidence(full["id"], source["entry_id"], source["revision"])
        assert source["quote"] in evidence["text"]
    project = reports.generate_report("project", "2024-12-31", start="2024-10-01", project_id=pid)
    assert project["view"]["period"]["stats"]["items"] == 3
    assert project["view"]["cumulative"]["stats"]["items"] == 12


def test_due_retries_versions_and_history(store):
    archive, _, reports = store
    assert reports.due("2025-01-01") == []
    old = archive.create("旧版", "2024-12-31")
    assert reports.due("2024-12-31") == []
    def fail(conn, report_id):
        raise InterruptedError()
    reports.on_published = fail
    with pytest.raises(InterruptedError):
        reports.due("2025-01-01")
    assert reports.list_reports() == []
    published = []
    reports.on_published = lambda conn, report_id: published.append(report_id)
    ids = reports.due("2025-01-01")
    assert len(ids) == 4 and published == ids
    assert reports.due("2025-01-01") == []
    archive.edit(old["id"], 1, "新版", "2024-12-31")
    assert all(r["stale"] for r in reports.list_reports())
    with pytest.raises(ValueError, match="stale_report"):
        reports.publish_report(ids[0])
    drafts = reports.due("2025-01-01")
    assert len(drafts) == 4 and published == ids
    assert reports.report_evidence(ids[0], old["id"], 1)["text"] == "旧版"
    assert reports.get_report(drafts[0])["revision_diff"]["changed"] == [old["id"]]
    for _ in range(2):
        assert reports.publish_report(drafts[0])["state"] == "published"
    assert published == ids + [drafts[0]]
    assert reports.weekly.list_reviews() == []
    with archive.db.transaction() as c:
        assert c.execute("SELECT count(*) FROM period_facts").fetchone()[0] == 2


def test_empty_long_and_offline_exports(store):
    archive, _, reports = store
    empty = reports.generate_report("month", "2023-02-28")
    assert not empty["view"]["period"]["conclusions"]
    archive.create("OUTSIDE_SCOPE", "2023-12-31")
    text = "中文第一行\n第二行 <img src=x>\n" + "长" * 80000 + "PRIVATE_TAIL"
    row = archive.create(text, "2024-01-01", True)
    report = reports.generate_report("year", "2024-01-01")
    quotes = report["view"]["period"]["conclusions"]
    assert len(quotes) == 1 and quotes[0]["truncated"]
    assert reports.report_evidence(report["id"], row["id"], 1)["text"] == text
    md = export_report(report, "md").decode()
    assert "中文第一行\n    第二行" in md and row["id"] in md
    assert "PRIVATE_TAIL" not in md and "OUTSIDE_SCOPE" not in md
    svg = export_report(report, "svg")
    assert ElementTree.fromstring(svg).tag.endswith("svg")
    assert b"OUTSIDE_SCOPE" not in svg and b"2024-01-01" in svg
    archive.lock(row["id"], "evidence", "中文第一行")
    week = reports.weekly.generate_report("2024-01-01", "2024-01-07")
    assert b"PRIVATE_TAIL" not in export_report(week, "md")
    with pytest.raises(ValueError):
        export_report(report, "html")



def test_ten_years_shared_facts(store):
    archive, _, reports = store
    start = date(2015, 1, 1)
    with archive.db.transaction(write=True) as c:
        c.executemany(
            """INSERT INTO entries(id,revision,day,text,best,deleted,created_at,updated_at,
               timezone,source,request_id) VALUES(?,1,?,?,0,0,'','','UTC','demo',?)""",
            ((str(i), str(start + timedelta(days=i % 3653)), f"模拟记录 {i}", str(i))
             for i in range(10000)),
        )
        c.execute("""INSERT INTO entry_versions
                  SELECT id,revision,day,text,best,deleted,created_at FROM entries""")
    assert len(reports.due("2025-01-01")) == 190
    assert not reports.due("2025-01-01")
    assert len(reports.list_reports()) == 190
    year = reports.list_reports(period="year")[0]
    stats = reports.get_report(year["id"])["view"]["cumulative"]["stats"]
    assert stats["items"] == 10000 and stats["record_days"] == 3653
    with archive.db.transaction() as c:
        assert c.execute("SELECT count(*) FROM period_facts").fetchone()[0] == 10000



@pytest.mark.parametrize("mutation", [
    "UPDATE period_reports SET start='2020-01-01'",
    "UPDATE period_reports SET refs=x'00'",
    "UPDATE period_reports SET selections='{}'",
    "UPDATE period_facts SET fact_json='{}'",
    "UPDATE entry_versions SET text='更改过' WHERE revision=1",
])
def test_period_backup_integrity(store, mutation):
    from keepawin.periods import verify_periods
    archive, _, reports = store
    item = archive.create("初版", "2024-03-05")
    reports.generate_report("month", "2024-03-31")
    archive.edit(item["id"], 1, "修订", "2024-03-05")
    reports.generate_report("month", "2024-03-31")
    with archive.db.transaction(write=True) as conn:
        verify_periods(conn)
        conn.execute(mutation)
        with pytest.raises(ValueError):
            verify_periods(conn)



def test_only_changed_analysis_and_affected_cutoffs_refresh(store):
    archive, _, reports = store
    early = archive.create("先前", "2023-10-01")
    item = archive.create("下一年", "2024-01-01")
    def analyze(model):
        with archive.db.transaction(write=True) as c:
            c.execute("UPDATE analyses SET active=0 WHERE entry_id=?", (item["id"],))
            return c.execute(
                """INSERT INTO analyses(entry_id,revision,result_json,active,config_id,created_at)
                   VALUES(?,1,'{}',1,?,'2025-01-01')""", (item["id"], model),
            ).lastrowid
    first = analyze("9b")
    reports.generate_report("year", "2023-12-31")
    before = reports.generate_report("year", "2024-12-31")
    second = analyze("qwen4")
    assert [r["stale"] for r in reports.list_reports()] == [True, False]
    after = reports.generate_report("year", "2024-12-31")
    assert after["revision_diff"]["changed"] == [item["id"]]
    assert reports.report_evidence(before["id"], item["id"], 1)["analysis_id"] == first
    assert reports.report_evidence(after["id"], item["id"], 1)["analysis_id"] == second
    assert reports.report_evidence(after["id"], early["id"], 1)["text"] == "先前"
    with pytest.raises(ValueError):
        reports.generate_report("project", "2024-12-31", project_id="not-a-project")
