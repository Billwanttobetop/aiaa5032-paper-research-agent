"""Translate the frozen SDK's field states and reported measurements for Module C."""

import re
from decimal import Decimal, InvalidOperation


def status(upstream):
    return {"extracted": "known", "conflict": "conflict"}.get(upstream, "unknown")


def quote_available(source):
    """An exact source span is locatable. Semantic support is a separate review label."""
    return bool(source and source.get("alignment_status") == "raw_exact"
                and source.get("raw_substring_verified") is True
                and source.get("semantic_support") != "rejected" and source.get("raw_text"))


def card_field(field, registry):
    ids = field.get("evidence_ids", [])
    state = status(field["status"])
    if (state == "known" and (field.get("support_status") != "located" or not ids
                             or not all(quote_available(registry.get(i)) for i in ids))):
        state = "unknown"
    value = field.get("value")
    display = ", ".join(map(str, value)) if isinstance(value, list) else str(value) if value is not None else None
    return {**field, "upstream_status": field["status"], "source_value": value, "status": state,
            "value": display, "quotes": {i: registry[i]["raw_text"] for i in ids if quote_available(registry.get(i))}}


_NUM = r"[+−-]?(?:\d+(?:\.\d*)?|\.\d+)(?:[eE][+-]?\d+)?"
_PLAIN = re.compile(rf"\s*({_NUM})\s*%?\s*(?:(?:±\s*{_NUM}\s*%?)|(?:\[\s*{_NUM}\s*\]))?\s*")


def cell_point(row, source):
    """Independently read a point estimate only from the precise reported cell.

    A normalized match in a merged cell can include other columns' values. Such
    a cell remains inspectable, but never confirms a scalar supplied by the SDK.
    """
    raw = source.get("raw_text") if source else None
    if not quote_available(source) or source.get("source_kind") != "table_cell" or raw != row["raw_value"]:
        return None
    match = _PLAIN.fullmatch(raw)
    if match:
        point = match.group(1)
    else:
        # Some cells print a word followed by a single value in parentheses.
        match = re.fullmatch(rf"[^\d()]+\(\s*({_NUM})\s*\)\s*", raw)
        if not match:
            return None
        point = match.group(1)
    point = point.replace("−", "-")
    try:
        return point if Decimal(point) == Decimal(str(row["numeric_value"])) else None
    except InvalidOperation:
        return None


def result_row(native, version, registry):
    field_refs = native["field_evidence"]
    value_ids = field_refs.get("value", [])
    row_state = status(native["status"])

    def bind(value, ids, *, supported=True):
        usable = supported and ids and value is not None and all(quote_available(registry.get(i)) for i in ids)
        state = row_state if row_state != "known" else "known" if usable else "unknown"
        return {"value": value, "status": state, "evidence_ids": list(ids)}

    # Header paths accompany the source cell. When a field is directly printed
    # in those headers, that cell can locate it even without a separate quote.
    headers = {str(h).strip().casefold() for h in native["row_header_path"] + native["col_header_path"]}

    def refs(key, value):
        if field_refs.get(key):
            return field_refs[key]
        return value_ids if value is not None and str(value).strip().casefold() in headers else []

    settings = {k: bind(native.get(k), refs(k, native.get(k))) for k in ("dataset", "split", "task", "metric")}
    for key, value in native["setting"].items():
        ids = field_refs.get("setting." + key) or field_refs.get(key) or field_refs.get("setting") or refs(key, value)
        # JSON booleans are meaningful experimental settings; C's scalar
        # representation distinguishes true/false and missing.
        value = str(value).lower() if isinstance(value, bool) else value
        settings[key] = bind(value, ids)
    for key in ("dataset_version", "metric_definition", "aggregation"):
        settings.setdefault(key, bind(None, []))
    direction = {"higher_better": "higher", "lower_better": "lower"}.get(native["metric_direction"])
    supported = len(value_ids) == 1 and cell_point(native, registry.get(value_ids[0])) is not None
    all_ids = list(dict.fromkeys(i for ids in field_refs.values() for i in ids))
    return {**native, "row_id": native["result_id"], "source_version": version, "upstream_status": native["status"],
            "status": row_state, "settings": settings, "value_evidence_ids": list(value_ids), "evidence_ids": all_ids,
            "value": bind(native["numeric_value"], value_ids, supported=supported),
            "reported_unit": native["unit"], "unit": bind(native["unit"], refs("unit", native["unit"])),
            "direction": bind(direction, field_refs.get("metric_direction", []))}
