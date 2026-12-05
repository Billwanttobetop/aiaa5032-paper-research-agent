import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from module_b.adapter import build_search
from module_b.evaluation import metrics, choose_threshold, choose_bonus
from module_b.retriever import RankedEvidenceSearch, METHODS
from module_b.test_contract import ExampleStore
from module_b.variants import Variants
from module_c.model import ModelError
from paper_agent.boundaries import CheckedSearch
from paper_agent.runtime import build_agent


class ClientDouble:
    model="unit"
    endpoint="http://localhost/test"
    temperature=0
    max_tokens=200
    def __init__(self):
        self.calls=[]
    def complete(self,prompt,payload):
        self.calls.append({"status":"ok","prompt_tokens":10,"completion_tokens":1,"cost_rmb":0})
        return {"query":"train CNN" if "Translate" in prompt else "networks"}


class RankTests(unittest.TestCase):
    def setUp(self):
        self.store=ExampleStore()
        for key,s in self.store.records.items():
            s.update(text="cnn networks" if key!="a2" else "training",section_path=["Results"] if key=="b" else ["Methods"])
        self.store.records["z"]=dict(self.store.records["a1"],evidence_id="z")
        self.search=build_search({"module_b":{"paper_ids":["A","B","empty"]}},self.store)
        self.checked=CheckedSearch(self.search,self.store)

    def test_selection_alias_and_integrity(self):
        r=self.checked.search_evidence("CNN",["B","A","empty"],1)
        self.assertEqual(r.excluded_by_budget,["B"])
        self.assertEqual(r.no_evidence,["empty"])
        d,=r.evidence
        self.assertEqual((d["evidence_id"],d["aliases"]),("a1",["z"]))
        self.assertNotIn("score",self.store.get_evidence("a1"))
        self.assertEqual(metrics([d],{"z":"A","b":"B"}),dict(hit=1,paper_coverage=.5,complete=0,no_positive=False))
        self.assertEqual(len(self.checked.search_evidence("CNN",["A","B"],99).evidence),2)
        self.assertTrue(metrics([],{})["no_positive"])

    def test_threshold_and_section(self):
        self.search.method="Section"
        r=self.checked.search_evidence("results CNN",["A","B"])
        self.assertEqual(r.evidence[0]["paper_id"],"B")
        self.assertEqual(self.search.last["scores"]["b"]["bonus"],.05)
        self.assertEqual(self.checked.search_evidence("results nonexistent",["A"]).no_evidence,["A"])
        score=self.search.last["scores"]
        self.search.threshold=1.1
        self.assertFalse(self.checked.search_evidence("results CNN",["B"]).evidence)

    def test_input_and_version(self):
        for q,p,k in [("",["A"],1),("ok",[],5),("ok",["A","A"],5),("ok",["A"],True)]:
            with self.assertRaises(ValueError):self.checked.search_evidence(q,p,k)
        with self.assertRaises(KeyError):self.checked.search_evidence("cnn",["absent"])
        self.store.records["a1"]["source_version"]="replaced"
        with self.assertRaisesRegex(ValueError,"version changed"):self.checked.search_evidence("cnn",["A"])

    def test_shared_translation_and_single_rewrite(self):
        with tempfile.TemporaryDirectory() as temp:
            path=Path(temp)/"unit.sqlite"
            client=ClientDouble()
            self.search.variants=Variants(path,client,"unit")
            for method in METHODS:
                self.search.method=method
                r=self.checked.search_evidence("网络",["A","B"])
                self.assertTrue(r.evidence)
                self.assertEqual(self.search.last["english"],"train CNN")
                if method in ("Rewrite","Combined"):
                    self.assertEqual(self.search.last["rewrite"],"networks")
            self.assertEqual(len(client.calls),2)
            self.search.variants=Variants(path,batch="unit")
            self.assertIn("combined",self.checked.search_evidence("网络",["A"]).strategy)
            self.assertTrue(all(e["status"]=="cached" for e in self.search.last["events"]))

    def test_missing_cache_and_network_failure(self):
        self.search.variants=Variants()
        self.search.method="Rewrite"
        r=self.checked.search_evidence("中文",["A"])
        self.assertTrue(r.strategy.endswith("translation_unavailable"))
        self.assertEqual(r.no_evidence,["A"])
        self.assertTrue(self.checked.search_evidence("cnn",["B"]).strategy.endswith("original_fallback"))
        class Broken(ClientDouble):
            def complete(self,*args):
                self.calls.append({"status":"error","request_sent":True})
                raise ModelError("Provider returned HTTP 503.")
        with tempfile.TemporaryDirectory() as temp:
            self.search.variants=Variants(Path(temp)/"test.sqlite",Broken(),"unit")
            self.assertTrue(self.checked.search_evidence("cnn",["B"]).evidence)
            self.assertEqual(len(self.search.last["events"][0]["calls"]),2)

    def test_equal_numeric_cells_stay_distinct(self):
        for key, split in [("a1","base"),("a2","new")]:
            self.store.records[key].update(source_kind="table_cell",type="table",text="61.1",
                cells={key:"61.1"},row_header_path=["CLIP"],col_header_path=[split])
        s=RankedEvidenceSearch(self.store,["A"])
        r=CheckedSearch(s,self.store).search_evidence("CLIP base new",["A"])
        self.assertEqual({d["evidence_id"] for d in r.evidence},{"a1","a2"})
        self.assertTrue(all(not d.get("aliases") for d in r.evidence))

    def test_zero_similarity_and_inclusive_threshold(self):
        hit=self.checked.search_evidence("cnn",["A"]).evidence[0]
        self.search.threshold=hit["score"]
        self.assertEqual(self.checked.search_evidence("cnn",["A"]).evidence[0]["score"],hit["score"])
        self.assertFalse(self.checked.search_evidence("unseenxyz",["A"]).evidence)

    def test_threshold_and_bonus_selection(self):
        grid=[dict(method=m,threshold=t,hit=1,complete=float(t<.05 or m=="Baseline"))
              for m in ("Baseline","Rewrite") for t in (0,.02,.05)]
        self.assertEqual(choose_threshold(grid),.02)
        self.assertEqual(choose_bonus([dict(hit=1,complete=1,bonus=b) for b in (.1,0,.05)]),0)


class Full10Ranked(unittest.TestCase):
    def test_opt_in_figure_caption_through_team_agent(self):
        config = {"provider": "module_a_full10", "module_b": {"method": "SourceAware"}}
        agent = build_agent(config)
        run = agent.answer_question(
            {"text": "What does the first figure contrast about prompt engineering and context optimization?",
             "kind": "lookup"}, ["arxiv_2109_01134"])
        outputs = next(t["outputs"] for t in run["trace"] if t["tool"] == "B.search_evidence")
        self.assertEqual(outputs["strategy"], "tfidf_sourceaware")
        self.assertEqual(outputs["evidence_ids"][0], "arxiv_2109_01134::fig_000::ev_caption")
        self.assertEqual(run["sources"][0]["page"], 2)

    def test_value_cell_flows_through_checked_boundary_to_c(self):
        config={"provider":"module_a_full10","cases":[{"question":{"text":"unused"},"paper_ids":[],"hits":[]}]}
        with patch.dict("os.environ",{"AIAA_B_METHOD":"Baseline","AIAA_B_MODE":"replay"}):
            agent=build_agent(config)
        p="arxiv_2205_14865"
        question={"text":"Compare CLIP 61.72 Base and 65.91 New accuracy for base-to-new generalization.","kind":"result"}
        run=agent.answer_question(question,[p])
        hit=next(t["outputs"] for t in run["trace"] if t["tool"]=="B.search_evidence")
        self.assertEqual(hit["strategy"],"tfidf_baseline")
        ids=set(hit["evidence_ids"])
        b=agent.store.get_paper(p)
        expected={r["row_id"] for r in b.rows if ids.intersection(r["value_evidence_ids"])}
        self.assertTrue(expected)
        self.assertEqual(expected,set(run["comparison"]["input_scope"]["selected_row_ids"]))
