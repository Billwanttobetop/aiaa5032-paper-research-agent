import json
import unittest
from unittest.mock import patch
from copy import deepcopy
from ui.execution import Execution
from ui.llm import LLM
from paper_agent.tracing import observe_trace, trace_step


class ExecutionTests(unittest.TestCase):
    def test_structured_public_output_keeps_text_instead_of_brackets(self):
        from ui.llm import public_output_line
        self.assertEqual(public_output_line('{"translations":[{"id":"p","text":"保留原文，继续核对。"}]}'),
                         '保留原文，继续核对。')
        self.assertEqual(public_output_line('first line\nlatest visible line\n}'),'latest visible line')
    def test_real_numeric_comparison_resolves_declared_condition_references(self):
        from paper_agent.runtime import build_agent
        p="arxiv_2205_14865"
        q={"text":"Compare CLIP Base and New accuracy 61.72 and 65.91.","kind":"result",
           "pairs":[[p+"::tab_001::T1::res_0000",p+"::tab_001::T1::res_0001"]]}
        result=build_agent({"provider":"module_a_full10"}).answer_question(q,[p])
        self.assertEqual(result["status"],"ok")
        pair=result["comparison"]["result_table"][0]
        self.assertEqual(pair["label"],"mismatched")
        self.assertIsNone(pair["difference"])
        self.assertEqual(pair["checks"]["split"]["status"],"inconsistent")
        self.assertEqual({pair["checks"]["split"]["baseline"],pair["checks"]["split"]["candidate"]},{"Base","New"})
        self.assertTrue(any(t["tool"]=="A.get_evidence" for t in result["trace"]))

    def test_natural_language_multi_paper_comparison(self):
        from paper_agent.runtime import build_agent
        run=build_agent({"provider":"module_a_full10"}).answer_question(
            "Compare how CoOp and ProGrad learn prompts and preserve pretrained knowledge.",
            ["arxiv_2109_01134","arxiv_2205_14865"])
        self.assertIn(run["status"],("ok","partial"))
        self.assertTrue(any(t["tool"]=="C.compare_papers" for t in run["trace"]))
        from ui.context import answer_selected
        scoped=answer_selected(build_agent({"provider":"module_a_full10"}),
            "Compare how CoOp and ProGrad learn prompts and preserve pretrained knowledge.",
            ["arxiv_2109_01134","arxiv_2205_14865"])
        self.assertEqual(scoped["status"],"ok")

    def test_nested_events_keep_real_start_order(self):
        execution = Execution()
        with observe_trace(execution.update):
            with trace_step([], "D.decide_depth"):
                with trace_step([], "LLM.generate"): pass
        self.assertEqual([e["tool"] for e in execution.events],["D.decide_depth","LLM.generate"])
        self.assertTrue(all(e["status"]=="ok" for e in execution.events))

    def test_stream_shows_only_latest_public_line_and_usage(self):
        class Response:
            headers={"Content-Type":"text/event-stream"}
            def __enter__(self): return self
            def __exit__(self,*args): pass
            def __iter__(self):
                for delta in [{"reasoning_content":"PRIVATE MUST NEVER BE SHOWN"},
                              {"content":"first line\n"},{"content":"latest visible line"}]:
                    yield ("data: "+json.dumps({"choices":[{"delta":delta}]})+"\n").encode()
                yield b'data: {"choices":[],"usage":{"completion_tokens":7}}\n'
                yield b'data: [DONE]\n'
        snapshots=[]
        with patch("ui.llm._OPENER.open",return_value=Response()), observe_trace(lambda t:snapshots.append(deepcopy(t))):
            text=LLM("https://example.invalid","test-key","test-model").chat([{"role":"user","content":"test"}])
        self.assertEqual(text,"first line\nlatest visible line")
        final=snapshots[-1][0]["outputs"]
        self.assertEqual(final["latest_line"],"latest visible line")
        self.assertEqual(final["usage"]["completion_tokens"],7)
        self.assertNotIn("PRIVATE",json.dumps(snapshots))
        self.assertNotIn("test-key",json.dumps(snapshots))

    def test_full10_method_followup_resolves_A_references_without_changing_B_C(self):
        from paper_agent.runtime import build_agent
        run=build_agent({"provider":"module_a_full10"}).answer_question(
            {"text":"Compare how CoOp and ProGrad learn prompts.","kind":"method","fields":["method"]},
            ["arxiv_2109_01134","arxiv_2205_14865"])
        self.assertEqual(run["status"],"ok")
        self.assertEqual(run["stop_reason"],"done")
        self.assertTrue(any(t["tool"]=="A.get_evidence" for t in run["trace"]))
        self.assertLessEqual(run["budget"]["rounds"],2)
        self.assertTrue(all(s.get("page") and s.get("evidence_id") for s in run["sources"]))
