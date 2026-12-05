"""Conservative setting alignment and signed arithmetic on versioned paper records."""

from decimal import Decimal, InvalidOperation, localcontext
import re


REQUIRED = ("dataset", "dataset_version", "split", "task", "metric", "metric_definition", "aggregation")
# Unit family, scale to the canonical unit, unit for the signed difference.
UNITS = {
    "score": ("score", "1", "score"), "unitless": ("score", "1", "score"),
    "count": ("count", "1", "count"),
    "ratio": ("proportion", "100", "percentage points"),
    "fraction": ("proportion", "100", "percentage points"),
    "%": ("proportion", "1", "percentage points"),
    "percent": ("proportion", "1", "percentage points"),
    "percentage": ("proportion", "1", "percentage points"),
    "s": ("time", "1", "s"), "ms": ("time", "0.001", "s"),
    "us": ("time", "0.000001", "s"), "µs": ("time", "0.000001", "s"),
}
UNKNOWN = {"", "unknown", "missing", "unreported", "not reported", "conflict", "n/a", "?"}
NUMBER_TOKEN = re.compile(r"(?<![\w.])[+\-−]?(?:\d{1,3}(?:,\d{3})+|\d+|(?=\.\d))(?:\.\d+)?(?:[eE][+\-]?\d+)?(?!\w|\.\d)")


def clean_value(raw):
    if isinstance(raw, dict):
        if raw.get("status", "known") != "known":
            return None
        raw = raw.get("value")
    if raw is None or isinstance(raw, (dict, list, bool)):
        return None
    return None if str(raw).strip().casefold() in UNKNOWN else raw


def number(raw):
    try:
        parsed = Decimal(str(raw))
    except (ValueError, InvalidOperation):
        return None
    # Bound pathological exponent/precision inputs from extracted tables.
    if not parsed.is_finite() or abs(parsed.as_tuple().exponent) > 200 or len(parsed.as_tuple().digits) > 200:
        return None
    return parsed


def reported_number(raw):
    """Read a reported point estimate; a printed ± spread stays intact in the original row."""
    if isinstance(raw, str) and "±" in raw:
        parts = raw.split("±")
        if len(parts) != 2:
            return None
        spread = number(parts[1].strip())
        if spread is None or spread < 0:
            return None
        raw = parts[0].strip()
    return number(raw)


def decimal_text(value):
    if value == 0:
        return "0"
    text = format(value, "f")
    return text.rstrip("0").rstrip(".") if "." in text else text


def normalized(value):
    if value is None:
        return None
    return " ".join(str(value).casefold().split())


def unit_spec(value):
    return UNITS.get(normalized(value))


def source_contains_value(value, ids, sources, row):
    """Prefer an identified table cell; fall back to locating the numeral in the passage."""
    target = reported_number(value)
    if target is None:
        return False
    saw_cells = False
    passages = []
    for i in ids:
        source = sources[i]
        cells = source.get("cells")
        # Only unstructured passages can use text fallback; a table may name several rows.
        if cells is None:
            passages.append(source)
        elif isinstance(cells, dict) and row["row_id"] in cells:
            saw_cells = True
            if reported_number(cells[row["row_id"]]) != target:
                return False
    if saw_cells:
        return True
    return any(number(t.group().replace(",", "").replace("−", "-")) == target
               for source in passages for field in ("text", "caption")
               for t in NUMBER_TOKEN.finditer(source.get(field) or ""))


def arithmetic(base, new, direction):
    """Inputs contain verified original scalars and dimensionally compatible units."""
    left, right = unit_spec(base["unit"]), unit_spec(new["unit"])
    if not left or not right or left[0] != right[0]:
        return None
    b, x = number(base["value"]), number(new["value"])
    if b is None or x is None:
        return None
    with localcontext() as ctx:
        ctx.prec = max(34, len(b.as_tuple().digits) + len(x.as_tuple().digits)
                       + abs(b.as_tuple().exponent - x.as_tuple().exponent) + 12)
        b *= Decimal(left[1])
        x *= Decimal(right[1])
        delta = x - b
        relative = 100 * delta / abs(b) if b else None
    change = "unchanged" if not delta else "improved" if (delta > 0) == (direction == "higher") else "worsened"
    return {"absolute": decimal_text(delta),
            "relative_percent": None if relative is None else decimal_text(relative),
            "unit": left[2], "interpretation": change,
            "normalized_baseline": decimal_text(b), "normalized_candidate": decimal_text(x)}


def resolve_row(row, card, sources):
    """Keep upstream states and reject stale, missing, or cross-paper references."""
    issues = []
    settings = row.get("settings") or {}
    if not isinstance(settings, dict):
        raise ValueError(f"{row['row_id']}: settings must be an object")
    data = {**settings, **{key: row.get(key) for key in ("unit", "value", "direction")}}
    values, refs = {}, {}
    for field, raw in data.items():
        ids = raw.get("evidence_ids", row.get("evidence_ids")) if isinstance(raw, dict) else row.get("evidence_ids")
        version = row.get("source_version")
        valid = isinstance(ids, list) and bool(ids) and bool(version) and version == card.get("source_version")
        if valid:
            valid = all(isinstance(i, str) and i in sources and sources[i]["paper_id"] == row["paper_id"]
                        and sources[i]["source_version"] == version for i in ids)
        refs[field] = list(dict.fromkeys(ids)) if valid else []
        if valid:
            if field == "value" and clean_value(raw) is not None and not source_contains_value(clean_value(raw), ids, sources, row):
                issues.append(f"{row['row_id']}.value: cannot corroborate reported value in cited source")
                valid = False
        elif clean_value(raw) is not None:
            issues.append(f"{row['row_id']}.{field}: missing or inconsistent source reference")
        values[field] = clean_value(raw) if valid and row.get("status", "known") == "known" else None
    # Normalize common direction labels. Unknown direction cannot imply improvement.
    direction = normalized(values.get("direction"))
    values["direction"] = {"lower": "lower", "higher": "higher", "lower is better": "lower",
                           "higher is better": "higher"}.get(direction)
    estimate = reported_number(values.get("value"))
    values["value"] = str(estimate) if estimate is not None else None
    return values, refs, issues


def combined_refs(*field_refs):
    return list(dict.fromkeys(i for mapping in field_refs for ids in mapping.values() for i in ids))


def make_pair(base, new, values, refs, requested):
    left, right = values[base["row_id"]], values[new["row_id"]]
    extra = list(dict.fromkeys([*requested, *(base.get("settings") or {}), *(new.get("settings") or {})]))
    if any("forecast" in str(v.get("task") or "").casefold() for v in (left, right)):
        extra.extend(["horizon", "input_features"])
    # All fields put in settings are comparability conditions, including extra task-specific ones.
    fields = list(dict.fromkeys([*REQUIRED, *extra, "direction", "unit", "value"]))
    checks = {}
    reasons = []
    for field in fields:
        a, b = left.get(field), right.get(field)
        a_key, b_key = normalized(a), normalized(b)
        if field == "unit":
            a_spec, b_spec = unit_spec(a), unit_spec(b)
            a_key, b_key = a_spec and a_spec[0], b_spec and b_spec[0]
        if a_key is None or b_key is None:
            state = "unknown"
        elif field == "value" or a_key == b_key:
            state = "consistent"
        else:
            state = "inconsistent"
        checks[field] = {"status": state, "baseline": a, "candidate": b,
                         "baseline_evidence_ids": refs[base["row_id"]].get(field, []),
                         "candidate_evidence_ids": refs[new["row_id"]].get(field, [])}
        if state == "unknown":
            checks[field]["unresolved_rows"] = [row["row_id"] for row, val in ((base, a_key), (new, b_key))
                                                 if val is None]
        if state != "consistent":
            reasons.append(f"{field}: {state} ({a!s} / {b!s})")
    states = {check["status"] for check in checks.values()}
    label = "mismatched" if "inconsistent" in states else "unknown" if "unknown" in states else "matched"
    return {"baseline": base["row_id"], "candidate": new["row_id"], "label": label,
            "original": [base, new], "checks": checks, "reasons": reasons, "difference": None,
            "evidence_ids": combined_refs(refs[base["row_id"]], refs[new["row_id"]])}
