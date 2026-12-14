"""Offline tests reuse frozen synthetic evidence. No engine calls."""
import json
from copy import deepcopy

from checks.phase9 import CASES, compare, rollback_check, digest


def read(name):
    # Only the frozen synthetic cases and the fields used by these checks are shipped.
    return json.loads(CASES.with_name("phase9.json").read_text(encoding="utf8"))[name]


def frozen():
    return [read(f"trial-{i}") for i in range(1, 7)], read("plan")


def test_pre_registered_conditions_and_identity():
    runs, plan = frozen()
    assert plan["configs"]["B"] == dict(plan["configs"]["A"], batch=512)
    assert plan["configs"]["A"]["batch"] == 256
    assert plan["order"] == "ABABAB"
    assert plan["frozen_at"] <= runs[0]["start"]
    for previous, current in zip(runs, runs[1:]):
        assert previous["end"] <= current["start"]
    assert all(r["panel"] == plan["panel"] and r["plan_digest"] == digest(plan) for r in runs)
    assert all(r["released"] for r in runs)


def test_regression_math_and_no_automatic_adoption():
    runs, plan = frozen()
    result = compare(runs, plan)
    assert not result["adopt"]
    assert "manual_blind_review_pending" in result["reasons"]
    if "status" in result:
        assert result["status"]["net"] == sum(result["B"]["status"]) - sum(result["A"]["status"])
    changed = deepcopy(runs)
    changed[2]["panel"][0] = "different"
    assert "incomplete_or_unmatched" in compare(changed, plan)["reasons"]
    assert "incomplete_or_unmatched" in compare(runs[:4], plan)["reasons"]
    changed = deepcopy(runs)
    changed[3]["blocked"] = "resource_deferred"
    assert "incomplete_run" in compare(changed, plan)["reasons"]


def test_encrypted_rollback(tmp_path, monkeypatch):
    # CI may have no local weights. Only exercise persistence and routing here.
    from checks.phase9 import Replay
    monkeypatch.setattr(Replay, "capabilities", lambda self, cfg: {"available": True})
    result = rollback_check(tmp_path, *frozen())
    assert result["checks_passed"]
    assert result["before"] == result["during"] == result["restored"]
    assert result["versions"] == [1, 2, 3]


def test_frozen_aggregate_and_extracts():
    from checks.phase9 import blind, benchmark
    runs, plan = frozen()
    aggregate = read("comparison")
    for key, value in compare(runs, plan).items():
        assert aggregate[key] == value
    assert blind(runs) == read("blind")
    data = benchmark.dataset(CASES, "holdout")
    assert data["sha256"] == plan["dataset_sha256"]
    cases = {item["id"]: item["text"] for item in data["cases"]}
    for run in runs:
        assert all(q["quote"] in cases[run["panel"][int(q["id"])]] for q in run["quotes"])
        assert all(row["attempts"][0]["cold"] is (i == 0) for i, row in enumerate(run["rows"]))
