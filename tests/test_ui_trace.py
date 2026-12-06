"""The observability API must preserve real call evidence, including failure details."""
import unittest
from ui.server import _trace

class TraceDetailsTests(unittest.TestCase):
    def test_preserves_inputs_outputs_and_timing(self):
        event = {"tool": "B.search_evidence", "status": "ok", "elapsed_ms": 1.25,
                 "inputs": {"question": "<which paper?>", "paper_ids": ["p1"]},
                 "outputs": {"evidence_ids": ["p1::p2"], "strategy": "lexical"}}
        result = _trace([event])[0]
        self.assertEqual(result["inputs"], event["inputs"])
        self.assertEqual(result["outputs"], event["outputs"])
        self.assertEqual(result["ms"], 1.25)
        self.assertIn("1 hits", result["detail"])

    def test_failed_step_keeps_failure_and_order(self):
        result = _trace([{"tool": "A.get_paper", "status": "ok"},
                         {"tool": "B.search_evidence", "status": "error", "error": "missing index"}])
        self.assertEqual([e["tool"] for e in result], ["A.get_paper", "B.search_evidence"])
        self.assertEqual(result[1]["error"], "missing index")
        self.assertEqual(result[1]["status"], "error")
        self.assertEqual(result[1]["outputs"], {})

    def test_run_id_matches_tools_record_and_sources_remain_grounded(self):
        from ui import server
        case = next(c for c in server.CASES if c["id"] == "base-new")
        result = server._run("adaptive", case["question"], case["paper_ids"])
        self.assertEqual(result["run_id"], server._tools_payload()["last_run"]["run_id"])
        self.assertTrue(all(s["evidence_id"] and s["page"] for s in result["sources"]))
        self.assertTrue(all("inputs" in t and "outputs" in t for t in result["trace"]))

    def test_new_activity_replaces_old_trace(self):
        from ui import server
        run_id = server._record_activity("LLM.chat", {"message_count": 1}, {"model": "test"}, 0.2)
        last = server._tools_payload()["last_run"]
        self.assertEqual(last["run_id"], run_id)
        self.assertEqual([t["tool"] for t in last["trace"]], ["LLM.chat"])

    def test_running_step_is_visible_before_controller_returns(self):
        import threading
        from unittest.mock import patch
        from paper_agent.tracing import trace_step
        from ui import server
        entered, release = threading.Event(), threading.Event()
        result, failures = [], []
        class SlowAgent:
            def answer_question(self, question, paper_ids):
                trace=[]
                with trace_step(trace, "B.search_evidence", question=question) as event:
                    entered.set()
                    if not release.wait(3): raise RuntimeError("test timed out")
                    event["outputs"]={"evidence_ids": ["p::e"], "strategy":"test"}
                return {"status":"ok","answer":"ok","trace":trace,"sources":[],"stop_reason":"done"}
        def run():
            try: result.append(server._run("adaptive", "question", ["p"], request_id="current-request"))
            except Exception as exc: failures.append(exc)
        with patch.dict(server.AGENTS, {"adaptive": SlowAgent()}):
            thread=threading.Thread(target=run);thread.start()
            try:
                self.assertTrue(entered.wait(2))
                running=server._tools_payload()["last_run"]
                self.assertEqual(running["status"],"running")
                self.assertEqual(running["request_id"],"current-request")
                step=next(t for t in running["trace"] if t["tool"]=="B.search_evidence")
                self.assertEqual(step["status"],"running")
                self.assertEqual(step["inputs"]["question"],"question")
                self.assertEqual(step["outputs"],{})
                run_id=running["run_id"]
            finally:
                release.set();thread.join(3)
            self.assertFalse(failures)
            self.assertEqual(result[0]["run_id"],run_id)
            self.assertEqual(result[0]["trace"][0]["status"],"ok")

    def test_observer_records_failure_and_does_not_leak_to_next_request(self):
        from copy import deepcopy
        from paper_agent.tracing import observe_trace, trace_step, PipelineError
        snapshots=[]
        with observe_trace(lambda trace:snapshots.append(deepcopy(trace))):
            with self.assertRaises(PipelineError):
                with trace_step([], "B.search_evidence"):
                    raise ValueError("index unavailable")
        self.assertEqual(snapshots[0][0]["status"],"running")
        self.assertEqual(snapshots[1][0]["status"],"error")
        with trace_step([], "A.get_paper"): pass
        self.assertEqual(len(snapshots),2)

    def test_attribution_distinguishes_teammate_sdk_and_adapters(self):
        from ui.server import _attribution, _display_trace
        self.assertIn("队友 A",_attribution("A.get_paper",{"paper_id":"arxiv_123"},{})["implementation"])
        self.assertIn("D 的本地",_attribution("A.upload",{},{})["implementation"])
        self.assertIn("本步未使用",_attribution("B.search_evidence",{},{"strategy":"saved_hits"})["implementation"])
        self.assertIn("队友 B",_attribution("B.search_evidence",{},{"strategy":"tfidf_baseline"})["implementation"])
        trace=_display_trace([{"tool":"A.get_paper","inputs":{"paper_id":"arxiv_123"},"status":"ok"}],"q",["arxiv_123"],.1,"done",{})
        self.assertEqual([t["module"] for t in trace],["D","A","D"])
        self.assertEqual(trace[-1]["outputs"]["stop_reason"],"done")
