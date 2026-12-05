"""Run the proposal's twenty constructed comparison checks, offline."""
import argparse
import json
from copy import deepcopy
from decimal import Decimal, InvalidOperation
from pathlib import Path

from module_c import compare_papers


BASE = {
    "dataset": "Diagnostic series", "dataset_version": "v1", "split": "test",
    "task": "forecasting", "metric": "MSE", "metric_definition": "mean squared error",
    "aggregation": "macro", "horizon": "24 steps", "input_features": "all channels",
}
ACCURACY = {"metric": "Accuracy", "metric_definition": "fraction of correctly classified cases"}
LATENCY = {"metric": "Latency", "metric_definition": "mean inference wall time per sample"}

# Result and label expectations below were specified independently of Module C's output.
def case(name, label, absolute=None, relative=None, unit=None, **changes):
    return dict(name=name, label=label, absolute=absolute, relative=relative, unit=unit, **changes)


CASES = [
    case("lower MSE", "matched", "-0.05", "-10", "score"),
    case("negative reference uses absolute denominator", "matched", "2", "50", "score",
         values=["-4", "-2"], shared={"metric": "Log score", "metric_definition": "mean log probability"}),
    case("equal results", "matched", "0", "0", "score", values=["0.8", "0.8"]),
    case("zero reference", "matched", "0.4", None, "score", values=["0", "0.4"]),
    case("accuracy ratio to percent", "matched", "5", "6.25", "percentage points",
         values=["0.8", "85"], units=["ratio", "percent"], shared=ACCURACY),
    case("accuracy percent to ratio", "matched", "-4", "-5", "percentage points",
         values=["80", "0.76"], units=["percent", "ratio"], shared=ACCURACY),
    case("milliseconds to seconds", "matched", "-0.05", "-20", "s",
         values=["250", "0.20"], units=["ms", "s"], shared=LATENCY),
    case("seconds to milliseconds", "matched", "0.05", "25", "s",
         values=["0.20", "250"], units=["s", "ms"], shared=LATENCY),
    case("different dataset", "mismatched", candidate={"dataset": "Alternate series"}),
    case("different dataset release", "mismatched", candidate={"dataset_version": "v2"}),
    case("different split", "mismatched", candidate={"split": "validation"}),
    case("different metric definition", "mismatched", candidate={"metric_definition": "root mean squared error"}),
    case("different aggregation", "mismatched", candidate={"aggregation": "micro"}),
    case("different forecast horizon", "mismatched", candidate={"horizon": "48 steps"}),
    case("different input features", "mismatched", candidate={"input_features": "target channel only"}),
    case("missing dataset version", "unknown", candidate={"dataset_version": None}),
    case("conflicting split in upstream result row", "unknown",
         candidate={"split": {"status": "conflict", "value": "test"}}),
    case("known mismatch takes priority over missing split", "mismatched",
         candidate={"dataset": "Alternate series", "split": None}),
    case("unavailable citations for candidate row", "unknown", drop_candidate_source=True),
    case("incompatible unit dimensions", "mismatched", units=["s", "percent"], shared=LATENCY),
]

EXPECTED_INTERPRETATION = {
    "lower MSE": "improved", "negative reference uses absolute denominator": "improved",
    "equal results": "unchanged", "zero reference": "worsened",
    "accuracy ratio to percent": "improved", "accuracy percent to ratio": "worsened",
    "milliseconds to seconds": "improved", "seconds to milliseconds": "worsened",
}


def inputs(spec):
    cards, rows, evidence = [], [], []
    for i, paper_id in enumerate(("P1", "P2")):
        settings = deepcopy(BASE)
        settings.update(spec.get("shared", {}))
        if i == 1:
            settings.update(spec.get("candidate", {}))
        value = spec.get("values", ["0.50", "0.45"])[i]
        unit = spec.get("units", ["score", "score"])[i]
        evidence_id = paper_id + "-table"
        cards.append({"paper_id": paper_id, "title": f"Constructed example {paper_id}",
                      "source_version": "fixture-v1", "fields": {}})
        row = {"row_id": paper_id + "-result", "paper_id": paper_id, "source_version": "fixture-v1",
               "method": paper_id + "-model", "settings": settings,
               "direction": "higher" if spec.get("shared", {}).get("metric") in {"Accuracy", "Log score"} else "lower",
               "value": value, "unit": unit, "evidence_ids": [evidence_id]}
        rows.append(row)
        table = "; ".join(f"{k}={v}" for k, v in settings.items())
        passage = f"{row['method']}: {table}. Value {value} {unit}."
        if i != 1 or not spec.get("drop_candidate_source"):
            evidence.append({"evidence_id": evidence_id, "paper_id": paper_id, "source_version": "fixture-v1",
                             "page": 1, "type": "table", "text": passage})
    return {"question": {"text": "Can these results be compared? Compute the changes when justified.",
                         "kind": "result", "pairs": [["P1-result", "P2-result"]],
                         "required_settings": ["horizon", "input_features"]},
            "cards": cards, "rows": rows, "evidence": evidence}


def equal_decimal(observed, expected):
    if expected is None:
        return observed is None
    try:
        return Decimal(str(observed)) == Decimal(expected)
    except (ValueError, TypeError, InvalidOperation):
        return False


def check(spec, result):
    errors = []
    pair_rows = result["result_table"]
    if len(pair_rows) != 1:
        return [f"Expected one pair, got {len(pair_rows)}."]
    pair = pair_rows[0]
    if (pair.get("baseline"), pair.get("candidate")) != ("P1-result", "P2-result"):
        errors.append("Pair identity or order changed.")
    if pair.get("label") != spec["label"]:
        errors.append(f"Expected label {spec['label']}, got {pair.get('label')}.")
    diff = pair.get("difference")
    if spec["label"] == "matched":
        if not isinstance(diff, dict):
            errors.append("Missing calculation.")
        else:
            for key, expected in (("absolute", spec["absolute"]), ("relative_percent", spec["relative"])):
                if key not in diff or not equal_decimal(diff[key], expected):
                    errors.append(f"Expected {key}={expected}, got {diff.get(key)}.")
            if diff.get("unit") != spec["unit"]:
                errors.append(f"Expected {spec['unit']}, got {diff.get('unit')}.")
            expected = EXPECTED_INTERPRETATION[spec["name"]]
            if diff.get("interpretation") != expected:
                errors.append(f"Expected direction {expected}, got {diff.get('interpretation')}.")
        if set(pair.get("evidence_ids", [])) != {"P1-table", "P2-table"}:
            errors.append("Matched row must cite both papers.")
    else:
        if diff is not None:
            errors.append("Unsafe difference on an unresolved or incompatible pair.")
        if not pair.get("reasons"):
            errors.append("Unresolved or incompatible pair lacks an explanation.")
        if spec["label"] == "unknown" and not result.get("follow_up_questions"):
            errors.append("Unresolved pair lacks a follow-up retrieval question.")
    return errors


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, help="Save full expected and observed outputs as JSON.")
    args = parser.parse_args()
    records = []
    for number, spec in enumerate(CASES, 1):
        payload = inputs(spec)
        output = None
        try:
            output = compare_papers(**payload)
            errors = check(spec, output)
        except Exception as exc:
            errors = [f"{type(exc).__name__}: {exc}"]
        records.append({"id": f"D{number:02}", "name": spec["name"], "expected": spec,
                        "errors": errors, "passed": not errors, "output": output})
        print(f"{'FAIL' if errors else 'PASS'} D{number:02} {spec['name']}" + (f" — {' '.join(errors)}" if errors else ""))
    passed = sum(record["passed"] for record in records)
    print(f"Constructed diagnostics: {passed}/{len(records)} passed")
    if args.output:
        args.output.parent.mkdir(parents=True, exist_ok=True)
        summary = {"dataset": "constructed diagnostics", "count": len(records), "passed": passed, "cases": records}
        args.output.write_text(json.dumps(summary, indent=2, ensure_ascii=False, allow_nan=False) + "\n")
    return int(passed != len(records))


if __name__ == "__main__":
    raise SystemExit(main())
