# Classroom demonstration project

Use the project folder `demo/课堂项目`. It contains two public PDFs with verified Full10 versions and a small research note. No personal conversation history is distributed.

## Try the interface

1. Start the application and enter your own DeepSeek key in Settings.
2. Open `demo/课堂项目` as a local project folder using the left sidebar.
3. Text research: ask “Survey CoOp, CoCoOp, ProGrad and MaPLe prompt learning. Compare research problems and methods using source evidence.”
4. Paper-seeded research: select both PDFs in Files & Notes, then ask “Find related papers on prompt-gradient alignment and generalization using both selected papers as seeds. Compare methods and identify evidence gaps.”
5. For a focused comparison, select both PDFs and ask “Compare how CoOp and ProGrad learn prompts and preserve pretrained knowledge.” Open an evidence citation to continue the conversation beside the PDF.
6. Switch to Workflow. It shows the current real execution and the latest public model output line. Details remain collapsed.

## Run all four long cases

With the server running:

```sh
.venv/bin/python -B demo/verify_modules.py
.venv/bin/python -B demo/run_long_cases.py
```

The runner creates a separate `Orchestration Showcase` folder, copies only the sample PDFs/records, saves four project conversations, and restores the previously active project. New request/response/trace records go to ignored `demo/results/` directories. Live model and search calls use your own account and can incur charges.

## Dated real run, 5 December 2026

The records under `cases/` are historical evidence. The application never uses them to answer a new request or simulate live tool calls. Search results and timing can change. “Partial” is a valid outcome when C cannot verify enough fields within the budget.

| Case | Actual steps | C calls | Stop reason | Run ID |
| --- | ---: | ---: | --- | --- |
| 01_research_and_alignment | 36 | 2 | budget | `11464d009c01` |
| 02_seeded_research_feedback | 57 | 4 | budget | `e8a68e459c01` |
| 03_numeric_recheck | 9 | 2 | done | `bc786e4321d3` |
| 04_unknown_is_preserved | 10 | 2 | no_progress | `2cc41092e4c4` |

The first research case retained 0 fully verified problem/method pairs out of a target of 3. The seeded case retained 2 fully verified papers out of a target of 3. Both stopped at the query budget and left the remaining fields unresolved. These are demonstrations of bounded incomplete research, not claims of a completed field survey.

The numeric case obtains A's exact missing condition references, reruns C, and labels CLIP Base 61.72 versus New 65.91 as `mismatched`, with no difference or ranking. The fourth case keeps A's genuinely unresolved row state as `unknown` and stops after no progress.

## Sample sources

- CoOp: [Learning to Prompt for Vision-Language Models](https://arxiv.org/abs/2109.01134), arXiv v1. The included PDF hash must match A's snapshot.
- ProGrad: [Prompt-aligned Gradient for Prompt Tuning](https://arxiv.org/abs/2205.14865), the source version recorded by A. The included PDF hash must match A's snapshot.

`prepare.py` validates the PDFs against A's source hashes and regenerates their project records. The Full10 SDK and original evidence remain unchanged.

## Chinese classroom cases

See [中文演示指南](中文演示指南.md). `run_long_cases.py` now defaults to Chinese questions. Use `--lang en` for English. Dated Chinese records are in `cases/zh/`; they are separate runs from the English slides.
