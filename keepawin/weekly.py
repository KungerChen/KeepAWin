import base64
from bisect import bisect_left, bisect_right
from collections import Counter
from datetime import UTC, date, datetime, timedelta
from hashlib import sha256
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from uuid import uuid4

from .archive import Taxonomy, clear_lock, effective_categories, set_lock
from .db import Database, _publish
from .projects import projects_for_entries


STATUSES = ("已完成", "部分完成", "计划", "待确认")
FIELDS = ("title", "category", "subcategory", "tags", "status", "kind", "value")
ONE_DAY = timedelta(days=1)
WEEK = timedelta(days=6)

_SCHEMA = (
    """CREATE TABLE IF NOT EXISTS weekly_jobs (
        id INTEGER PRIMARY KEY, trigger TEXT NOT NULL, start TEXT NOT NULL, end TEXT NOT NULL,
        scope TEXT NOT NULL DEFAULT '', created_at TEXT NOT NULL,
        UNIQUE(trigger,start,end,scope)
    )""",
    """CREATE TABLE IF NOT EXISTS weekly_reviews (
        id INTEGER PRIMARY KEY, entry_id TEXT NOT NULL, revision INTEGER NOT NULL,
        day TEXT NOT NULL, state TEXT NOT NULL DEFAULT 'queued', attempts INTEGER NOT NULL DEFAULT 0,
        next_at TEXT NOT NULL, lease TEXT, lease_until TEXT, error_code TEXT,
        base_analysis_id INTEGER, result_json TEXT, completed_at TEXT,
        UNIQUE(entry_id,revision,base_analysis_id)
    )""",
    """CREATE TABLE IF NOT EXISTS weekly_job_items (
        job_id INTEGER NOT NULL REFERENCES weekly_jobs(id),
        review_id INTEGER NOT NULL REFERENCES weekly_reviews(id),
        PRIMARY KEY(job_id,review_id)
    )""",
    """CREATE INDEX IF NOT EXISTS weekly_review_queue ON weekly_reviews(state,next_at,day)""",
    """CREATE UNIQUE INDEX IF NOT EXISTS weekly_review_waiting_for_analysis
       ON weekly_reviews(entry_id,revision) WHERE base_analysis_id IS NULL""",
    """CREATE TABLE IF NOT EXISTS weekly_differences (
        id INTEGER PRIMARY KEY, review_id INTEGER NOT NULL REFERENCES weekly_reviews(id),
        field TEXT NOT NULL, old_json TEXT NOT NULL, new_json TEXT NOT NULL,
        evidence TEXT NOT NULL, uncertainty TEXT NOT NULL, state TEXT NOT NULL DEFAULT 'pending',
        arbitration_json TEXT, UNIQUE(review_id,field)
    )""",
    """CREATE TABLE IF NOT EXISTS weekly_decisions (
        id INTEGER PRIMARY KEY, difference_id INTEGER NOT NULL REFERENCES weekly_differences(id),
        action TEXT NOT NULL, actor TEXT NOT NULL, previous_state TEXT NOT NULL,
        old_json TEXT NOT NULL, new_json TEXT NOT NULL, lock_before_json TEXT, lock_after_json TEXT,
        reverses INTEGER REFERENCES weekly_decisions(id), created_at TEXT NOT NULL
    )""",
    """CREATE INDEX IF NOT EXISTS weekly_decision_by_difference
       ON weekly_decisions(difference_id,id)""",
    """CREATE TABLE IF NOT EXISTS weekly_scheduler (
        key TEXT PRIMARY KEY, value TEXT NOT NULL
    )""",
    """CREATE TABLE IF NOT EXISTS weekly_due_reports (
        start TEXT NOT NULL, end TEXT NOT NULL, PRIMARY KEY(start,end)
    )""",
    """CREATE TABLE IF NOT EXISTS weekly_reports (
        id INTEGER PRIMARY KEY, period TEXT NOT NULL, start TEXT NOT NULL, end TEXT NOT NULL,
        as_of TEXT NOT NULL, version INTEGER NOT NULL, signature TEXT NOT NULL, state TEXT NOT NULL,
        snapshot_json TEXT NOT NULL, changes_json TEXT NOT NULL, created_at TEXT NOT NULL,
        published_at TEXT, UNIQUE(period,start,end,version)
    )""",
)


def _dump(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def _now(value=None):
    value = datetime.now(UTC) if value is None else value
    if value.tzinfo is None or value.utcoffset() is None:
        raise ValueError("timezone_required")
    return value.astimezone(UTC)


def _stamp(value):
    return value.isoformat(timespec="microseconds")


def _date(value):
    if isinstance(value, datetime):
        raise ValueError("calendar_date_required")
    if isinstance(value, date):
        return value
    try:
        parsed = date.fromisoformat(value)
    except (ValueError, TypeError) as exc:
        raise ValueError("invalid_date") from exc
    if parsed.isoformat() != value:
        raise ValueError("invalid_date")
    return parsed


def _week_start(day):
    return day - timedelta(days=day.weekday())


def _window(start, end):
    start, end = _date(start), _date(end)
    if not timedelta(0) <= end - start <= WEEK:
        raise ValueError("review_window_maximum_seven_days")
    return start, end


def _locks(conn, entry_id):
    return {
        row["field"]: (row["value_json"], row["revision"])
        for row in conn.execute(
            "SELECT field,value_json,revision FROM field_locks WHERE entry_id=?", (entry_id,)
        )
    }


def _result(raw, source, *, categories=None):
    if not isinstance(raw, dict):
        raise ValueError("invalid_review")
    if any(field not in raw for field in (*FIELDS, "evidence", "uncertainty")):
        raise ValueError("incomplete_review")
    strings = (*[field for field in FIELDS if field != "tags"], "evidence", "uncertainty")
    if any(not isinstance(raw[field], str) for field in strings):
        raise ValueError("invalid_review_field")
    if not isinstance(raw["tags"], list) or any(
        not isinstance(tag, str) or not tag.strip() for tag in raw["tags"]
    ):
        raise ValueError("invalid_tags")
    if raw["status"] not in STATUSES:
        raise ValueError("invalid_status")
    if not raw["evidence"].strip() or raw["evidence"] not in source:
        raise ValueError("invalid_evidence")
    if categories is not None:
        _validate_category(categories, raw["category"], raw["subcategory"])
    return {field: raw[field] for field in (*FIELDS, "evidence", "uncertainty")}


def _add_origin(conn, raw, result):
    # Only the service can attach this after schema validation. Do not trust a late
    # answer started under a different routing decision.
    origin = raw.get("_origin")
    if origin is not None:
        current = conn.execute("SELECT MAX(version) FROM task_routes").fetchone()[0]
        if origin["route_version"] != current:
            raise ValueError("stale_route")
        result["_origin"] = origin


def _categories(conn):
    rows = conn.execute("SELECT id,name,parent_id FROM categories WHERE active=1").fetchall()
    roots = {row["id"]: row["name"] for row in rows if row["parent_id"] is None}
    categories = {name: set() for name in roots.values()}
    for row in rows:
        if row["parent_id"] in roots:
            categories[roots[row["parent_id"]]].add(row["name"])
    return categories


def _validate_category(categories, category, subcategory):
    if category in {"", "待分类"} and not subcategory:
        return
    if (category and category not in categories) or (
        subcategory and subcategory not in categories.get(category, ())
    ):
        raise ValueError("category_hierarchy_mismatch")


class Weekly:
    def __init__(self, db, *, on_published=None):
        self.db = db
        self.on_published = on_published

    def initialize(self):
        with self.db.transaction(write=True) as conn:
            legacy = any(
                tuple(column["name"] for column in conn.execute(
                    "SELECT name FROM pragma_index_info(?) ORDER BY seqno", (index["name"],),
                )) == ("entry_id", "revision")
                for index in conn.execute("PRAGMA index_list(weekly_reviews)")
                if index["unique"] and not index["partial"]
            )
            tables = ("weekly_reviews", "weekly_job_items", "weekly_differences", "weekly_decisions")
            if legacy:
                self._checkpoint_reviews()
                for table in reversed(tables):
                    conn.execute(f"ALTER TABLE {table} RENAME TO {table}_v1")
            from .periods import _SCHEMA as fact_schema
            for sql in (*_SCHEMA,*fact_schema):
                conn.execute(sql)
            if legacy:
                for table in tables:
                    conn.execute(f"INSERT INTO {table} SELECT * FROM {table}_v1")
                conn.execute(
                    """UPDATE weekly_reviews SET state='retry',lease=NULL,lease_until=NULL
                       WHERE state='running' AND base_analysis_id IS NULL"""
                )
                for table in reversed(tables):
                    conn.execute(f"DROP TABLE {table}_v1")
                for sql in _SCHEMA:
                    if " INDEX " in sql:
                        conn.execute(sql)

    def _checkpoint_reviews(self):
        # The caller holds BEGIN IMMEDIATE before any writes. Database uses DELETE journaling.
        directory = self.db.data_dir
        with TemporaryDirectory(dir=directory) as temporary:
            checkpoint = Path(temporary) / "checkpoint"
            checkpoint.mkdir()
            for source in (self.db.path, self.db.key_path):
                _publish(checkpoint / source.name, source.read_bytes())
            Database(checkpoint)._inspect()
            checkpoint.rename(directory / f"before-weekly-review-scope-{uuid4().hex}")

    def _enqueue(self, conn, start, end, trigger, now, *, entry_id=None, revision=None):
        scope = f"{entry_id}:{revision}" if entry_id else ""
        conn.execute(
            "INSERT OR IGNORE INTO weekly_jobs(trigger,start,end,scope,created_at) VALUES(?,?,?,?,?)",
            (trigger, start.isoformat(), end.isoformat(), scope, now),
        )
        job = conn.execute(
            "SELECT * FROM weekly_jobs WHERE trigger=? AND start=? AND end=? AND scope=?",
            (trigger, start.isoformat(), end.isoformat(), scope),
        ).fetchone()
        params = [start.isoformat(), end.isoformat()]
        query = """SELECT e.id,e.revision,e.day,
                        (SELECT MAX(a.id) FROM analyses a WHERE a.entry_id=e.id
                         AND a.revision=e.revision AND a.active=1) AS analysis_id
                   FROM entries e WHERE e.deleted=0 AND e.day BETWEEN ? AND ?"""
        if entry_id:
            query += " AND e.id=? AND e.revision=?"
            params.extend((entry_id, revision))
        for record in conn.execute(query, params).fetchall():
            target = (record["id"], record["revision"], record["analysis_id"])
            if record["analysis_id"] is not None:
                # Reuse the request queued before the first analysis became available.
                conn.execute(
                    """UPDATE weekly_reviews SET base_analysis_id=?
                       WHERE entry_id=? AND revision=? AND base_analysis_id IS NULL
                           AND state IN ('queued','retry') AND NOT EXISTS (
                               SELECT 1 FROM weekly_reviews r
                               WHERE r.entry_id=? AND r.revision=? AND r.base_analysis_id=?)""",
                    (record["analysis_id"], record["id"], record["revision"], *target),
                )
            conn.execute(
                """INSERT OR IGNORE INTO weekly_reviews(entry_id,revision,base_analysis_id,day,next_at)
                   VALUES(?,?,?,?,?)""", (*target, record["day"], now),
            )
            conn.execute(
                """INSERT OR IGNORE INTO weekly_job_items(job_id,review_id)
                   SELECT ?,id FROM weekly_reviews WHERE entry_id=? AND revision=? AND base_analysis_id IS ?""",
                (job["id"], *target),
            )
        return self._job(conn, job)

    @staticmethod
    def _job(conn, job):
        counts = dict(conn.execute(
            """SELECT r.state, COUNT(*) FROM weekly_job_items i JOIN weekly_reviews r
               ON r.id=i.review_id WHERE i.job_id=? GROUP BY r.state""", (job["id"],),
        ).fetchall())
        return {**dict(job), "counts": counts}

    def enqueue_review(self, start, end, *, trigger="manual", now=None):
        start, end = _window(start, end)
        if trigger != "manual":
            raise ValueError("invalid_manual_trigger")
        with self.db.transaction(write=True) as conn:
            return self._enqueue(conn, start, end, trigger, _stamp(_now(now)))

    def schedule_due(self, today, *, now=None):
        today = _date(today)
        stamp = _stamp(_now(now))
        jobs = []
        with self.db.transaction(write=True) as conn:
            oldest = conn.execute("SELECT MIN(day) FROM entries WHERE deleted=0").fetchone()[0]
            marker = conn.execute(
                "SELECT value FROM weekly_scheduler WHERE key='calendar_through'"
            ).fetchone()
            cursor = _date(marker["value"]) + ONE_DAY if marker else (
                _date(oldest) if oldest else today
            )
            while cursor < today:
                if cursor.weekday() == 6:
                    start = _week_start(cursor)
                    jobs.append(self._enqueue(conn, start, cursor, "week", stamp))
                    conn.execute(
                        "INSERT OR IGNORE INTO weekly_due_reports(start,end) VALUES(?,?)",
                        (start.isoformat(), cursor.isoformat()),
                    )
                if (cursor + ONE_DAY).month != cursor.month:
                    jobs.append(self._enqueue(conn, cursor - WEEK, cursor, "milestone", stamp))
                cursor += ONE_DAY
            through = (today - ONE_DAY).isoformat()
            conn.execute(
                """INSERT INTO weekly_scheduler(key,value) VALUES('calendar_through',?)
                   ON CONFLICT(key) DO UPDATE SET value=MAX(excluded.value,value)""", (through,),
            )
            changes = conn.execute(
                """SELECT e.id,e.day,e.revision FROM entries e
                   WHERE e.deleted=0 AND
                         (e.day < ? OR EXISTS(
                             SELECT 1 FROM weekly_reviews r WHERE r.entry_id=e.id AND r.revision<e.revision
                         )) AND NOT EXISTS(
                             SELECT 1 FROM weekly_reviews r WHERE r.entry_id=e.id AND r.revision=e.revision
                         ) ORDER BY e.day,e.id""", (max(_week_start(today), today.replace(day=1)).isoformat(),),
            ).fetchall()
            for record in changes:
                day = _date(record["day"])
                jobs.append(self._enqueue(
                    conn, day, day, "changed_version", stamp,
                    entry_id=record["id"], revision=record["revision"],
                ))
                start = _week_start(day)
                if start + WEEK < today:
                    conn.execute(
                        "INSERT OR IGNORE INTO weekly_due_reports(start,end) VALUES(?,?)",
                        (start.isoformat(), (start + WEEK).isoformat()),
                    )

            due = [dict(row) for row in conn.execute(
                """SELECT 'week' AS period,start,end FROM weekly_due_reports
                   WHERE end < ? ORDER BY end""", (today.isoformat(),),
            )]
            if due:
                facts = self._facts(conn, today - ONE_DAY)
                index = self._index(facts)
                covered=set()
                for row in conn.execute("""SELECT start,end,as_of,signature,snapshot_json FROM weekly_reports r
                        WHERE period='week' AND end=as_of AND (state='published' OR version=(
                            SELECT MAX(version) FROM weekly_reports w WHERE w.period='week'
                            AND w.start=r.start AND w.end=r.end))"""):
                    if self._current(index,row):
                        covered.add((row["start"],row["end"]))
                due = [d for d in due if (d["start"],d["end"]) not in covered]
        return {"review_jobs": jobs, "reports": due}

    def list_reviews(self):
        with self.db.transaction() as conn:
            return [
                self._job(conn, row)
                for row in conn.execute("SELECT * FROM weekly_jobs ORDER BY start,id").fetchall()
            ]

    def _claim(self, now):
        stamp = _stamp(now)
        with self.db.transaction(write=True) as conn:
            conn.execute(
                """UPDATE weekly_reviews AS r SET state='superseded',lease=NULL,lease_until=NULL
                   WHERE state IN ('queued','retry','running') AND (
                       NOT EXISTS (SELECT 1 FROM entries e WHERE e.id=r.entry_id
                                   AND e.deleted=0 AND e.revision=r.revision)
                       OR (r.base_analysis_id IS NOT NULL AND NOT EXISTS (
                           SELECT 1 FROM analyses a WHERE a.id=r.base_analysis_id AND a.active=1)))"""
            )
            row = conn.execute(
                """SELECT r.*,e.text,a.id AS analysis_id
                   FROM weekly_reviews r JOIN entries e ON e.id=r.entry_id AND e.revision=r.revision
                   JOIN analyses a ON a.id=(SELECT MAX(a2.id) FROM analyses a2 WHERE a2.active=1
                                          AND a2.entry_id=e.id AND a2.revision=e.revision)
                   WHERE ((r.state IN ('queued','retry') AND next_at <= ?)
                           OR (r.state='running' AND lease_until <= ?))
                       AND (r.base_analysis_id=a.id OR (r.base_analysis_id IS NULL AND NOT EXISTS (
                           SELECT 1 FROM weekly_reviews w WHERE w.entry_id=e.id
                               AND w.revision=e.revision AND w.base_analysis_id=a.id)))
                   ORDER BY r.day,r.id LIMIT 1""", (stamp, stamp),
            ).fetchone()
            if not row:
                return None
            lease = uuid4().hex
            conn.execute(
                """UPDATE weekly_reviews SET state='running',base_analysis_id=?,attempts=attempts+1,
                       lease=?,lease_until=? WHERE id=?""",
                (row["analysis_id"], lease, _stamp(now + timedelta(minutes=30)), row["id"]),
            )
            return {**dict(row), "lease": lease, "attempts": row["attempts"] + 1}

    def _retry(self, item, now, error_code):
        delay = min(360, 3 ** min(item["attempts"] - 1, 6))
        with self.db.transaction(write=True) as conn:
            conn.execute(
                """UPDATE weekly_reviews SET state='retry',next_at=?,error_code=?,
                       lease=NULL,lease_until=NULL WHERE id=? AND lease=?""",
                (_stamp(now + timedelta(minutes=delay)), error_code, item["id"], item["lease"]),
            )

    def _finish(self, item, raw, now):
        with self.db.transaction(write=True) as conn:
            record = conn.execute(
                """SELECT e.text,a.result_json FROM entries e JOIN weekly_reviews r ON e.id=r.entry_id
                   JOIN analyses a ON a.id=(SELECT MAX(a2.id) FROM analyses a2 WHERE a2.active=1
                                          AND a2.entry_id=e.id AND a2.revision=e.revision)
                   WHERE r.id=? AND r.lease=? AND r.state='running'
                       AND e.deleted=0 AND e.revision=r.revision AND r.base_analysis_id=a.id""",
                (item["id"], item["lease"]),
            ).fetchone()
            if record is None:
                conn.execute(
                    """UPDATE weekly_reviews SET state='superseded',lease=NULL,lease_until=NULL
                       WHERE id=? AND lease=?""", (item["id"], item["lease"]),
                )
                return "superseded"
            result = _result(raw, record["text"], categories=_categories(conn))
            _add_origin(conn, raw, result)
            initial = json.loads(record["result_json"])
            locks = _locks(conn, item["entry_id"])
            rule = conn.execute(
                "SELECT value FROM weekly_scheduler WHERE key='auto_deduplicate_tags'"
            ).fetchone()
            deduplicate = rule is None or rule["value"] == "1"
            for field in FIELDS:
                old = json.loads(locks[field][0]) if field in locks else initial.get(field)
                proposed = result[field]
                if field == "tags":
                    if isinstance(old, list):
                        deduplicated = list(dict.fromkeys(old))
                        if deduplicate and deduplicated != old and field not in locks:
                            self._record_automatic_tags(
                                conn, item["id"], old, deduplicated,
                                initial.get("evidence", ""), record["text"], now,
                            )
                            old = deduplicated
                    proposed = list(dict.fromkeys(proposed))
                    if isinstance(old, list) and set(old) == set(proposed):
                        continue
                if old != proposed:
                    conn.execute(
                        """INSERT INTO weekly_differences(
                               review_id,field,old_json,new_json,evidence,uncertainty,state)
                           VALUES(?,?,?,?,?,?,?)""",
                        (
                            item["id"], field, _dump(old), _dump(proposed), result["evidence"],
                            result["uncertainty"], "locked" if field in locks else "pending",
                        ),
                    )
            conn.execute(
                """UPDATE weekly_reviews SET state='reviewed',result_json=?,
                       completed_at=?,error_code=NULL,lease=NULL,lease_until=NULL WHERE id=?""",
                (_dump(result), _stamp(now), item["id"]),
            )
            return "reviewed"

    @staticmethod
    def _record_automatic_tags(conn, review_id, old, new, evidence, source, now):
        # An audit-only field leaves the model's independent tag suggestion as its own difference.
        row = conn.execute(
            """INSERT INTO weekly_differences(
                   review_id,field,old_json,new_json,evidence,uncertainty,state)
               VALUES(?, 'tags_dedup', ?, ?, ?, '', 'automatic')""",
            (review_id, _dump(old), _dump(new), evidence if evidence in source else ""),
        )
        conn.execute(
            """INSERT INTO weekly_decisions(
               difference_id,action,actor,previous_state,old_json,new_json,created_at)
               VALUES(?, 'deduplicate', 'rule', 'pending', ?, ?, ?)""",
            (row.lastrowid, _dump(old), _dump(new), _stamp(now)),
        )

    def set_auto_dedup(self, enabled):
        if not isinstance(enabled, bool):
            raise ValueError("invalid_rule_setting")
        with self.db.transaction(write=True) as conn:
            conn.execute(
                """INSERT INTO weekly_scheduler(key,value) VALUES('auto_deduplicate_tags',?)
                   ON CONFLICT(key) DO UPDATE SET value=excluded.value""",
                ("1" if enabled else "0",),
            )
        return enabled

    def undo_automatic(self, job_id, *, actor="user", now=None):
        instant = _stamp(_now(now))
        with self.db.transaction(write=True) as conn:
            if not conn.execute("SELECT 1 FROM weekly_jobs WHERE id=?", (job_id,)).fetchone():
                raise KeyError(job_id)
            rows = conn.execute(
                """SELECT d.id,d.old_json,d.new_json,h.id AS original_decision
                   FROM weekly_differences d
                   JOIN weekly_job_items i ON i.review_id=d.review_id
                   JOIN weekly_decisions h ON h.difference_id=d.id AND h.action='deduplicate'
                   WHERE i.job_id=? AND d.state='automatic'""", (job_id,),
            ).fetchall()
            for row in rows:
                conn.execute(
                    """INSERT INTO weekly_decisions(
                           difference_id,action,actor,previous_state,old_json,new_json,reverses,created_at)
                       VALUES(?, 'undo', ?, 'automatic', ?, ?, ?, ?)""",
                    (row["id"], actor, row["new_json"], row["old_json"], row["original_decision"], instant),
                )
                conn.execute(
                    "UPDATE weekly_differences SET state='reverted' WHERE id=?", (row["id"],),
                )
            return len(rows)

    def run_reviews(self, reviewer, *, now=None, limit=20):
        if not isinstance(limit, int) or isinstance(limit, bool) or limit < 1:
            raise ValueError("invalid_limit")
        counts = Counter()
        if reviewer is None:
            return {}
        instant = _now(now)
        for _ in range(limit):
            claim = self._claim(instant)
            if claim is None:
                break
            try:
                raw = reviewer(claim["text"])
            except Exception:
                self._retry(claim, instant, "reviewer_failed")
                counts["retry"] += 1
                continue
            try:
                counts[self._finish(claim, raw, _now(now))] += 1
            except ValueError:
                self._retry(claim, instant, "invalid_review")
                counts["retry"] += 1
        return dict(counts)

    @staticmethod
    def _difference(conn, difference_id):
        row = conn.execute(
            """SELECT d.*,r.entry_id,r.revision,r.day,r.base_analysis_id,
                       v.text AS source,e.revision AS current_revision,e.deleted
               FROM weekly_differences d JOIN weekly_reviews r ON r.id=d.review_id
               JOIN entry_versions v ON v.entry_id=r.entry_id AND v.revision=r.revision
               LEFT JOIN entries e ON e.id=r.entry_id WHERE d.id=?""", (difference_id,),
        ).fetchone()
        if row is None:
            raise KeyError(difference_id)
        return dict(row)

    @staticmethod
    def _difference_state(conn, row, locks=None):
        if row["deleted"] or row["current_revision"] != row["revision"]:
            return "superseded"
        base_id = conn.execute(
            "SELECT MAX(id) FROM analyses WHERE entry_id=? AND revision=? AND active=1",
            (row["entry_id"], row["revision"]),
        ).fetchone()[0]
        if base_id != row["base_analysis_id"]:
            return "superseded"
        if row["state"] in {"pending", "locked"}:
            locks = _locks(conn, row["entry_id"]) if locks is None else locks
            return "locked" if row["field"] in locks else "pending"
        return row["state"]

    def _difference_view(self, conn, row):
        row["state"] = self._difference_state(conn, row)
        row["old_value"] = json.loads(row.pop("old_json"))
        row["new_value"] = json.loads(row.pop("new_json"))
        arbitration = row.pop("arbitration_json")
        row["arbitration"] = json.loads(arbitration) if arbitration else None
        if row["arbitration"] is not None:
            row["arbitration"].pop("_origin", None)
        row.pop("current_revision")
        row.pop("deleted")
        history = []
        for event in conn.execute(
            "SELECT * FROM weekly_decisions WHERE difference_id=? ORDER BY id", (row["id"],)
        ):
            decision = dict(event)
            decision["old_value"] = json.loads(decision.pop("old_json"))
            decision["new_value"] = json.loads(decision.pop("new_json"))
            decision.pop("lock_before_json")
            decision.pop("lock_after_json")
            history.append(decision)
        row["history"] = history
        return row

    def list_differences(self, *, state=None, entry_id=None):
        with self.db.transaction() as conn:
            query = """SELECT d.id FROM weekly_differences d
                       JOIN weekly_reviews r ON r.id=d.review_id"""
            params = []
            if entry_id is not None:
                query += " WHERE r.entry_id=?"
                params.append(entry_id)
            query += " ORDER BY r.day DESC,d.id"
            result = []
            for item in conn.execute(query, params).fetchall():
                row = self._difference(conn, item["id"])
                if state is None or self._difference_state(conn, row) == state:
                    result.append(self._difference_view(conn, row))
            return result

    def arbitrate(self, difference_id, reviewer):
        with self.db.transaction() as conn:
            row = self._difference(conn, difference_id)
            if self._difference_state(conn, row) not in {"pending", "locked"}:
                raise ValueError("difference_closed")
            if row["arbitration_json"]:
                return self._difference_view(conn, row)
        try:
            raw = reviewer(row["source"])
        except Exception:
            raise ValueError("arbitration_unavailable") from None
        with self.db.transaction(write=True) as conn:
            row = self._difference(conn, difference_id)
            if self._difference_state(conn, row) not in {"pending", "locked"}:
                raise ValueError("difference_closed")
            result = _result(raw, row["source"], categories=_categories(conn))
            _add_origin(conn, raw, result)
            conn.execute(
                """UPDATE weekly_differences SET arbitration_json=?
                   WHERE id=? AND arbitration_json IS NULL""", (_dump(result), difference_id),
            )
            return self._difference_view(conn, self._difference(conn, difference_id))

    def resolve(self, difference_id, action, *, value=None, actor="user", now=None):
        if action not in {"accept", "ignore", "correct", "undo"}:
            raise ValueError("invalid_decision")
        instant = _stamp(_now(now))
        with self.db.transaction(write=True) as conn:
            row = self._difference(conn, difference_id)
            field, entry_id = row["field"], row["entry_id"]
            locks = _locks(conn, entry_id)
            current = self._difference_state(conn, row, locks)
            if current == "superseded":
                raise ValueError("difference_superseded")
            before = locks.get(field)
            previous_state = current
            old = json.loads(before[0]) if before else json.loads(row["old_json"])
            reverses = None
            if action == "undo":
                states = {"accepted", "ignored", "corrected", "automatic"}
                if current not in states:
                    raise ValueError("decision_unavailable")
                previous = conn.execute(
                    """SELECT * FROM weekly_decisions WHERE difference_id=? AND action!='undo'
                       ORDER BY id DESC LIMIT 1""", (difference_id,),
                ).fetchone()
                if previous is None:
                    raise ValueError("decision_unavailable")
                reverses = previous["id"]
                old = json.loads(previous["new_json"])
                new = json.loads(previous["old_json"])
                if previous["action"] in {"accept", "correct"}:
                    saved = json.loads(previous["lock_after_json"])
                    later = conn.execute(
                        """SELECT 1 FROM weekly_decisions h JOIN weekly_differences d
                           ON d.id=h.difference_id JOIN weekly_reviews r ON r.id=d.review_id
                           WHERE r.entry_id=? AND d.field=? AND h.id>? AND h.difference_id<>?
                           LIMIT 1""", (entry_id, field, reverses, difference_id),
                    ).fetchone()
                    if before is None or list(before) != saved or later:
                        raise ValueError("lock_changed")
                    original = json.loads(previous["lock_before_json"])
                    if original is None:
                        clear_lock(conn, entry_id, field)
                    else:
                        self._set_value(conn, entry_id, field, json.loads(original[0]))
                        conn.execute(
                            """UPDATE field_locks SET revision=?
                               WHERE entry_id=? AND field=?""", (original[1], entry_id, field),
                        )
                state = "reverted" if current == "automatic" else previous["previous_state"]
            else:
                if current not in {"pending", "locked"}:
                    raise ValueError("difference_closed")
                if action == "ignore":
                    new = old
                    state = "ignored"
                else:
                    if action == "accept" and current == "locked":
                        raise ValueError("field_locked")
                    new = json.loads(row["new_json"]) if action == "accept" else value
                    new = self._set_value(conn, entry_id, field, new)
                    state = "accepted" if action == "accept" else "corrected"
            after = _locks(conn, entry_id).get(field)
            conn.execute(
                """INSERT INTO weekly_decisions(difference_id,action,actor,previous_state,
                           old_json,new_json,lock_before_json,lock_after_json,reverses,created_at)
                   VALUES(?,?,?,?,?,?,?,?,?,?)""",
                (
                    difference_id, action, actor, previous_state, _dump(old), _dump(new),
                    _dump(before), _dump(after), reverses, instant,
                ),
            )
            conn.execute("UPDATE weekly_differences SET state=? WHERE id=?", (state, difference_id))
            return self._difference_view(conn, self._difference(conn, difference_id))

    @staticmethod
    def _set_value(conn, entry_id, field, value):
        if field == "tags":
            if not isinstance(value, list) or any(
                not isinstance(tag, str) or not tag.strip() for tag in value
            ):
                raise ValueError("invalid_tags")
            value = list(dict.fromkeys(value))
        elif not isinstance(value, str) or (field == "status" and value not in STATUSES):
            raise ValueError("invalid_field_value")
        set_lock(conn, entry_id, field, value)
        return value

    def _facts(self, conn, cutoff):
        cutoff = cutoff.isoformat()
        rows = conn.execute(
            """SELECT e.id,e.revision,e.day,e.text,e.best,
                      r.id AS review_id,r.state,r.base_analysis_id,a.id AS analysis_id,a.result_json
               FROM entries e
               LEFT JOIN analyses a ON a.id=(SELECT MAX(a2.id) FROM analyses a2 WHERE a2.active=1
                        AND a2.entry_id=e.id AND a2.revision=e.revision)
               LEFT JOIN weekly_reviews r ON e.id=r.entry_id AND e.revision=r.revision AND r.base_analysis_id=a.id
               WHERE e.deleted=0 AND e.day<=? ORDER BY e.day,e.id""", (cutoff,),
        ).fetchall()
        locks = {}
        for row in conn.execute(
            """SELECT l.* FROM field_locks l JOIN entries e ON e.id=l.entry_id
               WHERE e.deleted=0 AND e.day<=?""", (cutoff,),
        ):
            locks.setdefault(row["entry_id"], {})[row["field"]] = json.loads(row["value_json"])
        differences = {}
        for row in conn.execute(
            """SELECT d.id,d.review_id,d.field,d.state,d.new_json,
                      (SELECT MAX(h.id) FROM weekly_decisions h WHERE h.difference_id=d.id) AS decision
               FROM weekly_differences d JOIN weekly_reviews r ON r.id=d.review_id
               JOIN entries e ON e.id=r.entry_id AND e.revision=r.revision
               JOIN analyses a ON a.id=r.base_analysis_id AND a.active=1
               WHERE e.deleted=0 AND e.day<=?""", (cutoff,),
        ):
            differences.setdefault(row["review_id"], []).append(row)
        tree = Taxonomy(conn)
        projects = projects_for_entries(conn)
        facts = []
        for row in rows:
            raw = json.loads(row["result_json"]) if row["result_json"] else {}
            overrides = locks.get(row["id"], {})
            fields = {key: overrides.get(key, raw.get(key)) for key in FIELDS}
            assessed = row["state"] == "reviewed" and row["base_analysis_id"] == row["analysis_id"]
            disputed = []
            decisions = []
            for diff in differences.get(row["review_id"], ()):
                if diff["decision"]:
                    decisions.append(diff["decision"])
                if not assessed:
                    continue
                if diff["state"] in {"pending", "locked"} and diff["field"] not in overrides:
                    disputed.append(diff["field"])
                if diff["state"] == "automatic" and "tags" not in overrides:
                    fields["tags"] = json.loads(diff["new_json"])
            fields["category"], fields["subcategory"] = effective_categories(
                conn, raw.get("category"), raw.get("subcategory"),
                locks=overrides, entry_id=row["id"], tree=tree,
            )
            if fields["status"] not in STATUSES:
                fields["status"] = "待确认"
            if not isinstance(fields["tags"], list):
                fields["tags"] = []
            evidence = overrides.get("evidence", raw.get("evidence"))
            if not isinstance(evidence, str) or evidence not in row["text"]:
                evidence = None
            facts.append({
                "entry_id": row["id"], "revision": row["revision"], "day": row["day"],
                "text": row["text"], "best": bool(row["best"]),
                "review_state": ("disputed" if disputed else "reviewed") if assessed else "unreviewed",
                "analysis_id": row["analysis_id"], "fields": fields, "evidence": evidence,
                "disputed_fields": sorted(disputed), "locked_fields": sorted(overrides),
                "decision_ids": sorted(decisions),
                **({"projects": projects[row["id"]]} if row["id"] in projects else {}),
            })
        return facts

    @staticmethod
    def _snapshot(facts, start, cutoff):
        return {
            "schema": 1, "start": start, "as_of": cutoff,
            "facts": [fact for fact in facts if fact["day"] <= cutoff],
        }

    @staticmethod
    def _signature(snapshot):
        return sha256(_dump(snapshot).encode("utf-8")).hexdigest()

    @staticmethod
    def _stats(facts, cutoff):
        dates = sorted({_date(fact["day"]) for fact in facts})
        run = longest = 0
        previous = None
        for day in dates:
            run = run + 1 if previous is not None and day - previous == ONE_DAY else 1
            longest = max(longest, run)
            previous = day
        statuses = Counter({status: 0 for status in STATUSES})
        statuses.update(fact["fields"]["status"] for fact in facts)
        tags = Counter(tag for fact in facts for tag in set(fact["fields"]["tags"]))
        return {
            "items": len(facts), "record_days": len(dates),
            "best": sum(fact["best"] for fact in facts), "by_status": dict(statuses),
            "by_category": dict(Counter(fact["fields"]["category"] or "" for fact in facts)),
            "by_tag": dict(tags), "by_year": dict(Counter(fact["day"][:4] for fact in facts)),
            "unreviewed": sum(fact["review_state"] == "unreviewed" for fact in facts),
            "disputed": sum(fact["review_state"] == "disputed" for fact in facts),
            "longest_streak": longest, "ending_streak": run if previous == _date(cutoff) else 0,
        }

    @staticmethod
    def _index(facts):
        from .periods import _Index
        return _Index(facts)

    def _current(self, index, row):
        saved = json.loads(row["snapshot_json"])
        if saved["schema"] == 1:
            return self._signature(self._snapshot(index.facts,row["start"],row["as_of"])) == row["signature"]
        end = bisect_right(index.days, row["as_of"])
        return (saved["prefix"] == index.prefix[end].hex()
                and saved["as_of"] == row["as_of"] and saved["start"] == row["start"])

    @staticmethod
    def _all_facts(conn, snapshot):
        if snapshot["schema"] == 1:
            return snapshot["facts"]
        from .periods import _thaw
        prior = _thaw(conn, {"refs": base64.b64decode(snapshot["before"],validate=True)})
        return prior + snapshot["facts"]

    def _report_view(self, conn, row, stale):
        report = dict(row)
        snapshot = json.loads(report.pop("snapshot_json"))
        items = self._all_facts(conn, snapshot)
        period = [fact for fact in items if fact["day"] >= report["start"]]
        report.pop("signature")
        report["stale"] = stale
        report["revision_diff"] = json.loads(report.pop("changes_json"))
        if report["version"] == 1:
            report["revision_diff"] = self._changes(None, snapshot)
        elif snapshot["schema"] == 2:
            prior = conn.execute("""SELECT snapshot_json FROM weekly_reports
                WHERE period=? AND start=? AND end=? AND version=?""",
                (report["period"],report["start"],report["end"],report["version"]-1)).fetchone()
            if prior:
                old = self._all_facts(conn, json.loads(prior[0]))
                report["revision_diff"] = self._changes({"facts":old},{"facts":items})
        cutoff = report["as_of"]
        report["view"] = {
            "period": {
                "start": report["start"], "end": cutoff,
                "stats": self._stats(period, cutoff), "facts": period,
                "conclusions": [
                    {"entry_id": fact["entry_id"], "revision": fact["revision"],
                     "day": fact["day"], "quote": fact["evidence"] or fact["text"]}
                    for fact in period
                ],
            },
            "cumulative": {
                "start": items[0]["day"] if items else None, "end": cutoff,
                "stats": self._stats(items, cutoff), "facts": items,
            },
        }
        return report

    @staticmethod
    def _changes(previous, snapshot):
        if previous is None:
            return {"added": [], "removed": [], "changed": []}
        earlier = {row["entry_id"]: row for row in previous["facts"]}
        current = {row["entry_id"]: row for row in snapshot["facts"]}
        return {
            "added": sorted(current.keys() - earlier.keys()),
            "removed": sorted(earlier.keys() - current.keys()),
            "changed": sorted(key for key in current.keys() & earlier.keys() if current[key] != earlier[key]),
        }

    def generate_report(self, start, end, *, as_of=None, period="week", now=None, publish=None):
        start, end = _window(start, end)
        cutoff = _date(as_of) if as_of is not None else end
        if not start <= cutoff <= end or period != "week":
            raise ValueError("invalid_report_period")
        instant = _stamp(_now(now))
        start, end, cutoff_iso = start.isoformat(), end.isoformat(), cutoff.isoformat()
        with self.db.transaction(write=True) as conn:
            index = self._index(self._facts(conn, cutoff))
            report_id = self._save_week(conn,index,start,end,cutoff_iso,publish,instant)
            row = conn.execute("SELECT * FROM weekly_reports WHERE id=?", (report_id,)).fetchone()
            return self._report_view(conn, row, False)

    def _save_week(self,conn,index,start,end,cutoff,publish,instant):
        latest = conn.execute(
            """SELECT * FROM weekly_reports WHERE period='week' AND start=? AND end=?
               ORDER BY version DESC LIMIT 1""",(start,end)
        ).fetchone()
        if latest and latest["as_of"]==cutoff and self._current(index,latest):
            report_id = latest["id"]
            should_publish = publish is True and latest["state"]=="draft"
        else:
            if latest:
                published = conn.execute("""SELECT * FROM weekly_reports
                    WHERE period='week' AND start=? AND end=? AND as_of=? AND state='published'
                    ORDER BY version DESC""",(start,end,cutoff))
                for prior in published:
                    if self._current(index,prior):
                        return prior["id"]
            left = bisect_left(index.days, start)
            right = bisect_right(index.days, cutoff)
            # Each week's own facts stay self-contained for mobile and the notification
            # outbox. Earlier history is shared and pinned to its exact immutable revisions.
            snapshot = {"schema":2,"start":start,"as_of":cutoff,"facts":index.facts[left:right],
                        "prefix":index.prefix[right].hex(),
                        "before":base64.b64encode(index.freeze(conn,left)).decode("ascii")}
            previous = json.loads(latest["snapshot_json"]) if latest else None
            if previous and previous["schema"]==1:
                previous["facts"]=[f for f in previous["facts"] if f["day"]>=start]
            changes=self._changes(previous,snapshot)
            should_publish = publish is True or (latest is None and publish is not False)
            created = conn.execute(
                """INSERT INTO weekly_reports(period,start,end,as_of,version,signature,state,
                       snapshot_json,changes_json,created_at)
                   VALUES('week',?,?,?,?,?,'draft',?,?,?)""",
                (start,end,cutoff,latest["version"]+1 if latest else 1,self._signature(snapshot),
                 _dump(snapshot),_dump(changes),instant))
            report_id=created.lastrowid
        if should_publish:
            self._publish_snapshot(conn,report_id,instant)
        return report_id

    def generate_due_many(self,due,*,now=None):
        if not due:
            return []
        windows=[]
        for item in due:
            start,end=_window(item["start"],item["end"])
            if item.get("period","week")!="week":
                raise ValueError("invalid_report_period")
            windows.append((str(start),str(end)))
        instant=_stamp(_now(now))
        with self.db.transaction(write=True) as conn:
            index=self._index(self._facts(conn,_date(max(w[1] for w in windows))))
            return [self._save_week(conn,index,a,b,b,None,instant) for a,b in windows]

    def _publish_snapshot(self, conn, report_id, instant):
        changed = conn.execute(
            """UPDATE weekly_reports SET state='published',published_at=? WHERE id=? AND state='draft'""",
            (instant, report_id),
        ).rowcount
        if changed and self.on_published is not None:
            self.on_published(conn, report_id)

    def publish_report(self, report_id, *, now=None):
        instant = _stamp(_now(now))
        with self.db.transaction(write=True) as conn:
            row = conn.execute("SELECT * FROM weekly_reports WHERE id=?", (report_id,)).fetchone()
            if row is None:
                raise KeyError(report_id)
            latest = conn.execute(
                """SELECT MAX(version) FROM weekly_reports
                   WHERE period=? AND start=? AND end=?""", (row["period"], row["start"], row["end"]),
            ).fetchone()[0]
            facts = self._facts(conn, _date(row["as_of"]))
            if latest != row["version"] or not self._current(self._index(facts),row):
                raise ValueError("stale_report")
            if row["state"] == "draft":
                self._publish_snapshot(conn, report_id, instant)
                row = conn.execute("SELECT * FROM weekly_reports WHERE id=?", (report_id,)).fetchone()
            return self._report_view(conn,row, False)

    def list_reports(self, *, period=None, metadata_only=False):
        with self.db.transaction() as conn:
            if period is None:
                rows = conn.execute(
                    "SELECT * FROM weekly_reports ORDER BY end DESC,version DESC"
                ).fetchall()
            else:
                rows = conn.execute(
                    "SELECT * FROM weekly_reports WHERE period=? ORDER BY end DESC,version DESC",
                    (period,),
                ).fetchall()
            if not rows:
                return []
            facts = self._facts(conn, _date(max(row["as_of"] for row in rows)))
            index=self._index(facts)
            reports=[]
            for row in rows:
                stale=not self._current(index,row)
                if metadata_only:
                    meta={k:row[k] for k in ("id","period","start","end","as_of","version","state","created_at","published_at")}
                    reports.append(dict(meta,stale=stale))
                else:
                    reports.append(self._report_view(conn,row,stale))
            return reports

    def get_report(self, report_id):
        with self.db.transaction() as conn:
            row = conn.execute("SELECT * FROM weekly_reports WHERE id=?", (report_id,)).fetchone()
            if row is None:
                raise KeyError(report_id)
            facts = self._facts(conn, _date(row["as_of"]))
            return self._report_view(conn,row,not self._current(self._index(facts),row))

    def report_evidence(self, report_id, entry_id, revision):
        with self.db.transaction() as conn:
            row = conn.execute(
                "SELECT snapshot_json FROM weekly_reports WHERE id=?", (report_id,),
            ).fetchone()
            if row is None:
                raise KeyError(report_id)
            snapshot = json.loads(row["snapshot_json"])
            for fact in self._all_facts(conn,snapshot):
                if fact["entry_id"] == entry_id and fact["revision"] == revision:
                    return fact
            raise KeyError((entry_id, revision))
