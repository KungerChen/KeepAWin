"""User-confirmed project links and versioned preferences in the encrypted archive."""
from collections import Counter, defaultdict
from datetime import date
from hashlib import sha256
import json
from uuid import uuid4

from .archive import _entry, _now, read_locks

SCHEMA = (
    """CREATE TABLE IF NOT EXISTS projects(
        id TEXT PRIMARY KEY, name TEXT NOT NULL, aliases TEXT NOT NULL,
        merged_into TEXT REFERENCES projects(id))""",
    """CREATE TABLE IF NOT EXISTS project_links(
        project_id TEXT NOT NULL REFERENCES projects(id), entry_id TEXT NOT NULL,
        confirmed_revision INTEGER NOT NULL, stage TEXT NOT NULL,
        PRIMARY KEY(project_id,entry_id),
        FOREIGN KEY(entry_id,confirmed_revision) REFERENCES entry_versions(entry_id,revision))""",
    "CREATE INDEX IF NOT EXISTS link_entry ON project_links(entry_id)",
    """CREATE TABLE IF NOT EXISTS personal_rules(
        id TEXT PRIMARY KEY, version INTEGER NOT NULL, enabled INTEGER NOT NULL,
        project_id TEXT REFERENCES projects(id), kind TEXT NOT NULL,
        match TEXT NOT NULL, value TEXT NOT NULL, reason TEXT NOT NULL)""",
    """CREATE TABLE IF NOT EXISTS project_history(
        id INTEGER PRIMARY KEY, action TEXT NOT NULL, before_json TEXT NOT NULL,
        after_json TEXT NOT NULL, at TEXT NOT NULL)""",
)


def _text(value, limit=80, optional=False):
    if not isinstance(value, str) or len(value.strip()) > limit or (not optional and not value.strip()):
        raise ValueError("请检查名称、条件或内容长度")
    return value.strip()


def _exists(c, name):
    return c.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name=?", (name,)).fetchone()


def _log(c, action, before, after):
    c.execute("INSERT INTO project_history(action,before_json,after_json,at) VALUES(?,?,?,?)",
              (action, json.dumps(before, ensure_ascii=False), json.dumps(after, ensure_ascii=False), _now()))


def _project(c, key):
    row = c.execute("SELECT * FROM projects WHERE id=? AND merged_into IS NULL", (key,)).fetchone()
    if not row:
        raise ValueError("项目不存在或已合并")
    return dict(id=row["id"], name=row["name"], aliases=json.loads(row["aliases"]))


def _projects(c):
    return [dict(id=r[0], name=r[1], aliases=json.loads(r[2])) for r in
            c.execute("SELECT id,name,aliases FROM projects WHERE merged_into IS NULL ORDER BY name")]


def projects_for_entries(conn):
    if not _exists(conn, "project_links"):
        return {}
    result = defaultdict(list)
    for key, pid, name, stage, revision, current in conn.execute("""
            SELECT e.id,p.id,p.name,l.stage,l.confirmed_revision,e.revision
            FROM project_links l JOIN entries e ON e.id=l.entry_id JOIN projects p ON p.id=l.project_id
            WHERE e.deleted=0 AND p.merged_into IS NULL ORDER BY p.name"""):
        result[key].append(dict(id=pid, name=name, stage=stage if revision == current else "",
                                confirmed_revision=revision, stale=revision != current))
    return dict(result)


def _rules(c):
    return [dict(dict(r), enabled=bool(r["enabled"])) for r in c.execute("SELECT * FROM personal_rules")]


def _write_rule(c, old, rule):
    c.execute("""INSERT INTO personal_rules(id,version,enabled,project_id,kind,match,value,reason)
                 VALUES(:id,:version,:enabled,:project_id,:kind,:match,:value,:reason)
                 ON CONFLICT(id) DO UPDATE SET version=:version,enabled=:enabled,project_id=:project_id,
                 kind=:kind,match=:match,value=:value,reason=:reason""", rule)
    _log(c, "rule", old, rule)


def _state(c):
    links = projects_for_entries(c)
    counts = Counter(p["id"] for group in links.values() for p in group)
    history = [dict(id=i, action=a, before=json.loads(b), after=json.loads(d), at=t)
               for i, a, b, d, t in c.execute("SELECT * FROM project_history ORDER BY id DESC")]
    return dict(projects=[dict(p, count=counts[p["id"]]) for p in _projects(c)],
                rules=_rules(c), history=history, unique_count=len(links))


def _link(c, pid, eid):
    row = c.execute("SELECT * FROM project_links WHERE project_id=? AND entry_id=?", (pid, eid)).fetchone()
    return dict(row) if row else None


def _matches(rule, text, tags, projects):
    if rule["project_id"] and rule["project_id"] not in projects:
        return False
    key = rule["match"].casefold()
    if rule["kind"] in ("alias", "ban"):
        return any(t.casefold() == key for t in tags)
    return key in text.casefold()


def daily_examples(c, entry_id, revision, text):
    """At most two confirmed hints, scoped to this revision. Never supply reasons or other entries."""
    if not _exists(c, "personal_rules"):
        return []
    rows = c.execute("""SELECT r.id,r.version,r.match,r.value FROM personal_rules r
                       WHERE r.enabled=1 AND r.kind='example'
                         AND (r.project_id IS NULL OR EXISTS(
                             SELECT 1 FROM project_links l WHERE l.project_id=r.project_id
                             AND l.entry_id=? AND l.confirmed_revision=?))
                       ORDER BY r.project_id IS NULL, length(r.match) DESC, r.rowid DESC""",
                     (entry_id,revision))
    folded = text.casefold()
    selected = []
    for row in rows:
        if row["match"].casefold() in folded:
            selected.append(dict(row))
            if len(selected) == 2:
                break
    return selected


def _previous(c, entry_id, revision):
    if _exists(c, "analyses"):
        row = c.execute("""SELECT result_json FROM analyses
            WHERE entry_id=? AND revision=? AND active=1""", (entry_id, revision)).fetchone()
        if row:
            return json.loads(row[0])
    return {}


def apply_rules(c, entry_id, revision, pred):
    """Called after model validation and before superseding any previous analysis."""
    if not _exists(c, "personal_rules"):
        return pred, {}
    entry = _entry(c, entry_id, revision)
    projects = {r[0] for r in c.execute(
        "SELECT project_id FROM project_links WHERE entry_id=? AND confirmed_revision=?", (entry_id, revision))}
    locks = read_locks(c, entry_id)
    result = dict(pred)
    trace = dict(model={f: pred.get(f) for f in ("category", "subcategory", "tags")},
                 applied=[], conflicts=[], examples=[], skipped=[])
    groups = defaultdict(list)
    for rule in _rules(c):
        if not rule["enabled"]:
            continue
        if not _matches(rule, entry["text"], pred["tags"], projects):
            reason = "scope" if rule["project_id"] and rule["project_id"] not in projects else "condition"
            trace["skipped"].append(dict(id=rule["id"], version=rule["version"], reason=reason))
        elif rule["kind"] == "example":
            trace["examples"].append(rule)
        else:
            # None is the single parent-category field. Each source tag has its own group.
            key = None if rule["kind"] == "category" else rule["match"].casefold()
            groups[key].append(rule)

    changes = {}
    tags_conflict = False
    for key, matches in groups.items():
        category = key is None
        if (category and ("category" in locks or locks.get("subcategory"))) or (not category and "tags" in locks):
            trace["skipped"].extend(dict(rule=r, reason="locked") for r in matches)
            continue
        scoped = [r for r in matches if r["project_id"]]
        chosen = scoped or matches
        if scoped:
            trace["skipped"].extend(dict(rule=r, reason="project_priority") for r in matches if not r["project_id"])
        if len({(r["kind"], r["value"]) for r in chosen}) > 1:
            trace["conflicts"].append(dict(field="category" if category else "tags", rules=chosen))
            old = _previous(c, entry_id, revision)
            if category:
                for f in ("category", "subcategory"):
                    result[f] = old.get(f, pred.get(f))
            else:
                tags_conflict = True
                result["tags"] = old.get("tags", pred["tags"])
            continue
        value = chosen[0]["value"]
        if category:
            if not c.execute("SELECT 1 FROM categories WHERE active=1 AND parent_id IS NULL AND name=?", (value,)).fetchone():
                trace["skipped"].extend(dict(rule=r, reason="inactive_category") for r in chosen)
                continue
            if value != result["category"]:
                result.update(category=value, subcategory="")
            trace["applied"].extend(chosen)
        else:
            changes[key] = chosen
    if not tags_conflict:
        tags = [changes[t.casefold()][0]["value"] if t.casefold() in changes else t for t in pred["tags"]]
        result["tags"] = list(dict.fromkeys(t for t in tags if t))
        for group in changes.values():
            trace["applied"].extend(group)
    else:
        trace["skipped"].extend(dict(rule=r, reason="tags_conflict") for group in changes.values() for r in group)
    return result, trace


class Projects:
    def __init__(self, db):
        self.db = db
        self._previews = {}

    def initialize(self):
        with self.db.transaction(write=True) as c:
            for statement in SCHEMA:
                c.execute(statement)

    def state(self):
        with self.db.transaction() as c:
            return _state(c)

    def save(self, name, aliases=None, project_id=None):
        name = _text(name)
        if aliases is None:
            aliases = []
        if not isinstance(aliases, list):
            raise ValueError("别名应为列表")
        aliases = [_text(a) for a in aliases]
        names = {x.casefold() for x in [name, *aliases]}
        with self.db.transaction(write=True) as c:
            old = _project(c, project_id) if project_id is not None else None
            if len(names) != len(aliases) + 1 or any(
                    x.casefold() in names for p in _projects(c) if p["id"] != project_id
                    for x in [p["name"], *p["aliases"]]):
                raise ValueError("项目名称或别名重复")
            key = project_id or uuid4().hex
            c.execute("""INSERT INTO projects(id,name,aliases) VALUES(?,?,?)
                ON CONFLICT(id) DO UPDATE SET name=excluded.name, aliases=excluded.aliases""",
                      (key, name, json.dumps(aliases, ensure_ascii=False)))
            _log(c, "save", old, _project(c, key))
            return _state(c)

    def link(self, project_id, entry_id, revision, stage=""):
        return self._change_link(project_id, entry_id, revision, _text(stage, 200, True))

    def remove(self, project_id, entry_id, revision):
        return self._change_link(project_id, entry_id, revision, None)

    def _change_link(self, pid, eid, revision, stage):
        if type(revision) is not int:
            raise ValueError("请核对记录版本")
        with self.db.transaction(write=True) as c:
            _project(c, pid)
            _entry(c, eid, revision)
            old = _link(c, pid, eid)
            if stage is None:
                if not old:
                    raise ValueError("未关联该项目")
                c.execute("DELETE FROM project_links WHERE project_id=? AND entry_id=?", (pid, eid))
            else:
                c.execute("""INSERT INTO project_links VALUES(?,?,?,?)
                    ON CONFLICT(project_id,entry_id) DO UPDATE SET
                    confirmed_revision=excluded.confirmed_revision,stage=excluded.stage""", (pid, eid, revision, stage))
            _log(c, "remove" if stage is None else "link", old, _link(c, pid, eid))
            return _state(c)

    def timeline(self, project_id):
        with self.db.transaction() as c:
            project = _project(c, project_id)
            entries = [dict(dict(r), stale=r["revision"] != r["confirmed_revision"]) for r in c.execute("""
                SELECT e.id,e.day,e.revision,e.text,l.stage,l.confirmed_revision FROM entries e
                JOIN project_links l ON e.id=l.entry_id WHERE e.deleted=0 AND l.project_id=?
                ORDER BY e.day,e.created_at,e.id""", (project_id,))]
            return dict(project=project, entries=entries)


    def merge(self, project_id, target_id, confirmed=False):
        if confirmed is not True or project_id == target_id:
            raise ValueError("请确认合并到其他项目")
        with self.db.transaction(write=True) as c:
            src, dst = _project(c, project_id), _project(c, target_id)
            rows = c.execute("SELECT * FROM project_links WHERE project_id=?", (project_id,)).fetchall()
            for row in rows:
                eid = row["entry_id"]
                existing = _link(c, target_id, eid)
                if existing:
                    if (existing["confirmed_revision"] != row["confirmed_revision"] or
                            existing["stage"] and row["stage"] and existing["stage"] != row["stage"]):
                        raise ValueError("项目阶段冲突，请先核对相同记录的阶段")
                    if not existing["stage"]:
                        c.execute("UPDATE project_links SET stage=? WHERE project_id=? AND entry_id=?",
                                  (row["stage"], target_id, eid))
                    c.execute("DELETE FROM project_links WHERE project_id=? AND entry_id=?", (project_id, eid))
                else:
                    c.execute("UPDATE project_links SET project_id=? WHERE project_id=? AND entry_id=?",
                              (target_id, project_id, eid))
                _log(c, "move", dict(source=dict(row), target=existing), _link(c, target_id, eid))
            # Do not broaden the scope of a source project's rules automatically.
            for rule in _rules(c):
                if rule["project_id"] == project_id and rule["enabled"]:
                    _write_rule(c, rule, dict(rule, enabled=False, version=rule["version"] + 1))
            c.execute("UPDATE projects SET merged_into=? WHERE id=?", (target_id, project_id))
            aliases = dst["aliases"] + [src["name"], *src["aliases"]]
            c.execute("UPDATE projects SET aliases=? WHERE id=?", (json.dumps(aliases), target_id))
            _log(c, "merge", dict(source=src, target=dst), _project(c, target_id))
            return _state(c)

    def suggestions(self, entry_id):
        with self.db.transaction() as c:
            entry = _entry(c, entry_id)
            text = entry["text"].casefold()
            attached = {r[0] for r in c.execute("SELECT project_id FROM project_links WHERE entry_id=?", (entry_id,))}
            result = []
            for p in _projects(c):
                if p["id"] in attached:
                    continue
                term = next((v for v in [p["name"], *p["aliases"]] if v.casefold() in text), None)
                if term:
                    reason = "原文包含 " + term
                else:
                    recent = c.execute("""SELECT l.stage,e.day FROM project_links l JOIN entries e ON e.id=l.entry_id
                        WHERE l.project_id=? AND e.deleted=0 AND e.revision=l.confirmed_revision AND e.day<=?
                        AND length(l.stage)>=3 ORDER BY e.day DESC LIMIT 10""", (p["id"], entry["day"]))
                    hit = next((stage for stage, day in recent if stage.casefold() in text and
                                (date.fromisoformat(entry["day"]) - date.fromisoformat(day)).days <= 90), None)
                    if not hit:
                        continue
                    reason = "原文提及近期确认阶段 " + hit
                result.append(dict(id=p["id"], name=p["name"], reason=reason))
            return result

    @staticmethod
    def _inspect(c, rule):
        if rule["project_id"] is not None:
            _project(c, rule["project_id"])
        if rule["kind"] == "category" and not c.execute(
                "SELECT 1 FROM categories WHERE name=? AND active=1 AND parent_id IS NULL",
                (rule["value"],)).fetchone():
            raise ValueError("请选择启用中的主类")
        rules = _rules(c)
        old = next((r for r in rules if r["id"] == rule["id"]), None)
        if rule["version"] != (old["version"] + 1 if old else 1):
            raise ValueError("规则版本已变更，请重新预览")
        links = projects_for_entries(c)
        tags = {}
        if _exists(c, "analyses") and rule["kind"] in ("alias", "ban"):
            for eid, raw, provenance in c.execute("""SELECT a.entry_id,a.result_json,a.provenance
                FROM analyses a JOIN entries e ON e.id=a.entry_id AND e.revision=a.revision
                WHERE a.active=1 AND e.deleted=0"""):
                model = json.loads(provenance).get("rules", {}).get("model", {})
                tags[eid] = model.get("tags", json.loads(raw).get("tags", []))
        matches, conflicts = [], {}
        others = [r for r in rules if r["enabled"] and r["id"] != rule["id"] and
                  bool(rule["project_id"]) == bool(r["project_id"]) and r["value"] != rule["value"] and
                  (r["kind"] == rule["kind"] == "category" or
                   r["kind"] in ("alias", "ban") and rule["kind"] in ("alias", "ban") and
                   r["match"].casefold() == rule["match"].casefold())]
        for other in others:
            if other["project_id"] == rule["project_id"] and other["match"].casefold() == rule["match"].casefold():
                conflicts[other["id"]] = other
        for row in c.execute("SELECT id,revision,day,text FROM entries WHERE deleted=0 ORDER BY day DESC,id"):
            eid = row["id"]
            pids = {p["id"] for p in links.get(eid, []) if not p["stale"]}
            args = (row["text"], tags.get(eid, []), pids)
            if _matches(rule, *args):
                locks = read_locks(c, eid)
                locked = ("tags" in locks if rule["kind"] in ("alias", "ban") else
                          rule["kind"] == "category" and ("category" in locks or bool(locks.get("subcategory"))))
                matches.append(dict(dict(row), locked=locked))
                for other in others:
                    if _matches(other, *args):
                        conflicts[other["id"]] = other
        data = dict(rule=rule, count=len(matches), matches=matches[:20], conflicts=list(conflicts.values()))
        digest = sha256(json.dumps([matches, data, rules], sort_keys=True).encode()).digest()
        return data, digest, old

    def preview(self, kind, match, value="", project_id=None, reason="", rule_id=None):
        if kind not in ("category", "alias", "ban", "example"):
            raise ValueError("规则类型无效")
        match = _text(match, 40 if kind in ("alias", "ban") else 200, kind == "category" and bool(project_id))
        value = "" if kind == "ban" else _text(value, 40 if kind == "alias" else 500)
        with self.db.transaction(write=True) as c:
            version = 1
            if rule_id is not None:
                row = c.execute("SELECT version FROM personal_rules WHERE id=?", (rule_id,)).fetchone()
                if not row:
                    raise ValueError("规则不存在")
                version = row[0] + 1
            rule = dict(id=rule_id or uuid4().hex, version=version, enabled=True, project_id=project_id,
                        kind=kind, match=match, value=value, reason=_text(reason, 500, True))
            data, digest, _ = self._inspect(c, rule)
            if len(self._previews) >= 32:
                self._previews.pop(next(iter(self._previews)))
            token = uuid4().hex
            self._previews[token] = (dict(rule), digest)
            return dict(data, token=token)

    def confirm(self, token, confirmed=False):
        if confirmed is not True:
            raise ValueError("需要明确确认规则")
        with self.db.transaction(write=True) as c:
            pending = self._previews.pop(_text(token), None)
            if not pending:
                raise ValueError("请重新预览规则")
            rule, digest = pending
            _, current, old = self._inspect(c, rule)
            if digest != current:
                raise ValueError("预览已变化，请重新预览")
            _write_rule(c, old, rule)
            return _state(c)

    def toggle(self, rule_id, version, enabled, confirmed=False):
        if confirmed is not True or type(enabled) is not bool or type(version) is not int:
            raise ValueError("请确认规则及版本")
        with self.db.transaction(write=True) as c:
            old = next((r for r in _rules(c) if r["id"] == rule_id), None)
            if not old or old["version"] != version:
                raise ValueError("规则版本已变更")
            updated = dict(old, enabled=enabled, version=version + 1)
            if enabled:
                self._inspect(c, updated)
            _write_rule(c, old, updated)
            return _state(c)
