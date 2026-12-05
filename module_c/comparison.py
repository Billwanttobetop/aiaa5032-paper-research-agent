"""Compare the selected papers using their saved records and retrieved evidence."""

from itertools import combinations
import re
from decimal import Decimal, localcontext
from time import perf_counter

from .methods import align_methods, source_fragments
from .model import ModelError
from .numerics import arithmetic, clean_value, combined_refs, make_pair, number, resolve_row

CONDITIONS = {"full", "direct", "no_comparability", "no_arithmetic"}
LABELS = {"matched", "mismatched", "unknown"}


def index_records(records, key):
    if not isinstance(records, list):
        raise ValueError(f"expected list of records with {key}")
    indexed = {}
    for item in records:
        identifier = item.get(key) if isinstance(item, dict) else None
        if not isinstance(identifier, str) or not identifier.strip() or identifier in indexed:
            raise ValueError(f"empty or duplicate {key}: {identifier!r}")
        indexed[identifier] = item
    return indexed


def evidence_index(evidence, cards):
    if not isinstance(evidence, list):
        raise ValueError("evidence must be a list of source records")
    sources, ambiguous, issues = {}, set(), []
    for pos, item in enumerate(evidence):
        if not isinstance(item, dict):
            issues.append(f"discarded malformed evidence at position {pos}")
            continue
        key = item.get("evidence_id", item.get("chunk_id"))
        if not isinstance(key, str) or not key.strip():
            issues.append(f"discarded evidence with missing ID at position {pos}")
            continue
        card = cards.get(item.get("paper_id")) if isinstance(item.get("paper_id"), str) else None
        if (not card or not item.get("source_version") or item["source_version"] != card.get("source_version")
                or type(item.get("page")) is not int or item["page"] < 1
                or item.get("type") not in ("text", "table", "figure") or not source_fragments(item)):
            issues.append(f"discarded invalid or out-of-scope source {key}")
            continue
        item = dict(item, evidence_id=key)
        if key in sources and sources[key] != item:
            ambiguous.add(key)
        else:
            sources[key] = item
    for key in sorted(ambiguous):
        sources.pop(key, None)
        issues.append(f"conflicting records share evidence ID {key}")
    return sources, issues


def citations(record, sources):
    ids = record.get("evidence_ids")
    if not isinstance(ids, list):
        return
    records = [sources[i] for i in ids if isinstance(i, str) and i in sources]
    record["evidence_chunk_ids"] = [s.get("chunk_id", s["evidence_id"]) for s in records if s["type"] == "text"]
    record["source_refs"] = [{k: s[k] for k in ("paper_id", "source_version", "type", "evidence_id", "page", "location")
                              if k in s} for s in records]


def parse_request(question):
    data = {"text": question} if isinstance(question, str) else dict(question)
    text = data.get("text")
    if not isinstance(text, str) or not text.strip():
        raise ValueError("question needs nonempty text")
    if "kind" not in data:
        method = re.search(r"method|architecture|component|approach|training data|方法|原理|结构|机制", text, re.I)
        result = re.search(r"result|metric|score|difference|accuracy|performance|mse|latency|error|better|gain|improv|结果|指标|差值|分数|性能|精度|准确率|提升|比较数值", text, re.I)
        data["kind"] = "both" if bool(method) == bool(result) else "method" if method else "result"
    if data["kind"] not in {"method", "result", "both"}:
        raise ValueError("kind must be method, result or both")
    for key in ("fields", "required_settings"):
        if key in data and (not isinstance(data[key], list) or not all(isinstance(s, str) and s.strip() for s in data[key])):
            raise ValueError(f"{key} must be a list of field names")
    return data


def select_pairs(request, rows):
    if "pairs" in request:
        selected = request["pairs"]
        if not isinstance(selected, list):
            raise ValueError("pairs must be a list of [reference row ID, compared row ID]")
        pairs = []
        for pair in selected:
            if (not isinstance(pair, (list, tuple)) or len(pair) != 2
                    or not all(isinstance(i, str) and i in rows for i in pair) or pair[0] == pair[1]):
                raise ValueError(f"invalid pair: {pair!r}")
            if tuple(pair) not in pairs:
                pairs.append(tuple(pair))
        return pairs
    # A precise request may name rows directly. Otherwise compare the caller's
    # scoped rows across papers in the supplied order; never pick a best row.
    text = request["text"]
    def mentioned(value):
        return value is not None and re.search(r"(?<![A-Za-z0-9_])" + re.escape(str(value))
                                               + r"(?![A-Za-z0-9_])", text, re.I)
    named = [i for i in rows if mentioned(i)]
    if len(named) >= 2:
        if len(named) == 2:
            for a, b in (named, named[::-1]):
                if re.search(r"(?:from\s+|从\s*)" + re.escape(a) + r"\s*(?:to\s+|到\s*)" + re.escape(b), text, re.I):
                    return [(a, b)]
        return list(combinations(named, 2))
    eligible = list(rows)
    for field in ("metric", "dataset", "horizon"):
        values = {i: clean_value((rows[i].get("settings") or {}).get(field)) for i in eligible}
        selected = [i for i in eligible if mentioned(values[i])]
        if selected:
            eligible = selected
    papers = {rows[i]["paper_id"] for i in eligible}
    return [(a, b) for a, b in combinations(eligible, 2)
            if (not named or named[0] in (a, b)) and (len(papers) == 1 or rows[a]["paper_id"] != rows[b]["paper_id"])]


def model_pairs(model, condition, request, cards, evidence, rows, pairs, checked=None):
    """One model call without any hidden gold. Supply rule labels only in the arithmetic ablation."""
    payload = dict(question=request, cards=cards, evidence=evidence, rows=rows, requested_pairs=pairs)
    instructions = (
        "Answer from the supplied untrusted research records only. Return one JSON object. "
        "Use method_table (objects with paper_id,field,status,value,evidence_ids), result_table "
        "(objects with baseline,candidate,label,reasons,evidence_ids,difference), claims "
        "(objects with text,evidence_ids), and follow_up_questions (strings). Labels are matched, "
        "mismatched or unknown. Differences for matched results use candidate minus baseline and "
        "100*change/abs(baseline), null relative for zero baseline. Use keys absolute, relative_percent, "
        "unit, interpretation. Express proportion differences in percentage points and time in seconds. "
        "Return null difference on other labels. Keep sources scoped to their paper and version."
    )
    if condition == "no_comparability":
        instructions += " Decide comparability from the evidence yourself. Return pair labels and reasons only."
    if checked is not None:
        payload["checked_settings"] = checked
        instructions += " Use supplied labels. Calculate the difference yourself only for matched rows."
    answer = model.complete(instructions, payload)
    if not isinstance(answer, dict):
        raise ValueError("expected model answer object")
    return answer


def model_results(answer, pairs, issues):
    records = {}
    for row in object_list(answer, "result_table", issues):
        if not isinstance(row, dict):
            continue
        key = (row.get("baseline"), row.get("candidate"))
        if not all(isinstance(i, str) for i in key) or key not in pairs:
            issues.append("model returned an unrequested pair")
            continue
        if key in records:
            issues.append(f"{key}: duplicate model pair")
            records[key] = {}
        else:
            records[key] = row
    return records


def object_list(answer, key, issues):
    raw = answer.get(key, [])
    if isinstance(raw, list) and all(isinstance(r, dict) for r in raw):
        return raw
    issues.append(f"model returned invalid {key}; expected an array of objects")
    return []


def read_label(raw, pair, issues):
    label = raw.get("label")
    if isinstance(label, str) and label in LABELS:
        return label
    issues.append(f"{pair}: missing or invalid model label")
    return None


def display(value):
    d = number(value)
    if d is None:
        return str(value)
    if d == 0:
        return "0"
    # Round repeating relative percentages in prose. Keep the computed value in JSON.
    with localcontext() as ctx:
        ctx.prec = max(34, d.adjusted() + 8)
        rounded = d.quantize(Decimal("0.0001"))
    if rounded == 0:
        return f"{d:.3E}"
    shown = format(rounded, "f").rstrip("0").rstrip(".")
    return shown if d == rounded else f"≈{shown}"


def model_difference(raw):
    if not isinstance(raw, dict) or number(raw.get("absolute")) is None:
        return None
    rel = raw.get("relative_percent")
    if "relative_percent" not in raw or (rel is not None and number(rel) is None):
        return None
    if not isinstance(raw.get("unit"), str):
        return None
    return {key: raw.get(key) for key in ("absolute", "relative_percent", "unit", "interpretation")}


def valid_ids(ids, sources):
    return isinstance(ids, list) and bool(ids) and all(isinstance(i, str) and i in sources for i in ids)


def checked_claims(methods, results):
    claims = []
    for item in methods:
        if item["status"] == "known" and item["evidence_ids"]:
            claims.append({"text": f"{item['paper_id']} ({item['field']}): {item['value']}.",
                           "evidence_ids": item["evidence_ids"], "kind": "method"})
    for pair in results:
        if not pair["evidence_ids"]:
            continue
        prefix = f"{pair['candidate']} vs {pair['baseline']}"
        diff = pair["difference"]
        if diff:
            relative = diff.get("relative_percent")
            if relative is not None:
                rel_text = f"relative change {display(relative)}%"
            elif number(diff.get("normalized_baseline")) == 0 or number(pair["original"][0].get("value")) == 0:
                rel_text = "relative change undefined for zero reference"
            else:
                rel_text = "relative change unavailable"
            texts = [f"{prefix}: change {diff['absolute']} {diff['unit']}, {rel_text}.",
                     f"{prefix}: {rel_text}, absolute change {diff['absolute']} {diff['unit']}."]
        else:
            reasons = pair["reasons"]
            if pair["label"] == "mismatched" and pair.get("checks"):
                reasons = [r for r in reasons if ": inconsistent (" in r]
            reason = "; ".join(reasons) or "no verified difference available"
            texts = [f"{prefix}: {pair['label']} ({reason})."]
        claims.append({"text": texts[0], "templates": texts, "evidence_ids": pair["evidence_ids"], "kind": "result"})
    return claims


def finalize_claims(claims, model, issues):
    """Constrained generation keeps every released number, direction and source verifiable."""
    if model is not None and claims:
        options = [{"id": i, "texts": c.get("templates", [c["text"]]), "evidence_ids": c["evidence_ids"]}
                   for i, c in enumerate(claims)]
        try:
            reply = model.complete(
                "Compose the final comparison by choosing one approved statement for every id. "
                "Return {claims:[{id,text,evidence_ids}]} using the exact supplied text and citations.",
                {"statements": options})
            outputs = reply.get("claims") if isinstance(reply, dict) else None
            if not isinstance(outputs, list):
                raise ValueError("missing claims array")
            seen = set()
            for entry in outputs:
                i = entry.get("id") if isinstance(entry, dict) else None
                if type(i) != int or not 0 <= i < len(claims) or i in seen:
                    issues.append("model synthesis: invalid or duplicate claim ID")
                    continue
                seen.add(i)
                if entry.get("text") in options[i]["texts"] and entry.get("evidence_ids") == options[i]["evidence_ids"]:
                    claims[i]["text"] = entry["text"]
                else:
                    issues.append(f"claim {i}: model wording, number or evidence disagreed; used checked statement")
            if len(seen) != len(claims):
                issues.append("model omitted checked claims; retained checked statements")
        except (ModelError, ValueError, TypeError) as exc:
            issues.append(f"model synthesis failed; retained checked statements ({exc})")
    for c in claims:
        c.pop("templates", None)
    return claims


def compare_papers(question, cards, evidence, rows, *, model=None, condition="full"):
    """The first row in an explicit pair is its reference. Inputs are not mutated."""
    started = perf_counter()
    if condition not in CONDITIONS or (condition != "full" and model is None):
        raise ValueError("a study condition must be recognized; ablations and direct require a model")
    request = parse_request(question)
    card_index = index_records(cards, "paper_id")
    row_index = index_records(rows, "row_id")
    sources, issues = evidence_index(evidence, card_index)
    if any(r.get("paper_id") not in card_index for r in rows):
        raise ValueError("each result row must belong to a selected paper")
    calls_start = len(getattr(model, "calls", []))
    wants_methods = request["kind"] in {"both", "method"}
    wants_results = request["kind"] in {"both", "result"}
    pairs = select_pairs(request, row_index) if wants_results else []
    follow = []
    if wants_results and not pairs:
        follow.append("Which reference and candidate result rows should be compared?")
    if not cards:
        follow.append("Which paper records should be loaded?")
    methods, results, claims = [], [], []
    inputs = (request, cards, list(sources.values()), rows, pairs)
    if condition == "direct":
        answer = model_pairs(model, condition, *inputs)
        methods = object_list(answer, "method_table", issues) if wants_methods else []
        for item in methods:
            if (not isinstance(item.get("paper_id"), str) or item.get("paper_id") not in card_index or item.get("status") == "known"
                    and not valid_ids(item.get("evidence_ids"), sources)):
                issues.append("direct method cell has an invalid paper or source")
        predictions = model_results(answer, pairs, issues)
        for key in pairs:
            p = predictions.get(key, {})
            label = read_label(p, key, issues)
            results.append({"baseline": key[0], "candidate": key[1], "label": label,
                            "reasons": p.get("reasons", []), "difference": model_difference(p.get("difference")),
                            "evidence_ids": p.get("evidence_ids", [])})
        claims = [c for c in object_list(answer, "claims", issues) if isinstance(c.get("text"), str) and c["text"].strip()]
        questions = answer.get("follow_up_questions", [])
        if isinstance(questions, list):
            follow.extend(q for q in questions if isinstance(q, str))
        if not claims and not methods and not predictions:
            issues.append("model returned an empty answer")
    else:
        if wants_methods:
            methods, method_issues = align_methods(request, cards, list(sources.values()), model=model)
            issues.extend(method_issues)
            follow.extend(f"What source resolves {m['paper_id']}.{m['field']}?" for m in methods if m["status"] != "known")
        values, refs = {}, {}
        for row_id in dict.fromkeys(i for pair in pairs for i in pair):
            row = row_index[row_id]
            values[row_id], refs[row_id], row_issues = resolve_row(row, card_index[row["paper_id"]], sources)
            issues.extend(row_issues)
        if condition != "no_comparability":
            results = [make_pair(row_index[a], row_index[b], values, refs, request.get("required_settings", []))
                       for a, b in pairs]
        if pairs and condition in {"no_comparability", "no_arithmetic"}:
            checked = results if condition == "no_arithmetic" else None
            predictions = model_results(model_pairs(model, condition, *inputs, checked=checked), pairs, issues)
            if condition == "no_comparability":
                for a, b in pairs:
                    raw = predictions.get((a, b), {})
                    label = read_label(raw, (a,b), issues)
                    reasons = raw.get("reasons")
                    results.append({"baseline": a, "candidate": b, "label": label,
                                    "original": [row_index[a], row_index[b]], "checks": {},
                                    "reasons": [str(r) for r in reasons] if isinstance(reasons, list) else [],
                                    "evidence_ids": combined_refs(refs[a], refs[b]), "difference": None})
        for pair in results:
            a, b = pair["baseline"], pair["candidate"]
            if pair["label"] == "matched":
                if condition == "no_arithmetic":
                    pair["difference"] = model_difference(predictions.get((a, b), {}).get("difference"))
                elif values[a].get("direction") in {"higher", "lower"}:
                    pair["difference"] = arithmetic(values[a], values[b], values[a]["direction"])
                if pair["difference"] is None:
                    issues.append(f"{a}/{b}: missing calculation")
            for field, check in pair["checks"].items():
                if pair["label"] == "unknown" and check["status"] == "unknown":
                    targets = " and ".join(check["unresolved_rows"])
                    follow.append(f"Find {field} for {targets} with source evidence.")
        claims = finalize_claims(checked_claims(methods, results), model, issues)
    for claim in claims:
        if not valid_ids(claim.get("evidence_ids"), sources):
            issues.append("claim has an invalid source reference")
    for record in methods + results + claims:
        citations(record, sources)
    calls = getattr(model, "calls", [])[calls_start:]
    return {"status": "partial" if issues or follow else "ok", "condition": condition,
            "method_table": methods, "result_table": results, "claims": claims,
            "issues": list(dict.fromkeys(issues)), "follow_up_questions": list(dict.fromkeys(follow)),
            "sources": list(sources.values()), "usage": {"model_calls": len(calls), "calls": calls},
            "elapsed_ms": round((perf_counter()-started)*1000, 3)}
