"""Evaluate local blind category review on isolated fixtures, never personal entries."""
import argparse
from collections import Counter
from datetime import date, timedelta
from hashlib import sha256
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import time

from keepawin.analysis import dump, stamp
from keepawin.service import Journal, ROOT
from keepawin.llm import AIError


def run(journal, data, profile, high=False):
    key=profile
    if high:
        configured=dict(journal.analysis.config(profile),thinking='high',max_tokens=2600)
        key=journal.analysis.add('audit-high',configured)['id']
    mapping = {t: key for t in ("daily", "review", "report")}
    journal.analysis.route(mapping, True)
    start = date(2026, 10, 5)
    categories = list(data["categories"])
    expected = {}
    errors = Counter()
    locked = set()
    for i, case in enumerate(data["cases"]):
        day = start + timedelta(days=i % 7)
        entry = journal.archive.create(case["text"],day.isoformat())
        actual = case["category"]
        original = categories[(categories.index(actual)+1) % len(categories)] if i%5==0 else actual
        expected[entry["id"]] = (original,actual)
        # Initial labels are synthetic; no initial label or answer is passed to the reviewer.
        initial = dict(category=original,subcategory="",status=case["status"],title=case["text"][:16],
                       tags=case["tags"],kind="sample",value=case["text"],evidence=case["text"],uncertainty="")
        with journal.db.transaction(write=True) as c:
            c.execute("""INSERT INTO analyses(entry_id,revision,result_json,active,config_id,created_at)
                    VALUES(?,1,?,1,?,?)""",(entry["id"],dump(initial),key,stamp()))
        if i%10==7:
            journal.archive.lock(entry["id"],"category",actual)
            locked.add(entry["id"])
    journal.review(start,start+timedelta(days=6))
    session = journal.weekly
    attempts = []
    def reviewer(text):
        for attempt in range(3):
            try:
                result = journal.blind_review(text)
                attempts.append("ok")
                return result
            except AIError as exc:
                errors[exc.code]+=1
                attempts.append(exc.code)
                if exc.code!="resource_deferred" or attempt==2:
                    raise
                time.sleep(15)
    states=Counter()
    for i in range(100):
        result = session.run_reviews(reviewer,limit=1)
        states.update(result)
        if i%10==9:
            print(i+1,dict(states),dict(errors),flush=True)
        if errors["resource_deferred"]>=6 or errors["engine_exit"]>=2:
            break
    journal.ai.close()
    accepted = corrections = regressions = abstentions = misses = 0
    for diff in session.list_differences():
        if diff["field"]!="category" or diff["state"]!="pending":
            continue
        if diff["new_value"]=="待分类":
            abstentions+=1
        else:
            before, gold=expected[diff["entry_id"]]
            decision=session.resolve(diff["id"],"accept")
            assert decision["state"]=="accepted"
            accepted+=1
            if before!=gold and diff["new_value"]==gold:
                corrections+=1
            elif before==gold and diff["new_value"]!=gold:
                regressions+=1
            else:
                misses+=1
    violations=sum(journal.archive.get(i)["locks"]["category"]!=expected[i][1] for i in locked)
    return dict(model=profile,profile=journal.analysis.config(key),cases=len(expected),injected=20,controls=80,
                locked=len(locked),locked_changes=violations,reviewed=states["reviewed"],states=dict(states),
                attempted=len(attempts),errors=dict(errors),simulated_acceptances=accepted,corrections=corrections,
                regressions=regressions,wrong_to_wrong=misses,abstentions=abstentions,net=corrections-regressions)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--model",choices=["qwen4","9b"],default="qwen4")
    parser.add_argument("--output",type=Path,required=True)
    parser.add_argument("--high",action="store_true")
    args=parser.parse_args()
    raw=(ROOT/"tests/fixtures/achievement-100.json").read_bytes()
    start = stamp()
    if args.output.exists():
        raise FileExistsError(args.output)
    with TemporaryDirectory() as tmp:
        j=Journal(tmp,"http://127.0.0.1:8789",demo=True)
        j.initialize()
        try:
            report=run(j,json.loads(raw),args.model,args.high)
        finally:
            j.close()
    report.update(start=start,end=stamp(),dataset_sha256=sha256(raw).hexdigest())
    args.output.write_text(json.dumps(report,indent=2,ensure_ascii=False),encoding="utf8")
    print({k:v for k,v in report.items() if k!="profile"})
    if report["locked_changes"] or report["net"]<=0 or report["reviewed"]!=100:
        raise SystemExit(1)


if __name__=="__main__":
    main()
