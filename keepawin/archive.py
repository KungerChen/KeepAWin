"""Single-user archive, revision history, manual decisions and plaintext export."""
import csv
from datetime import date, datetime, timezone
from hashlib import sha256
import io
import json
from uuid import uuid4

from .db import Database


DEFAULT_CATEGORIES = {
    "工作事业": ["项目推进", "职业发展"], "学习成长": ["考试学习", "阅读"],
    "健康运动": ["运动", "健康管理"], "人际关系": ["家庭", "朋友"],
    "财务管理": ["储蓄", "消费"], "兴趣创造": ["创作", "个人项目"],
    "生活改善": ["家务", "居住"], "自我成长": ["习惯", "反思"],
}
LOCK_FIELDS = {"title", "category", "subcategory", "tags", "status", "kind",
               "value", "evidence", "uncertainty"}


def _now():
    return datetime.now(timezone.utc).isoformat()


def _date(day):
    if day is None:
        return date.today().isoformat()
    if not isinstance(day, str) or date.fromisoformat(day).isoformat() != day:
        raise ValueError("归属日期格式错误")
    return day


def _text(text):
    if not isinstance(text, str) or not text.strip() or "\0" in text:
        raise ValueError("请填写有效原文")
    return text


def _entry(c, entry_id, revision=None):
    row = c.execute("SELECT * FROM entries WHERE id=? AND deleted=0", (entry_id,)).fetchone()
    if not row:
        raise ValueError("记录不存在或已删除")
    if revision is not None and row["revision"] != revision:
        raise ValueError("原文已更改，请重新读取")
    return dict(row)


def read_locks(conn, entry_id):
    return {r["field"]: json.loads(r["value_json"]) for r in
            conn.execute("SELECT field,value_json FROM field_locks WHERE entry_id=?", (entry_id,))}


def _category(c, category_id, active=False):
    row = c.execute("SELECT * FROM categories WHERE id=?", (category_id,)).fetchone()
    if not row or (active and not row["active"]):
        raise ValueError("类别不存在或已停用")
    return dict(row)


class Taxonomy:
    """Resolve old labels within their original parent, then follow merge IDs."""

    def __init__(self, conn):
        self.rows = {r["id"]: dict(r) for r in conn.execute("SELECT * FROM categories")}
        self.names = {(r["parent_id"], r["name"]): r["id"] for r in self.rows.values()}
        for r in conn.execute("SELECT parent_id,name,category_id FROM category_history ORDER BY id"):
            self.names.setdefault((r["parent_id"], r["name"]), r["category_id"])

    def resolve(self, key):
        seen = set()
        while key:
            if key in seen:
                raise ValueError("invalid category cycle")
            seen.add(key)
            row = self.rows[key]
            if not row["merged_into"]:
                return row
            key = row["merged_into"]
        return None

    def pair(self, name, sub):
        original = self.names.get((None, name))
        root = self.resolve(original)
        child = None
        if root and sub:
            key = self.names.get((original, sub)) or self.names.get((root["id"], sub))
            child = self.resolve(key)
        return root, child


def category_aliases(conn):
    tree = Taxonomy(conn)
    aliases = {}
    for (parent, name), key in tree.names.items():
        if parent is None:
            root = tree.resolve(key)
            aliases[name] = root["name"] if root["active"] else "待分类"
    return aliases


def _bound_child(conn, tree, entry_id):
    row = conn.execute("""SELECT subcategory_id FROM field_locks
        WHERE entry_id=? AND field='subcategory'""", (entry_id,)).fetchone()
    return tree.resolve(row[0]) if row else None


def effective_categories(conn, category, subcategory, *, locks=None, entry_id=None, tree=None):
    """Project active labels for views. Keep both raw analysis and manual locks intact."""
    tree = tree or Taxonomy(conn)
    locks = locks or {}
    root, child = tree.pair(category, subcategory)
    if "category" in locks:
        root, _ = tree.pair(locks["category"], None)
    if "subcategory" in locks:
        if not locks["subcategory"]:
            child = None
        elif entry_id is not None:
            child = _bound_child(conn, tree, entry_id)
            if child and child["active"] and "category" not in locks:
                root = tree.resolve(child["parent_id"])
        else:
            _, child = tree.pair(locks.get("category", category), locks["subcategory"])
    if not root or not root["active"]:
        return None, None
    if not child or not child["active"] or child["parent_id"] != root["id"]:
        return root["name"], None
    return root["name"], child["name"]


def _migrate_subcategories(conn):
    tree = Taxonomy(conn)
    analyses = conn.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='analyses'").fetchone()
    for row in conn.execute("SELECT * FROM field_locks WHERE field='subcategory'").fetchall():
        sub = json.loads(row["value_json"])
        if not sub:
            continue
        entry_id = row["entry_id"]
        names = set()
        locks = read_locks(conn, entry_id)
        if "category" in locks:
            names.add(locks["category"])
        elif analyses:
            for r in conn.execute("SELECT result_json FROM analyses WHERE entry_id=? AND revision=?",
                                  (entry_id, row["revision"])):
                names.add(json.loads(r[0]).get("category"))
        keys = {child["id"] for name in names if (child := tree.pair(name, sub)[1])}
        if len(keys) == 1:
            conn.execute("""UPDATE field_locks SET subcategory_id=?
                WHERE entry_id=? AND field='subcategory'""", (keys.pop(), entry_id))


def set_lock(conn, entry_id, field, value):
    row = _entry(conn, entry_id)
    if field not in LOCK_FIELDS:
        raise ValueError("字段不可锁定")
    if field == "tags":
        if not isinstance(value, list) or any(not isinstance(t, str) or not t.strip() for t in value):
            raise ValueError("标签格式错误")
    elif not isinstance(value, str):
        raise ValueError("字段格式错误")
    if field == "status" and value not in {"已完成", "部分完成", "计划", "待确认"}:
        raise ValueError("状态无效")
    if field == "evidence" and (not value or value not in row["text"]):
        raise ValueError("证据须来自原文")
    child_id = None
    if field in ("category", "subcategory"):
        locks = read_locks(conn, entry_id)
        locks[field] = value
        category = locks.get("category")
        if category is None and value and conn.execute(
                "SELECT 1 FROM sqlite_master WHERE type='table' AND name='analyses'").fetchone():
            active = conn.execute("""SELECT result_json FROM analyses WHERE entry_id=?
                AND revision=? AND active=1""", (entry_id, row["revision"])).fetchone()
            if active:
                category = json.loads(active[0]).get("category")
        tree = Taxonomy(conn)
        sub = locks.get("subcategory")
        root, child = tree.pair(category, sub)
        if field == "category" and sub:
            child = _bound_child(conn, tree, entry_id)
        if category not in (None, "", "待分类") and (not root or not root["active"]):
            raise ValueError("主类无效")
        if sub:
            if not root or not child or not child["active"] or child["parent_id"] != root["id"]:
                raise ValueError("主类或子类无效")
            if field == "subcategory":
                child_id = child["id"]
    conn.execute("""INSERT INTO field_locks(entry_id,field,value_json,revision,subcategory_id)
        VALUES(?,?,?,?,?) ON CONFLICT(entry_id,field) DO UPDATE SET value_json=excluded.value_json,
        revision=excluded.revision,subcategory_id=excluded.subcategory_id""",
        (entry_id, field, json.dumps(value, ensure_ascii=False), row["revision"], child_id))


def clear_lock(conn, entry_id, field):
    _entry(conn, entry_id)
    if field == "category" and read_locks(conn, entry_id).get("subcategory"):
        raise ValueError("请先解除子类锁定")
    conn.execute("DELETE FROM field_locks WHERE entry_id=? AND field=?", (entry_id, field))


def _decorate(c, row):
    result = dict(row)
    locks, stale = {}, []
    for r in c.execute("SELECT * FROM field_locks WHERE entry_id=?", (row["id"],)):
        locks[r["field"]] = json.loads(r["value_json"])
        unresolved = (r["field"] == "subcategory" and locks[r["field"]]
                      and "subcategory_id" in r.keys() and r["subcategory_id"] is None)
        if r["revision"] != row["revision"] or unresolved:
            stale.append(r["field"])
    result.update(locks=locks, stale_locks=stale)
    return result


def _version(c, entry_id):
    c.execute("""INSERT INTO entry_versions(entry_id,revision,day,text,best,deleted,created_at)
        SELECT id,revision,day,text,best,deleted,updated_at FROM entries WHERE id=?""", (entry_id,))
    c.execute("""INSERT INTO jobs(kind,entry_id,revision)
        SELECT 'analyze',id,revision FROM entries WHERE id=? AND deleted=0""", (entry_id,))


def _best(c, entry_id, day, best, now):
    c.execute("INSERT INTO best_history(day,entry_id,best,changed_at) VALUES(?,?,?,?)",
              (day, entry_id, int(best), now))
    c.execute("UPDATE entries SET best=?,updated_at=? WHERE id=?", (int(best), now, entry_id))


def _replace_best(c, day, now):
    current = c.execute("SELECT id FROM entries WHERE day=? AND best=1", (day,)).fetchone()
    if current:
        _best(c, current[0], day, False, now)


_NO_DRAFT_CHECK = object()


def _draft(c, key):
    if not isinstance(key, str) or not key or len(key) > 128:
        raise ValueError("invalid_request")
    row = c.execute("SELECT * FROM drafts WHERE key=?", (key,)).fetchone()
    if row is None:
        return None
    version = sha256(json.dumps([key, row["updated_at"], row["day"], row["text"]]).encode()).hexdigest()
    return dict(row, version=version)


def _check_draft(c, key, expected):
    # Read under the same write transaction as the update or entry creation.
    current = _draft(c, key)
    if expected is not _NO_DRAFT_CHECK and expected != (current and current["version"]):
        raise ValueError("draft_conflict")


class Archive:
    def __init__(self, db: Database):
        self.db = db

    def create(self, text, day=None, best=False, request_id=None, *,
               draft_key="new", draft_version=_NO_DRAFT_CHECK):
        text, day = _text(text), _date(day)
        if request_id is None:
            request_id = uuid4().hex
        if not isinstance(request_id, str) or not request_id.strip() or not isinstance(best, bool):
            raise ValueError("请求号或最佳标记无效")
        with self.db.transaction(write=True) as c:
            previous = c.execute("""SELECT v.* FROM entries e JOIN entry_versions v
                ON v.entry_id=e.id AND v.revision=1 WHERE e.request_id=?""", (request_id,)).fetchone()
            if previous:
                if (text, day, best) != (previous["text"], previous["day"], previous["best"]):
                    raise ValueError("重复请求内容不符")
                return _decorate(c, _entry(c, previous["entry_id"]))
            if draft_version is not _NO_DRAFT_CHECK:
                _check_draft(c, draft_key, draft_version)
                c.execute("DELETE FROM drafts WHERE key=?", (draft_key,))
            entry_id, now = uuid4().hex, _now()
            tz = datetime.now().astimezone().strftime("%Z %z")
            c.execute("""INSERT INTO entries(id,revision,day,text,best,deleted,created_at,
                updated_at,timezone,source,request_id) VALUES(?,1,?,?,0,0,?,?,?,'desktop',?)""",
                      (entry_id, day, text, now, now, tz, request_id))
            if best:
                _replace_best(c, day, now)
                _best(c, entry_id, day, True, now)
            _version(c, entry_id)
            return _decorate(c, _entry(c, entry_id))

    def edit(self, entry_id, revision, text, day, best=None):
        text, day = _text(text), _date(day)
        with self.db.transaction(write=True) as c:
            old = _entry(c, entry_id, revision)
            now = _now()
            if best is None:
                best = bool(old["best"]) and old["day"] == day
            if not isinstance(best, bool) or revision is None:
                raise ValueError("修订或最佳标记无效")
            if old["best"] and (day != old["day"] or not best):
                _best(c, entry_id, old["day"], False, now)
            changed = (old["text"], old["day"]) != (text, day)
            if changed:
                c.execute("""UPDATE entries SET revision=revision+1,text=?,day=?,updated_at=?
                    WHERE id=?""", (text, day, now, entry_id))
            if best and (day != old["day"] or not old["best"]):
                _replace_best(c, day, now)
                _best(c, entry_id, day, True, now)
            if changed:
                _version(c, entry_id)
            return _decorate(c, _entry(c, entry_id))

    def set_best(self, entry_id, best=True):
        if not isinstance(best, bool):
            raise ValueError("最佳标记无效")
        with self.db.transaction(write=True) as c:
            row = _entry(c, entry_id)
            if row["best"] != best:
                now = _now()
                if best:
                    _replace_best(c, row["day"], now)
                _best(c, entry_id, row["day"], best, now)
            return _decorate(c, _entry(c, entry_id))

    def delete(self, entry_id, revision):
        if revision is None:
            raise ValueError("缺少原文版本")
        with self.db.transaction(write=True) as c:
            old = _entry(c, entry_id, revision)
            now = _now()
            if old["best"]:
                _best(c, entry_id, old["day"], False, now)
            c.execute("UPDATE entries SET deleted=1,revision=revision+1,updated_at=? WHERE id=?",
                      (now, entry_id))
            _version(c, entry_id)
            return _decorate(c, c.execute("SELECT * FROM entries WHERE id=?", (entry_id,)).fetchone())

    def get(self, entry_id):
        with self.db.transaction() as c:
            return _decorate(c, _entry(c, entry_id))

    def history(self, entry_id):
        with self.db.transaction() as c:
            return [dict(r) for r in c.execute(
                "SELECT * FROM entry_versions WHERE entry_id=? ORDER BY revision", (entry_id,))]

    def search(self, start=None, end=None, q=None, category=None):
        conditions, args = ["e.deleted=0"], []
        for bound, operator in ((start, ">="), (end, "<")):
            if bound:
                conditions.append("e.day" + operator + "?")
                args.append(_date(bound))
        if q:
            conditions.append("instr(lower(e.text),lower(?))>0")
            args.append(q)
        with self.db.transaction() as c:
            select = "SELECT e.*"
            if category:
                tree = Taxonomy(c)
                if c.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='analyses'").fetchone():
                    select += """, (SELECT json_extract(result_json,'$.category') FROM analyses
                        WHERE entry_id=e.id AND revision=e.revision AND active=1) AS model_category"""
            query = select + " FROM entries e WHERE " + " AND ".join(conditions)
            rows = []
            for row in c.execute(query + " ORDER BY e.day DESC,e.created_at DESC", args):
                item = _decorate(c, row)
                if category:
                    name, _ = effective_categories(c, item.pop("model_category", None), None,
                                                    locks=item["locks"], entry_id=item["id"], tree=tree)
                    if (name or "待分类") != category:
                        continue
                rows.append(item)
            return rows

    def lock(self, entry_id, field, value):
        with self.db.transaction(write=True) as c:
            set_lock(c, entry_id, field, value)
            return _decorate(c, _entry(c, entry_id))

    def unlock(self, entry_id, field):
        with self.db.transaction(write=True) as c:
            clear_lock(c, entry_id, field)
            return _decorate(c, _entry(c, entry_id))


    def categories(self):
        with self.db.transaction() as c:
            return [dict(r) for r in c.execute("SELECT * FROM categories ORDER BY rowid")]

    @staticmethod
    def _name(c, name, parent_id, exclude=""):
        name = _text(name).strip()
        if name == "待分类" or c.execute("""SELECT id FROM categories WHERE name=?
            AND parent_id IS ? AND id<>? UNION ALL SELECT category_id FROM category_history
            WHERE name=? AND parent_id IS ? AND category_id<>?""",
            (name, parent_id, exclude, name, parent_id, exclude)).fetchone():
            raise ValueError("类别名重复或已保留")
        return name

    def add_category(self, name, parent_id=None):
        with self.db.transaction(write=True) as c:
            if parent_id is not None and _category(c, parent_id, active=True)["parent_id"] is not None:
                raise ValueError("只能在主类下添加子类")
            key = uuid4().hex
            c.execute("INSERT INTO categories(id,name,parent_id) VALUES(?,?,?)",
                      (key, self._name(c, name, parent_id), parent_id))
            return _category(c, key)

    @staticmethod
    def _remember(c, key):
        c.execute("""INSERT INTO category_history(category_id,name,parent_id,active,merged_into,changed_at)
            SELECT id,name,parent_id,active,merged_into,? FROM categories WHERE id=?""", (_now(), key))

    def update_category(self, category_id, name=None, active=None, merge_into=None):
        with self.db.transaction(write=True) as c:
            old = _category(c, category_id)
            if old["merged_into"]:
                raise ValueError("已合并的类别仅供查阅")
            if active is not None and not isinstance(active, bool):
                raise ValueError("启用状态无效")
            parent = old["parent_id"]
            if merge_into is not None:
                dest = _category(c, merge_into, active=True)
                if dest["parent_id"] != parent or category_id == merge_into or active:
                    raise ValueError("仅可合并到不同的同级类别")
                active = False
            if active and parent:
                _category(c, parent, active=True)
            label = old["name"] if name is None else self._name(c, name, parent, category_id)
            self._remember(c, category_id)
            if active is False and not parent:
                for child in c.execute("SELECT * FROM categories WHERE parent_id=? AND active=1",
                                       (category_id,)).fetchall():
                    self._remember(c, child["id"])
                    if merge_into:
                        same = c.execute("SELECT id,active FROM categories WHERE parent_id=? AND name=?",
                                         (merge_into, child["name"])).fetchone()
                        if not same:
                            self._name(c, child["name"], merge_into, child["id"])
                            c.execute("UPDATE categories SET parent_id=? WHERE id=?", (merge_into, child["id"]))
                            continue
                        if not same["active"]:
                            raise ValueError("目标主类有同名停用子类")
                        c.execute("UPDATE categories SET active=0,merged_into=? WHERE id=?",
                                  (same["id"], child["id"]))
                    else:
                        c.execute("UPDATE categories SET active=0 WHERE id=?", (child["id"],))
            c.execute("UPDATE categories SET name=?,active=COALESCE(?,active),merged_into=? WHERE id=?",
                      (label, active, merge_into, category_id))
            return _category(c, category_id)

    def save_draft(self, text, day, key="new", *, expected=_NO_DRAFT_CHECK):
        if not isinstance(text, str):
            raise ValueError("草稿内容无效")
        with self.db.transaction(write=True) as c:
            _check_draft(c, key, expected)
            c.execute("""INSERT INTO drafts(key,day,text,updated_at) VALUES(?,?,?,?)
                ON CONFLICT(key) DO UPDATE SET day=excluded.day,text=excluded.text,
                updated_at=excluded.updated_at""", (key, _date(day), text, _now()))
            return _draft(c, key)

    def draft(self, key="new"):
        with self.db.transaction() as c:
            return _draft(c, key)

    def clear_draft(self, key="new", *, expected=_NO_DRAFT_CHECK):
        with self.db.transaction(write=True) as c:
            _check_draft(c, key, expected)
            c.execute("DELETE FROM drafts WHERE key=?", (key,))

    def export(self, fmt, confirmed=False):
        """Explicit plaintext export of active entries and their complete original revisions."""
        if confirmed is not True or fmt not in ("json", "csv", "md", "markdown"):
            raise ValueError("请明确选择并确认明文导出格式")
        with self.db.transaction() as c:
            rows = []
            for item in c.execute("SELECT * FROM entries WHERE deleted=0 ORDER BY day,created_at"):
                entry = _decorate(c, item)
                entry["versions"] = [dict(v) for v in c.execute(
                    "SELECT * FROM entry_versions WHERE entry_id=? ORDER BY revision", (item["id"],))]
                rows.append(entry)
        if fmt == "json":
            return json.dumps(rows, ensure_ascii=False, indent=2).encode()
        if fmt == "csv":
            out = io.StringIO(newline="")
            writer = csv.writer(out)
            fields = ("id", "revision", "day", "text", "best", "deleted", "created_at", "updated_at",
                      "timezone", "source", "request_id", "locks", "stale_locks", "versions")
            writer.writerow(fields)
            for row in rows:
                cells = []
                for field in fields:
                    cell = row[field]
                    if isinstance(cell, (dict, list)):
                        cell = json.dumps(cell, ensure_ascii=False)
                    if isinstance(cell, str) and cell.lstrip().startswith(("=", "+", "-", "@")):
                        cell = "'" + cell
                    cells.append(cell)
                writer.writerow(cells)
            return out.getvalue().encode("utf-8-sig")
        out = ["# KeepAWin\n"]
        for row in rows:
            out.append(f"## {row['day']} · v{row['revision']}" + (" · 今日最佳" if row["best"] else ""))
            out.append("\n".join("    " + line for line in row["text"].split("\n")))
            meta = {k: v for k, v in row.items() if k != "text"}
            out.append("    " + json.dumps(meta, ensure_ascii=False))
        return "\n\n".join(out).encode()
