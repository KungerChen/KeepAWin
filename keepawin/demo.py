"""Isolated, explicitly marked cross-year fixture from design chapter 13."""
from datetime import date, timedelta

WEEK = [
    (0, "完成共模电感原因分析，验证留到下周", "工作事业", "已完成", False),
    (1, "完成 PMP 模拟题并复盘", "学习成长", "已完成", False),
    (3, "跑步五公里，选为今日最佳", "健康运动", "已完成", True),
    (3, "完成 KeepAWin 记录页原型", "兴趣创造", "已完成", False),
    (4, "陪家人散步", "人际关系", "已完成", False),
    (5, "准备明天验证电感，今天尚未开始", "工作事业", "计划", False),
    (6, "记录页联调完成一半", "兴趣创造", "部分完成", False),
]


def seed(journal):
    if not journal.demo:
        raise ValueError("invalid_archive_mode")
    with journal.db.transaction() as c:
        if c.execute("SELECT 1 FROM weekly_scheduler WHERE key='demo_seed'").fetchone():
            return
    journal.analysis.route(journal.analysis.models()["routes"], False)
    start=date(2026,12,28)
    for idx,(day,text,category,status,best) in enumerate(WEEK):
        row=journal.archive.create(text,(start+timedelta(days=day)).isoformat(),best,f"fixture-{idx}")
        journal.archive.lock(row['id'],"category",category)
        journal.archive.lock(row['id'],"status",status)
    journal.generate(start.isoformat(),(start+timedelta(days=6)).isoformat())
    with journal.db.transaction(write=True) as c:
        c.execute("INSERT INTO weekly_scheduler(key,value) VALUES('demo_seed','1')")
