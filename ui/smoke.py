"""Isolated HTTP smoke: real local A/B/C, fixture external search, no paid calls."""
from __future__ import annotations
import base64
from contextlib import ExitStack
import http.client
from http.server import ThreadingHTTPServer
import json
from pathlib import Path
import tempfile
import threading
import urllib.request
from unittest.mock import patch
from . import server
from .projects import ProjectManager


class NoModel:
    available=False
    model='offline-smoke'


def sample_pdf():
    text=b'BT /F1 12 Tf 50 700 Td (Prompt learning uses continuous context vectors.) Tj ET'
    objects=[b'<< /Type /Catalog /Pages 2 0 R >>',b'<< /Type /Pages /Kids [3 0 R] /Count 1 >>',
        b'<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] /Resources << /Font << /F1 4 0 R >> >> /Contents 5 0 R >>',
        b'<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>',b'<< /Length '+str(len(text)).encode()+b' >>\nstream\n'+text+b'\nendstream']
    data=b'%PDF-1.4\n';offsets=[0]
    for i,obj in enumerate(objects,1):offsets.append(len(data));data+=f'{i} 0 obj\n'.encode()+obj+b'\nendobj\n'
    start=len(data);data+=b'xref\n0 6\n0000000000 65535 f \n'
    data+=b''.join(f'{o:010d} 00000 n \n'.encode() for o in offsets[1:])
    return data+f'trailer\n<< /Size 6 /Root 1 0 R >>\nstartxref\n{start}\n%%EOF\n'.encode()


def main():
    checks=[]
    def check(name,condition):
        checks.append(bool(condition));print(f'{name:<22}{"PASS" if condition else "FAIL"}')
    with tempfile.TemporaryDirectory() as directory,ExitStack() as stack:
        pm=ProjectManager(Path(directory)/'data',NoModel())
        project=pm.create('HTTP smoke',str(Path(directory)/'project'))
        pm.save_note('Reading plan','# Priorities\nPrompt learning and original source verification.')
        stack.enter_context(patch.object(server,'PM',pm));stack.enter_context(patch.object(server,'LLM',NoModel()))
        ids=['arxiv_2109_01134','arxiv_2205_14865']
        items=[{'work_id':'W'+str(i+1),'title':server.BASE_STORE.get_paper(pid).card['title'],
                'abstract':server.BASE_STORE.get_paper(pid).card['fields']['research_problem']['value']} for i,pid in enumerate(ids)]
        stack.enter_context(patch('research.service.provider.search',return_value={'results':items,'total':2,'engine':'offline_fixture'}))
        stack.enter_context(patch.object(server.openalex,'work',return_value=items[0]))
        srv=ThreadingHTTPServer(('127.0.0.1',0),server.Handler)
        threading.Thread(target=srv.serve_forever,daemon=True).start()
        base=f'http://127.0.0.1:{srv.server_address[1]}'
        def api(path,body=None):
            req=urllib.request.Request(base+path,data=None if body is None else json.dumps(body).encode(),headers={'Content-Type':'application/json'})
            with urllib.request.urlopen(req,timeout=30) as r:return json.load(r)
        try:
            check('health',api('/api/health')['ok'])
            check('meta',len(api('/api/meta')['cases'])==len(server.CASES))
            case=next(c for c in server.CASES if c['id']=='base-new')
            answer=api('/api/ask',{'question':case['question'],'paper_ids':case['paper_ids']})
            check('verified numeric',answer['status']=='ok' and answer['labels']==['mismatched'])
            review=next(c for c in server.CASES if c['id']=='needs-review')
            compare=api('/api/compare',{'question':review['question'],'paper_ids':review['paper_ids']})
            check('unknown stays unknown',all('unknown' in row['labels'] for row in compare['rows']))
            context=api('/api/project/context?project_id='+project['id'])
            check('context files',context['items'][0]['kind']=='笔记')
            read=api('/api/conversation',{'project_id':project['id'],'question':'What are the prompt learning priorities?','attachments':[context['items'][0]['key']]})
            check('attached reading',read['sources'] and any(t['tool']=='B.search_evidence' for t in read['trace']))
            search=api('/api/conversation',{'project_id':project['id'],'question':'prompt learning','attachments':[]})
            tools={t['tool'] for t in search['execution']}
            check('search -> A/B/C',all(t in tools for t in ['S.search','A.get_paper','B.search_evidence','C.compare_papers','D.check_coverage']))
            chat=api('/api/chats',{'project_id':project['id'],'messages':[{'role':'user','text':'Reading plan'}],
                                   'attachments':[context['items'][0]['key']]})
            restored=api('/api/chats/'+chat['id']+'?project_id='+project['id'])
            check('chat + attachments',restored['attachments']==[context['items'][0]['key']])
            upload=api('/api/upload',{'filename':'smoke.pdf','data_b64':base64.b64encode(sample_pdf()).decode()})
            check('PDF upload',upload['pages']==1)
            imported=api('/api/library/import',{'work_id':'W1'})
            check('library import',bool(imported['paper_id']))
            payload=api('/api/tools')
            check('tools + project count',payload['counts']['scopes']['project']>=3 and 'trace' in payload['last_run'])
            settings=api('/api/settings');check('key never returned','api_key' not in settings)
            for route in ['/vendor/../../.env','/vendor/%2e%2e/%2e%2e/.env','/vendor/../../../team/data/projects.json']:
                connection=http.client.HTTPConnection('127.0.0.1',srv.server_address[1]);connection.request('GET',route)
                response=connection.getresponse();check('blocked static escape',response.status==404);response.close();connection.close()
            with urllib.request.urlopen(base+'/vendor/marked.umd.js') as response:check('static asset',response.status==200)
        finally:srv.shutdown();srv.server_close()
    print(f'\n{sum(checks)}/{len(checks)} passed (external search fixture; real local A/B/C)')
    return 0 if all(checks) else 1


if __name__=='__main__':raise SystemExit(main())
