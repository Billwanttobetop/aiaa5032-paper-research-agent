import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from module_a import build_store
from research import service
from research.review import ResearchReview
from paper_agent.tracing import observe_trace


class NoLLM:
    available=False
    model="offline"


class ReviewTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):cls.base=build_store({"provider":"module_a_full10"})
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory();self.addCleanup(self.tmp.cleanup)
    def papers(self,ids):
        return [{"work_id":p,"title":self.base.get_paper(p).card["title"]} for p in ids]

    def test_discovery_really_calls_sdk_B_and_C_then_stops_on_coverage(self):
        review=ResearchReview(self.base,NoLLM(),Path(self.tmp.name))
        items=self.papers(["arxiv_2109_01134","arxiv_2205_14865"])
        events=[]
        with observe_trace(lambda trace:events.extend(e for e in trace if not any(e is old for old in events))),\
             patch.object(service.provider,"search",return_value={"total":2,"results":items}) as search:
            result=service.run("prompt learning methods",depth="quick",review=review)
        self.assertEqual(search.call_count,1)
        self.assertEqual(result["stop_reason"],"coverage_satisfied")
        analysis=result["analysis"]
        self.assertEqual(analysis["coverage"]["complete_papers"],2)
        self.assertTrue(all(p["scope"]=="full10" for p in analysis["papers"]))
        self.assertEqual(analysis["relationships"][0]["status"],"supported")
        self.assertTrue(any(e["tool"]=="B.search_evidence" and e["outputs"]["strategy"]=="tfidf_sourceaware" for e in events))
        self.assertTrue(any(e["tool"]=="C.compare_papers" for e in events))
        self.assertTrue(all(s["page"] and s["evidence_id"] for s in analysis["sources"]))

    def test_C_gaps_trigger_a_targeted_search_branch_with_budget(self):
        review=ResearchReview(self.base,NoLLM(),Path(self.tmp.name))
        items=[{"work_id":"x","title":"External paper","abstract":"A paper about retrieval methods and evidence evaluation."}]
        with patch.object(service.provider,"search",return_value={"total":1,"results":items}) as search:
            result=service.run("retrieval methods",depth="quick",max_queries=3,review=review)
        self.assertEqual(search.call_count,2)
        self.assertIn("method abstract",search.call_args_list[1].args[0])
        self.assertTrue(result["analysis"]["coverage"]["needs_more"])
        self.assertEqual(result["stop_reason"],"no_new")
        self.assertTrue(all(s["page"] is None for s in result["analysis"]["sources"]))

    def test_metadata_is_not_promoted_to_verified_method(self):
        review=ResearchReview(self.base,NoLLM(),Path(self.tmp.name))
        result=review([{"work_id":"x","title":"Claiming perfect performance"}],"retrieval evidence methods","quick")
        self.assertEqual(result["papers"][0]["scope"],"metadata")
        self.assertEqual(result["method_table"],[])
        self.assertTrue(result["coverage"]["needs_more"])

    def test_abstract_claims_must_be_exact_quotes_checked_by_original_C(self):
        class FakeModel:
            calls=[]
            def complete(self,system,payload):
                if "statements" in payload:return {"claims":[{"id":s["id"],"text":s["texts"][0],"evidence_ids":s["evidence_ids"]} for s in payload["statements"]]}
                source=payload["evidence"][0]
                return {"fields":["research_problem","method"],"cells":[
                    {"paper_id":source["paper_id"],"field":"research_problem","value":"retrieval evidence","evidence_ids":[source["evidence_id"]]},
                    {"paper_id":source["paper_id"],"field":"method","value":"fabricated perfect method","evidence_ids":[source["evidence_id"]]}]}
        review=ResearchReview(self.base,NoLLM(),Path(self.tmp.name),model=FakeModel())
        result=review([{"work_id":"x","title":"Study","abstract":"We study retrieval evidence with source alignment."}],"retrieval evidence methods","quick")
        cells={r["field"]:r for r in result["method_table"]}
        self.assertEqual(cells["research_problem"]["status"],"known")
        self.assertEqual(cells["method"]["status"],"unknown")
        self.assertNotIn("fabricated perfect method",str(cells["method"].get("value")))
