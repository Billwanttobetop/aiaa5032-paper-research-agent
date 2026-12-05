import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from ui.projects import ProjectManager


class NoModel:
    available=False


class ContextSelectionTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory()
        self.root=Path(self.temp.name)
        self.pm=ProjectManager(self.root/'data',NoModel())
        self.project=self.pm.create('Selection test',str(self.root/'project'))
        self.folder=Path(self.project['folder'])
        self.pm.save_note('Research plan','# Priorities\n\nFocus on retrieval benchmark coverage and quantum memory.')
        (self.folder/'methods.md').write_text('# Methods\n\nUse quantum retrieval experiments for benchmark coverage.')

    def tearDown(self): self.temp.cleanup()

    def test_files_and_notes_have_stable_keys_without_importing_on_selection(self):
        items=self.pm.context_files(self.project['id'])['items']
        self.assertEqual({i['key'] for i in items},{'path:methods.md','path:notes/Research plan.md'})
        self.assertEqual(next(i for i in items if i['kind']=='笔记')['title'],'Research plan')
        self.assertEqual(self.pm.active.store.list_papers(),[])
        self.assertEqual({i['path'] for i in self.pm.library_files(self.project['id'])['items']},{'methods.md'})

    def test_context_and_selection_persist_without_losing_markdown(self):
        keys=['path:notes/Research plan.md','path:methods.md']
        chat=self.pm.save_chat(self.project['id'],None,[{'role':'assistant','text':'## Answer\n\n**Evidence**'}],attachments=keys)
        again=ProjectManager(self.root/'data',NoModel())
        got=again.read_chat(self.project['id'],chat['id'])
        self.assertEqual(got['attachments'],keys)
        self.assertIn('**Evidence**',got['messages'][0]['text'])

    def test_selected_notes_are_versioned_fragments_and_do_not_duplicate_inventory(self):
        first=self.pm.open_library_file(self.project['id'],'notes/Research plan.md')
        record=self.pm.active.store.get_evidence(self.pm.active.store.get_paper(first['paper_id']).evidence_ids[0])
        self.assertEqual(record['source_kind'],'note')
        self.assertIn('Priorities',record['text'])
        self.pm.save_note('Research plan','Changed plan with new evidence')
        second=self.pm.open_library_file(self.project['id'],'notes/Research plan.md')
        self.assertNotEqual(first['paper_id'],second['paper_id'])
        self.assertEqual(len(self.pm.context_files(self.project['id'])['items']),2)

    def test_pdf_import_keeps_original_selection_key_without_duplicate_copy(self):
        import shutil
        source=Path(__file__).resolve().parents[2]/'demo/课堂项目/papers/arxiv_2109_01134.pdf'
        if not source.exists(): self.skipTest('public demo PDF unavailable')
        shutil.copy2(source,self.folder/'original.pdf')
        info=self.pm.open_library_file(self.project['id'],'original.pdf')
        files=[i for i in self.pm.context_files(self.project['id'])['items'] if i['kind']=='PDF']
        self.assertEqual(len(files),1)
        self.assertEqual(files[0]['key'],'path:original.pdf')
        self.assertEqual(files[0]['paper_id'],info['paper_id'])

    def test_context_rejects_foreign_project_or_missing_file(self):
        with self.assertRaises(ValueError):self.pm.selected_files(self.project['id'],['path:../outside.md'])
        with self.assertRaises(ValueError):self.pm.selected_files(self.project['id'],['paper:arxiv_2109_01134'])
        with self.assertRaises(ValueError):self.pm.selected_files(self.project['id'],['path:methods.md']*9)
        (self.folder/'escape.md').symlink_to(self.root/'outside.md')
        (self.root/'outside.md').write_text('private')
        with self.assertRaises(ValueError):self.pm.context_text(self.project['id'],'path:escape.md')

    def test_real_selection_reaches_B_and_retains_note_provenance(self):
        from ui import server
        with patch.object(server,'PM',self.pm):
            out=server._conversation('What are the priorities for quantum retrieval benchmark coverage?',self.project['id'],
                                     ['path:notes/Research plan.md','path:methods.md'])
            self.assertEqual(out['kind'],'result')
            self.assertEqual(out['mode'],'selected_reading')
            self.assertEqual(out['status'],'ok')
            self.assertIn('### Research plan',out['answer'])
            self.assertTrue(any(s['kind']=='note' for s in out['sources']))
            self.assertEqual(sum(t['tool']=='A.load_selected' for t in out['trace']),2)
            self.assertTrue(any(t['outputs'].get('strategy','').startswith('tfidf_') for t in out['trace']))
            self.assertFalse(any(t['tool']=='C.compare_papers' for t in out['trace']))

    def test_selected_paper_related_intent_uses_existing_research_route(self):
        from ui.context import wants_related_papers
        self.assertTrue(wants_related_papers('帮我找几篇相关论文'))
        self.assertTrue(wants_related_papers('Find related papers about this method'))
        self.assertFalse(wants_related_papers('总结这些论文和笔记'))

    def test_chinese_note_is_still_readable_when_lexical_search_has_no_match(self):
        from ui import server
        self.pm.save_note('中文笔记','优先核对原文页码，保留待查项。')
        with patch.object(server,'PM',self.pm):
            out=server._conversation('Summarize this selected note',self.project['id'],['path:notes/中文笔记.md'])
        self.assertTrue(out['sources'])
        self.assertEqual(out['sources'][0]['kind'],'note')
        self.assertIn('优先核对原文',out['answer'])
        self.assertTrue(any(t['tool']=='D.read_selected_note' for t in out['trace']))
