"""Run and score a frozen, paired Module C study. See evaluation/README.md."""
import argparse
import hashlib
import json
import os
import re
import sys
from collections import Counter, defaultdict
from contextlib import contextmanager
from copy import deepcopy
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP
from pathlib import Path
from random import Random
from statistics import mean
from time import perf_counter

ARMS = ("direct", "full", "no_comparability", "no_arithmetic")
INPUT_KEYS = ("question", "cards", "evidence", "rows")
SCORE_KEYS = ("item_accuracy", "coverage", "comparability_accuracy", "numerical_correctness", "evidence_support")
PROJECT = Path(__file__).resolve().parents[1]


def canonical(value):
    return json.dumps(value, sort_keys=True, ensure_ascii=False, allow_nan=False, separators=(",", ":"))


def digest(value):
    return hashlib.sha256(canonical(value).encode("utf-8")).hexdigest()


def input_hash(group):
    # Object insertion order can affect prompt text and the order of explanations.
    payload = {k: group[k] for k in INPUT_KEYS}
    return hashlib.sha256(json.dumps(payload, ensure_ascii=False, allow_nan=False, separators=(",", ":")).encode("utf-8")).hexdigest()


def read(path):
    return json.loads(path.read_text(encoding="utf-8"))


def save(path, value):
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(value, ensure_ascii=False, indent=2, allow_nan=False) + "\n", encoding="utf-8")
    tmp.replace(path)


def require(ok, message):
    if not ok:
        raise ValueError(message)


def validate(manifest, pilot):
    groups = manifest["groups"]
    require(isinstance(groups, list) and groups, "Expected a non-empty list of groups.")
    counts = Counter()
    identifiers = set()
    main_questions = set()
    for group in groups:
        gid = group["id"]
        require(isinstance(gid, str) and re.fullmatch(r"[A-Za-z0-9_-]{1,80}", gid), "Unsafe or empty group id.")
        require(gid not in identifiers, f"Duplicate group id {gid}.")
        identifiers.add(gid)
        require(group["split"] in ("dev", "heldout") and group["task"] in ("method", "result"), f"{gid}: bad split/task.")
        counts[group["split"], group["task"]] += 1
        payload = {key: group[key] for key in INPUT_KEYS}
        question = payload["question"]
        text = question if isinstance(question, str) else question["text"]
        require(isinstance(text, str) and text.strip(), f"{gid}: empty main wording.")
        fingerprint = (text.strip().casefold(), tuple(sorted(card["paper_id"] for card in payload["cards"])))
        require(fingerprint not in main_questions, f"{gid}: repeated main wording for identical papers.")
        main_questions.add(fingerprint)
        evidence_ids = [row["evidence_id"] for row in payload["evidence"]]
        require(len(set(evidence_ids)) == len(evidence_ids), f"{gid}: repeated evidence id.")
        if not pilot:
            passage_ids = group.get("retrieved_passage_ids", evidence_ids)
            require(isinstance(passage_ids, list) and len(set(passage_ids)) == len(passage_ids)
                    and set(passage_ids) <= set(evidence_ids), f"{gid}: invalid retrieved_passage_ids.")
            require(all(ev["type"] == "figure" for ev in payload["evidence"] if ev["evidence_id"] not in passage_ids),
                    f"{gid}: supplemental evidence outside B's passage budget must be A figure records.")
            require(len(passage_ids) <= 5, f"{gid}: B returned more than the five-passage budget.")
            if len(passage_ids) < 5:
                reason = group.get("retrieval_shortfall")
                require(isinstance(reason, str) and reason.strip(), f"{gid}: document retrieval_shortfall when B returns fewer than five passages.")
        gold = group["gold"]
        items, pairs = gold["items"], gold["pairs"]
        require(isinstance(items, list) and items, f"{gid}: supply at least one annotated item.")
        item_ids = set()
        for item in items:
            require(item["id"] and item["id"] not in item_ids and item["description"], f"{gid}: incomplete or duplicate item.")
            item_ids.add(item["id"])
            require(isinstance(item["evidence_ids"], list), f"{gid}: list original source ids for every item.")
        seen = set()
        row_ids = {row["row_id"] for row in payload["rows"]}
        for pair in pairs:
            key = (pair["baseline"], pair["candidate"])
            require(key not in seen and key[0] != key[1] and set(key) <= row_ids, f"{gid}: invalid gold pair {key}.")
            seen.add(key)
            label = pair["label"]
            require(label in ("matched", "mismatched", "unknown"), f"{gid}: invalid gold label.")
            if label == "matched":
                require(pair.get("absolute") is not None and pair.get("unit") and "relative_percent" in pair,
                        f"{gid}: matched gold pairs require absolute, relative_percent (may be null), and unit.")
                require(isinstance(pair.get("places", 2), int) and 0 <= pair.get("places", 2) <= 16, f"{gid}: invalid precision.")
                for k in ("absolute", "relative_percent"):
                    if pair[k] is not None:
                        require(Decimal(str(pair[k])).is_finite(), f"{gid}: nonfinite gold difference.")
            else:
                require(pair.get("absolute") is None and pair.get("relative_percent") is None, f"{gid}: arithmetic on nonmatched gold pair.")
        require(group["task"] != "result" or pairs, f"{gid}: a result question requires at least one labelled pair.")
    if not pilot:
        require(counts == {("dev", "method"): 10, ("dev", "result"): 5, ("heldout", "method"): 10, ("heldout", "result"): 5},
                f"Formal study requires 10 method + 5 result groups in each split, found {dict(counts)}.")
    return groups


def planned(groups, config):
    for group in groups:
        for repeat in range(1, config["repeats"] + 1):
            for arm in config["arms"]:
                rid = f"{group['id']}--{arm}--{repeat:02}"
                yield rid, group, repeat, arm


def runner_config(manifest, args):
    require(args.offline is False or args.pilot, "--offline is available only for an explicitly labelled --pilot.")
    repeats = args.repeats if args.repeats is not None else (1 if args.pilot else 5)
    require(repeats > 0 and (args.pilot or repeats == 5), "Formal study requires five repeats.")
    # A digest identifies the endpoint without exposing its URL, credentials or query string.
    settings = {k: os.environ.get(k, default) for k, default in (
        ("AIAA_MODEL_NAME", None), ("AIAA_MODEL_TEMPERATURE", "0"), ("AIAA_MODEL_MAX_TOKENS", "1600"),
        ("AIAA_MODEL_TIMEOUT", "45"), ("AIAA_MODEL_INPUT_RMB_PER_MTOK", None),
        ("AIAA_MODEL_OUTPUT_RMB_PER_MTOK", None))}
    modules = {p.name: hashlib.sha256(p.read_bytes()).hexdigest() for p in sorted((PROJECT / "module_c").glob("*.py"))}
    ledger = os.environ.get("AIAA_BUDGET_LEDGER")
    budget = None
    if ledger and not args.offline:
        budget = {k: os.environ.get(k, default) for k, default in (
            ("AIAA_BUDGET_MEMBER", "C"), ("AIAA_BUDGET_MEMBER_RMB", "150"),
            ("AIAA_BUDGET_TEAM_RMB", "600"), ("AIAA_BUDGET_INPUT_TOKEN_BOUND", None))}
        budget["ledger_sha256"] = digest(str(Path(ledger).expanduser().resolve()))
    return {"mode": "offline pilot" if args.offline else ("model pilot" if args.pilot else "paper study"),
            "arms": ["full"] if args.offline else list(ARMS), "repeats": repeats,
            "manifest_sha256": digest(manifest), "inputs_sha256": digest([input_hash(g) for g in manifest["groups"]]),
            "model_settings": {} if args.offline else settings, "budget_settings": budget,
            "model_endpoint_sha256": None if args.offline else digest(os.environ.get("AIAA_MODEL_BASE_URL", "")),
            "engine_sha256": digest(modules), "runner_sha256": hashlib.sha256(Path(__file__).read_bytes()).hexdigest()}


@contextmanager
def exclusive_run(path):
    # macOS/Linux release this lock on process exit, including interruption.
    import fcntl
    with path.open("a") as stream:
        try:
            fcntl.flock(stream, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError as err:
            raise ValueError("This output directory already has an active runner.") from err
        yield


def run(args):
    from module_c import compare_papers
    manifest = read(args.manifest)
    groups = validate(manifest, args.pilot)
    config = runner_config(manifest, args)
    model = None
    if not args.offline:
        from module_c.model import ModelClient
        model = ModelClient.from_env()
    args.out.mkdir(parents=True, exist_ok=True)
    with exclusive_run(args.out / ".run.lock"):
        config_path = args.out / "config.json"
        if config_path.exists():
            require(args.resume, "Output already contains a run. Use --resume or choose a new output directory.")
            require(read(config_path) == config, "Resume refused: input, model settings, or code changed.")
        else:
            require(not args.resume, "No previous run to resume.")
            require(not any(p.name != ".run.lock" for p in args.out.iterdir()), "Choose a fresh output directory.")
            save(config_path, config)
        runs = args.out / "runs"
        runs.mkdir(exist_ok=True)
        failures = 0
        for rid, group, repeat, arm in planned(groups, config):
            path = runs / (rid + ".json")
            if path.exists():
                failures += read(path)["error"] is not None
                continue
            # Copy inputs separately for every arm and repeat. Exclude gold labels.
            payload = deepcopy({k: group[k] for k in INPUT_KEYS})
            mark = len(model.calls) if model is not None else 0
            started = perf_counter()
            output, error = None, None
            try:
                output = compare_papers(**payload, model=model, condition=arm)
                require(isinstance(output, dict) and isinstance(output["claims"], list) and
                        isinstance(output["result_table"], list), "Malformed Module C output.")
            except Exception as exc:
                error = f"{type(exc).__name__}: {exc}"
                secret = os.environ.get("AIAA_MODEL_API_KEY")
                if secret:
                    error = error.replace(secret, "[redacted]")
                output = None
            record = {"run_id": rid, "group": group["id"], "split": group["split"], "condition": arm,
                      "repeat": repeat, "input_sha256": input_hash(group),
                      "elapsed_s": perf_counter() - started, "model_calls": model.calls[mark:] if model is not None else [],
                      "error": error, "output": output}
            save(path, record)
            failures += error is not None
        print(f"{len(groups)} groups × {len(config['arms'])} conditions × {config['repeats']} repeats; {failures} runtime failures.")
    return int(failures != 0)


def get_records(manifest_path, out):
    manifest, config = read(manifest_path), read(out / "config.json")
    require(digest(manifest) == config["manifest_sha256"] and
            digest([input_hash(g) for g in manifest["groups"]]) == config["inputs_sha256"], "Manifest or input field order differs from the run.")
    groups = validate(manifest, config["mode"] != "paper study")
    for rid, group, repeat, arm in planned(groups, config):
        path = out / "runs" / (rid + ".json")
        require(path.is_file(), f"Missing planned run {rid}. Resume the run before scoring.")
        record = read(path)
        require((record["run_id"], record["group"], record["repeat"], record["condition"]) == (rid, group["id"], repeat, arm),
                f"Run file identity differs: {rid}")
        require(record["input_sha256"] == input_hash(group), f"Input digest differs: {rid}")
        yield group, record


def review_key(record):
    return digest([record["run_id"], record["input_sha256"], record["error"], record["output"]])


def make_review(args):
    require(not args.file.exists(), "Review file exists. Choose a new file to preserve earlier annotations.")
    review = {}
    for group, rec in get_records(args.manifest, args.out):
        if rec["error"] is not None:
            continue
        review[rec["run_id"]] = {
            "output_sha256": review_key(rec),
            "items": {item["id"]: {"description": item["description"], "source_ids": item["evidence_ids"],
                                   "covered": None, "correct": None} for item in group["gold"]["items"]},
            "claims": [{"text": claim["text"], "evidence_ids": claim.get("evidence_ids", []), "supported": None}
                       for claim in rec["output"]["claims"]]}
    save(args.file, review)
    print(f"Created review sheet for {len(review)} completed runs: {args.file}")


def displayed_equal(actual, expected, places):
    quantum = Decimal(1).scaleb(-places)
    try:
        return Decimal(str(actual)).quantize(quantum, rounding=ROUND_HALF_UP) == Decimal(str(expected)).quantize(quantum, rounding=ROUND_HALF_UP)
    except (InvalidOperation, TypeError, ValueError):
        return False


def fraction(num, den):
    return num / den if den else None


def score_one(group, rec, judgment):
    gold = group["gold"]
    output = rec["output"] if rec["error"] is None else None
    indexed = defaultdict(list)
    for row in (output or {}).get("result_table", []):
        indexed[row.get("baseline"), row.get("candidate")].append(row)
    counts = {"required_items": len(gold["items"]), "pairs": len(gold["pairs"]), "correct_labels": 0,
              "eligible_differences": 0, "correct_differences": 0, "unsafe_differences": 0,
              "generated_claims": len((output or {}).get("claims", [])),
              "covered_items": None, "correct_items": None, "supported_claims": None}
    errors = []
    if rec["error"] is not None:
        errors.append({"kind": "runtime", "message": rec["error"]})
    for expected in gold["pairs"]:
        candidates = indexed[expected["baseline"], expected["candidate"]]
        actual = candidates[0] if len(candidates) == 1 else {}
        pair = [expected["baseline"], expected["candidate"]]
        if actual.get("label") == expected["label"]:
            counts["correct_labels"] += 1
        else:
            errors.append({"kind": "label", "pair": pair, "expected": expected["label"], "observed": actual.get("label")})
        if expected["label"] != "matched":
            if any(r.get("difference") is not None for r in candidates):
                counts["unsafe_differences"] += 1
                errors.append({"kind": "difference_on_nonmatched_pair", "pair": pair})
            continue
        diff = actual.get("difference") or {}
        for key in ("absolute", "relative_percent"):
            if expected[key] is None:  # e.g. undefined relative change for a zero reference
                if diff.get(key) is not None:
                    counts["unsafe_differences"] += 1
                    errors.append({"kind": "undefined_relative_percent", "pair": pair, "observed": diff[key]})
                continue
            counts["eligible_differences"] += 1
            valid_unit = key == "relative_percent" or diff.get("unit") == expected["unit"]
            if actual.get("label") == "matched" and valid_unit and displayed_equal(diff.get(key), expected[key], expected.get("places", 2)):
                counts["correct_differences"] += 1
            else:
                errors.append({"kind": key, "pair": pair, "expected": expected[key], "observed": diff.get(key),
                               "expected_unit": expected["unit"] if key == "absolute" else "%",
                               "output_absolute_unit": diff.get("unit")})
    empty = not output or not any(output.get(k) for k in ("claims", "method_table", "result_table"))
    if empty:
        counts.update(covered_items=0, correct_items=0, supported_claims=0)
    if judgment is not None:
        require(judgment["output_sha256"] == review_key(rec), f"Stale review for {rec['run_id']}")
        items, claims = judgment["items"], judgment["claims"]
        require(set(items) == {item["id"] for item in gold["items"]}, "Review has missing or unexpected items.")
        require(len(claims) == counts["generated_claims"], "Review claim count differs.")
        for item_id, item in items.items():
            require(isinstance(item["covered"], bool) and isinstance(item["correct"], bool), "Review all item fields as true/false.")
            require(not item["correct"] or item["covered"], "A correct item must be covered.")
            require(not empty or not item["covered"], "An empty answer has zero coverage.")
            if not item["correct"]:
                errors.append({"kind": "incorrect_item" if item["covered"] else "missing_item", "item_id": item_id})
        for checked, actual in zip(claims, output["claims"]):
            require(checked["text"] == actual["text"] and checked["evidence_ids"] == actual.get("evidence_ids", []), "Claim or source changed in review.")
            require(isinstance(checked["supported"], bool), "Review all claim support labels as true/false.")
            require(not checked["supported"] or bool(checked["evidence_ids"]), "A supported claim must cite evidence.")
            if not checked["supported"]:
                errors.append({"kind": "unsupported_claim", "text": checked["text"]})
        counts.update(covered_items=sum(i["covered"] for i in items.values()), correct_items=sum(i["correct"] for i in items.values()),
                      supported_claims=sum(c["supported"] for c in claims))
    def ratio(key, denominator):
        return fraction(counts[key], counts[denominator]) if counts[key] is not None else None
    metrics = {"item_accuracy": ratio("correct_items", "required_items"), "coverage": ratio("covered_items", "required_items"),
               "comparability_accuracy": ratio("correct_labels", "pairs"),
               "numerical_correctness": ratio("correct_differences", "eligible_differences"),
               "evidence_support": ratio("supported_claims", "generated_claims")}
    return {"group": group["id"], "split": group["split"], "condition": rec["condition"], "repeat": rec["repeat"],
            "runtime_failure": rec["error"] is not None,
            "failed_model_calls": sum(c.get("status") == "error" for c in rec.get("model_calls", [])),
            "counts": counts, "errors": errors, "metrics": metrics}


def aggregate(rows):
    return {k: mean(values) if (values := [r["metrics"][k] for r in rows if r["metrics"][k] is not None]) else None for k in SCORE_KEYS}


def paired_differences(questions):
    """Paired percentage-point differences, bootstrapping whole questions."""
    index = {(q["split"], q["group"], q["condition"]): q["metrics"] for q in questions}
    contrasts = []
    for split in sorted({q["split"] for q in questions}):
        groups = sorted(q["group"] for q in questions if q["split"] == split and q["condition"] == "full")
        for arm in ARMS:
            if arm == "full" or not any((split, g, arm) in index for g in groups):
                continue
            for metric in SCORE_KEYS:
                diffs = []
                for group in groups:
                    full = index[split, group, "full"][metric]
                    other = index[split, group, arm][metric]
                    if full is not None and other is not None:
                        diffs.append(100 * (full - other))
                interval = None
                if len(diffs) >= 2:
                    rng = Random(2026)
                    draws = sorted(mean(rng.choices(diffs, k=len(diffs))) for _ in range(2000))
                    interval = [draws[49], draws[1949]]
                contrasts.append({"split": split, "contrast": f"full minus {arm}", "metric": metric,
                                  "paired_groups": len(diffs), "difference_pp": mean(diffs) if diffs else None,
                                  "bootstrap_95pct_pp": interval})
    return contrasts


def score(args):
    reviews = read(args.review) if args.review else None
    if reviews is not None:
        require(isinstance(reviews, dict), "Expected a review object keyed by run id.")
    results = []
    for group, rec in get_records(args.manifest, args.out):
        if reviews is not None and rec["error"] is None:
            require(rec["run_id"] in reviews, f"Missing review for {rec['run_id']}.")
        if reviews is not None and rec["error"] is not None:
            require(rec["run_id"] not in reviews, "A failed run cannot have a semantic review.")
        judgment = reviews.pop(rec["run_id"], None) if reviews is not None else None
        results.append(score_one(group, rec, judgment))
    require(not reviews, "Review contains extra run IDs.")
    partitions = defaultdict(list)
    for row in results:
        partitions[(row["split"], row["condition"], row["group"])].append(row)
    questions = []
    for (split, cond, gid), rows in partitions.items():
        metrics = aggregate(rows)
        if args.review is None and any(r["counts"]["correct_items"] is None for r in rows):
            metrics.update(item_accuracy=None, coverage=None, evidence_support=None)
        questions.append({"split": split, "condition": cond, "group": gid, "metrics": metrics,
                          "runtime_failures": sum(r["runtime_failure"] for r in rows),
                          "failed_model_calls": sum(r["failed_model_calls"] for r in rows)})
    splits = defaultdict(list)
    for q in questions:
        splits[(q["split"], q["condition"])].append(q)
    summary = []
    for (split, cond), rows in splits.items():
        metrics = aggregate(rows)
        if args.review is None and any(r["metrics"]["item_accuracy"] is None for r in rows):
            metrics.update(item_accuracy=None, coverage=None, evidence_support=None)
        summary.append({"split": split, "condition": cond, "groups": len(rows), "metrics": metrics,
                        "scored_groups": {key: sum(r["metrics"][key] is not None for r in rows) for key in SCORE_KEYS},
                        "runtime_failures": sum(r["runtime_failures"] for r in rows),
                        "failed_model_calls": sum(r["failed_model_calls"] for r in rows)})
    result = {"human_review": "supplied" if args.review else "pending", "summary": summary,
              "paired_differences": paired_differences(questions), "per_question": questions, "per_run": results}
    save(args.out / "scores.json", result)
    print(json.dumps(summary, ensure_ascii=False, indent=2))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)
    for name, action in (("run", run), ("review", make_review), ("score", score)):
        p = sub.add_parser(name)
        p.set_defaults(action=action)
        p.add_argument("manifest", type=Path)
        p.add_argument("out", type=Path)
        if name == "run":
            p.add_argument("--pilot", action="store_true")
            p.add_argument("--offline", action="store_true")
            p.add_argument("--resume", action="store_true")
            p.add_argument("--repeats", type=int)
        elif name == "review":
            p.add_argument("file", type=Path)
        else:
            p.add_argument("--review", type=Path)
    args = parser.parse_args()
    try:
        return args.action(args) or 0
    except (ValueError, KeyError, TypeError, OSError, InvalidOperation, RuntimeError) as exc:
        print(f"Study error: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
