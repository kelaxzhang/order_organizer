"""Offline desktop entry and one-time, non-destructive legacy migration."""
from __future__ import annotations
import argparse,hashlib,io,json,os,pathlib,runpy,shutil,sqlite3,sys,tempfile,uuid

APP=pathlib.Path(__file__).resolve().parent
sys.path.insert(0,str(APP))

def migrate(source,destination):
    source=pathlib.Path(source).resolve()/'data';root=pathlib.Path(destination).resolve();target=root/'data'
    if (target/'cfid.sqlite3').exists():return {'migrated':False,'reason':'destination_exists'}
    if not (source/'cfid.sqlite3').is_file():return {'migrated':False,'reason':'source_not_found'}
    root.mkdir(parents=True,exist_ok=True);stage=root/('migration-'+uuid.uuid4().hex);stage.mkdir()
    try:
        src=sqlite3.connect((source/'cfid.sqlite3').as_uri()+'?mode=ro',uri=True);dst=sqlite3.connect(stage/'cfid.sqlite3')
        try:
            src.backup(dst)
            if dst.execute('PRAGMA quick_check').fetchone()[0]!='ok':raise RuntimeError('资料完整性检查未通过')
        finally:src.close();dst.close()
        for folder in ['originals','removals']:
            if (source/folder).is_dir():shutil.copytree(source/folder,stage/folder)
        for name in ['assistant-settings.json','assistant-key.bin']:
            if (source/name).is_file():shutil.copy2(source/name,stage/name)
        if target.exists():target.rmdir()  # Refuses to replace any nonempty target.
        os.replace(stage,target)
        return {'migrated':True}
    finally:
        if stage.exists():
            stage.resolve().relative_to(root);shutil.rmtree(stage)

def self_test(output):
    import openpyxl,et_xmlfile
    from domain import Store
    from workspace_policy import apply_policy
    from workspace_engine import workspace
    import intake,document_management,todo_explanations,agent_engine,agent_provider,agent_evidence,agent_history,business_memory,business_insights,followup_agent,ssl
    # Exercise the actual bundled spreadsheet reader and SQLite runtime.
    b=io.BytesIO();w=openpyxl.Workbook();w.active['A1']='CFID';w.save(b);b.seek(0)
    assert openpyxl.load_workbook(b,read_only=True).active['A1'].value=='CFID'
    with tempfile.TemporaryDirectory(prefix='cfid-selftest-') as temp:
        s=Store(temp)
        try:apply_policy(s);agent_engine.AgentRuntime(s);assert workspace(s)['counts']['orders']==0;assert agent_provider.settings(s)['provider']=='deepseek';assert ssl.create_default_context()
        finally:s.db.close()
    required=['index.html','app.js','workbench.js','intake.js','management.js','chart-layout.css','assistant.js','assistant.css','insights.js','insights.css','followup-ui.js','adaptive.css']
    assert all((APP/'web'/x).is_file() for x in required)
    result={'ok':True,'python':sys.version.split()[0],'openpyxl':openpyxl.__version__,'app':str(APP),'assets':required}
    pathlib.Path(output).write_text(json.dumps(result,ensure_ascii=False,indent=2),encoding='utf-8')

def main():
    parser=argparse.ArgumentParser();parser.add_argument('--self-test');parser.add_argument('--migrate-source');parser.add_argument('--data-root',required=True);parser.add_argument('--port',type=int,default=8890)
    args=parser.parse_args()
    if args.self_test:return self_test(args.self_test)
    if args.migrate_source:
        print(json.dumps(migrate(args.migrate_source,args.data_root),ensure_ascii=False));return
    pathlib.Path(args.data_root).mkdir(parents=True,exist_ok=True)
    os.chdir(APP)
    sys.argv=['server.py','--data-root',args.data_root,'--port',str(args.port)]
    runpy.run_path(str(APP/'server.py'),run_name='__main__')

if __name__=='__main__':main()
