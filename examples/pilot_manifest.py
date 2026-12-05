"""Export the fixed real-paper demo cases as development inputs for evaluation.study."""

import argparse
import json
from pathlib import Path

from evaluation.study import save, validate
from paper_agent.runtime import build_replay_agent


ROOT = Path(__file__).resolve().parents[1]
DEFAULT_FIXTURE = ROOT / "examples" / "papers.json"
DEFAULT_OUTPUT = ROOT / "results" / "paper_inputs.json"


def _capture_request(question, cards, evidence, rows):
    """Capture the exact arguments D hands to C without invoking a model."""
    return {"status": "ok", "inputs": {
        "question": question, "cards": cards, "evidence": evidence, "rows": rows,
    }}


def build_manifest(fixture):
    controller = build_replay_agent(fixture, compare=_capture_request)
    groups = []
    for case in fixture["cases"]:
        question = case["question"]
        run = controller.answer_question(question, case["paper_ids"])
        groups.append({
            "id": case["id"], "split": "dev", "task": question["kind"],
            **run["comparison"]["inputs"], "gold": case["gold"],
        })
    manifest = {
        "description": fixture["description"],
        "purpose": "Development pilot with fixed A/B records and source-linked reference answers.",
        "groups": groups,
    }
    validate(manifest, pilot=True)
    return manifest


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--fixture", type=Path, default=DEFAULT_FIXTURE)
    parser.add_argument("--output", type=Path, default=DEFAULT_OUTPUT)
    args = parser.parse_args()
    fixture = json.loads(args.fixture.read_text(encoding="utf-8"))
    manifest = build_manifest(fixture)
    args.output.parent.mkdir(parents=True, exist_ok=True)
    save(args.output, manifest)
    print(f"Exported {len(manifest['groups'])} development pilot cases to {args.output}")


if __name__ == "__main__":
    main()
