"""Exercise Module A through its public factory, independently of B, C or D."""

import json
from pathlib import Path
import unittest

from module_a import build_store
from paper_agent.contracts import PaperBundle


class PaperStoreContract(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        path = Path(__file__).resolve().parents[1] / "examples" / "papers.json"
        corpus = json.loads(path.read_text(encoding="utf-8"))
        cls.store = build_store({key: corpus[key] for key in ("cards", "rows", "evidence")})
        cls.sources = {item["evidence_id"]: item for item in corpus["evidence"]}

    def test_paper_returns_its_saved_rows_and_source_ids(self):
        bundle = self.store.get_paper("guo2017")
        self.assertIsInstance(bundle, PaperBundle)
        self.assertEqual(bundle.card["paper_id"], "guo2017")
        self.assertEqual({r["row_id"] for r in bundle.rows}, {"uncalibrated", "temperature"})
        self.assertTrue(bundle.evidence_ids)
        self.assertEqual(len(set(bundle.evidence_ids)), len(bundle.evidence_ids))
        for row in bundle.rows:
            self.assertEqual(row["paper_id"], bundle.card["paper_id"])
            self.assertEqual(row["source_version"], bundle.card["source_version"])
            self.assertTrue(set(row["evidence_ids"]).issubset(bundle.evidence_ids))
        for eid in bundle.evidence_ids:
            source = self.store.get_evidence(eid)
            self.assertEqual(source["paper_id"], "guo2017")
            self.assertEqual(source["source_version"], bundle.card["source_version"])
            self.assertEqual(source["page"], self.sources[eid]["page"])

    def test_lookup_preserves_table_cells_and_figure_location(self):
        table = self.store.get_evidence("guo-table")
        self.assertEqual(table["cells"], self.sources["guo-table"]["cells"])
        figure = self.store.get_figure("bn-figure")
        for key in ("paper_id", "type", "page", "location", "text", "cells", "source_version"):
            self.assertEqual(figure[key], self.sources["bn-figure"][key])

    def test_unknown_identifiers_and_wrong_figure_type(self):
        with self.assertRaises(KeyError):
            self.store.get_paper("missing")
        with self.assertRaises(KeyError):
            self.store.get_evidence("missing")
        with self.assertRaises(ValueError):
            self.store.get_figure("guo-table")


if __name__ == "__main__":
    unittest.main()
