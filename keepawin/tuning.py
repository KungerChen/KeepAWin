"""Read-only comparison of registered profiles and explicitly labelled experiments."""
import hashlib
import json
from pathlib import Path

from . import hardware
from .llm import AIError, ENGINE, WEIGHTS, LocalAI, normalize_config


def _reports(directory):
    records = []
    current = hashlib.sha256(Path(__file__).with_name("llm.py").read_bytes()).hexdigest()
    # Do not carry a trial across a prompt/code change or a different controlled vocabulary.
    vocabulary = json.loads(Path(__file__).with_name("tags.json").read_text("utf8"))
    vocabulary_hash = hashlib.sha256(json.dumps(vocabulary).encode()).hexdigest()
    for path in sorted(directory.glob("*.json"), key=lambda file: file.name):
        try:
            data = json.loads(path.read_text(encoding="utf-8-sig"))
        except (OSError, ValueError):
            continue
        if not isinstance(data, dict) or data.get("review") is not False or not isinstance(data.get("runs"), list):
            continue
        for i, run in enumerate(data["runs"]):
            try:
                caps = run["capabilities"]
                if run.get("adapter_sha256", current) != current:
                    continue
                config = normalize_config(run["config"])
                if run.get("tags_sha256") == vocabulary_hash:
                    config = normalize_config(dict(config, tags=vocabulary))
                elif "tags_sha256" in run and run["tags_sha256"] != hashlib.sha256(json.dumps(config["tags"]).encode()).hexdigest():
                    continue
                if (caps["engine"] != ENGINE or caps["model"] != config["model"]
                        or caps["weights"] != WEIGHTS[config["model"]]):
                    continue
                metrics, holdout = run["metrics"], run.get("holdout", {})
                if not metrics["n"]:
                    continue
                scores = metrics["scores"]
                if any(not 0 <= scores[field]["correct"] <= scores[field]["graded"] <= metrics["n"]
                       for field in ("category", "status")):
                    continue
                failed = bool(run.get("blocked") or run.get("summary", {}).get("error")
                              or metrics["failed"] or metrics["skipped"] or metrics["plan_as_done"])
                quality = "sampled"
                if holdout.get("n") == 70:
                    if (holdout["scores"]["category"]["correct"] < 63 or holdout["plan_as_done"]
                            or holdout["tag_micro_f1"] is None or holdout["tag_micro_f1"] < .85):
                        failed = True
                    elif metrics["first_attempts"] >= 100:
                        if metrics["first_format_rate"] >= .98:
                            quality = "thresholds_met"
                        else:
                            failed = True
                record = dict(file=path.name, run=i, split=data["split"], dataset_sha256=data["dataset_sha256"],
                              load=data["load_label"], blocked=run.get("blocked"),
                              quality="failed" if failed else quality,
                              category=scores["category"], status=scores["status"],
                              tag_micro_f1=holdout.get("tag_micro_f1"),
                              first_format_rate=metrics.get("first_format_rate"), failed=metrics["failed"],
                              warm_median_s=run.get("warm_median_s"), cold_s=run.get("cold_s"))
            except (KeyError, TypeError, AttributeError, AIError):
                continue
            records.append((config, record))
    return records


def _variants(base, metrics, reports):
    # Never alter task intent, tags or sampling settings. Surface a tested
    # timeout separately, not as evidence for the user's original timeout.
    variants = [base]
    for prompt in dict.fromkeys((base["prompt"], "v2")):
        for context in dict.fromkeys((4096, 8192, base["context"])):
            if context <= base["max_tokens"]:
                continue
            c = dict(base, prompt=prompt, context=context)
            variants.append(c)
            if c["model"] == "qwen4" and c["gpu_layers"]:
                # Compare minimum CPU offload to the chosen setting, then
                # show the next larger split if enough RAM remains.
                for layers in range(41):
                    trial = dict(c, cpu_moe=layers)
                    if hardware.budget(trial)["vram_free_mb"] <= (metrics.get("vram_free_mb") or 0):
                        variants.append(trial)
                        if layers < 40:
                            extra = dict(trial, cpu_moe=layers+1)
                            if hardware.budget(extra)["ram_free_mb"] <= (metrics.get("ram_free_mb") or 0):
                                variants.append(extra)
                        break
            for tested, _ in reports:
                if dict(tested, timeout=c["timeout"], cpu_moe=c["cpu_moe"]) == c:
                    variants.append(tested)
    unique = []
    for config in variants:
        if config not in unique:
            unique.append(config)
            yield config


def _candidate(profile, base, config, metrics, caps, reports):
    decision = hardware.assess(metrics, config)
    evidence = [record for tested, record in reports if tested == config]
    quality = "untested"
    if evidence:
        outcomes = {r["quality"] for r in evidence}
        quality = "failed" if "failed" in outcomes else (
            "thresholds_met" if "thresholds_met" in outcomes else "sampled")
    reasons = decision["reasons"]
    if not caps["available"]:
        reasons.append("missing_files")
    if reasons:
        action = "defer"
    elif quality == "failed":
        action = "failed"
    elif quality == "untested":
        action = "trial"
    else:
        action = "recommendable"
    reasons.append(quality)
    if any(r["status"]["correct"] < r["status"]["graded"] for r in evidence):
        reasons.append("status_mismatch")
    if any(r["category"]["correct"] < r["category"]["graded"] for r in evidence):
        reasons.append("category_mismatch")
    changes = {key: value for key, value in config.items() if value != base[key]}
    if changes:
        reasons.append("new_profile_required")
    return dict(profile_id=profile["id"], name=profile["name"], config=config, changes=changes,
                action=action, reasons=reasons, required_mb=decision["required_mb"],
                missing=caps["missing"], evidence=evidence, quality=quality)


def recommend(root, profiles, metrics=None, evidence_dir=None):
    root = Path(root)
    if metrics is None:
        metrics = hardware.snapshot(root, detailed=True)
    reports = _reports(Path(evidence_dir) if evidence_dir is not None else root / "docs/evidence")
    ai = LocalAI(root)
    candidates = []
    for profile in profiles:
        base = normalize_config(profile["config"])
        caps = ai.capabilities(base)
        for config in _variants(base, metrics, reports):
            candidates.append(_candidate(profile, base, config, metrics, caps, reports))

    def rank(c):
        return (c["quality"] != "thresholds_met", c["config"]["prompt"] != "v2",
                c["config"]["context"], c["required_mb"]["ram_free_mb"],
                c["required_mb"]["vram_free_mb"], len(c["changes"]))

    options = [c for c in candidates if c["action"] == "recommendable"]
    chosen = min(options, key=rank, default=None)
    reason = "no_verified_candidate"
    if chosen:
        reason = "quality_metrics_met" if chosen["quality"] == "thresholds_met" else "sampled_only"
    elif not any(c["action"] != "defer" for c in candidates):
        reason = "defer"
    return dict(metrics=metrics, candidates=candidates, recommended=chosen, reason=reason,
                requires_confirmation=True)
