"""Reproducible, isolated local-model acceptance run; no notifications or real diary."""
from __future__ import annotations
import argparse
import json
from tempfile import TemporaryDirectory
from pathlib import Path
from time import monotonic
from datetime import date, timedelta

from keepawin.demo import WEEK
from keepawin.service import Journal
from keepawin.analysis import stamp
from keepawin.llm import AIError
from keepawin.hardware import snapshot


def cycle(j, evidence):
    start=date(2026,12,28)
    end=start+timedelta(days=6)
    expected={}
    for i,(offset,text,category,status,best) in enumerate(WEEK):
        day=(start+timedelta(days=offset)).isoformat()
        for _ in range(3 if i==4 else 1):
            e=j.archive.create(text,day,best,request_id=f"sample{i}")
        expected[e["id"]]=(text,category,status)
    assert len(expected)==7
    observed=[]
    for _ in range(7):
        assert j.analysis.run_one()
    for item in j.analysis.entries():
        text,cat,status=expected[item["id"]]
        prediction=item['analysis']
        observed.append(dict(updated=item['job'], category_ok=bool(prediction and prediction['category']==cat),
                             status_ok=bool(prediction and prediction['status']==status),
                             quote_ok=bool(prediction and prediction['evidence'] in text),
                             error=item.get('error')))
    evidence["first_pass"]=observed
    j.analysis.route(dict(daily='9b',review='qwen4',report='9b'),True)
    j.review(start,end)
    counts=j.weekly.run_reviews(j.blind_review,limit=7)
    evidence["review"]=counts
    evidence["differences"]=len(j.weekly.list_differences())
    # Emulate a human who supplies the known labels. Keep machine-only results above.
    for key,(_,cat,status) in expected.items():
        fields=j.analysis.history(key)
        if fields and fields[0]['result'].get("subcategory") and fields[0]['result']["category"]!=cat:
            j.archive.lock(key,'subcategory','')
        j.archive.lock(key,'category',cat)
        j.archive.lock(key,'status',status)
    report=j.generate(start,end,publish=True)
    j._summarize_one()
    report=j.report(report["id"])
    stats=report['view']['period']['stats']
    evidence["summary"]={"state":report['summary_state'],"quotes":len(report['quotes'])}
    evidence["gold_counts"]=stats
    assert stats["record_days"]==6 and stats["items"]==7
    assert stats['by_year']=={'2026':4,'2027':3}
    assert stats['by_status']['已完成']==5 and stats['by_status']['计划']==1 and stats['by_status']['部分完成']==1
    for key,(text,_,_) in expected.items():
        assert j.weekly.report_evidence(report["id"],key,1)['text']==text
    assert not j.notifications.list_notifications()
    evidence["cited_originals"]=7
    evidence["all_pass"]=all(row["quote_ok"] for row in observed) and counts.get("reviewed")==7 and report["summarized"]


def summaries(j,evidence):
    rows=[]
    starts=[date(2024,2,26),date(2024,12,30),date(2025,3,31),date(2025,6,30),
            date(2025,12,29),date(2026,1,26),date(2026,2,23),date(2026,3,30),
            date(2026,6,29),date(2026,9,28),date(2026,11,30),date(2026,12,28)]
    j.analysis.route(dict(daily='9b',review='9b',report='9b'),True)
    source=json.loads(Path("tests/fixtures/achievement-100.json").read_text("utf8"))["cases"]
    for i,start in enumerate(starts):
        sl=source[i*7:(i+1)*7]
        texts={}
        for n,case in enumerate(sl):
            entry=j.archive.create(case["text"],(start+timedelta(days=n)).isoformat())
            texts[entry["id"]]=entry["text"]
        report=j.generate(start,start+timedelta(days=6),publish=True)
        j._summarize_one()
        report=j.report(report['id'])
        quotes=report['quotes']
        counts=report['view']['period']['stats']
        valid=all(q['id'] in texts and q['quote'] in texts[q['id']] for q in quotes)
        ok=(valid and report["summarized"] and len(quotes)>0 and counts["items"]==len(texts)
            and counts["record_days"]==len(texts) and report['view']['cumulative']['stats']['items']==7*(i+1))
        rows.append(dict(period=start.isoformat(),valid=ok,count=len(quotes),summary_state=report["summary_state"]))
    evidence.update(weeks=rows,all_pass=all(r["valid"] for r in rows))


def main():
    parser=argparse.ArgumentParser()
    parser.add_argument("--output",required=True,type=Path)
    parser.add_argument("--summaries",action="store_true")
    args=parser.parse_args()
    if args.output.exists():
        raise FileExistsError(args.output)
    info={"start":stamp(),"scope":"12 synthetic week summaries" if args.summaries else "cross-year week with synthetic corrections"}
    with TemporaryDirectory() as tmp:
        j=Journal(tmp,"http://127.0.0.1:8789",demo=True)
        j.initialize()
        try:
            (summaries if args.summaries else cycle)(j,info)
        finally:
            j.close()
            info["end"]=stamp()
            args.output.write_text(json.dumps(info,ensure_ascii=False,indent=2),encoding="utf8")
    print(json.dumps(info,ensure_ascii=False))
    if not info["all_pass"]:
        raise SystemExit(1)

if __name__=="__main__":
    main()
