"""项目管理的单元测试：绑定文件夹、去重、笔记、名称校验。"""

import tempfile
import hashlib
import unittest
from pathlib import Path
from unittest.mock import patch

from ui.projects import ProjectManager


class _NoLLM:
    available = False


class ProjectTests(unittest.TestCase):
    def test_open_exact_full10_pdf_reuses_sdk_metadata_instead_of_creating_upload(self):
        project=self.pm.create('SDK project',str(self.root/'sdk'))
        data=b'%PDF-identical-published-source'
        path=Path(project['folder'])/'papers/paper.pdf'
        path.write_bytes(data)
        self.pm.active.store._register({'card':{'paper_id':'arxiv_original','provider':'module_a_full10',
            'source_version':'sha256:'+hashlib.sha256(data).hexdigest(),'title':'Original paper','fields':{}},
            'evidence_ids':['original::e1']},[{'evidence_id':'original::e1','page':3}])
        with patch.object(self.pm.active.store,'add_pdf',side_effect=ValueError('must not parse again')):
            info=self.pm.open_library_file(project['id'],'papers/paper.pdf')
        self.assertEqual(info['paper_id'],'arxiv_original')
        self.assertTrue(info['reused'])
        path.write_bytes(b'%PDF-different-source-version')
        with patch.object(self.pm.active.store,'add_pdf',side_effect=ValueError('changed source')) as parse:
            with self.assertRaisesRegex(ValueError,'changed source'):
                self.pm.open_library_file(project['id'],'papers/paper.pdf')
            parse.assert_called_once()
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name)
        self.pm = ProjectManager(self.root / "data", _NoLLM())

    def tearDown(self):
        self._tmp.cleanup()

    def test_create_binds_a_folder_with_papers_and_notes(self):
        info = self.pm.create("RAG 调研", str(self.root / "proj"))
        folder = Path(info["folder"])
        self.assertTrue((folder / "papers").is_dir())
        self.assertTrue((folder / "notes").is_dir())
        self.assertTrue((folder / "project.json").exists())
        self.assertEqual(self.pm.active.name, "RAG 调研")

    def test_same_folder_reuses_the_project(self):
        first = self.pm.create("A", str(self.root / "proj"))
        second = self.pm.create("B", str(self.root / "proj"))
        self.assertEqual(first["id"], second["id"])
        self.assertEqual(len(self.pm.list()["projects"]), 1)

    def test_notes_roundtrip(self):
        self.pm.create("P", str(self.root / "proj"))
        self.pm.save_note("想法", "# 标题\n内容")
        names = [n["name"] for n in self.pm.notes()]
        self.assertIn("想法", names)
        self.assertEqual(self.pm.read_note("想法"), "# 标题\n内容")

    def test_rejects_unsafe_names(self):
        self.pm.create("P", str(self.root / "proj"))
        for bad in ("../x", "a/b", "", "x" * 80):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                self.pm.save_note(bad, "x")
        with self.assertRaises(ValueError):
            self.pm.create("ok", str(self.root / "proj"))  # 已被占用但名字合法 -> 复用
            self.pm.create("bad/name", str(self.root / "proj2"))

    def test_notes_require_a_project(self):
        with self.assertRaises(ValueError):
            self.pm.notes()

    def test_internal_project_survives_copy_of_data_folder(self):
        import shutil
        import json
        self.pm.create("Portable", str(self.root / "data" / "projects" / "demo"))
        self.pm.save_note("idea", "keep this note")
        registry = json.loads((self.root / "data" / "projects.json").read_text())
        self.assertFalse(Path(registry["projects"][0]["folder"]).is_absolute())
        destination = self.root / "moved-data"
        shutil.copytree(self.root / "data", destination)
        moved = ProjectManager(destination, _NoLLM())
        self.assertEqual(moved.active.folder, destination.resolve() / "projects" / "demo")
        self.assertEqual(moved.read_note("idea"), "keep this note")

    def test_registry_survives_restart(self):
        self.pm.create("P", str(self.root / "proj"))
        again = ProjectManager(self.root / "data", _NoLLM())
        self.assertEqual(len(again.list()["projects"]), 1)
        self.assertEqual(again.active.name, "P")

    def test_chats_survive_restart_and_are_isolated_by_project(self):
        a=self.pm.create("A", str(self.root/"a"))
        saved=self.pm.save_chat(a["id"],None,[{"role":"user","text":"RAG question"},{"role":"assistant","text":"answer","payload":{"sources":[{"page":3}]}}],"draft","paper1")
        b=self.pm.create("B",str(self.root/"b"))
        self.assertNotEqual(a["id"],b["id"])
        self.assertEqual(self.pm.list_chats(b["id"]),[])
        with self.assertRaises(ValueError):self.pm.read_chat(b["id"],saved["id"])
        again=ProjectManager(self.root/"data",_NoLLM())
        restored=again.read_chat(a["id"],saved["id"])
        self.assertEqual(restored["messages"][1]["payload"]["sources"][0]["page"],3)
        self.assertEqual(restored["draft"],"draft")
        self.assertEqual(restored["scope"],"paper1")
        with self.assertRaises(ValueError):again.read_chat(a["id"],"../project")

    def test_library_lists_existing_folder_files_and_rejects_escape(self):
        a=self.pm.create("A",str(self.root/"a"))
        folder=Path(a["folder"])
        (folder/"existing.pdf").write_bytes(b"%PDF-test")
        (folder/"article.md").write_text("a local article")
        self.pm.save_chat(a["id"],None,[{"role":"user","text":"private chat"}])
        files=self.pm.library_files(a["id"])["items"]
        self.assertEqual({f["path"] for f in files},{"existing.pdf","article.md"})
        with self.assertRaises(ValueError):self.pm.open_library_file(a["id"],"../data/projects.json")
        self.assertTrue((folder/"existing.pdf").exists())


if __name__ == "__main__":
    unittest.main()
