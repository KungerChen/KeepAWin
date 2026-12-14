"""Single-user service and its restartable background work."""
from __future__ import annotations
from datetime import date, datetime, timezone, timedelta
import json
import logging
from pathlib import Path
from threading import Event, Thread

from apscheduler.schedulers.background import BackgroundScheduler

from .analysis import Analysis, dump, provenance, stamp
from .backups import Backups
from .periods import Periods
from .projects import Projects
from .db import Database
from .llm import AIError, LocalAI, validate_result, validate_summary
from .notify import Notifications
from .preferences import Preferences
from .weekly import Weekly

ROOT = Path(__file__).resolve().parents[1]
COPY = json.loads(Path(__file__).with_name("messages.json").read_text("utf8"))
LOG = logging.getLogger(__name__)


class Journal:
    def __init__(self, data_dir, base_url, *, demo=False, ai=None):
        self.demo = demo
        self.db = Database(Path(data_dir))
        self.ai = ai or LocalAI(ROOT)
        self.analysis = Analysis(self.db,self.ai)
        self.archive = self.analysis.archive
        self.weekly = Weekly(self.db)
        self.notifications = Notifications(self.db)
        self.preferences = Preferences(self.db, COPY, base_url, demo=demo)
        self.backups = Backups(self.db)
        self.projects = Projects(self.db)
        self.periods = Periods(self.db, self.weekly, on_published=self._period_published)
        self.weekly.on_published = self._published
        self.shutdown = Event()
        self.wake = Event()
        self.last_errors = {}

    def initialize(self):
        if self.demo and not self.db.path.exists():
            self.db.data_dir.mkdir(parents=True,exist_ok=True)
            (self.db.data_dir/"demo-only").touch()
        self.db.initialize()
        if self.db.is_demo()!=self.demo:
            raise RuntimeError("archive_mode_mismatch")
        self.analysis.initialize()
        self.projects.initialize()
        self.weekly.initialize()
        self.periods.initialize()
        self.notifications.initialize()
        self.preferences.initialize()
        with self.db.transaction(write=True) as c:
            c.execute("""CREATE TABLE IF NOT EXISTS highlights(
                report_id INTEGER PRIMARY KEY REFERENCES weekly_reports(id), state TEXT NOT NULL,
                attempts INTEGER NOT NULL DEFAULT 0, result_json TEXT, config_json TEXT, error TEXT,
                created_at TEXT NOT NULL)""")
            c.execute("UPDATE highlights SET state='pending' WHERE state='running'")

    def blind_review(self,text,*,arbitrate=False):
        key, cfg, cats, version = self.analysis.selection("review")
        if arbitrate and cfg["model"]=="qwen4":
            cfg.update(thinking="high",max_tokens=min(2600,cfg["context"]-512))
        fallback=None
        try:
            result = self.ai.analyze(text, cats, cfg, review=True)
        except AIError as e:
            # Only a known local profile can replace an absent model. System pressure
            # still defers work and quality failures still require review.
            if e.code!="missing_files" or cfg["model"]=="9b" or arbitrate:
                raise
            fallback=key
            key="9b"
            cfg=self.analysis.config(key)
            result=self.ai.analyze(text,cats,cfg,review=True)
        safe=validate_result(result,text,cats,cfg["tags"])
        meta=provenance(cfg,"arbitration" if arbitrate else "review",key)
        return dict(safe,_origin=dict(meta,route_version=version,fallback_for=fallback))

    def review(self,start,end):
        data = self.weekly.enqueue_review(start,end)
        self.wake.set()
        return data

    def arbitrate(self,difference_id):
        return self.weekly.arbitrate(difference_id,lambda text:self.blind_review(text,arbitrate=True))

    def _attach(self,report):
        with self.db.transaction() as c:
            row = c.execute("SELECT state,result_json FROM highlights WHERE report_id=?",
                            (report["id"],)).fetchone()
        report["summarized"] = bool(row and row["state"]=="done")
        report["quotes"] = json.loads(row["result_json"]) if report["summarized"] else []
        report["summary_state"] = row["state"] if row else "facts"
        if report["summary_state"]=="pending" and not self.analysis.models()["enabled"]:
            report["summary_state"]="facts"
        return report

    def report(self,report_id):
        return self._attach(self.weekly.get_report(report_id))

    def _period_published(self, conn, report_id):
        row = conn.execute("SELECT selections FROM period_reports WHERE id=?", (report_id,)).fetchone()
        if json.loads(row["selections"]).get("conclusions"):
            self.preferences.on_period_published(conn,report_id)

    def _published(self, conn, report_id):
        # A crash can never leave the archive committed and a requested reminder missing.
        row=conn.execute("SELECT start,snapshot_json FROM weekly_reports WHERE id=?", (report_id,)).fetchone()
        if any(f["day"] >= row["start"] for f in json.loads(row["snapshot_json"])["facts"]):
            self.preferences.on_published(conn, report_id)

    def generate(self,start,end,publish=None,*,period="week"):
        if publish is not None and type(publish) is not bool:
            raise ValueError("invalid_request")
        result = self.weekly.generate_report(start,end,period=period,publish=publish)
        if result["view"]["period"]["facts"]:
            with self.db.transaction(write=True) as c:
                c.execute("""INSERT OR IGNORE INTO highlights(report_id,state,created_at)
                             VALUES(?,'pending',?)""",(result["id"],stamp()))
            self.wake.set()
        return self._attach(result)

    def retry_summary(self,report_id):
        if not self.analysis.models()["enabled"]:
            raise ValueError("disabled")
        if self.weekly.get_report(report_id)["stale"]:
            raise ValueError("stale_report")
        with self.db.transaction(write=True) as c:
            changed=c.execute("""UPDATE highlights SET state='pending',attempts=0,error=NULL
                WHERE state='failed' AND report_id=?""",(report_id,)).rowcount
            if not changed:
                raise ValueError("invalid_request")
        self.wake.set()
        return self.report(report_id)

    def publish(self,report_id):
        self.weekly.publish_report(report_id)
        return self.report(report_id)

    def _reject_late_summary(self,c,rid,version):
        report=c.execute("SELECT * FROM weekly_reports WHERE id=?", (rid,)).fetchone()
        facts=self.weekly._facts(c,date.fromisoformat(report["as_of"]))
        if not self.weekly._current(self.weekly._index(facts),report):
            c.execute("UPDATE highlights SET state='superseded' WHERE report_id=?", (rid,))
            return True
        if self.analysis._routing(c)["version"]!=version:
            c.execute("UPDATE highlights SET state='pending',attempts=0,error=NULL WHERE report_id=?", (rid,))
            return True
        return False

    def _summarize_one(self):
        with self.db.transaction(write=True) as c:
            r = c.execute("SELECT report_id FROM highlights WHERE state='pending' ORDER BY report_id LIMIT 1").fetchone()
            if not r:
                return False
            rid = r[0]
            version = self.analysis._routing(c)["version"]
            c.execute("UPDATE highlights SET state='running',attempts=attempts+1 WHERE report_id=?", (rid,))
        try:
            report = self.weekly.get_report(rid)
            if report["stale"]:
                with self.db.transaction(write=True) as c:
                    c.execute("UPDATE highlights SET state='superseded' WHERE report_id=?",(rid,))
                return True
            facts = sorted(report["view"]["period"]["facts"], key=lambda f:not f["best"])
            sources = [dict(id=f["entry_id"], text=f["text"]) for f in facts[:12]]
            profile, cfg, _ = self.analysis.selected("report")
            # Select only whole, traceable excerpts. Counts always use every source row.
            inputs = [dict(id=f["id"], text=f["text"][:180]) for f in sources]
            result = validate_summary(self.ai.summarize(inputs,cfg), sources)
            with self.db.transaction(write=True) as c:
                if self._reject_late_summary(c,rid,version):
                    return True
                c.execute("""UPDATE highlights SET state='done',result_json=?,config_json=?,error=NULL
                             WHERE report_id=?""",
                          (dump(result["items"]),dump(provenance(cfg,"report",profile)),rid))
        except Exception as e:
            reason = e.code if isinstance(e,AIError) else "worker_failure"
            with self.db.transaction(write=True) as c:
                if self._reject_late_summary(c,rid,version):
                    return True
                c.execute("""UPDATE highlights SET state=CASE WHEN attempts<2 THEN 'pending' ELSE 'failed' END,
                             error=? WHERE report_id=?""", (reason,rid))
            return False
        return True

    def check_calendar(self,today=None):
        scheduled = self.weekly.schedule_due(today or date.today())
        ready=scheduled["reports"]
        if ready and self.analysis.models()["enabled"]:
            # Let work queued within the last two minutes finish before publishing.
            # Unavailable inference cannot hold up a historical catch-up indefinitely.
            recent=(datetime.now(timezone.utc)-timedelta(seconds=120)).isoformat()
            with self.db.transaction() as c:
                pending={r[0] for r in c.execute("""SELECT r.day FROM weekly_reviews r
                    JOIN weekly_job_items i ON i.review_id=r.id JOIN weekly_jobs j ON j.id=i.job_id
                    WHERE r.state IN ('queued','running') GROUP BY r.day HAVING MIN(j.created_at)>?""",(recent,))}
            ready=[d for d in ready if not any(d['start']<=day<=d['end'] for day in pending)]
        if len(ready)==1:
            self.generate(**ready[0])
        elif ready:
            # Earlier weeks retain their extractive facts, with no historical model rerun.
            ids=self.weekly.generate_due_many(ready)
            last=self.weekly.get_report(ids[-1])
            if last["view"]["period"]["facts"]:
                with self.db.transaction(write=True) as c:
                    c.execute("""INSERT OR IGNORE INTO highlights(report_id,state,created_at)
                                 VALUES(?,'pending',?)""",(last["id"],stamp()))
                self.wake.set()
        if scheduled["review_jobs"]:
            self.wake.set()
        if not self.demo:
            scheduled["periods"] = self.periods.due(today or date.today())
        return scheduled

    def process(self):
        if not self.analysis.models()["enabled"]:
            self.ai.close()
            return False
        if self.analysis.run_one():
            return True
        result = self.weekly.run_reviews(self.blind_review, limit=1)
        if result:
            return True
        return self._summarize_one()

    def _safe(self,task,func):
        try:
            outcome = func()
            self.last_errors.pop(task,None)
            return outcome
        except Exception as exc:
            self.last_errors[task] = type(exc).__name__
            LOG.warning("keepawin %s: %s", task, type(exc).__name__)
            return None

    def _work(self):
        while not self.shutdown.is_set():
            self.wake.clear()
            if not self._safe("worker", self.process):
                self.wake.wait(4)

    def start(self):
        # One instance per archive. Calendar and reminders do not wait for the GPU.
        self._safe("calendar",self.check_calendar)
        self.scheduler=BackgroundScheduler(daemon=True, job_defaults={"max_instances":1,"coalesce":True})
        for kind,seconds,fn in [
            ("calendar",60,self.check_calendar),
            ("notifications",30,self.preferences.tick),
            ("backups",900,lambda:self.backups.tick(date.today())),
        ]:
            self.scheduler.add_job(self._safe, "interval", seconds=seconds, args=[kind,fn],id=kind)
        self.scheduler.start()
        self.scheduler.add_job(self._safe, args=["backups",lambda:self.backups.tick(date.today())])
        self.scheduler.add_job(self._safe, args=["notifications",self.preferences.tick])
        self.worker=Thread(target=self._work,name="KeepAWin-local",daemon=True)
        self.worker.start()

    def close(self):
        self.shutdown.set()
        self.wake.set()
        if hasattr(self,"scheduler"):
            self.scheduler.shutdown(wait=True)
        if hasattr(self,"worker"):
            self.worker.join(timeout=3)
        self.ai.close()
        if hasattr(self,"worker"):
            self.worker.join(timeout=3)
