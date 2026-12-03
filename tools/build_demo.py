"""Derive public demo snapshots with the real business engine, using synthetic inputs only."""
from pathlib import Path
import base64,copy,hashlib,json,re,shutil,sqlite3,sys,zipfile
ROOT=Path(__file__).resolve().parents[1];REPO=ROOT;BUILD=REPO/'build';WORK=BUILD/'demo-workspace';SAMPLES=REPO/'samples';DOCS=REPO/'docs'
sys.path.insert(0,str(REPO/'app'));sys.stdout.reconfigure(encoding='utf-8')
from domain import Store,jdump,unpacked
from intake import stage,commit
from workspace_policy import apply_policy
from workspace_engine import workspace
from agent_evidence import EvidenceIndex
from business_insights import analyze,customer_insights,order_timeline,save_followup
from agent_provider import settings
from business_memory import catalog,save as save_rule
import agent_history as ah

def main():
    if WORK.exists():WORK.resolve().relative_to(BUILD.resolve());shutil.rmtree(WORK)
    s=Store(WORK);apply_policy(s);ah.init(s);source=json.loads((SAMPLES/'dataset.json').read_text(encoding='utf-8'))
    preview=stage(s,path=SAMPLES/'CFID模拟销售订单.xlsx',name='CFID模拟销售订单.xlsx');commit(s,preview['token'])
    preview=stage(s,text=(SAMPLES/'模拟首都出库记录.txt').read_text(encoding='utf-8'),name='模拟首都出库记录.txt');commit(s,preview['token'])
    w=workspace(s);assert w['counts']['orders']==len(source['orders']);assert w['counts']['customers']==12,w['counts']
    c=next(c for c in w['customers'] if 'RIVERSTONE' in c['name']);save_followup(s,dict(customer_id=c['id'],contact_date='2026-12-01',next_date='2026-12-05',outcome='待回复',note='模拟联系：客户表示12月5日确认下一批用量。'))
    save_rule(s,dict(kind='phrase',alias='已装完待通知',target='hold',note='虚构示例：装车完成不表示已获放行。'))
    ix=EvidenceIndex(s);evidence={k:ix.public(v) for k,v in ix.facts.items()};baseline=workspace(s)
    balances=json.loads((SAMPLES/'balance-dataset.json').read_text(encoding='utf-8'))
    balances['workbook_base64']=base64.b64encode((SAMPLES/balances['source_name']).read_bytes()).decode()
    for number,account in enumerate(balances['accounts']):
        ident=account['evidence_id']='balance:'+str(number)
        evidence[ident]={'id':ident,'kind':'statement','text':balances['source_name']+' / 预转入账单\n'+account['customer']+' / '+account['currency']+'\n'+'\n'.join('第'+str(r['row'])+'行：'+r['date']+' '+r['document']+' '+r['type']+' 入账 '+str(r['credit'])+' 出库 '+str(r['out'])+' 转出 '+str(r['transfer_out'])+' '+r['state']+'\n'+r['note'] for r in account['rows']),'sources':[]}
    common={'overview':s.overview(),'settings':settings(s),'memory':catalog(s),'records':{r[0]:s.record_detail(r[0]) for r in s.db.execute('SELECT id FROM records')},'customers':{c['id']:s.customer_detail(c['id']) for c in baseline['customers']},'timelines':{o['id']:order_timeline(s,o['id']) for o in baseline['orders']},'sheets':{r[0]:s.sheet_view(r[0],1,100) for r in s.db.execute('SELECT id FROM sheets')},'evidence':evidence,'originals':{},'cases':source['cases'],'as_of':source['as_of']}
    common['balances']=balances
    for doc in s.db.execute('SELECT id,name,path FROM documents'):common['originals'][doc['id']]={'name':doc['name'],'base64':base64.b64encode((s.data/doc['path']).read_bytes()).decode()}
    def snapshot():
        w=workspace(s);a=customer_insights(s,'2026-12-02');raw={c['id']:c for c in analyze(w,'2026-12-02',[])['customers']}
        for c in a['customers']:c['_without_contact']={k:raw[c['id']][k] for k in ['status','label','reasons','action']}
        return copy.deepcopy({'work':w,'insights':a,'history':ah.history(s)})
    phases=[snapshot()];chosen=[]
    for case in ['hold','kpk_erp','conflict']:
        ref=next(c['ref'] for c in source['cases'] if c['scenario']==case);o=next(o for o in baseline['orders'] if o['ref']==ref);bundle=ix.bundle(o['id']);candidate=copy.deepcopy(bundle['candidate']);candidate['summary']='预设演示：'+{'hold':'200件装车后暂不放行；后续装完确认不能解除暂扣，需要明确的放行记录。','kpk_erp':'本单属于KPK仓，首都聊天不覆盖；采用ERP明确出库登记90件。','conflict':'订单300件、ERP登记300件，首都实际记录260件，40件差异保留待办。'}[case];candidate.setdefault('ref',ref)
        ah.apply(s,o['id'],candidate,'synthetic-demo',ah.fingerprint(s));phases.append(snapshot());chosen.append({'id':o['id'],'ref':ref,'summary':candidate['summary'],'status':candidate['status']})
    ah.rollback(s,0);s.db.commit();s.db.execute('PRAGMA wal_checkpoint(TRUNCATE)');s.db.close()
    # Baseline backup is a separate, explicitly synthetic download. The installer stays empty.
    with zipfile.ZipFile(SAMPLES/'模拟工作台备份.zip','w',zipfile.ZIP_DEFLATED) as z:
        z.write(WORK/'data/cfid.sqlite3','data/cfid.sqlite3')
        for p in (WORK/'data/originals').glob('*'):z.write(p,'data/originals/'+p.name)
    data={'fictional':True,'common':common,'phases':phases,'review_steps':chosen}
    (BUILD/'demo-data.json').write_text(json.dumps(data,ensure_ascii=False,separators=(',',':')),encoding='utf-8')
    DOCS.mkdir(exist_ok=True);(DOCS/'.nojekyll').touch()
    html=(REPO/'app/web/index.html').read_text(encoding='utf-8')
    html=re.sub(r'<script\b[^>]*src="[^"]+"[^>]*></script>','',html);html=re.sub(r'<link\b[^>]*rel="stylesheet"[^>]*>','',html)
    css=('\n'.join((REPO/'app/web'/name).read_text(encoding='utf-8') for name in ['style.css','workspace.css','workbench.css','intake.css','management.css','chart-layout.css','assistant.css','insights.css','adaptive.css'])+'\n'+(ROOT/'tools/demo/demo.css').read_text(encoding='utf-8')).replace('#88867d','#66685f')
    html=html.replace('</head>','<style>'+css+'</style></head>').replace('<title>CFID · 客户工作台</title>','<title>CFID 客户工作台 | 功能演示</title>')
    payload=json.dumps(data,ensure_ascii=False,separators=(',',':')).replace('<','\\u003c')
    pre='<script>window.CFID_DEMO='+payload+';</script><script>'+(ROOT/'tools/demo/demo-adapter.js').read_text(encoding='utf-8').replace('</script','<\\/script')+'</script>'
    html=html.replace('<body>','<body>'+pre)
    scripts='\n'.join((REPO/'app/web'/name).read_text(encoding='utf-8').replace('cfid.','cfid.public-demo.') for name in ['workbench.js','app.js','intake.js','management.js','assistant.js','insights.js','followup-ui.js'])+'\n'+(ROOT/'tools/demo/demo-ui.js').read_text(encoding='utf-8')+'\n'+(ROOT/'tools/demo/balance-ui.js').read_text(encoding='utf-8')
    html=html.replace('</body>','<script>'+scripts.replace('</script','<\\/script')+'</script></body>');(DOCS/'index.html').write_text(html,encoding='utf-8')
    # Public fixtures are transparent and portable; build intermediates stay ignored.
    report={'fictional':True,'counts':baseline['counts'],'review_examples':chosen,'demo_bytes':len(html.encode()),'no_model_key':True,'snapshot_source':'real importer and reconciliation engine'};(BUILD/'demo-acceptance.json').write_text(json.dumps(report,ensure_ascii=False,indent=2),encoding='utf-8');print(jdump(report))
if __name__=='__main__':main()
