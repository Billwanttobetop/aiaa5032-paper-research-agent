"""Long, real Module-D demonstrations. External Search/Fetch and LLM calls are live."""
import argparse
from datetime import datetime,timezone
import json
from pathlib import Path
import shutil
import urllib.request

HERE=Path(__file__).resolve().parent


def main():
    ap=argparse.ArgumentParser();ap.add_argument('--base',default='http://127.0.0.1:8770');ap.add_argument('--lang',choices=['zh','en'],default='zh');ap.add_argument('--case',choices=['text','seeded','numeric','unknown']);args=ap.parse_args()
    chinese=args.lang=='zh'
    project_folder=HERE/('中文课堂演示' if chinese else 'Orchestration Showcase')
    def api(path,body=None):
        request=urllib.request.Request(args.base+path,data=None if body is None else json.dumps(body).encode(),headers={'Content-Type':'application/json'})
        with urllib.request.urlopen(request,timeout=300) as response:return json.load(response)
    previous=api('/api/projects').get('active')
    project_folder.mkdir(exist_ok=True);(project_folder/'papers').mkdir(exist_ok=True);(project_folder/'notes').mkdir(exist_ok=True)
    for source in (HERE/'课堂项目/papers').iterdir():
        if source.suffix in {'.pdf','.json'}:shutil.copy2(source,project_folder/'papers'/source.name)
    (project_folder/('notes/课堂调研说明.md' if chinese else 'notes/Research plan.md')).write_text(('# 课堂调研说明\n\n用中文提问，比较提示学习论文的研究问题、方法与实验条件。\n\n- A 提供论文记录与原文引用，B 检索证据，C 核验，D 决定补检、分支和停止。\n- 保留英文论文标题和证据，方便回查原文。\n- 证据不足时保留待查项。\n' if chinese else '# Research plan\n\nCompare prompt learning problems, methods, and experimental conditions.\n\n- Inspect paper evidence.\n- Expand when C finds missing information.\n- Stop at coverage, no progress, or budget.\n'),encoding='utf-8')
    project=api('/api/projects',{'name':'中文课堂演示' if chinese else 'Orchestration Showcase','folder':str(project_folder)})
    context=api('/api/project/context?project_id='+project['id'])['items']
    keys=[i['key'] for i in context if i['key'] in ['path:papers/arxiv_2109_01134.pdf','path:papers/arxiv_2205_14865.pdf']]
    if len(keys)!=2:raise RuntimeError('The two seed PDFs must exist in the dedicated demonstration folder.')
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
    if chinese:
        prompts=[
          '请调研 CoOp、CoCoOp、ProGrad 和 MaPLe 这些提示学习方法，比较它们的研究问题和方法，并提供原文依据。',
          '请以选中的 CoOp 和 ProGrad 两篇论文为起点，查找提示梯度对齐与泛化相关的论文，比较研究问题和方法，并说明还缺哪些原文证据。',
          'ProGrad 论文中 CLIP 的 Base 准确率 61.72 和 New 准确率 65.91，能直接比较并判断谁更好吗？请核对实验条件。',
          'CoOp 表 1 中的 58.18 和 55.87 能直接比较吗？如果证据不足，请说明缺少什么，并在没有新进展时停止。']
        names=['01_文字找论文','02_论文找论文与补检','03_数值条件核验','04_证据不足时停止']
        tasks=[(names[i],endpoint,{**body,'question':({**body['question'],'text':prompts[i]} if isinstance(body['question'],dict) else prompts[i])}) for i,(_,endpoint,body) in enumerate(tasks)]
    if args.case: tasks=[tasks[['text','seeded','numeric','unknown'].index(args.case)]]
    destination=HERE/'results'/(('zh_' if chinese else 'long_')+datetime.now().strftime('%Y%m%d_%H%M%S_%f'));destination.mkdir(parents=True)
    report={'started':datetime.now(timezone.utc).isoformat(),'language':args.lang,'provider':'DeepSeek official Search/Fetch + configured model','cases':[]}
    chats={c['title']:c['id'] for c in api('/api/chats?project_id='+project['id'])['chats']}
    try:
      for name,endpoint,body in tasks:
        print('RUN '+name,flush=True)
        try:
          response=api(endpoint,body);run=api('/api/tools')['last_run'];trace=run.get('trace',[])
          record={'request':body,'response':response,'run':run}
          (destination/(name+'.json')).write_text(json.dumps(record,ensure_ascii=False,indent=2),encoding="utf-8")
          question=body['question'] if isinstance(body['question'],str) else body['question']['text']
          api('/api/chats',{'project_id':project['id'],'id':chats.get(question[:48]),'messages':[{'role':'user','text':question},
             {'role':'assistant','text':response.get('answer') or ('原文证据对照' if chinese else 'Research evidence alignment'),'kind':'search' if response.get('kind')=='search' else 'result','payload':response}],
             'attachments':body.get('attachments', ['path:papers/'+body['paper_ids'][0]+'.pdf'] if body.get('paper_ids') else [])})
          row={'name':name,'run_id':run.get('run_id'),'status':run.get('status'),'stop':run.get('stop_reason'),
              'step_count':len(trace),'modules':list(dict.fromkeys(t.get('module') for t in trace)),
              'seconds':run.get('elapsed'),'searches':run.get('budget',{}).get('searches'),'comparison_rounds':run.get('budget',{}).get('rounds'),
              'C_calls':sum(t['tool']=='C.compare_papers' for t in trace),'B_calls':sum(t['tool']=='B.search_evidence' for t in trace),
              'labels':response.get('labels',[]),'coverage':(response.get('analysis') or {}).get('coverage'),
              'same_run':response.get('run_id')==run.get('run_id'),
              'seed_inputs_verified':not body.get('attachments') or (len(response.get('seed_paper_ids',[]))==len(body['attachments']) and sum(t['tool']=='A.load_selected' for t in trace)==len(body['attachments']))}
          report['cases'].append(row);print(json.dumps(row),flush=True)
        except Exception as exc:report['cases'].append({'name':name,'error':str(exc)});print('ERROR '+str(exc),flush=True)
    finally:
      if previous:api('/api/projects/activate',{'id':previous})
      (destination/'summary.json').write_text(json.dumps(report,indent=2));(HERE/('results/zh_latest.json' if chinese else 'results/long_latest.json')).write_text(json.dumps(report,indent=2))
    print(str(destination),flush=True)
    return 0 if all(c.get('same_run') and c.get('seed_inputs_verified') and c.get('C_calls',0)>0 for c in report['cases']) else 1


if __name__=='__main__':raise SystemExit(main())
