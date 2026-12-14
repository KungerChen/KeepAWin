"""Cross-phase contracts. No personal archive, LAN or outbound service."""
from datetime import date, timedelta
import json

from fastapi.testclient import TestClient
import pytest

from keepawin.app import create_app
from keepawin.growth import calendar_view
from keepawin.weekly import _dump

HOST = "http://127.0.0.1:8789"


@pytest.fixture
def client(tmp_path):
    app = create_app(tmp_path / 'book', worker=False)
    with TestClient(app,base_url=HOST,client=("127.0.0.1", 42113)) as http:
        http.headers.update({'Origin':HOST,'X-KeepAWin':http.get('/api/session').json()['token']})
        def call(action,**payload):
            r=http.post('/api/'+action,json=payload)
            assert r.status_code==200,(action,r.status_code,r.text[:180])
            return r.json()
        yield http,call,app.state.journal


def fact(i,day,category="阅读"):
    return dict(entry_id=str(i),revision=1,day=str(day),text="isolated "+str(i),best=False,
                fields=dict(status="已完成",category=category,tags=[]),review_state="reviewed")


@pytest.mark.parametrize("y,n",[(2024,366),(2025,365)])
def test_daily_ring_every_slot_and_milestones(y,n):
    start=date(y,1,1)
    facts=[fact(i,start+timedelta(days=i)) for i in range(n)]
    facts.extend([fact(n,start),facts[2]])
    for count,stage in [(1,1),(6,1),(7,2),(30,3),(90,4),(180,5),(365,6)]:
        view=calendar_view(facts,y,start+timedelta(days=count-1))
        assert view['stage']==stage
        assert view['stats']['record_days']==count and view['stats']['items']==count+1
    view=calendar_view(facts,y,date(y,12,31))
    assert view['days_in_year']==n and view['stats']['items']==n+1
    assert len(view['months'])==12
    assert view['months'][1]['record_days']==(29 if n==366 else 28)
    assert sum(m['items'] for m in view['months'])==n+1
    assert view['stats']['longest_streak']==n
    assert view['years'][0]['record_days']==n


def test_same_day_uses_real_leap_day_and_counts_no_gaps(client):
    http,call,j=client
    calls=[call("create",day=d,text="Case "+d) for d in ("2024-02-29","2024-02-28","2026-02-28","2028-02-29")]
    view=call("growth",as_of="2028-02-29")
    assert [r["day"] for r in view["anniversary"]]==["2024-02-29"]
    assert view["stats"]["items"]==1 and view["cumulative_days"]==4
    call("delete", entry_id=calls[0]["id"],revision=1)
    assert call("growth",as_of="2028-02-29")["anniversary"]==[]
    assert http.post("/api/growth",json={"year":True}).status_code==400


def test_http_project_freeze_and_source_integrity(client):
    http,call,j=client
    root=call("project_save",name="樟树",aliases=["种树"])["projects"][0]
    state=call("project_save",name="插画")
    other=next(r for r in state['projects'] if r['id']!=root['id'])
    a=call("create",day="2026-03-29",text="画了樟树的初稿",best=True)
    b=call("create",day="2026-09-15",text="修完第二版")
    for e,project,stage in ((a,root,"初稿"),(b,root,"二稿"),(a,other,"植物")):
        linked=call("project_link",project_id=project["id"],entry_id=e["id"],revision=1,stage=stage)
    assert linked['unique_count']==2
    assert len(call("project_timeline",project_id=root['id'])['entries'])==2
    data=call("period_generate",period="year",end="2026-12-31",publish=True)
    assert len(data["view"]["projects"])==2
    view=call("growth",report_id=data["id"])
    assert view["is_snapshot"] and view["stats"]["record_days"]==2
    assert view["projects"][0]["days"]==2 and view["projects"][0]["span_days"]==170
    assert view["stats"]["items"]==2
    week=call("generate",start="2026-09-14",end="2026-09-20",publish=True)
    assert week["view"]["period"]["facts"][0]["projects"][0]["name"]=="樟树"
    assert week["view"]["cumulative"]["stats"]["items"]==2
    call("edit",entry_id=b['id'],revision=1,text="新稿待核对",day=b["day"])
    assert call("period_report",report_id=data["id"])["stale"]
    assert call("report",report_id=week["id"])["stale"]
    frozen=call("growth",report_id=data["id"])
    assert frozen["facts"]==view["facts"]
    assert call("growth",year=2026,as_of="2026-12-31")["facts"][-1]["projects"][0]["stale"]
    assert call("period_evidence",report_id=data["id"],entry_id=b["id"],revision=1)["text"]=="修完第二版"
    assert call("evidence",report_id=week["id"],entry_id=a["id"],revision=1)["text"]==a['text']
    project=call("period_generate",period="project",project_id=other['id'],end="2026-12-31")
    assert project["view"]["period"]["stats"]["items"]==1
    assert http.post("/api/period_export",json={"report_id":data['id'],"fmt":"md"}).status_code==400
    for kind,report in [("report",week),("period",data)]:
        for fmt in ("md","svg"):
            result=http.post("/api/"+kind+"_export",json={"report_id":report["id"],"fmt":fmt,"confirmed":True})
            assert result.status_code==200 and len(result.content)>10
            assert "attachment;" in result.headers["content-disposition"]
            assert "新稿待核对" not in result.text
    assert j.db.verify()["reports"]==3


def test_rejects_missing_week_history_even_when_latest_week_unchanged(client):
    http,call,j=client
    call("create",day="2025-06-01",text="先前记录")
    call("create",day="2025-06-10",text="此周记录")
    call("generate",start="2025-06-09",end="2025-06-15")
    j.db.verify()
    with j.db.transaction(write=True) as c:
        c.execute("DELETE FROM period_facts")
    with pytest.raises(ValueError):
        j.db.verify()


def test_legacy_week_and_compact_history_are_compatible(client):
    http,call,j=client
    call("create",day="2026-01-01",text="before")
    call("create",day="2026-04-01",text="current")
    old=call("generate",start="2026-03-30",end="2026-04-05")
    rows=old["view"]["cumulative"]["facts"]
    legacy=j.weekly._snapshot(rows,old["start"],old["as_of"])
    with j.db.transaction(write=True) as c:
        c.execute('UPDATE weekly_reports SET signature=?,snapshot_json=? WHERE id=?',
                  (j.weekly._signature(legacy),_dump(legacy),old["id"]))
    assert call("generate",start=old["start"],end=old["end"])["id"]==old["id"]
    assert not call("reports")[0]["stale"]
    j.db.verify()
    call("create",day="2025-12-29",text="earlier")
    new=call("generate",start=old["start"],end=old["end"])
    assert new["view"]["cumulative"]["stats"]["items"]==3 and new["version"]==2
    assert call("report",report_id=old["id"])["stale"]
    assert call("report",report_id=old["id"])["view"]["cumulative"]["facts"]==rows


def test_multiple_due_windows_use_consistent_calendar(client):
    http,call,j=client
    first=call("create",day="2025-12-22",text="第一周")
    call("create",day="2026-01-01",text="第二周")
    call("model_route",routes=call("models")["routes"],enabled=False)
    j.check_calendar(date(2026,1,5))
    assert len(call("reports"))==2
    assert {r['period'] for r in call('periods')}=={"month","quarter","half","year"}
    assert j.check_calendar(date(2026,1,5))["reports"]==[]
    assert len(call('periods'))==4
    assert call("receipts")==[]
    assert call('mobile_status')["enabled"] is False
    assert http.post("/api/mobile_pair",json={"write":True}).status_code==400
    assert not any(r['authorized'] for r in call('channels').values())
    assert j.db.verify()['reports']==6


def test_rehearsal_requires_demo_and_separates_sample_from_user(tmp_path):
    with pytest.raises(ValueError):
        create_app(tmp_path/'bad',tour=True)
    path=tmp_path/'test'
    for _ in range(2):
        app=create_app(path,demo=True,tour=True,worker=False)
        with TestClient(app,base_url=HOST,client=("127.0.0.1",42113)):
            j=app.state.journal
            assert j.db.is_demo() and j.archive.search()
            assert len(j.archive.search())==52
            assert len(j.projects.state()["projects"])==3
            assert len(j.periods.list_reports())==5 and len(j.weekly.list_reports())==1
            assert j.db.verify()["reports"]==6


def test_same_published_snapshot_after_reverting_best_is_not_republished(client):
    http,call,j=client
    e=call("create",day="2026-06-01",text="A")
    call("settings_save",desktop=True)
    def generate(published):
        week=call("generate",start="2026-06-01",end="2026-06-07",publish=published)
        month=call("period_generate",period="month",end="2026-06-30",publish=published)
        return week["id"], month["id"]
    first=generate(True)
    call("best",entry_id=e["id"],best=True)
    intermediate=generate(False)
    assert all(x!=y for x,y in zip(first,intermediate))
    call("best",entry_id=e["id"],best=False)
    again=generate(True)
    assert again==first
    assert len(call("receipts"))==2
    assert len(call("reports"))==len(call("periods"))==2


def test_week_changes_include_corrected_history(client):
    http,call,j=client
    old=call("create",day="2026-05-13",text="first")
    call("create",day="2026-06-01",text="second")
    before=call("generate",start="2026-06-01",end="2026-06-07")
    call("edit",day="2026-05-13",entry_id=old["id"],revision=1,text="updated")
    after=call("generate",start="2026-06-01",end="2026-06-07")
    assert after["version"]==before["version"]+1
    assert after["revision_diff"]["changed"]==[old["id"]]
    assert call("evidence",report_id=before["id"],entry_id=old["id"],revision=1)["text"]=="first"


@pytest.mark.parametrize(("directory","demo","tour"),[
    ("tour",False,False), ("tour",True,False), ("demo",True,True),
    ("data",True,True), ("demo",False,False), ("data",True,False)
])
def test_default_archive_names_cannot_switch_modes_before_first_start(tmp_path,monkeypatch,directory,demo,tour):
    from keepawin import app
    monkeypatch.setattr(app,"ROOT",tmp_path)
    target=tmp_path/".local"/directory
    with pytest.raises(ValueError,match="invalid_archive_mode"):
        app.create_app(target,demo=demo,tour=tour,worker=False)
    assert not target.exists()


def test_first_release_has_no_revision_baseline(client):
    http,call,j=client
    row=call("create",day="2026-02-02",text="第一次记录")
    def both():
        return [
            call("generate",start="2026-02-02",end="2026-02-08"),
            call("period_generate",period="year",end="2026-02-08"),
        ]
    first=both()
    for report in first:
        assert report["revision_diff"] == {"added":[],"removed":[],"changed":[]}
    call("edit",entry_id=row['id'],revision=1,text="第一次修订",day=row["day"])
    for report in both():
        assert report["revision_diff"] == {"added":[],"removed":[],"changed":[row["id"]]}
    assert not call("report",report_id=first[0]['id'])["revision_diff"]["added"]
