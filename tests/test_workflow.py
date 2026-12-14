from datetime import date
from threading import Event

from fastapi.testclient import TestClient
import pytest

from keepawin.app import create_app, exclusive
from keepawin.llm import AIError
from keepawin.service import Journal

BASE = "http://127.0.0.1:8789"
START = "2026-12-28"
END = "2027-01-03"

class Controlled:
    def __init__(self):
        self.received=[]
        self.unavailable=False
        self.close_count=0

    def capabilities(self,config,**kwargs):
        return {"available":not self.unavailable}

    def close(self):
        self.close_count+=1

    def analyze(self,text,categories,config,*,review=False):
        self.received.append((text,review,config["model"]))
        if self.unavailable:
            raise AIError("resource_deferred")
        return dict(title=text[:20],category="工作事业" if review else "学习成长",
                    subcategory="",tags=[],kind="试验",value=text,evidence=text,
                    uncertainty="",status="计划" if text.startswith("准备") else "已完成")

    def summarize(self,sources,config):
        return dict(items=[dict(id=s["id"],quote=s["text"]) for s in sources[:2]])


@pytest.fixture
def journal(tmp_path):
    j=Journal(tmp_path, BASE, ai=Controlled())
    j.initialize()
    yield j
    j.close()


def test_model_registry_and_rollback_preserve_history(journal):
    j=journal
    a=j.analysis
    source=j.archive.create("已完成一项分析",START)
    assert a.run_one()
    ident=source["id"]
    version1=a.history(ident)
    assert len(version1)==1 and version1[0]["config_id"]=="9b"
    profile=a.add("local review",{"model":"qwen4","cpu_moe":10,"prompt":"v2"})
    routes={"daily":profile["id"],"review":"qwen4","report":"9b"}
    a.route(routes,True)
    assert a.history(ident)==version1
    with pytest.raises(ValueError):
        a.remove(profile["id"])
    a.reanalyze([ident,ident])
    assert a.run_one() and not a.run_one()
    assert len(a.history(ident))==2
    assert a.history(ident)[0]["provenance"]["settings"]["model"]=="qwen4"
    assert a.rollback()["routes"]["daily"]=="9b"
    a.remove(profile["id"])
    assert a.history(ident)[0]["config_id"]==profile["id"]
    assert a.rollback()["routes"]==routes
    assert j.archive.get(ident)["text"]==source["text"]
    with pytest.raises(AIError):
        a.add("external",{"url":"https://example.invalid"})
    with pytest.raises(ValueError):
        a.route({"daily":"9b"},True)


def test_process_and_rollback_on_bad_model(journal):
    j=journal
    a=j.analysis
    row=j.archive.create("测试中文原文",START)
    j.ai.unavailable=True
    assert a.run_one()
    assert a.entries()[0]["job"]=="pending"
    assert not a.history(row["id"])
    with pytest.raises(ValueError):
        a.route(a.models()["routes"],True)
    j.ai.unavailable=False
    a.route(a.models()["routes"],True)
    assert j.process()
    assert a.entries()[0]["job"]=="done"
    a.route(a.models()["routes"],False)
    assert not j.process()
    assert j.ai.close_count==1


def test_midflight_change_does_not_apply_previous_route(journal):
    j=journal
    a=j.analysis
    entry=j.archive.create("已完成跑步",START)
    original=j.ai.analyze
    def change(*args,**kwargs):
        a.route({"daily":"qwen4","review":"qwen4","report":"9b"},True)
        return original(*args,**kwargs)
    j.ai.analyze=change
    a.run_one()
    assert not a.history(entry["id"])
    j.ai.analyze=original
    assert a.run_one()
    assert a.history(entry["id"])[0]["config_id"]=="qwen4"


def test_weekly_and_recovery_through_http(tmp_path):
    ai=Controlled()
    app=create_app(tmp_path/"a",ai=ai,worker=False)
    with TestClient(app,base_url=BASE,client=("127.0.0.1",50001)) as c:
        c.headers.update({'X-KeepAWin':c.get("/api/session").json()["token"]})
        def post(action_name, **params):
            r=c.post("/api/"+action_name,json=params)
            assert r.status_code==200,(action_name,r.text)
            return r.json()
        j=app.state.journal
        assert post("draft") is None
        assert post("models")["enabled"] is True
        assert post("settings")["email"] is False
        assert c.post("/api/review",json={"start":START,"end":"2027-01-04"}).status_code==400
        entry=post("create",text="完成项目评审",day=START)
        assert ai.received==[]
        assert j.process()
        post("model_route",routes={"daily":"9b","report":"9b","review":"qwen4"},enabled=True)
        post("review",start=START,end=END)
        assert j.process()
        assert ai.received==[("完成项目评审",False,"9b"),("完成项目评审",True,"qwen4")]
        diff=next(d for d in post("differences") if d["field"]=="category")
        assert post("arbitrate",difference_id=diff["id"])["arbitration"]
        post("resolve",difference_id=diff["id"],action="accept")
        assert post("entries")[0]["locks"]["category"]=="工作事业"
        original=post("generate",start=START,end=END,publish=True)
        assert j.process()
        report=post("report",report_id=str(original["id"]))
        assert report["summarized"] and report["quotes"][0]["quote"]==entry["text"]
        assert report["view"]["period"]["stats"]["items"]==1
        post("resolve",difference_id=diff["id"],action="undo")
        post("edit",entry_id=entry["id"],revision=1,text="修改后的内容",day=START)
        assert post("report",report_id=report["id"])["stale"]
        assert post("evidence",entry_id=entry["id"],revision=1,report_id=report["id"])["text"]==entry["text"]
        rev=post("generate",start=START,end=END,publish=False)
        assert rev["version"]==2 and rev["state"]=="draft"
        assert post("publish",report_id=rev["id"])["state"]=="published"
        assert post("receipts")==[]
        saved=post("backup",recovery="unshared example passphrase")
        assert post("preview",name=saved["name"],recovery="unshared example passphrase")["reports"]==2


def test_instance_lock(tmp_path):
    with exclusive(tmp_path):
        with pytest.raises(RuntimeError):
            with exclusive(tmp_path):
                pytest.fail("second writer")
    with exclusive(tmp_path):
        pass


def test_demo_sealed(tmp_path):
    app=create_app(tmp_path,ai=Controlled(),demo=True,worker=False)
    with TestClient(app,base_url=BASE,client=("127.0.0.1",50001)) as c:
        token=c.get("/api/session").json()
        assert token["demo"]
        c.headers["X-KeepAWin"]=token["token"]
        assert c.post("/api/test_email",json={}).status_code==400
        assert len(c.post("/api/entries",json={}).json())==7
        with pytest.raises(RuntimeError):
            with TestClient(create_app(tmp_path,worker=False)):
                pytest.fail("demo reopened as personal")


def test_application_save_while_inference_is_blocked(tmp_path):
    ai=Controlled()
    started, finish=Event(), Event()
    original=ai.analyze
    def slow(*args,**kwargs):
        started.set()
        assert finish.wait(10)
        return original(*args,**kwargs)
    ai.analyze=slow
    app=create_app(tmp_path,worker=True,ai=ai)
    with TestClient(app,base_url=BASE,client=("127.0.0.1",50001)) as c:
        c.headers["X-KeepAWin"]=c.get("/api/session").json()["token"]
        try:
            assert c.post("/api/create",json={"text":"第一件事"}).is_success
            assert started.wait(5)
            assert c.post("/api/create",json={"text":"第二件事"}).is_success
            assert len(c.post("/api/entries",json={}).json())==2
        finally:
            finish.set()
    assert not app.state.journal.last_errors


def test_offline_calendar_and_summary_retry(journal):
    j=journal
    j.archive.create("准备下周处理",START)
    j.analysis.route(j.analysis.models()["routes"],False)
    due=j.check_calendar(date(2027,1,4))["reports"]
    assert len(due)==1
    source=j.report(j.weekly.list_reports()[0]["id"])
    assert source["view"]["period"]["stats"]["unreviewed"]==1
    assert not j.process()
    assert not j.check_calendar(date(2027,1,4))["reports"]
    j.analysis.route(j.analysis.models()["routes"],True)
    assert j.process() and j.process()
    assert j.check_calendar(date(2027,1,4))["reports"]
    revised=j.weekly.list_reports()[0]
    assert revised["state"]=="draft"
    assert j.report(source["id"])["stale"]
    assert revised["view"]["period"]["stats"]["by_status"]["计划"]==1
    assert j._summarize_one()
    original=j.ai.summarize
    j.ai.summarize=lambda *args: {"items":[{"id":"no-source","quote":"forged"}]}
    assert not j._summarize_one()
    assert not j._summarize_one()
    unavailable=j.report(revised["id"])
    assert not unavailable["quotes"] and unavailable["summary_state"]=="failed"
    j.retry_summary(revised["id"])
    j.ai.summarize=original
    assert j._summarize_one()
    assert j.report(revised["id"])["summarized"]
    assert not j.notifications.list_notifications()


def test_weekly_ready_before_calendar_publication(journal):
    j=journal
    j.archive.create("项目评审",START)
    current=date(2027,1,4)
    assert j.check_calendar(current)["reports"]
    assert j.weekly.list_reports()==[]
    assert j.process()
    assert j.process()
    j.check_calendar(current)
    reports=j.weekly.list_reports()
    assert len(reports)==1
    assert reports[0]["state"]=="published"
    assert not reports[0]["view"]["period"]["stats"]["unreviewed"]


def test_invalid_input_never_exposes_sensitive_body(tmp_path):
    private='unshared-test-secret'
    app=create_app(tmp_path,ai=Controlled(),worker=False)
    with TestClient(app,base_url=BASE,client=("127.0.0.1",50001)) as c:
        c.headers["X-KeepAWin"]=c.get("/api/session").json()["token"]
        for route,payload in [
            ("settings_save",{"host":"127.0.0.1","username":"person","password":private,"port":-20}),
            ("capabilities",{"profile_id":private}),
            ("restore",{"name":"../"+private,"recovery":private,"confirmed":True}),
            ("model_add",{"name":"external","config":{"token":private,"url":"https://example.invalid"}}),
            ("export",{"fmt":"csv","confirmed":1,"password":private}),
        ]:
            r=c.post("/api/"+route,json=payload)
            assert not r.is_success and private not in r.text


def test_two_days_same_id_conflict_and_frozen_report(journal):
    a=journal.archive
    a.create("同一条",START,request_id="same-request")
    with pytest.raises(ValueError):
        a.create("同一条",END,request_id="same-request")
    v1=journal.generate(START,END)
    row=a.search()[0]
    a.edit(row["id"],1,"新版本",END)
    v2=journal.generate(START,END)
    assert v1['id']!=v2['id']
    assert journal.weekly.report_evidence(v1["id"],row['id'],1)['text']=="同一条"
    assert journal.weekly.report_evidence(v2["id"],row['id'],2)['text']=="新版本"


def test_old_model_failure_cannot_consume_new_profile_attempts(journal):
    j=journal
    row=j.archive.create("完成学习",START)
    with j.db.transaction(write=True) as c:
        c.execute("UPDATE jobs SET attempts=2 WHERE entry_id=?", (row["id"],))
    original=j.ai.analyze
    def switch_and_fail(*args,**kwargs):
        j.analysis.route({"daily":"qwen4","review":"9b","report":"9b"},True)
        raise AIError("format_invalid")
    j.ai.analyze=switch_and_fail
    assert j.analysis.run_one()
    j.ai.analyze=original
    assert j.analysis.entries()[0]["job"]=="pending"
    assert j.analysis.run_one()
    assert j.analysis.history(row["id"])[0]["config_id"]=="qwen4"


def test_late_summary_does_not_write_after_profile_change(journal):
    j=journal
    j.archive.create("完成一份资料",START)
    j.analysis.run_one()
    first=j.generate(START,END)
    original=j.ai.summarize
    def change(*args,**kwargs):
        j.analysis.route({"daily":"9b","review":"9b","report":"qwen4"},True)
        return original(*args,**kwargs)
    j.ai.summarize=change
    j._summarize_one()
    got=j.report(first["id"])
    assert got["summary_state"]=="pending" and not got["quotes"]
    j.ai.summarize=original
    assert j._summarize_one()
    assert j.report(first["id"])["summarized"]


def test_late_summary_does_not_attach_to_stale_snapshot(journal):
    j=journal
    entry=j.archive.create("原版本",START)
    j.analysis.run_one()
    first=j.generate(START,END)
    original=j.ai.summarize
    def change(*args,**kwargs):
        j.archive.edit(entry["id"],1,"新版本",START)
        return original(*args,**kwargs)
    j.ai.summarize=change
    j._summarize_one()
    result=j.report(first["id"])
    assert result["stale"] and not result['summarized']
    assert result["summary_state"]=="superseded"


def test_embedded_completion_in_an_unstarted_plan_is_never_counted_done(journal):
    j=journal
    sample="计划先核实是否已经完成了联调，今天尚未开始。"
    j.archive.create(sample, START)
    analyze=j.ai.analyze
    j.ai.analyze=lambda *a,**kw: dict(analyze(*a,**kw),status="已完成")
    assert j.analysis.run_one()
    report=j.generate(START,END)
    assert report["view"]["period"]["stats"]["by_status"]["已完成"]==0
    assert j.analysis.entries()[0]["error"]=="status_conflict"


def test_genuine_mixed_fact_is_not_rejected(journal):
    j=journal
    j.archive.create("完成了工作汇报，但下个项目尚未开始。",START)
    j.analysis.run_one()
    assert j.analysis.entries()[0]["job"]=="done"


def test_demo_cannot_be_activated_as_live_after_restore(tmp_path):
    directory=tmp_path/"demo"
    app=create_app(directory,worker=False,demo=True)
    with TestClient(app,base_url=BASE,client=("127.0.0.1",50001)):
        j=app.state.journal
        phrase="temporary isolated recovery 123"
        saved=j.backups.create(phrase)
        j.backups.preview(saved["name"],phrase)
        restored=j.backups.restore(saved["name"],phrase,True)
    with pytest.raises(RuntimeError,match="archive_mode_mismatch"):
        with TestClient(create_app(restored["path"],worker=False),base_url=BASE,client=("127.0.0.1",50001)):
            pytest.fail("restored demo must not become a personal archive")


def test_report_publish_is_atomic_with_outbox_and_skips_empty_week(journal,monkeypatch):
    j=journal
    j.preferences.save(desktop=True)
    def interrupted(*args):
        raise RuntimeError("abrupt exit")
    j.archive.create("整理了项目文档",START)
    with monkeypatch.context() as m:
        m.setattr(j.preferences,"on_published",interrupted)
        with pytest.raises(RuntimeError,match="abrupt exit"):
            j.generate(START,END,publish=True)
        assert not j.notifications.list_notifications()
        assert not j.weekly.list_reports()
    first=j.generate(START,END,publish=True)
    assert j.generate(START,END,publish=True)["id"]==first["id"]
    j.generate("2027-01-04","2027-01-10",publish=True)
    assert len(j.notifications.list_notifications())==1
    assert j.notifications.list_notifications()[0]["state"]=="queued"


def test_reported_first_action_can_be_followed_by_tomorrow_plan(journal):
    j=journal
    j.archive.create("下午整理了两箱文件，明天再搬到书房。",START)
    assert j.analysis.run_one()
    assert j.analysis.entries()[0]["job"]=="done"

@pytest.mark.parametrize("text", ["明天再去提交报告。","准备做一次试验，今天还没开始。","核对是否已经完成了手续。"])
def test_future_or_quoted_status_cannot_establish_completion(text):
    from keepawin.llm import completion_conflict
    assert completion_conflict(text)


def test_review_provenance_and_stale_route_rejection(journal):
    j=journal
    entry=j.archive.create("完成了项目评审",START)
    j.analysis.run_one()
    j.review(START,END)
    def change(text):
        result=j.blind_review(text)
        j.analysis.route({"daily":"9b","review":"9b","report":"9b"},True)
        return result
    assert j.weekly.run_reviews(change,limit=1)=={"retry":1}
    assert not j.weekly.list_differences()
    with j.db.transaction(write=True) as c:
        c.execute("UPDATE weekly_reviews SET next_at='2000-01-01' WHERE entry_id=?",(entry["id"],))
    assert j.weekly.run_reviews(j.blind_review,limit=1)=={"reviewed":1}
    with j.db.transaction() as c:
        row=c.execute("SELECT json_extract(result_json,'$._origin.profile') FROM weekly_reviews").fetchone()
        assert row[0]=="9b"


def test_review_can_only_fallback_on_missing_local_weights(journal):
    j=journal
    analyze=j.ai.analyze
    def missing(text,categories,config,**kwargs):
        if config['model']=='qwen4':
            raise AIError('missing_files')
        return analyze(text,categories,config,**kwargs)
    j.ai.analyze=missing
    result=j.blind_review("本地测试")
    assert result["_origin"]["fallback_for"]=="qwen4"
    assert result["_origin"]["profile"]=="9b"
    def busy(*args,**kwargs):
        raise AIError('resource_deferred')
    j.ai.analyze=busy
    with pytest.raises(AIError,match="resource_deferred"):
        j.blind_review("不降级")
