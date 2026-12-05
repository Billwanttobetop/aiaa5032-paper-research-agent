"""Offline acceptance tests for the teammate's released SDK and the live team entry."""

import hashlib
import json
import subprocess
import sys
import unittest
from pathlib import Path

from module_a import build_store
from module_a.corpus10_full_v1.module_a_sdk import EvidenceStore
from module_b.adapter import StarterSearch
from module_c import compare_papers
from module_d.adapter import FixedController
from paper_agent.contracts import SearchResult
from paper_agent.runtime import build_agent
from paper_agent.tracing import PipelineError


ROOT = Path(__file__).resolve().parents[1]
RELEASE = ROOT / "module_a" / "corpus10_full_v1"
CONFIG = ROOT / "examples" / "full10.json"
COOP = "arxiv_2109_01134"
PROGRAD = "arxiv_2205_14865"


class Full10ReleaseTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.raw = EvidenceStore(RELEASE)
        cls.store = build_store({"provider": "module_a_full10"})
        cls.bundles = {p: cls.store.get_paper(p) for p in cls.raw.list_paper_ids()}
        cls.ids = {p: set(bundle.evidence_ids) for p, bundle in cls.bundles.items()}

    def test_every_validated_result_retains_identity_value_and_review_state(self):
        self.assertEqual((len(self.bundles), len(self.raw.results)), (10, 2346))
        for paper_id, bundle in self.bundles.items():
            paper = self.raw.papers[paper_id]
            self.assertEqual(bundle.card["paper_id"], paper_id)
            version = "sha256:" + paper["document_sha256"]
            self.assertEqual(bundle.card["source_version"], version)
            self.assertCountEqual([r["row_id"] for r in bundle.rows], paper["result_ids"])
            self.assertEqual(len(self.ids[paper_id]), len(bundle.evidence_ids))
            for row in bundle.rows:
                raw = self.raw.results[row["row_id"]]
                self.assertEqual(row["paper_id"], paper_id)
                self.assertEqual(row["source_version"], version)
                self.assertEqual(row["upstream_status"], raw["status"])
                for field in ("raw_value", "numeric_value", "row_header_path", "col_header_path", "field_evidence"):
                    self.assertEqual(row[field], raw[field], (row["row_id"], field))
                if raw["status"] != "extracted":
                    self.assertNotEqual(row.get("status", "known"), "known", row["row_id"])

    def test_all_registry_records_resolve_to_the_original_paper_page_and_geometry(self):
        self.assertEqual(len(self.raw.evidence), 3750)
        for eid, raw in self.raw.evidence.items():
            got = self.store.get_evidence(eid)
            paper_id = raw["paper_id"]
            self.assertIn(eid, self.ids[paper_id])
            self.assertEqual((got["evidence_id"], got["paper_id"], got["page"]),
                             (eid, paper_id, raw["location"]["pdf_page"]))
            self.assertEqual(got["source_version"], self.bundles[paper_id].card["source_version"])
            self.assertEqual(got["location"], raw["location"], eid)
            for field in ("raw_text", "source_kind", "semantic_support"):
                self.assertEqual(got[field], raw[field], (eid, field))
            if raw["semantic_support"] == "rejected":
                self.assertFalse(got.get("text"), eid)
                self.assertNotIn("cells", got, eid)

    def test_text_chunks_keep_page_specific_citations(self):
        self.assertEqual(len(self.raw.chunks), 255)
        for cid, chunk in self.raw.chunks.items():
            pages = sorted({s["location"]["pdf_page"] for s in chunk["source_segments"]})
            for page in pages:
                eid = cid if len(pages) == 1 else f"{cid}::page_{page}"
                self.assertIn(eid, self.ids[chunk["paper_id"]])
                evidence = self.store.get_evidence(eid)
                self.assertEqual((evidence["chunk_id"], evidence["type"], evidence["page"]),
                                 (cid, "text", page))
                # The first original source span on this file page must occur in its citation.
                seg = next(s for s in chunk["source_segments"] if s["location"]["pdf_page"] == page)
                excerpt = chunk["source_text"][seg["chunk_start"]:seg["chunk_end"]]
                self.assertIn(excerpt, evidence["text"], eid)

    def test_all_figures_resolve_and_assets_match_the_sdk_digests(self):
        self.assertEqual(len(self.raw.figures), 74)
        seen = set()
        for fid, raw in self.raw.figures.items():
            self.assertIn(fid, self.ids[raw["paper_id"]])
            figure = self.store.get_figure(fid)
            self.assertEqual(figure["evidence_id"], fid)
            self.assertEqual(figure["paper_id"], raw["paper_id"])
            self.assertEqual(figure["caption_source"], raw["caption_source"])
            self.assertEqual(figure["generated_description"], raw["generated_description"])
            # Original metadata survives even when the adapter withholds it from D.
            if figure.get("caption"):
                self.assertEqual(figure["caption"], raw["caption_source"]["value"])
                self.assertEqual(raw["caption_source"]["status"], "extracted")
            if raw["status"] != "ok":
                self.assertIsNone(figure.get("description"))
            expected = {asset["path"]: asset["sha256"] for asset in raw["image_assets"]}
            self.assertEqual({a["path"]: a["sha256"] for a in figure["image_assets"]}, expected)
            for asset in figure["image_assets"]:
                path = (RELEASE / asset["path"]).resolve()
                self.assertTrue(path.is_relative_to(RELEASE))
                self.assertEqual(hashlib.sha256(path.read_bytes()).hexdigest(), expected[asset["path"]])
                seen.add(path)
        self.assertEqual(len(seen), 148)


class Full10HandoffTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.config = json.loads(CONFIG.read_text(encoding="utf-8"))
        cls.cases = {case["id"]: case for case in cls.config["cases"]}
        # Pin only the sample retrieval and fixed orchestration for regression. A and C are real.
        cls.agent = build_agent(cls.config, search_factory=StarterSearch, controller_factory=FixedController)

    def replay(self, case_id):
        case = self.cases[case_id]
        return self.agent.answer_question(case["question"], case["paper_ids"])

    def test_two_papers_match_the_released_method_summaries_and_original_passages(self):
        run = self.replay("methods")
        self.assertEqual(run["comparison"]["usage"]["model_calls"], 0)
        methods = {r["paper_id"]: r for r in run["comparison"]["method_table"]}
        self.assertEqual(set(methods), {COOP, PROGRAD})
        sources = {s["evidence_id"]: s for s in run["sources"]}
        for p, phrase, pages in ((COOP, "Context Optimization", [1, 2]), (PROGRAD, "ProGrad", [1])):
            row = methods[p]
            self.assertEqual(row["status"], "known")
            self.assertIn(phrase, row["value"])
            self.assertEqual(sorted(sources[e]["page"] for e in row["evidence_ids"]), pages)
            for q in row["source_quotes"]:
                self.assertIn(q["quote"], sources[q["evidence_id"]]["text"])
        self.assertEqual([e["tool"] for e in run["trace"]],
                         ["A.get_paper", "A.get_paper", "B.search_evidence", "C.compare_papers"])

    def test_distinct_supported_class_splits_take_precedence_over_missing_fields(self):
        run = self.replay("base-new")
        pair, = run["comparison"]["result_table"]
        self.assertEqual(pair["label"], "mismatched")
        self.assertIsNone(pair["difference"])
        self.assertEqual([r["numeric_value"] for r in pair["original"]], ["61.72", "65.91"])
        split = pair["checks"]["split"]
        self.assertEqual((split["status"], split["baseline"], split["candidate"]),
                         ("inconsistent", "Base", "New"))
        self.assertEqual({s["page"] for s in run["sources"]}, {7})

    def test_unresolved_extraction_cannot_be_ranked(self):
        run = self.replay("needs-review")
        self.assertEqual(run["status"], "partial")
        row, = run["comparison"]["result_table"]
        self.assertEqual(row["label"], "unknown")
        self.assertIsNone(row["difference"])
        self.assertEqual([r["upstream_status"] for r in row["original"]], ["needs_review"]*2)
        self.assertEqual([r["raw_value"] for r in row["original"]], ["58.18", "55.87"])
        self.assertTrue(run["follow_up_questions"])

    def test_caption_lookup_uses_the_pdf_caption(self):
        run = self.replay("caption")
        self.assertIsNone(run["comparison"])
        src, = run["sources"]
        self.assertEqual(src["evidence_id"], COOP + "::fig_000::ev_caption")
        self.assertEqual(src["page"], 2)
        self.assertIn("Prompt engineering vs Context Optimization", run["answer"])
        self.assertNotIn("C.compare_papers", [t["tool"] for t in run["trace"]])

    def test_replace_b_without_matching_evidence(self):
        class EmptySearch:
            def search_evidence(self, question, paper_ids, top_k=5):
                return SearchResult([], list(paper_ids), [], strategy="empty-contract-test")

        agent = build_agent(self.config, search_factory=lambda corpus, store: EmptySearch(),
                            controller_factory=FixedController)
        case = self.cases["base-new"]
        run = agent.answer_question(case["question"], case["paper_ids"])
        row, = run["comparison"]["result_table"]
        self.assertEqual((run["status"], row["label"], row["difference"]), ("partial", "unknown", None))

    def test_b_cannot_upgrade_source_review_metadata(self):
        class AlteredSearch(StarterSearch):
            def search_evidence(self, question, paper_ids, top_k=5):
                result = super().search_evidence(question, paper_ids, top_k)
                result.evidence[0] = dict(result.evidence[0], semantic_support="human_verified")
                return result

        case = self.cases["methods"]
        agent = build_agent(self.config, search_factory=AlteredSearch, controller_factory=FixedController)
        with self.assertRaises(PipelineError) as raised:
            agent.answer_question(case["question"], case["paper_ids"])
        self.assertIn("semantic_support", str(raised.exception))
        self.assertEqual(raised.exception.trace[-1]["tool"], "B.search_evidence")

    def test_replacement_d_can_retrieve_more_from_replacement_b(self):
        """Future modules can use C feedback to request evidence, with the real A and C."""
        case = self.cases["base-new"]

        class TwoStepSearch:
            def __init__(self, corpus, store):
                self.store = store
                self.calls = 0

            def search_evidence(self, question, paper_ids, top_k=5):
                self.calls += 1
                if self.calls == 1:
                    return SearchResult([], paper_ids, [], "initial")
                sources = [self.store.get_evidence(hit["evidence_id"]) for hit in case["hits"][:top_k]]
                return SearchResult(sources, [], [], "follow_up")

        class RetryController(FixedController):
            def answer_question(self, question, paper_ids):
                first = super().answer_question(question, paper_ids)
                if not first["follow_up_questions"]:
                    return first
                query = {**question, "text": question["text"] + " " + first["follow_up_questions"][0]}
                second = super().answer_question(query, paper_ids)
                second["trace"] = first["trace"] + second["trace"]
                return second

        agent = build_agent(self.config, search_factory=TwoStepSearch, controller_factory=RetryController)
        answer = agent.answer_question(case["question"], case["paper_ids"])
        calls = [s["outputs"]["strategy"] for s in answer["trace"] if s["tool"] == "B.search_evidence"]
        self.assertEqual(calls, ["initial", "follow_up"])
        row, = answer["comparison"]["result_table"]
        self.assertEqual((row["label"], row["difference"]), ("mismatched", None))

    def test_freeform_result_questions_only_compare_retrieved_value_rows(self):
        case = self.cases["base-new"]
        pair = case["question"]["pairs"][0]
        method_id = PROGRAD + "::ev_card_method_00"
        question = {"kind": "result", "text": "Can we compare the two classification results?"}
        for hit_ids, expected_ids in (([method_id], []), ([h["evidence_id"] for h in case["hits"]], pair)):
            with self.subTest(expected=expected_ids):
                calls = []

                def search_factory(corpus, store):
                    class SelectedHits:
                        def search_evidence(self, question, paper_ids, top_k=5):
                            return SearchResult([store.get_evidence(i) for i in hit_ids], [], [])
                    return SelectedHits()

                def compare(question, cards, evidence, rows):
                    row_ids = [r["row_id"] for r in rows]
                    # Reject an unbounded call before the real comparator could construct all pairs.
                    self.assertCountEqual(row_ids, expected_ids)
                    calls.append(row_ids)
                    return compare_papers(question, cards, evidence, rows)

                agent = build_agent(self.config, search_factory=search_factory,
                                    controller_factory=FixedController, compare=compare)
                out = agent.answer_question(question, [PROGRAD])
                self.assertEqual(len(calls), 1)
                if expected_ids:
                    row, = out["comparison"]["result_table"]
                    self.assertEqual(row["label"], "mismatched")
                    self.assertIsNone(row["difference"])
                else:
                    self.assertEqual(out["status"], "partial")
                    self.assertEqual(out["comparison"]["result_table"], [])
                    self.assertTrue(out["follow_up_questions"])

    def test_team_cli_with_the_current_four_factories(self):
        case = self.cases["base-new"]
        q = case["question"]
        p = subprocess.run(
            [sys.executable, "-B", "-m", "paper_agent", "ask", "--case", "base-new"],
            cwd=ROOT, capture_output=True, text=True, timeout=40)
        self.assertEqual(p.returncode, 0, p.stderr)
        run = json.loads(p.stdout)
        pair, = run["comparison"]["result_table"]
        self.assertEqual([pair["baseline"], pair["candidate"]], q["pairs"][0])
        # A future B can return partial evidence. These two splits cannot support a matched ranking.
        self.assertIn(pair["label"], {"mismatched", "unknown"})
        self.assertIsNone(pair["difference"])
        self.assertTrue(run["answer"])
        self.assertTrue(any(t["tool"] == "C.compare_papers" for t in run["trace"]))


if __name__ == "__main__":
    unittest.main()
