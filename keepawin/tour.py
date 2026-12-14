"""Optional synthetic demonstration. Never seed a personal or an existing archive."""
import json
from datetime import date
from pathlib import Path

from .archive import DEFAULT_CATEGORIES
from .weekly import STATUSES


def seed_tour(j):
    if not j.demo or not j.db.is_demo():
        raise ValueError("demo_only")
    with j.db.transaction() as c:
        if c.execute("SELECT 1 FROM weekly_scheduler WHERE key='tour_seed'").fetchone():
            return
        if c.execute("SELECT 1 FROM entries WHERE request_id NOT LIKE 'tour-%'").fetchone():
            raise ValueError("archive_mode_mismatch")
    j.analysis.route(j.analysis.models()["routes"], False)
    projects = ("阳台菜园","五公里跑","老照片整理")
    project_ids={p["name"]:p["id"] for p in j.projects.state()["projects"]}
    for name in projects:
        if name not in project_ids:
            result=j.projects.save(name)
            project_ids[name]=next(p["id"] for p in result["projects"] if p["name"]==name)
    records = json.loads(Path(__file__).with_name("tour-data.json").read_text(encoding="utf8"))
    earlier = [
        ("2024-02-29","复盘完一道模拟题，终于弄清了进度偏差的算法。",2),
        ("2024-12-13","换好老相机的电池，重新拍了两张窗台上的花。",6),
        ("2025-04-06","清理了占满阳台的纸箱，空出一块放花盆的地方。",7),
        ("2025-12-13","和家人挑了几张想洗出来的合照。",4),
    ]
    for idx,(day, text, group) in enumerate(earlier):
        row=j.archive.create(text,day,True,f"tour-past-{idx}")
        j.archive.lock(row["id"],"category",list(DEFAULT_CATEGORIES)[group-1])
        j.archive.lock(row["id"],"status",STATUSES[0])
    calendar = ((2,12,26),(3,8,15,16,24),(2,9,9,23),(1,12,26),
                (2,8,12,17,18,25),(4,9,13,13,25),(8,27),(2,14,17,25),
                (3,7,14,15,20,25),(4,4,27),(5,6,17,22),(2,11,13))
    dates = [(month,pos,day) for month, days in enumerate(calendar,1) for pos,day in enumerate(days)]
    for idx,(group,status,text,project,stage) in enumerate(records):
        month,pos,day=dates[idx]
        row=j.archive.create(text, date(2026,month,day).isoformat(),pos==0,f"tour-{idx}")
        j.archive.lock(row["id"],"status",STATUSES[status-1])
        j.archive.lock(row["id"],"category",list(DEFAULT_CATEGORIES)[group-1])
        if project:
            j.projects.link(project_ids[projects[project-1]],row["id"],row["revision"],stage)
    for kind in ("month","quarter","half","year","cumulative"):
        j.periods.generate_report(kind,"2026-12-13",publish=True)
    j.generate("2026-12-07","2026-12-13",publish=True)
    with j.db.transaction(write=True) as c:
        c.execute("INSERT INTO weekly_scheduler(key,value) VALUES('tour_seed','1')")
        c.execute("INSERT INTO weekly_scheduler(key,value) VALUES('demo_seed','1')")
        c.execute("INSERT OR REPLACE INTO weekly_scheduler(key,value) VALUES('calendar_through','2026-12-12')")
