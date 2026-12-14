"""One offline, synthetic phase 9 batch-size comparison. Never sets app defaults."""
from datetime import date, datetime, timezone
import hashlib
import json
from pathlib import Path
import shutil
from statistics import median
from tempfile import TemporaryDirectory
import time

import psutil

from keepawin import benchmark, hardware, llm
from keepawin.analysis import BUILTINS, FILES
from keepawin.projects import Projects
from keepawin.service import Journal

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "docs/evidence"
CASES = ROOT / "tests/fixtures/achievement-100.json"
PANEL = ("K001", "K009", "K015", "K027", "K058", "K059", "K077", "K008")
BUDGET_S = 540


def digest(data):
    return hashlib.sha256(json.dumps(data, ensure_ascii=False, sort_keys=True).encode()).hexdigest()


def stamp():
    return datetime.now(timezone.utc).isoformat()


def record(name, data):
    OUT.mkdir(parents=True, exist_ok=True)
    with (OUT / f"phase9-{name}.json").open("x", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=2)


def servers():
    return [p.pid for p in psutil.process_iter(["name"]) if (p.info["name"] or "").lower() == "llama-server.exe"]


def prepare():
    data = benchmark.dataset(CASES, "holdout")
    indexed = {c["id"]: c for c in data["cases"]}
    data["cases"] = [indexed[i] for i in PANEL]
    baseline = llm.normalize_config(BUILTINS["9b"][1])
    if baseline["batch"] != 256 or baseline["prompt"] != "v2":
        raise ValueError("baseline_changed")
    variant = llm.normalize_config(dict(baseline, batch=512))
    model = llm.WEIGHTS["9b"][0]
    source = ROOT / ".local/models" / model
    with source.open("rb") as f:
        header = f.read(8192)
    if b"apache-2.0" not in header or source.stat().st_size != FILES[model]["bytes"]:
        raise ValueError("source_changed")
    folder = ROOT / ".local/engine" / llm.ENGINE
    tools = {name: (folder / (name + ".exe")).is_file() for name in
             ("llama-server", "llama-imatrix", "llama-quantize")}
    tools.update({name: bool(shutil.which(name)) for name in ("ollama", "lms", "strata")})
    plan = dict(frozen_at=stamp(), order="ABABAB", panel=PANEL, dataset_sha256=data["sha256"],
                previous="labels-100-release.json", prior_holdout_status="57/70", prior_cold_s=3.595,
                regression_failures=["K015", "K027", "K058", "K059", "K077"],
                debug_used=False, scope="previously observed synthetic regression subset",
                configs=dict(A=baseline, B=variant), model=FILES[model], license_metadata="apache-2.0",
                engine=llm.ENGINE, tools=tools, source_check="checks.verify_files",
                expected="larger prefill batch lowers latency to first validated response",
                goals=dict(median_cold_gain=.10, pairs_faster=2, status_net_min=0,
                           category_net_min=0, tag_f1_delta_min=0, plan_as_done=0, failed=0,
                           peak_vram_delta_mb_max=512, max_warm_regression=.10),
                budget=dict(seconds=BUDGET_S, concurrency=1, trials=6, entries_per_trial=len(PANEL),
                            summaries_per_trial=1, download_bytes=0, cost=0, new_weights_bytes=0,
                            reports_mb_max=10, preflight=hardware.budget(baseline)),
                stop=["time_limit", "foreign_server", "unreleased_process", "storage_limit"],
                adoption="none: requires full section 06 and user acceptance")
    return data, plan


class Capture(llm.LocalAI):
    def __init__(self, root, deadline):
        super().__init__(root)
        self.deadline = deadline
        self.answers = []
        self.quotes = []

    def _request(self, c, prompt, payload, schema, deadline):
        return super()._request(c, prompt, payload, schema, min(self.deadline, deadline))

    def analyze(self, *args, **kwargs):
        result = super().analyze(*args, **kwargs)
        self.answers.append(result)
        return result

    def summarize(self, *args, **kwargs):
        result = super().summarize(*args, **kwargs)
        self.quotes = result["items"]
        return result


def experiment():
    data, plan = prepare()
    if servers():
        raise RuntimeError("foreign_server")
    record("plan", plan)
    deadline = time.monotonic() + BUDGET_S
    runs = []
    for i, label in enumerate(plan["order"], 1):
        if servers() or time.monotonic() > deadline - 8:
            break
        if sum(p.stat().st_size for p in OUT.glob("phase9*.json")) > 9 * 2**20:
            break
        ai = Capture(ROOT, deadline)
        started = stamp()
        try:
            run = benchmark.trial(ai, data, plan["configs"][label], retries=0)
        finally:
            ai.close()
        run.update(label=label, start=started, end=stamp(), panel=PANEL, plan_digest=digest(plan),
                   answers=ai.answers, quotes=ai.quotes, released=not servers())
        record(f"trial-{i}", run)
        runs.append(run)
        print(i, label, run["cold_s"], run["warm_median_s"], run["blocked"],
              run["metrics"]["scores"]["status"], run["released"], flush=True)
        if not run["released"]:
            break
    return runs, plan


class Replay(llm.LocalAI):
    """Exercise real encrypted persistence using only the observed first synthetic answer."""
    def __init__(self, responses):
        super().__init__(ROOT)
        self.responses = responses

    def analyze(self, text, categories, config, *, review=False):
        result = self.responses[config["batch"]]
        if result["evidence"] not in text:
            raise ValueError("wrong_source")
        return llm.validate_result(result.copy(), text, categories, config["tags"])


def rollback_check(tmp, runs, plan):
    responses = {plan["configs"][r["label"]]["batch"]: r["answers"][0]
                 for r in runs if r["answers"] and r["rows"][0]["ok"]}
    j = Journal(tmp, "http://127.0.0.1:8789", demo=True, ai=Replay(responses))
    j.initialize()
    try:
        projects = Projects(j.db)
        projects.initialize()
        first = responses[256]["evidence"]
        entry = j.archive.create(first, "2026-12-28")
        if not j.analysis.run_one() or not j.analysis.history(entry["id"]):
            raise RuntimeError("baseline_missing")
        pid = projects.save("Synthetic project")["projects"][0]["id"]
        projects.link(pid, entry["id"], 1, "Synthetic stage")
        report = j.generate(date(2026, 12, 28), date(2027, 1, 3), publish=True)
        if report["state"] != "published":
            raise RuntimeError("unpublished")

        def history():
            with j.db.transaction() as c:
                jobs = [dict(row) for row in c.execute("SELECT * FROM jobs WHERE entry_id=?", (entry["id"],))]
            return dict(analysis=digest(j.analysis.history(entry["id"])), project=digest(projects.timeline(pid)),
                        published_report=digest(j.report(report["id"])), jobs=digest(jobs))

        initial = history()
        before = j.analysis.models()
        variant = j.analysis.add("Batch 512", plan["configs"]["B"])["id"]
        switched = j.analysis.route(dict(before["routes"], daily=variant), True)
        during = history()
        new = j.archive.create(first, "2027-01-04")
        j.analysis.run_one()
        changed = j.analysis.history(new["id"])[0]
        restored = j.analysis.rollback()
        j.analysis.remove(variant)
        after = history()
        final = j.archive.create(first, "2027-01-05")
        j.analysis.run_one()
        unchanged = j.analysis.history(final["id"])[0]
        ok = (initial == during == after and changed["config_id"] == variant
              and unchanged["config_id"] == "9b" and restored["routes"] == before["routes"]
              and j.analysis.selected("daily")[1] == plan["configs"]["A"]
              and changed == j.analysis.history(new["id"])[0])
        return dict(mode="temporary SQLCipher and replayed synthetic predictions", checks_passed=ok,
                    before=initial, during=during, restored=after,
                    versions=[item["version"] for item in (before, switched, restored)],
                    candidate_used=changed["config_id"] == variant, reverted=unchanged["config_id"] == "9b")
    finally:
        j.close()


def compare(runs, plan):
    result = dict(adopt=False, reasons=["full_section_06_not_run", "manual_blind_review_pending"])
    if "".join(r["label"] for r in runs) != plan["order"] or any(
            tuple(r["panel"]) != tuple(plan["panel"]) or r["plan_digest"] != digest(plan) for r in runs):
        result["reasons"].append("incomplete_or_unmatched")
        return result
    if any(not r["released"] or r["blocked"] or r["metrics"]["failed"] or r["summary"].get("error")
           or not r["cold_s"] or not r["warm_median_s"] for r in runs):
        result["reasons"].append("incomplete_run")
        return result
    left, right = runs[::2], runs[1::2]
    limits = plan["goals"]

    def stats(group):
        return dict(cold_s=median(r["cold_s"] for r in group),
                    warm_s=median(r["warm_median_s"] for r in group),
                    peak_vram_mb=max(r["vram_peak_used_mb"] for r in group),
                    peak_ram_mb=max(r["ram_peak_used_mb"] for r in group),
                    min_ram_free_mb=min(r["ram_min_free_mb"] for r in group),
                    unload_s=median(r["unload_s"] for r in group),
                    tag_f1=median(r["metrics"]["tag_micro_f1"] for r in group),
                    status=[r["metrics"]["scores"]["status"]["correct"] for r in group],
                    category=[r["metrics"]["scores"]["category"]["correct"] for r in group],
                    plans_as_done=sum(r["metrics"]["plan_as_done"] for r in group))

    def changes(field):
        pairs = [(a[field], b[field]) for old, new in zip(left, right)
                 for a, b in zip(old["rows"], new["rows"], strict=True)]
        fixes = sum(not a and b for a, b in pairs)
        regressions = sum(a and not b for a, b in pairs)
        return dict(fixes=fixes, regressions=regressions, net=fixes-regressions)

    a, b = stats(left), stats(right)
    status, category = changes("status"), changes("category")
    gain = 1 - b["cold_s"]/a["cold_s"]
    faster = sum(y["cold_s"] < x["cold_s"] for x, y in zip(left, right))
    checks = dict(cold=gain >= limits["median_cold_gain"], faster=faster >= limits["pairs_faster"],
                  status=status["net"] >= limits["status_net_min"],
                  category=category["net"] >= limits["category_net_min"],
                  tag_f1=b["tag_f1"] - a["tag_f1"] >= limits["tag_f1_delta_min"],
                  plan=b["plans_as_done"] == limits["plan_as_done"],
                  vram=b["peak_vram_mb"] - a["peak_vram_mb"] <= limits["peak_vram_delta_mb_max"],
                  warm=b["warm_s"] <= a["warm_s"] * (1 + limits["max_warm_regression"]))
    result["reasons"].extend(k for k, ok in checks.items() if not ok)
    result.update(A=a, B=b, median_cold_gain=gain, faster_pairs=faster, status=status,
                  category=category, checks=checks, summary_equal=[x["quotes"] == y["quotes"]
                                                                 for x, y in zip(left, right)])
    return result


def blind(runs):
    """Anonymous paired report extracts, with input-local source numbers."""
    pairs = []
    for n, (first, second) in enumerate(zip(runs[::2], runs[1::2]), 1):
        if n % 2:
            first, second = second, first
        pairs.append(dict(pair=n, left=first["quotes"], right=second["quotes"]))
    return dict(pairs=pairs, manual_preference=None)


def finish(runs, plan):
    result = compare(runs, plan)
    if all(any(r["label"] == label and r["answers"] and r["rows"][0]["ok"] for r in runs)
           for label in ("A", "B")):
        with TemporaryDirectory() as tmp:
            result["rollback"] = rollback_check(tmp, runs, plan)
        result["rollback"]["temporary_directory_removed"] = not Path(tmp).exists()
    result["finished_at"] = stamp()
    result["engine_absent"] = not servers()
    record("comparison", result)
    record("blind", blind(runs))
    return result


if __name__ == "__main__":
    import argparse

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--run", action="store_true", help="Run a new six-round local GPU experiment")
    if parser.parse_args().run:
        finish(*experiment())
    elif (OUT / "phase9-plan.json").exists():
        frozen = json.loads((OUT / "phase9-plan.json").read_text(encoding="utf8"))
        observed = [json.loads(f.read_text(encoding="utf8")) for f in sorted(OUT.glob("phase9-trial-*.json"))]
        print(json.dumps(compare(observed, frozen), indent=2))
    else:
        fixture = json.loads(CASES.with_name("phase9.json").read_text(encoding="utf8"))
        print(json.dumps(compare([fixture[f"trial-{n}"] for n in range(1, 7)], fixture["plan"]), indent=2))
