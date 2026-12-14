"""An encrypted, version-aware queue. No model call holds a write lock."""
from __future__ import annotations

from datetime import date, datetime, timedelta, timezone
import json
import time
from uuid import uuid4
from pathlib import Path

from .archive import Archive, Taxonomy, effective_categories
from .llm import AIError, ENGINE, WEIGHTS, normalize_config, validate_result
from .projects import apply_rules, daily_examples, projects_for_entries

TASKS = ("daily", "review", "report")
FILES = json.loads(Path(__file__).with_name("files.json").read_text("utf8"))
DEFAULT_TAGS = json.loads(Path(__file__).with_name("tags.json").read_text("utf8"))
BUILTINS = {
    "9b": ("Qwen3.5-9B Q5_K_M", {"model": "9b", "tags": DEFAULT_TAGS, "prompt":"v2"}),
    "qwen4": ("Qwen4-35B-A3B Ora 2.6bpw", {"model": "qwen4", "cpu_moe": 10, "tags": DEFAULT_TAGS, "prompt":"v2", "timeout":150}),
}
SCHEMA = (
    """CREATE TABLE IF NOT EXISTS profiles(
       id TEXT PRIMARY KEY, name TEXT UNIQUE NOT NULL, config TEXT NOT NULL, archived INTEGER NOT NULL DEFAULT 0)""",
    """CREATE TABLE IF NOT EXISTS task_routes(
       version INTEGER PRIMARY KEY, enabled INTEGER NOT NULL, assignments TEXT NOT NULL, created_at TEXT NOT NULL)""",
    """CREATE TABLE IF NOT EXISTS analyses(
       id INTEGER PRIMARY KEY, entry_id TEXT NOT NULL, revision INTEGER NOT NULL,
       result_json TEXT NOT NULL, active INTEGER NOT NULL, config_id TEXT NOT NULL REFERENCES profiles(id),
       created_at TEXT NOT NULL, provenance TEXT NOT NULL DEFAULT '{}',
       FOREIGN KEY(entry_id,revision) REFERENCES entry_versions(entry_id,revision))""",
    """CREATE UNIQUE INDEX IF NOT EXISTS current_analysis ON analyses(entry_id,revision) WHERE active=1""",
    """CREATE INDEX IF NOT EXISTS job_entry_version ON jobs(entry_id,revision,kind,id)""",
)

def stamp():
    return datetime.now(timezone.utc).isoformat()


def dump(data):
    return json.dumps(data, ensure_ascii=False, separators=(",", ":"), sort_keys=True)


def taxonomy(c):
    rows = list(c.execute("SELECT id,name,parent_id FROM categories WHERE active=1 ORDER BY rowid"))
    return {r[1]: [x[1] for x in rows if x[2] == r[0]] for r in rows if r[2] is None}


def provenance(cfg, task, profile):
    return dict(engine=ENGINE, model=cfg["model"], weights=WEIGHTS[cfg["model"]], task=task,
                profile=profile, template="gguf", settings=cfg,
                files={name:FILES[name] for name in WEIGHTS[cfg["model"]]},
                load_mode="none", lazy="on", repack=False, cache_ram=0)


class Analysis:
    def __init__(self, db, ai):
        self.db = db
        self.ai = ai
        self.archive = Archive(db)

    def initialize(self):
        with self.db.transaction(write=True) as c:
            for statement in SCHEMA:
                c.execute(statement)
            for key, (name, values) in BUILTINS.items():
                c.execute("INSERT OR IGNORE INTO profiles(id,name,config) VALUES (?,?,?)",
                          (key, name, dump(normalize_config(values))))
            if not c.execute("SELECT 1 FROM task_routes").fetchone():
                self._append(c, {"daily":"9b", "review":"qwen4", "report":"9b"}, True)
            # A per-directory instance lock bars concurrent service owners.
            c.execute("""UPDATE jobs SET state='pending',available_at=0,started_at=NULL
                         WHERE kind='analyze' AND state='running'""")

    @staticmethod
    def _append(c, routes, enabled):
        if type(enabled) is not bool or not isinstance(routes, dict) or set(routes) != set(TASKS):
            raise ValueError("invalid_route")
        for profile_id in routes.values():
            Analysis._profile(c, profile_id)
        c.execute("INSERT INTO task_routes(assignments,enabled,created_at) VALUES (?,?,?)",
                  (dump(routes), int(enabled), stamp()))

    @staticmethod
    def _profile(c, profile_id):
        r = c.execute("SELECT config FROM profiles WHERE id=? AND archived=0", (profile_id,)).fetchone()
        if not r:
            raise ValueError("profile_missing")
        return normalize_config(json.loads(r[0]))

    def config(self, profile_id):
        with self.db.transaction() as c:
            return self._profile(c, profile_id)

    @staticmethod
    def _routing(c, offset=0):
        return c.execute("SELECT * FROM task_routes ORDER BY version DESC LIMIT 1 OFFSET ?", (offset,)).fetchone()

    def models(self):
        with self.db.transaction() as c:
            current = self._routing(c)
            return dict(profiles=[dict(id=row[0], name=row[1], config=json.loads(row[2]))
                                  for row in c.execute("SELECT id,name,config FROM profiles WHERE archived=0")],
                        routes=json.loads(current["assignments"]), enabled=bool(current["enabled"]),
                        version=current["version"], previous=self._routing(c, 1) is not None)

    def add(self, name, config):
        if type(name) is not str or not 1 <= len(name.strip()) <= 90:
            raise ValueError("unknown_profile")
        if isinstance(config,dict):
            config=dict(config)
            config.setdefault("tags",DEFAULT_TAGS)
            if config.get("model")=="qwen4" and config.get("thinking") in ("high","xhigh"):
                config.setdefault("max_tokens",2600)
        config = normalize_config(config)
        key = uuid4().hex
        with self.db.transaction(write=True) as c:
            if c.execute("SELECT 1 FROM profiles WHERE name=?", (name.strip(),)).fetchone():
                raise ValueError("duplicate_profile")
            c.execute("INSERT INTO profiles(id,name,config) VALUES (?,?,?)", (key,name.strip(),dump(config)))
        return {"id": key}

    def remove(self, profile_id):
        with self.db.transaction(write=True) as c:
            self._profile(c, profile_id)
            if profile_id in BUILTINS or profile_id in json.loads(self._routing(c)["assignments"]).values():
                raise ValueError("profile_in_use")
            c.execute("UPDATE profiles SET archived=1 WHERE id=?", (profile_id,))

    def route(self, routes, enabled):
        with self.db.transaction(write=True) as c:
            if enabled:
                for key in set(routes.values()):
                    if not self.ai.capabilities(self._profile(c, key))["available"]:
                        raise ValueError("missing_files")
            self._append(c, routes, enabled)
            if enabled:
                c.execute("""UPDATE jobs SET available_at=0,attempts=0,state='pending'
                            WHERE kind='analyze' AND error IN ('missing_files','resource_deferred','disabled')
                            AND state IN ('pending','failed')""")
        # Engine teardown is handled by the worker, never in the save path.
        return self.models()

    def rollback(self):
        with self.db.transaction(write=True) as c:
            previous = self._routing(c, 1)
            if previous is None:
                raise ValueError("no_previous")
            old = json.loads(previous["assignments"])
            c.executemany("UPDATE profiles SET archived=0 WHERE id=?", [(v,) for v in set(old.values())])
            self._append(c, old, bool(previous["enabled"]))
        return self.models()

    def selected(self, task):
        return self.selection(task)[:3]

    def selection(self, task):
        with self.db.transaction() as c:
            route = self._routing(c)
            if not route["enabled"]:
                raise AIError("disabled")
            key = json.loads(route["assignments"])[task]
            return key, self._profile(c,key), taxonomy(c), route["version"]

    def entries(self, start=None, end=None, q=None, category=None):
        if end:
            end = (date.fromisoformat(end) + timedelta(days=1)).isoformat()
        rows = self.archive.search(start or None, end or None, q or None, category or None)
        with self.db.transaction() as c:
            tree = Taxonomy(c)
            linked = projects_for_entries(c)
            for row in rows:
                row["projects"] = linked.get(row["id"], [])
                key = row["id"], row["revision"]
                result = c.execute("""SELECT result_json FROM analyses
                    WHERE entry_id=? AND revision=? AND active=1""", key).fetchone()
                current = json.loads(result[0]) if result else None
                model = current or {}
                category_name, sub_name = effective_categories(
                    c,model.get("category"),model.get("subcategory"),locks=row["locks"],entry_id=row["id"],tree=tree)
                row.update(resolved_category=category_name, resolved_subcategory=sub_name)
                for field, value in (("category",category_name),("subcategory",sub_name)):
                    if field in row["locks"]:
                        row["locks"][field]=value or ""
                    elif current is not None:
                        current[field]=value or ("待分类" if field=="category" else "")
                job = c.execute("""SELECT state,error FROM jobs WHERE entry_id=? AND revision=?
                             AND kind='analyze' ORDER BY id DESC LIMIT 1""", key).fetchone()
                row.update(best=bool(row['best']),analysis=current,job=job[0] if job else None,
                           error=job[1] if job else None)
                row.pop("request_id",None)
        return rows

    def history(self, entry_id):
        with self.db.transaction() as c:
            rows = [dict(r) for r in c.execute(
                "SELECT * FROM analyses WHERE entry_id=? ORDER BY id DESC",(entry_id,))]
        for row in rows:
            row["result"] = json.loads(row.pop("result_json"))
            row["provenance"] = json.loads(row["provenance"])
        return rows

    def reanalyze(self, entry_ids):
        if not isinstance(entry_ids,list) or not entry_ids or any(type(v)!=str for v in entry_ids):
            raise ValueError("empty_selection")
        count = 0
        with self.db.transaction(write=True) as c:
            for key in dict.fromkeys(entry_ids):
                r=c.execute("SELECT revision FROM entries WHERE id=? AND deleted=0",(key,)).fetchone()
                if not r:
                    raise ValueError("entry_missing")
                if not c.execute("""SELECT 1 FROM jobs WHERE entry_id=? AND revision=? AND kind='analyze'
                                  AND state IN ('pending','running')""", (key, r[0])).fetchone():
                    c.execute("INSERT INTO jobs(kind,entry_id,revision) VALUES('analyze',?,?)",(key,r[0]))
                    count+=1
        return {"queued":count}

    def _claim(self):
        with self.db.transaction(write=True) as c:
            route = self._routing(c)
            if not route["enabled"]:
                return None
            row = c.execute("""SELECT j.*, e.text, e.deleted, e.revision AS latest
                FROM jobs j JOIN entries e ON e.id=j.entry_id
                WHERE j.kind='analyze' AND j.state='pending' AND j.available_at<=? ORDER BY j.id LIMIT 1""",
                (time.time(),)).fetchone()
            if not row:
                return None
            if row["deleted"] or row["latest"]!=row["revision"]:
                c.execute("UPDATE jobs SET state='superseded' WHERE id=?", (row["id"],))
                return {}
            c.execute("UPDATE jobs SET state='running',started_at=?,attempts=attempts+1 WHERE id=?",
                      (time.time(),row["id"]))
            key = json.loads(route["assignments"])["daily"]
            hints = daily_examples(c,row["entry_id"],row["revision"],row["text"])
            return dict(row), route["version"], key, self._profile(c,key), taxonomy(c), hints

    def run_one(self):
        claim = self._claim()
        if not claim:
            return claim is not None
        job, revision, key, cfg, cats, hints = claim

        def changed(c):
            return (self._routing(c)["version"] != revision or taxonomy(c) != cats or
                    daily_examples(c,job["entry_id"],job["revision"],job["text"]) != hints)

        try:
            examples = [{"match":r["match"], "value":r["value"]} for r in hints]
            pred = self.ai.analyze(job["text"], cats, cfg, **({"examples": examples} if examples else {}))
            validate_result(pred,job["text"],cats,cfg["tags"])
            with self.db.transaction(write=True) as c:
                source = (job["entry_id"],job["revision"])
                if not c.execute("SELECT 1 FROM entries WHERE id=? AND revision=? AND deleted=0",source).fetchone():
                    c.execute("UPDATE jobs SET state='superseded' WHERE id=?", (job["id"],))
                    return True
                if changed(c):
                    c.execute("UPDATE jobs SET state='pending',available_at=0,attempts=0 WHERE id=?",(job["id"],))
                    return True
                pred, trace = apply_rules(c, job["entry_id"], job["revision"], pred)
                meta = provenance(cfg,"daily",key)
                if trace:
                    meta["rules"] = trace
                    if hints:
                        trace["prompt_examples"] = [{"id":r["id"],"version":r["version"]} for r in hints]
                c.execute("UPDATE analyses SET active=0 WHERE entry_id=? AND revision=?",source)
                c.execute("""INSERT INTO analyses(entry_id,revision,result_json,active,config_id,created_at,provenance)
                    VALUES(?,?,?,1,?,?,?)""", (*source,dump(pred),key,stamp(),dump(meta)))
                c.execute("UPDATE jobs SET state='done',error=NULL WHERE id=?", (job["id"],))
        except Exception as exc:
            code = exc.code if isinstance(exc,AIError) else "worker_failure"
            wait = code in ("missing_files","resource_deferred","disabled")
            state = "pending" if wait or job["attempts"]<2 else "failed"
            delay = 120 if wait else (5 if not job["attempts"] else 30)
            with self.db.transaction(write=True) as c:
                source=(job["entry_id"],job["revision"])
                if not c.execute("SELECT 1 FROM entries WHERE id=? AND revision=? AND deleted=0",source).fetchone():
                    c.execute("UPDATE jobs SET state='superseded' WHERE id=?",(job["id"],))
                elif changed(c):
                    c.execute("""UPDATE jobs SET state='pending',attempts=0,error=NULL,started_at=NULL,
                                  available_at=0 WHERE id=?""",(job["id"],))
                else:
                    c.execute("UPDATE jobs SET state=?,error=?,available_at=? WHERE id=?",
                              (state,code,time.time()+delay,job["id"]))
        return True
