from copy import deepcopy
import json
import unittest
from unittest.mock import Mock

from ui.reporting import build_report


class GroundedReportTests(unittest.TestCase):
    def setUp(self):
        self.rows=[{'paper_id':p,'field':'method','status':'known','value':v,'evidence_ids':[e]}
                   for p,v,e in [('p1','Learn 16 context vectors.','e1'),('p2','Align gradients.','e2')]]
        self.data={'sources':[{'evidence_id':'e1','paper_id':'p1','page':2},
                              {'evidence_id':'e2','paper_id':'p2','page':4}],
                   'stop_reason':'budget','analysis':{'coverage':{'reviewed_papers':2,'complete_papers':2,'target':3,'needs_more':True}}}
        self.translated={'p1:method':'学习 16 个上下文向量。','p2:method':'对齐梯度。'}
        self.llm=Mock(available=True)

    def build(self,enabled=True):
        return build_report(self.data,self.rows,{'p1':'论文甲','p2':'论文乙'},self.translated,
                            llm=self.llm,enabled=enabled,question='请比较方法')

    def test_explanation_requires_known_cells_and_links_actual_sources(self):
        self.llm.chat.return_value=json.dumps({'summary':[{'text':'一种学习上下文，另一种对齐梯度。','cells':['p1:method','p2:method']}],
                                              'comparison':[{'text':'二者关注的更新方式不同。','cells':['p1:method','p2:method']}]})
        original=deepcopy(self.data)
        out=self.build()
        self.assertIn('共同点与差异',out['answer'])
        self.assertIn('[原文 1](#cite-1)',out['answer'])
        self.assertIn('未达到',out['answer'])
        self.assertIn('检索预算',out['answer'])
        self.assertEqual(out['evidence_index'][1]['page'],4)
        self.assertEqual(self.data,original)
        self.llm.chat.assert_called_once()

    def test_invented_number_and_unknown_cell_are_rejected(self):
        self.llm.chat.return_value=json.dumps({'summary':[
            {'text':'性能提升 99%。','cells':['p1:method']},
            {'text':'没有证据的结论。','cells':['p3:method']}],
            'comparison':[{'text':'单篇论文不能支持跨论文比较。','cells':['p1:method']}]})
        out=self.build()
        self.assertNotIn('99%',out['answer'])
        self.assertNotIn('没有证据的结论',out['answer'])
        self.assertNotIn('单篇论文不能支持跨论文比较',out['answer'])
        self.assertTrue(out['notice'])

    def test_failure_falls_back_to_verified_fields_without_losing_content(self):
        self.llm.chat.side_effect=RuntimeError('temporary outage')
        out=self.build()
        self.assertIn('16 个上下文向量',out['answer'])
        self.assertIn('下一步怎么用',out['answer'])
        self.assertTrue(out['notice'])

    def test_offline_report_does_not_call_model(self):
        self.assertIn('16 个上下文向量',self.build(False)['answer'])
        self.llm.chat.assert_not_called()

    def test_shared_property_cannot_be_transferred_from_one_paper(self):
        self.rows[0]['value']='Learn context vectors while keeping all pretrained parameters fixed.'
        self.llm.chat.return_value=json.dumps({'summary':[{
            'text':'两者都固定预训练参数。前者学习提示上下文，后者约束提示更新方向，关注点有所不同。',
            'cells':['p1:method','p2:method']}], 'comparison':[]})
        answer=self.build()['answer']
        self.assertNotIn('两者都固定预训练参数',answer)
        self.assertIn('16 个上下文向量',answer)

    def test_numeric_mismatch_explains_exact_conditions_without_arithmetic(self):
        self.data['result_table']=[{'label':'mismatched','difference':None,'checks':{
            'split':{'status':'inconsistent','baseline':'Base','candidate':'New',
                     'baseline_evidence_ids':['e1'],'candidate_evidence_ids':['e2']},
            'unit':{'status':'unknown','baseline':None,'candidate':None}}}]
        original=deepcopy(self.data)
        out=self.build()
        self.assertIn('Base / New',out['answer'])
        self.assertIn('单位',out['answer'])
        self.assertIn('不能直接',out['answer'])
        self.assertIn('为什么不能直接排名',out['answer'])
        self.assertEqual(self.data,original)
        self.llm.chat.assert_not_called()
