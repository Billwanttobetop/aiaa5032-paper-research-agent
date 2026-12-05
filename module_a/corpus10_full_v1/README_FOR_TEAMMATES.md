# AIAA5032 Module A — Structured Evidence Bundle & SDK Guide

This directory contains Module A's structured multimodal evidence outputs and a **zero-dependency Python SDK** (`module_a_sdk.py`) for integration with **Module B (Retrieval)**, **Module C (Comparison & Calculation)**, and **Module D (Orchestration & Cited QA)**.

## 1. Included Files

| File | Description | Primary Consumer |
|---|---|---|
| `papers.json` | 7 grounded paper-card fields (`title`, `year`, `research_problem`, `method`, `datasets`, `metrics`, `main_results`) + linked `result_ids` & `figure_ids` | B / C / D |
| `chunks.jsonl` | Section-aware text chunks (`source_text` verbatim + `index_text` with section headers + `source_segments` mapping to 1-based PDF pages & top-left PDF-point `bbox`) | **Module B** |
| `results.jsonl` | Condition-bound experimental records (`method`, `dataset`, `task`, `split`, `metric`, `raw_value`, `numeric_value` as Decimal string, `unit`, `setting`, `row_header_path`, `col_header_path`, `field_evidence`) | **Module C** |
| `figures.jsonl` + `assets/` | Cropped figures (`body_crop` & `context_crop` via portable relative paths), `caption_source`, `generated_description`, typed `structured_facts` (`architecture` / `quantitative_plot`), and provenance-tagged `claims` | **Module B & D** |
| `evidence.jsonl` | Unified provenance registry (`text`, `caption`, `table_cell`, `figure_region`) with PDF page, `bbox` in PDF points, and `char_interval` / `cell` coordinates | **Module B / C / D** |
| `module_a_sdk.py` | Zero-dependency Python 3 standard-library client (`EvidenceStore`, `get_paper`, `get_figure`, `get_evidence`) | **All Modules** |
| `contract_v0_2.schema.json` | Frozen JSON Schema v0.2 contract (`0` validation errors verified) | **All Modules** |
| `digestables_reference_table.json` | Expert cross-paper comparison dimensions from `ArXivDIGESTables` (`tabid=ee7717e7`) for designing end-to-end system queries | **Module C & D** |

---

## 2. Zero-Dependency Quickstart (No `pip install` Required)

```python
from module_a_sdk import configure_default_store, get_paper, get_figure, get_evidence

store = configure_default_store(".")  # path to this folder
print("Available papers:", store.list_paper_ids())

# 1. Paper card + all validated experimental tuples + figure summaries
p = get_paper(store.list_paper_ids()[0])
print(p["status"], p["paper"]["fields"]["title"]["value"], "results:", p["results_count"])

# 2. Figure crops (with auto-resolved local file paths) + structured visual facts
fig_id = p["figures_summary"][0]["figure_id"]
f = get_figure(p["paper"]["paper_id"], fig_id)
print("Local PNG path:", f["figure"]["image_assets"][0]["resolved_path"])
print("Structured facts:", f["figure"]["structured_facts"])

# 3. Exact source provenance (1-based PDF page, bbox, verbatim quote or cell coords)
sample_ev_id = p["results"][0]["field_evidence"]["value"][0]
ev = get_evidence(sample_ev_id)
print(ev["evidence"]["location"], ev["evidence"]["raw_text"])
```

---

## 3. Contract Rules by Downstream Module

* **For Module B (Retrieval)**:
  * You may index `chunk.index_text` and `figure.generated_description`, **but always return `chunk_id` / `figure_id` / `evidence_id` and `source_kind`** so Module D cites original paper spans/crops rather than model-generated descriptions.
* **For Module C (Comparison & Arithmetic)**:
  * Parse `result.numeric_value` using Python ` decimal.Decimal` (never float approximations; `raw_value` preserves `±` uncertainty and `[+delta]` notations).
  * Check `dataset`, `split` (e.g., `Seen`/`Base` vs `Unseen`/`New`), `unit`, and `setting` (e.g., `backbone`, `shots`) before computing differences; flag mismatched conditions as non-comparable!
* **For Module D (Agent Orchestration)**:
  * Check `status` (`ok` / `partial` / `failed`) on `get_paper`, `get_figure`, and `get_evidence`, and check field-level `status` (`extracted` / `not_found` / `ambiguous` / `conflict` / `needs_review`).
