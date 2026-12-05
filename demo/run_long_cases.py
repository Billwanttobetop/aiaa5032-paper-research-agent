"""Long, real Module-D demonstrations. External Search/Fetch and LLM calls are live."""
import argparse
from datetime import datetime,timezone
import json
from pathlib import Path
import shutil
import urllib.request

HERE=Path(__file__).resolve().parent
PROJECT=HERE/'Orchestration Showcase'


def main():
    ap=argparse.ArgumentParser();ap.add_argument('--base',default='http://127.0.0.1:8770');args=ap.parse_args()
    def api(path,body=None):
        request=urllib.request.Request(args.base+path,data=None if body is None else json.dumps(body).encode(),headers={'Content-Type':'application/json'})
        with urllib.request.urlopen(request,timeout=300) as response:return json.load(response)
    previous=api('/api/projects').get('active')
    PROJECT.mkdir(exist_ok=True);(PROJECT/'papers').mkdir(exist_ok=True);(PROJECT/'notes').mkdir(exist_ok=True)
    for source in (HERE/'课堂项目/papers').iterdir():
        if source.suffix in {'.pdf','.json'}:shutil.copy2(source,PROJECT/'papers'/source.name)
    (PROJECT/'notes/Research plan.md').write_text('# Research plan\n\nCompare prompt learning problems, methods, and experimental conditions.\n\n- Inspect paper evidence.\n- Expand when C finds missing information.\n- Stop at coverage, no progress, or budget.\n')
    project=api('/api/projects',{'name':'Orchestration Showcase','folder':str(PROJECT)})
    context=api('/api/project/context?project_id='+project['id'])['items']
    keys=[i['key'] for i in context if i.get('paper_id') in ['arxiv_2109_01134','arxiv_2205_14865']]
    p='arxiv_2205_14865';coop='arxiv_2109_01134'
    tasks=[
      ('01_research_and_alignment','/api/conversation',{'project_id':project['id'],'attachments':[],
       'question':'Survey CoOp, CoCoOp, ProGrad and MaPLe prompt learning. Compare the research problems and methods using source evidence.'}),
      ('02_seeded_research_feedback','/api/conversation',{'project_id':project['id'],'attachments':keys,
       'question':'Find related papers on prompt-gradient alignment and generalization using both selected papers as seeds. Compare methods and identify evidence gaps.'}),
      ('03_numeric_recheck','/api/ask',{'question':{'text':'Can CLIP Base accuracy 61.72 and New accuracy 65.91 be directly ranked?',
       'kind':'result','pairs':[[p+'::tab_001::T1::res_0000',p+'::tab_001::T1::res_0001']]},'paper_ids':[p]}),
      ('04_unknown_is_preserved','/api/ask',{'question':{'text':'Can CoOp Table 1 values 58.18 and 55.87 be directly compared?',
       'kind':'result','pairs':[[coop+'::tab_000::T1::res_0000',coop+'::tab_000::T1::res_0005']]},'paper_ids':[coop]}),
    ]
    destination=HERE/'results'/('long_'+datetime.now().strftime('%Y%m%d_%H%M%S'));destination.mkdir()
    report={'started':datetime.now(timezone.utc).isoformat(),'provider':'DeepSeek official Search/Fetch + configured model','cases':[]}
    chats={c['title']:c['id'] for c in api('/api/chats?project_id='+project['id'])['chats']}
    try:
      for name,endpoint,body in tasks:
        print('RUN '+name,flush=True)
        try:
          response=api(endpoint,body);run=api('/api/tools')['last_run'];trace=run.get('trace',[])
          record={'request':body,'response':response,'run':run}
          (destination/(name+'.json')).write_text(json.dumps(record,ensure_ascii=False,indent=2))
          question=body['question'] if isinstance(body['question'],str) else body['question']['text']
          api('/api/chats',{'project_id':project['id'],'id':chats.get(question[:48]),'messages':[{'role':'user','text':question},
             {'role':'assistant','text':response.get('answer') or 'Research evidence alignment','kind':'search' if response.get('kind')=='search' else 'result','payload':response}],
             'attachments':body.get('attachments', ['path:papers/'+body['paper_ids'][0]+'.pdf'] if body.get('paper_ids') else [])})
          row={'name':name,'run_id':run.get('run_id'),'status':run.get('status'),'stop':run.get('stop_reason'),
              'step_count':len(trace),'modules':list(dict.fromkeys(t.get('module') for t in trace)),
              'seconds':run.get('elapsed'),'searches':run.get('budget',{}).get('searches'),'comparison_rounds':run.get('budget',{}).get('rounds'),
              'C_calls':sum(t['tool']=='C.compare_papers' for t in trace),'B_calls':sum(t['tool']=='B.search_evidence' for t in trace),
              'labels':response.get('labels',[]),'coverage':(response.get('analysis') or {}).get('coverage'),
              'same_run':response.get('run_id')==run.get('run_id')}
          report['cases'].append(row);print(json.dumps(row),flush=True)
        except Exception as exc:report['cases'].append({'name':name,'error':str(exc)});print('ERROR '+str(exc),flush=True)
    finally:
      if previous:api('/api/projects/activate',{'id':previous})
      (destination/'summary.json').write_text(json.dumps(report,indent=2));(HERE/'results/long_latest.json').write_text(json.dumps(report,indent=2))
    print(str(destination),flush=True)
    return 0 if all(c.get('same_run') and c.get('C_calls',0)>0 for c in report['cases']) else 1


if __name__=='__main__':raise SystemExit(main())
