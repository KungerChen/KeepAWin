"""Calendar projections of the same original facts used in the period reports."""
from bisect import bisect_right
from calendar import isleap
from collections import defaultdict
from datetime import date

from .weekly import _date, Weekly

THRESHOLDS = (1, 7, 30, 90, 180, 365)


def _stage(n):
    return bisect_right(THRESHOLDS, n)


def _totals(rows):
    dates = sorted({f["day"] for f in rows})
    return dict(items=len(rows), record_days=len(dates))


def calendar_view(facts, year, as_of, *, snapshot=False):
    """Dates are recorded days, not UTC timestamps. A record counts once per scope."""
    as_of = _date(as_of)
    if type(year) is not int or not 1 <= year <= 9999:
        raise ValueError("invalid_year")
    seen = set()
    by_year, categories, by_month, projects = (defaultdict(list) for _ in range(4))
    anniversary = []
    by_year[year] = []
    for fact in facts:
        day = _date(fact["day"])
        key = fact["entry_id"]
        if day > as_of or key in seen:
            continue
        seen.add(key)
        by_year[day.year].append(fact)
        if day.year < as_of.year and (day.month, day.day) == (as_of.month, as_of.day):
            anniversary.append(fact)
        if day.year != year:
            continue
        by_month[day.month].append(fact)
        categories[fact["fields"].get("category") or ""].append(fact)
        for link in fact.get("projects", []):
            projects[link["id"],link["name"]].append(fact)

    years = []
    total = 0
    for y in sorted(by_year):
        yearly = _totals(by_year[y])
        total += yearly["record_days"]
        years.append(dict(year=y, **yearly, cumulative_days=total, stage=_stage(total)))
        if y == year:
            cumulative = total
    timeline = []
    for (pid,name), rows in projects.items():
        days = sorted({item["day"] for item in rows})
        timeline.append(dict(id=pid, name=name, entry_ids=[item["entry_id"] for item in rows],
                             items=len(rows), days=len(days), start=days[0],end=days[-1],
                             span_days=(_date(days[-1])-_date(days[0])).days))
    timeline.sort(key=lambda x:(-x["days"], -x["items"], x["name"]))
    classes=[dict(name=k,**_totals(v)) for k,v in categories.items()]
    classes.sort(key=lambda x:(-x["items"],x["name"]))
    current = sorted(by_year[year],key=lambda x:(x["day"],x["entry_id"]))
    cutoff = min(as_of, date(year,12,31))
    return dict(year=year, days_in_year=366 if isleap(year) else 365,
                as_of=as_of.isoformat(), today=date.today().isoformat(), years=years,
                facts=current, stats=Weekly._stats(current,cutoff.isoformat()),
                cumulative_days=cumulative, stage=_stage(cumulative),
                months=[dict(month=m,**_totals(by_month[m])) for m in range(1,13)],
                categories=classes, projects=timeline,
                anniversary=sorted(anniversary,key=lambda x:x["day"],reverse=True), is_snapshot=snapshot)


def view(journal,year=None,as_of=None,report_id=None):
    if report_id is not None:
        report = journal.periods.get_report(report_id)
        if report["period"] != "year":
            raise ValueError("annual_report_required")
        cutoff = _date(report["as_of"])
        return calendar_view(report["view"]["cumulative"]["facts"],cutoff.year,cutoff,snapshot=True)
    cutoff = _date(as_of) if as_of is not None else date.today()
    if as_of is None and journal.demo:
        with journal.db.transaction() as conn:
            newest = conn.execute("SELECT MAX(day) FROM entries WHERE deleted=0").fetchone()[0]
        if newest:
            cutoff = max(cutoff, _date(newest))
    selected = year if year is not None else (date.today().year if as_of is None else cutoff.year)
    return calendar_view(journal.periods.live_facts(cutoff),selected,cutoff)
