"""A fresh Chinese demo project must copy and attach both seed PDFs."""
import importlib.util
import io
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

class DemoRunnerTests(unittest.TestCase):
    def test_fresh_chinese_project_really_attaches_both_copied_papers(self):
        root=Path(__file__).resolve().parents[1]
        script=(root/'demo/run_long_cases.py') if (root/'demo/run_long_cases.py').exists() else root.parent/'demo/run_long_cases.py'
        spec=importlib.util.spec_from_file_location('tested_demo_runner',script)
        runner=importlib.util.module_from_spec(spec);spec.loader.exec_module(runner)
        with tempfile.TemporaryDirectory() as folder:
            here=Path(folder);source=here/'课堂项目/papers';source.mkdir(parents=True)
            ids=['arxiv_2109_01134','arxiv_2205_14865']
            for pid in ids:(source/(pid+'.pdf')).write_bytes(b'test source PDF')
            calls=[]
            def api(request,timeout):
                body=json.loads(request.data) if request.data else None
                path=request.full_url.split('8770',1)[1];calls.append((path,body))
                if path=='/api/projects':out={'active':'previous'} if body is None else {'id':'chinese-project'}
                elif path.startswith('/api/project/context'):
                    for pid in ids:self.assertEqual((here/'中文课堂演示/papers'/(pid+'.pdf')).read_bytes(),b'test source PDF')
                    out={'items':[{'key':'path:papers/'+pid+'.pdf','paper_id':None} for pid in ids]}
                elif path.startswith('/api/chats'):out={'chats':[]} if body is None else {}
                elif path=='/api/conversation':
                    self.assertEqual(set(body['attachments']),{'path:papers/'+pid+'.pdf' for pid in ids})
                    self.assertIn('请以选中的',body['question'])
                    out={'kind':'search','run_id':'r','seed_paper_ids':ids}
                elif path=='/api/tools':out={'last_run':{'run_id':'r','trace':[{'tool':'A.load_selected','module':'A'},{'tool':'A.load_selected','module':'A'},{'tool':'C.compare_papers','module':'C'}]}}
                else:out={}
                return io.BytesIO(json.dumps(out).encode())
            with patch.object(runner,'HERE',here),patch.object(runner.urllib.request,'urlopen',side_effect=api),patch('sys.argv',['demo','--lang','zh','--case','seeded']),patch('sys.stdout',new=io.StringIO()):
                self.assertEqual(runner.main(),0)
            self.assertEqual(calls[-1],('/api/projects/activate',{'id':'previous'}))
