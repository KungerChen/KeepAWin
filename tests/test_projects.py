"""Phase 4 acceptance checks with synthetic entries and temporary encrypted archives."""
import json

import pytest

from keepawin.analysis import Analysis
from keepawin.archive import Archive
from keepawin.db import Database
from keepawin.projects import Projects, apply_rules, projects_for_entries


@pytest.fixture
def archive(tmp_path):
    db = Database(tmp_path / "private")
    db.initialize()
    Analysis(db, None).initialize()
    manager = Projects(db)
    manager.initialize()
    manager.initialize()
    return Archive(db), manager


def add(manager, *args, **kwargs):
    preview = manager.preview(*args, **kwargs)
    manager.confirm(preview["token"], True)
    return preview["rule"]


def model(**kwargs):
    return {**dict(category="工作事业", subcategory="项目推进", tags=["CANFD", "琐事", "CAN FD"]), **kwargs}


def run(manager, row, **kwargs):
    pred = model(**kwargs)
    with manager.db.transaction() as c:
        result = apply_rules(c, row["id"], row["revision"], pred)
    assert pred == model(**kwargs)
    return result


def seed_analysis(manager, row, raw):
    with manager.db.transaction(write=True) as c:
        c.execute("""INSERT INTO analyses(entry_id,revision,result_json,active,config_id,created_at)
                     VALUES(?,?,?,1,'9b','2026-01-01')""", (row["id"], row["revision"], json.dumps(raw)))


def test_one_correction_and_project_scope(archive):
    a, p = archive
    first = a.create("拾成开发")
    second = a.create("工作中的开发")
    project = p.save("KeepAWin", ["拾成"])["projects"][0]["id"]
    assert p.suggestions(first["id"])[0]["id"] == project
    assert not p.suggestions(second["id"])
    a.lock(first["id"], "category", "兴趣创造")
    assert p.state()["rules"] == []
    assert run(p, second)[0] == model()
    add(p, "category", "", "兴趣创造", project)
    assert not p.preview("category", "", "健康运动", project)["count"]
    p.link(project, first["id"], 1, "开发启动")
    assert run(p, first)[1]["skipped"][0]["reason"] == "locked"
    a.unlock(first["id"], "category")
    assert run(p, first)[0] == model(category="兴趣创造", subcategory="")
    assert run(p, second)[1]["skipped"][0]["reason"] == "scope"
    assert p.state()["unique_count"] == 1
    assert p.suggestions(a.create("记录开发启动后的进展")["id"])


def test_tags_examples_and_confirmation(archive):
    a, p = archive
    row = a.create("PMP 备考中，记录共模电感与 CANFD")
    seed_analysis(p, row, model())
    preview = p.preview("alias", "canfd", "CAN FD")
    assert preview["count"] == 1
    for flag in [False, 1, "true"]:
        with pytest.raises(ValueError):
            p.confirm(preview["token"], flag)
    assert run(p, row)[0] == model()
    p.confirm(preview["token"], True)
    with pytest.raises(ValueError):
        p.confirm(preview["token"], True)
    add(p, "ban", "琐事")
    add(p, "example", "共模电感", "仅分析完成，不推断验证通过")
    add(p, "category", "PMP 备考", "学习成长")
    pred, trace = run(p, row)
    assert pred == model(tags=["CAN FD"], category="学习成长", subcategory="")
    assert trace["model"]["tags"] == model()["tags"]
    assert trace["examples"][0]["match"] == "共模电感"
    assert a.get(row["id"])["text"] == row["text"]
    a.lock(row["id"], "tags", ["自定"])
    assert run(p, row)[0]["tags"] == model()["tags"]
    assert a.get(row["id"])["locks"]["tags"] == ["自定"]


def test_preview_expiry_and_conflict_preserve_existing(archive):
    a, p = archive
    draft = p.preview("category", "验证", "学习成长")
    row = a.create("验证方向")
    with pytest.raises(ValueError, match="重新预览"):
        p.confirm(draft["token"], True)
    seed_analysis(p, row, model(category="财务管理", subcategory="储蓄"))
    add(p, "category", "验证", "学习成长")
    ids = []
    for name in ["A", "B"]:
        project = p.save(name)["history"][0]["after"]["id"]
        ids.append(project)
        p.link(project, row["id"], 1)
    add(p, "category", "", "兴趣创造", ids[0], "个人开发")
    assert run(p, row)[0]["category"] == "兴趣创造"
    preview = p.preview("category", "", "健康运动", ids[1])
    assert preview["conflicts"][0]["reason"] == "个人开发"
    p.confirm(preview["token"], True)
    pred, trace = run(p, row)
    assert len(trace["conflicts"][0]["rules"]) == 2
    assert pred == model(category="财务管理", subcategory="储蓄")
    add(p, "alias", "CANFD", "CAN FD")
    add(p, "ban", "CANFD")
    assert run(p, row)[0]["tags"] == model()["tags"]


def test_rules_migration_toggle_and_history(archive, tmp_path):
    a, p = archive
    row = a.create("PMP")
    seed_analysis(p, row, model())
    project = p.save("学习")["projects"][0]["id"]
    p.link(project, row["id"], 1, "报名")
    rule = add(p, "category", "PMP", "学习成长")
    assert run(p, row)[0]["category"] == "学习成长"
    p.toggle(rule["id"], 1, False, True)
    with pytest.raises(ValueError):
        p.toggle(rule["id"], 1, True, True)
    assert run(p, row)[0] == model()
    add(p, "category", "PMP", "兴趣创造", rule_id=rule["id"])
    assert p.state()["rules"][0]["version"] == 3
    with p.db.transaction() as c:
        assert json.loads(c.execute("SELECT result_json FROM analyses").fetchone()[0]) == model()
    target = tmp_path / "copy"
    path = tmp_path / "portable.kaw"
    p.db.backup(path, "synthetic test only")
    Database.restore(path, "synthetic test only", target)
    db = Database(target)
    db.initialize()
    restored = Projects(db)
    assert restored.state() == p.state()
    assert restored.timeline(project) == p.timeline(project)
    assert run(restored, row)[0]["category"] == "兴趣创造"


def test_timeline_revisions_and_merge(archive):
    a, p = archive
    early = a.create("确定验证方向", day="2026-01-08")
    late = a.create("验证通过", day="2026-06-30")
    x = p.save("X", ["甲"])["projects"][0]["id"]
    y = p.save("Y")["history"][0]["after"]["id"]
    with pytest.raises(ValueError):
        p.save("x")
    p.link(x, late["id"], 1, "通过")
    p.link(x, early["id"], 1, "方向")
    state = p.link(y, early["id"], 1, "冲突")
    assert state["unique_count"] == 2
    assert [r["stage"] for r in p.timeline(x)["entries"]] == ["方向", "通过"]
    with pytest.raises(ValueError):
        p.merge(x, y, True)
    assert p.state() == state
    assert p.remove(y, early["id"], 1)["history"][0]["before"]["stage"] == "冲突"
    add(p, "category", "", "学习成长", x)
    merged = p.merge(x, y, True)
    assert not merged["rules"][0]["enabled"]
    assert merged["projects"][0]["aliases"] == ["X", "甲"]
    assert len(p.timeline(y)["entries"]) == 2
    a.edit(early["id"], 1, "修订后待核对", early["day"])
    with pytest.raises(ValueError):
        p.link(y, early["id"], 1, "错误")
    with p.db.transaction() as c:
        links = projects_for_entries(c)
    assert links[early["id"]][0]["stale"] and not links[early["id"]][0]["stage"]
    assert links[late["id"]][0]["stage"] == "通过"
    a.delete(late["id"], 1)
    assert p.state()["unique_count"] == 1



class LocalPrediction:
    def capabilities(self, config, **kwargs):
        return {"available": True}

    def analyze(self, text, categories, config):
        return model(title="已完成学习", category="学习成长", subcategory="阅读", tags=["阅读", "备考"],
                     status="已完成", kind="学习", value=text, evidence=text, uncertainty="")


def test_worker_replay_across_model_changes_with_category_locks(archive):
    a, p = archive
    analysis = Analysis(p.db, LocalPrediction())
    eid = a.create("已完成阅读和练习")["id"]
    project = p.save("学习应用")["projects"][0]["id"]
    p.link(project, eid, 1, "练习")
    assert analysis.run_one()
    initial = analysis.history(eid)
    rule = add(p, "category", "", "兴趣创造", project)
    ban = add(p, "ban", "备考", project_id=project)
    assert analysis.history(eid) == initial and not analysis.run_one()

    def replay():
        assert analysis.reanalyze([eid]) == {"queued": 1}
        assert analysis.run_one() and not analysis.run_one()
        return analysis.entries()[0]

    analysis.route({"daily": "qwen4", "review": "qwen4", "report": "9b"}, True)
    row = replay()
    assert (row["resolved_category"], row["resolved_subcategory"]) == ("兴趣创造", None)
    assert row["analysis"]["tags"] == ["阅读"]
    trace = analysis.history(eid)[0]["provenance"]["rules"]
    assert {r["id"] for r in trace["applied"]} == {rule["id"], ban["id"]}
    a.lock(eid, "subcategory", "个人项目")
    assert analysis.rollback()["routes"]["daily"] == "9b"
    add(p, "category", "练习", "工作事业", project, rule_id=rule["id"])
    row = replay()
    assert (row["resolved_category"], row["resolved_subcategory"]) == ("兴趣创造", "个人项目")
    assert row["locks"] == {"subcategory": "个人项目"}
    a.lock(eid, "category", "兴趣创造")
    assert replay()["locks"] == {"category": "兴趣创造", "subcategory": "个人项目"}
    a.unlock(eid, "subcategory")
    assert replay()["resolved_category"] == "兴趣创造"
    a.unlock(eid, "category")
    assert replay()["resolved_category"] == "工作事业"
    p.toggle(rule["id"], 2, False, True)
    p.toggle(ban["id"], 1, False, True)
    row = replay()
    assert row["resolved_category"] == "学习成长"
    assert row["analysis"]["tags"] == ["阅读", "备考"]
    assert analysis.history(eid)[-1]["result"] == initial[0]["result"]
    prior = next(h["before"] for h in p.state()["history"] if h["action"] == "rule" and
                 h["after"]["id"] == rule["id"] and h["after"]["version"] == 2)
    add(p, prior["kind"], prior["match"], prior["value"], prior["project_id"], rule_id=prior["id"])
    assert replay()["resolved_category"] == "兴趣创造"
    assert a.get(eid)["text"] == "已完成阅读和练习"



def test_existing_archive_without_phase_four_tables(tmp_path):
    db = Database(tmp_path / "older")
    db.initialize()
    entry = Archive(db).create("历史记录")
    with db.transaction() as c:
        assert projects_for_entries(c) == {}
        assert apply_rules(c, entry["id"], 1, model()) == (model(), {})


def test_only_confirmed_examples_reach_daily_prompt_and_revocation_discards_inflight(archive):
    a,p=archive
    sample=a.create("读书，整理例题")
    group=p.save("读书笔记")["projects"][0]["id"]
    rule=add(p,"example","例题","写清做到了哪一步",group)
    trial=p.preview("example","读书","还未确认")
    assert trial["token"]
    observed=[]
    class Local(LocalPrediction):
        def analyze(self,text,categories,config,**kw):
            observed.append(kw.get('examples',[]))
            if len(observed)==2:
                p.toggle(rule["id"],1,False,True)
            return super().analyze(text,categories,config)
    worker=Analysis(p.db,Local())
    assert worker.run_one() and observed==[[]]
    p.link(group,sample["id"],1,"整理")
    worker.reanalyze([sample['id']])
    assert worker.run_one()
    assert observed[-1]==[{"match":"例题","value":"写清做到了哪一步"}]
    assert len(worker.history(sample["id"]))==1
    assert worker.run_one() and observed[-1]==[]
    assert len(worker.history(sample["id"]))==2
    assert not worker.run_one()

def test_model_keeps_style_reference_out_of_review_and_source(archive,monkeypatch):
    from keepawin.llm import LocalAI
    model=LocalAI(archive[1].db.data_dir)
    monkeypatch.setattr(model,"_run",lambda c,system,payload,schema,validate:(system,payload))
    examples=[{"match":"薄荷","value":"示例文字与原文不同"}]
    text="给薄荷浇水。"
    args=(text,{"生活改善":[]},{"model":"9b","prompt":"v2"})
    system,payload=model.analyze(*args,examples=examples)
    assert payload["text"]==text and payload["examples"]==examples
    assert examples[0]["value"] not in system
    assert "examples" not in model.analyze(*args,review=True,examples=examples)[1]
    assert "examples" not in model.analyze(*args)[1]
