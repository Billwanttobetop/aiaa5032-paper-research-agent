"""Human-written English questions for live B retrieval, never saved evidence hits."""
QUERIES = {
    "caption": "What does the first figure contrast about prompt engineering and context optimization?",
    "methods": "Compare how CoOp and ProGrad learn prompts and preserve pretrained knowledge.",
    "base-new": "Compare CLIP 61.72 Base and 65.91 New accuracy for base-to-new generalization.",
    "needs-review": "Compare 58.18 and 55.87 accuracy in CoOp Table 1: are their evaluation settings comparable?",
}


def question(case):
    original = case["question"]
    return {**original, "text":QUERIES[case["id"]]}
