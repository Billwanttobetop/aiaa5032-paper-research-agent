"""论文库存储的单元测试：不联网、不解析 PDF。"""

import tempfile
import unittest
from pathlib import Path

from ui.uploads import UploadStore


class _NoLLM:
    available = False


WORK = {
    "work_id": "W123",
    "title": "A Survey of Something",
    "year": 2024,
    "abstract": "This survey covers three families of methods.",
    "doi": "10.1000/x",
    "venue": "TestConf",
    "authors": ["A. Author"],
    "cited_by": 12,
    "oa_url": "",
}


class LibraryStoreTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.dir = Path(self._tmp.name)
        self.store = UploadStore(_NoLLM(), directory=self.dir)

    def tearDown(self):
        self._tmp.cleanup()

    def test_abstract_becomes_citable_paper(self):
        info = self.store.add_abstract(WORK, source="search:test")
        self.assertEqual(info["paper_id"], "lib-w123")
        bundle = self.store.get_paper("lib-w123")
        self.assertEqual(bundle.evidence_ids, ["lib-w123::p1"])
        self.assertEqual(bundle.card["meta"]["source"], "search:test")
        pages = self.store.pages("lib-w123")
        self.assertEqual(len(pages), 1)
        self.assertIn("three families", pages[0]["text"])

    def test_duplicate_import_reuses_the_same_paper(self):
        first = self.store.add_abstract(WORK)
        second = self.store.add_abstract(WORK)
        self.assertEqual(first["paper_id"], second["paper_id"])
        self.assertEqual(len(self.store.list_papers()), 1)

    def test_survives_restart(self):
        self.store.add_abstract(WORK)
        reloaded = UploadStore(_NoLLM(), directory=self.dir)
        self.assertIn("lib-w123", reloaded)
        self.assertEqual(reloaded.pages("lib-w123")[0]["page"], 1)

    def test_metadata_only_paper_still_has_one_evidence(self):
        work = dict(WORK, work_id="W999", abstract="")
        self.store.add_abstract(work)
        bundle = self.store.get_paper("lib-w999")
        self.assertTrue(bundle.evidence_ids)


if __name__ == "__main__":
    unittest.main()
