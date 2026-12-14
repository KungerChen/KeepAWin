import copy
import json
from pathlib import Path
from unittest.mock import Mock

import pytest

from keepawin import llm, tuning


FREE = dict(ram_free_mb=4510, vram_free_mb=11100)


def profile(**config):
    return dict(id="user", name="custom", config=config)


def report(config, *, failed=0, review=False):
    config = llm.normalize_config(config)
    caps = dict(model=config["model"], engine=llm.ENGINE, weights=llm.WEIGHTS[config["model"]])
    scores = dict(category=dict(correct=5, graded=5), status=dict(correct=4, graded=5))
    metrics = dict(n=5, failed=failed, skipped=0, first_format_rate=1, first_attempts=5,
                   plan_as_done=0, scores=scores)
    return dict(review=review, split="special", dataset_sha256="abc", load_label="daily",
                runs=[dict(config=config, capabilities=caps, metrics=metrics, summary={})])


@pytest.fixture
def compare(monkeypatch):
    monkeypatch.setattr(tuning.hardware, "snapshot", Mock(side_effect=AssertionError))
    monkeypatch.setattr(llm.LocalAI, "analyze", Mock(side_effect=AssertionError))
    monkeypatch.setattr(llm.LocalAI, "capabilities", Mock(return_value=dict(available=True, missing=[])))

    def run(profiles, reports, metrics=FREE):
        files = []
        for i, data in enumerate(reports):
            file = Mock()
            file.name = f"{i}.json"
            file.read_text.return_value = json.dumps(data)
            files.append(file)
        monkeypatch.setattr(Path, "glob", lambda *_: files)
        return tuning.recommend(".", profiles, metrics)
    return run


def test_explicit_alternative_keeps_source_and_quality_separate(compare):
    profiles = [profile()]
    untouched = copy.deepcopy(profiles)
    result = compare(profiles, [report({}), report(dict(prompt="v2"))])
    assert result["requires_confirmation"]
    assert profiles == untouched
    chosen = result["recommended"]
    assert chosen["profile_id"] == "user"
    assert chosen["changes"] == {"prompt": "v2"}
    assert chosen["quality"] == "sampled"
    assert "status_mismatch" in chosen["reasons"]
    assert result["reason"] == "sampled_only"
    assert result["candidates"][0]["changes"] == {}
    assert result["candidates"][0]["config"]["prompt"] == "v1"


def test_failures_preserved_even_if_another_run_succeeded(compare):
    result = compare([profile()], [report({}), report({}, failed=1)])
    original = result["candidates"][0]
    assert original["action"] == "failed"
    assert len(original["evidence"]) == 2
    assert result["recommended"] is None


def test_no_cross_profile_evidence(compare):
    wrong = report({})
    wrong["runs"][0]["capabilities"]["engine"] = "other"
    result = compare([profile()], [wrong, report(dict(threads=8)), report({}, review=True)])
    assert result["recommended"] is None
    assert all(c["quality"] == "untested" for c in result["candidates"])


def test_offload_steps_timeout_and_ram(compare):
    base = dict(model="qwen4", cpu_moe=10)
    evidence = report(dict(base, timeout=150, prompt="v2"))
    result = compare([profile(**base)], [evidence])
    assert result["recommended"]["changes"] == dict(timeout=150, prompt="v2")
    assert result["candidates"][0]["quality"] == "untested"
    assert any(c["config"]["cpu_moe"] == 9 for c in result["candidates"])
    assert any(c["config"]["context"] == 8192 and "ram_free_mb" in c["reasons"]
               for c in result["candidates"])
    for pressure in [dict(vram_free_mb=1), dict(ram_free_mb=1), dict(sustained_paging=True)]:
        blocked = compare([profile(**base)], [evidence], dict(FREE, **pressure))
        assert blocked["recommended"] is None
        assert blocked["reason"] == "defer"


def test_missing_files(compare):
    llm.LocalAI.capabilities.return_value = dict(available=False, missing=["engine"])
    result = compare([profile()], [report({})])
    assert result["recommended"] is None
    assert "missing_files" in result["candidates"][0]["reasons"]


def test_holdout_quality_is_independent_of_format(compare):
    data = report({})
    run = data["runs"][0]
    run["metrics"].update(n=100, first_attempts=100)
    run["holdout"] = dict(n=70, scores=dict(category=dict(correct=63, graded=70)),
                          plan_as_done=0, tag_micro_f1=.8)
    assert compare([profile()], [data])["recommended"] is None
    run["holdout"]["tag_micro_f1"] = .85
    assert compare([profile()], [data])["reason"] == "quality_metrics_met"
