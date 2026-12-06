# Module D policy comparison

This is a small paired offline evaluation, not a general answer-accuracy benchmark. It holds the A/B/C implementations, 12 English task questions, selected papers and first B retrieval (top_k=5) fixed, and changes the D policy. Four tasks are lookup, four are method comparison and four are numeric comparison. No external search or model generation is enabled.

| Policy | Completed tasks | Method tasks | Numeric tasks | Mean A/B/C calls |
| --- | ---: | ---: | ---: | ---: |
| Single pass A/B/C | 4/12 | 0/4 | 0/4 | 3.0 |
| Full D feedback loop | 10/12 | 4/4 | 2/4 | 6.2 |
| Exact reference refill only | 10/12 | 4/4 | 2/4 | 6.0 |
| Search loop only | 4/12 | 0/4 | 0/4 | 4.4 |

All policies complete 4/4 lookup tasks. Completion means `status == "ok"` with no follow-up items under C/controller acceptance. It is not independently annotated factual accuracy. Mean tool calls includes A paper loads, A exact evidence reads, B retrievals and C comparisons. D can retrieve extra evidence within its limits, so this is not an equal-cost comparison. It excludes network/model and UI latency.

The gain in this task set comes from retrieving declared A source references. Search-only recovery does not yield extra completions here. The full loop leaves two cases incomplete rather than forcing numeric conclusions. The set contains only 12 designed tasks from Full10 and does not establish open-domain or online performance. Three deterministic reruns confirm stable outcomes and are not 36 independent questions.

## Reproduce

After installing project dependencies:

```sh
python -B -m module_d.evaluate --policies fixed,adaptive,refill-only,search-only --repeats 3 --out demo/evaluation/rerun.json
```

`d_policy_results.json` contains all 144 case-policy-repeat records. `d_policy_trace_audit.json` adds one full trace/output per case and policy, input/code hashes, recovery bounds and safety checks. All four policies receive identical initial evidence IDs for each question. The trace audit contains 48 case-policy pairs, zero missing claim-to-source links and zero numeric differences on nonmatched results. Link integrity is not a semantic accuracy judgment. Use code/input hashes to identify the evaluated version before comparing later edits.
