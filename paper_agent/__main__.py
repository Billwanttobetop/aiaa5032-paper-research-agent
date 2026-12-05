"""Ask the team agent a question, replay a fixed demo, or call the comparison module."""

import argparse
import json
import sys
from functools import partial
from pathlib import Path

from module_c import compare_papers
from module_c.model import ModelClient, ModelError
from .tracing import PipelineError
from .runtime import build_agent, build_replay_agent


DEFAULT_FIXTURE = Path(__file__).resolve().parents[1] / "examples" / "demo.json"
DEFAULT_CORPUS = DEFAULT_FIXTURE.with_name("full10.json")
CONDITIONS = ("full", "direct", "no_comparability", "no_arithmetic")


def _load(path: Path) -> dict:
    obj = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(obj, dict):
        raise ValueError(f"{path}: expected a JSON object")
    return obj


def _pretty(obj) -> str:
    return json.dumps(obj, ensure_ascii=False, indent=2, allow_nan=False)


def _comparison_question(bundle, args):
    saved = args.question if args.question is not None else bundle.get("question")
    if saved is None:
        raise ValueError("Supply --question when the input contains only saved paper records.")
    if args.kind is None and args.pair is None:
        return saved
    question = {"text": saved} if isinstance(saved, str) else dict(saved)
    if args.kind:
        question["kind"] = args.kind
    if args.pair:
        if question.get("kind") == "method":
            raise ValueError("--pair requires a result or combined method/result question.")
        question.setdefault("kind", "result")
        question["pairs"] = args.pair
    return question


def _team_question(args) -> dict:
    question = {"text": args.question}
    for key, value in (("fields", args.field), ("pairs", args.pair), ("required_settings", args.required_setting)):
        if value:
            question[key] = value
    method_fields = bool(args.field)
    results = bool(args.pair or args.required_setting)
    if args.kind:
        if method_fields and args.kind not in ("method", "both"):
            raise ValueError("--field requires a method or combined comparison")
        if results and args.kind not in ("result", "both"):
            raise ValueError("--pair and --required-setting require a result or combined comparison")
        question["kind"] = args.kind
    elif method_fields or results:
        question["kind"] = "both" if method_fields and results else "method" if method_fields else "result"
    return question


def _case(fixture, case_id):
    cases = fixture["cases"]
    by_id = {case["id"]: case for case in cases}
    if len(by_id) != len(cases) or not cases:
        raise ValueError("fixture needs at least one case and unique case IDs")
    if case_id is None:
        case_id = cases[0]["id"]
    if case_id not in by_id:
        raise ValueError(f"unknown case {case_id!r}; choose from {', '.join(by_id)}")
    return by_id[case_id]


def _replay(fixture, case_id, compare):
    case = _case(fixture, case_id)
    controller = build_replay_agent(fixture, compare=compare)
    result = controller.answer_question(case["question"], case["paper_ids"])
    return {"case_id": case["id"], "fixture_description": fixture.get("description", ""), **result}


def _print_demo(run):
    print(run["fixture_description"])
    print(run["question"]["text"])
    print(" → ".join(event["tool"] for event in run["trace"]))
    comparison = run["comparison"]
    print("Comparison status:", comparison["status"])
    for pair in comparison["result_table"]:
        original = pair.get("original", [])
        if len(original) == 2:
            print("Reported values:",
                  " → ".join(f"{r['row_id']} {r.get('value')} {r.get('unit')}" for r in original))
    for claim in comparison["claims"]:
        ids = claim.get("evidence_ids")
        refs = ", ".join(str(i) for i in ids) if isinstance(ids, list) else ""
        print(f"- {claim['text']}" + (f" [{refs}]" if refs else ""))
    if not comparison["claims"]:
        for row in comparison["method_table"] + comparison["result_table"]:
            print(_pretty(row))
    for issue in comparison["issues"]:
        print("Issue:", issue)
    for follow_up in comparison["follow_up_questions"]:
        print("Follow-up:", follow_up)
    for item in comparison["sources"]:
        print(f"[{item['evidence_id']}] {item['paper_id']} {item['source_version']} p. {item['page']}",
              item.get("location", ""))


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    demo = commands.add_parser("demo", help="Replay saved A/B responses through the fixed controller")
    demo.add_argument("--fixture", type=Path, default=DEFAULT_FIXTURE)
    demo.add_argument("--case", help="Saved question ID (bundled: matched, mismatch, methods)")
    demo.add_argument("--json", action="store_true", help="Print the full comparison and tool trace")
    compare = commands.add_parser("compare", help="Ask Module C about saved paper records")
    compare.add_argument("input", type=Path, help="JSON with cards, evidence, rows and an optional question")
    compare.add_argument("--question", help="New question to ask in place of any saved request")
    compare.add_argument("--kind", choices=("method", "result", "both"), help="Which comparisons to return")
    compare.add_argument("--pair", nargs=2, action="append", metavar=("BASE", "NEW"),
                         help="Compare two row IDs in reference, candidate order. Can be repeated.")
    ask = commands.add_parser("ask", help="Run the current A/B/C/D team implementations")
    ask.add_argument("--corpus", type=Path, default=DEFAULT_CORPUS, help="Corpus config or paper records JSON (default: bundled Full10)")
    ask.add_argument("--paper", action="append", help="Selected paper ID; repeat for more papers")
    choice = ask.add_mutually_exclusive_group(required=True)
    choice.add_argument("--question", help="Your question about the selected papers")
    choice.add_argument("--case", help="Run a saved question using the current team modules")
    ask.add_argument("--kind", choices=("lookup", "method", "result", "both"), help="Omit for automatic routing")
    ask.add_argument("--pair", nargs=2, action="append", metavar=("BASE", "NEW"),
                     help="Reference and candidate row IDs for C; repeat for more pairs")
    ask.add_argument("--field", action="append", help="Method field to compare; repeat for more fields")
    ask.add_argument("--required-setting", action="append", help="Additional required result setting")
    for command in (demo, compare, ask):
        command.add_argument("--condition", default="full", choices=CONDITIONS)
        command.add_argument("--model", action="store_true",
                             help="Use the model configured by AIAA_MODEL_* environment variables")
    args = parser.parse_args(argv)
    try:
        client = ModelClient.from_env() if args.model else None
        run_c = partial(compare_papers, model=client, condition=args.condition)
        if args.command == "ask":
            corpus = _load(args.corpus)
            if args.case is None:
                if not args.paper:
                    raise ValueError("--question needs at least one --paper")
                question, paper_ids = _team_question(args), args.paper
            else:
                if any((args.paper, args.pair, args.field, args.kind, args.required_setting)):
                    raise ValueError("--case already specifies its papers and question")
                case = _case(corpus, args.case)
                question, paper_ids = case["question"], case["paper_ids"]
            agent = build_agent(corpus, compare=run_c)
            result = agent.answer_question(question, paper_ids)
            status = result["status"]
            print(_pretty(result))
        elif args.command == "demo":
            result = _replay(_load(args.fixture), args.case, run_c)
            if args.json:
                print(_pretty(result))
            else:
                _print_demo(result)
            status = result["comparison"]["status"]
        else:
            bundle = _load(args.input)
            result = run_c(_comparison_question(bundle, args), bundle["cards"], bundle["evidence"], bundle["rows"])
            print(_pretty(result))
            status = result["status"]
        return 1 if status in {"error", "failed"} else 0
    except PipelineError as exc:
        print(_pretty({"error": str(exc), "trace": exc.trace}), file=sys.stderr)
    except (OSError, KeyError, TypeError, ValueError, ModelError) as exc:
        print(f"paper_agent: {exc}", file=sys.stderr)
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
