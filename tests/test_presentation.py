import json
from copy import deepcopy
from pathlib import Path
import tempfile
import unittest
from unittest.mock import Mock

from ui.presentation import ChinesePresentation
from paper_agent.tracing import observe_trace


class ChinesePresentationTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.model = Mock(available=True)
        self.presenter = ChinesePresentation(self.model, Path(self.tmp.name)/'cache.json')
        self.result = {'method_table':[
            {'paper_id':'p1','field':'method','status':'known','value':'Learn 16 context vectors.'},
            {'paper_id':'p2','field':'method','status':'unknown','value':None}],
            'sources':[{'evidence_id':'e1','page':3,'text':'Learn 16 context vectors.'}]}

    def response(self, items):
        self.model.chat.return_value = json.dumps({'translations':items},ensure_ascii=False)
        self.presenter.enabled = True

    def test_translation_preserves_evidence_unknown_and_has_real_trace(self):
        original=deepcopy(self.result)
        self.response([{'id':'title:p1','text':'学习提示'},
                       {'id':'cell:p1:method','text':'学习 16 个上下文向量。'},
                       {'id':'cell:p2:method','text':'未经核验的方法。'}])
        events=[]
        with observe_trace(lambda trace:events.extend(deepcopy(trace))):
            out=self.presenter.build(self.result,{'p1':'Learning to Prompt'})
        self.assertEqual(self.result,original)
        self.assertEqual(out['titles']['p1'],'学习提示')
        self.assertIn('16 个上下文向量',out['answer'])
        self.assertNotIn('p2:method',out['cells'])
        self.assertTrue(any(e['tool']=='D.present_answer' for e in events))
        self.assertIn('原文',out['answer'])

    def test_rejects_changed_or_dropped_numbers(self):
        for value in ['学习 17 个向量。','学习上下文向量。']:
            self.response([{'id':'cell:p1:method','text':value}])
            out=self.presenter.build(self.result)
            self.assertEqual(out['cells'],{})
            self.assertTrue(out['notice'])

    def test_cache_reuses_translation_without_new_model_calls(self):
        self.response([{'id':'cell:p1:method','text':'学习 16 个上下文向量。'}])
        self.presenter.build(self.result)
        again=ChinesePresentation(self.model,self.presenter.path)
        self.assertIn('学习 16',again.build(self.result)['answer'])
        self.assertEqual(self.model.chat.call_count,1)

    def test_offline_never_calls_model_and_preserves_uncertainty(self):
        for label in ['unknown','mismatched']:
            out=self.presenter.build({'labels':[label],'answer':'English source'})
            self.assertTrue(out['answer'])
            self.assertNotIn('English source',out['answer'])
        self.presenter.build(self.result)
        self.model.chat.assert_not_called()

    def test_numeric_supported_answer_can_be_translated(self):
        self.response([{'id':'answer','text':'差值为 2。'}])
        out=self.presenter.build({'labels':['matched'],'answer':'Difference is 2.'})
        self.assertEqual(out['answer'],'差值为 2。')

    def test_invalid_json_shape_falls_back_without_failing_task(self):
        self.response([])
        self.model.chat.return_value='[]'
        self.assertTrue(self.presenter.build(self.result)['notice'])
