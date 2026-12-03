from __future__ import annotations
import argparse
import csv
import hashlib
import io
import json
import mimetypes
import pathlib
import sqlite3
import sys
import tempfile
import urllib.parse
import urllib.request
import uuid
import webbrowser
import zipfile
if hasattr(sys.stdout,'reconfigure'):sys.stdout.reconfigure(encoding='utf-8')
from http.server import BaseHTTPRequestHandler,ThreadingHTTPServer
from domain import Store,jdump

CODE=pathlib.Path(__file__).resolve().parent

class Handler(BaseHTTPRequestHandler):
    def log_message(self,fmt,*args):
        if self.path.startswith('/api/') and args and str(args[1] if len(args)>1 else '').startswith('4'):super().log_message(fmt,*args)
    @property
    def store(self):return self.server.store
    def send(self,data,status=200,kind='application/json; charset=utf-8',filename=None):
        if not isinstance(data,bytes):data=jdump(data).encode('utf-8')
        self.send_response(status);self.send_header('Content-Type',kind);self.send_header('Content-Length',str(len(data)));self.send_header('X-Content-Type-Options','nosniff');self.send_header('Cache-Control','no-store')
        self.send_header('Content-Security-Policy',"default-src 'self'; script-src 'self'; style-src 'self' 'unsafe-inline'; img-src 'self' data:; connect-src 'self'; frame-ancestors 'none'")
        if filename:self.send_header('Content-Disposition',"attachment; filename*=UTF-8''"+urllib.parse.quote(filename))
        self.end_headers();self.wfile.write(data)
    def request_parts(self):
        u=urllib.parse.urlsplit(self.path);q={k:v[0] for k,v in urllib.parse.parse_qs(u.query).items()};return u.path,q
    def do_GET(self):
        try:
            route,q=self.request_parts();s=self.store
            if route=='/api/health':return self.send({'app':'cfid-full-v1','version':'1.4.0-native','payment_mode':'all_paid','root':hashlib.sha256(str(s.root).encode()).hexdigest()[:12]})
            if route=='/api/business-memory':
                from business_memory import catalog
                with s.lock:return self.send(catalog(s))
            if route=='/api/customer-insights':
                from business_insights import customer_insights
                return self.send(customer_insights(s,q.get('as_of')))
            if route=='/api/order-timeline':
                from business_insights import order_timeline
                return self.send(order_timeline(s,q.get('id')))
            if route=='/api/agent/settings':
                from agent_provider import settings
                return self.send(settings(s))
            if route=='/api/agent/plan':
                from agent_evidence import EvidenceIndex
                from agent_engine import protected_orders
                from workspace_engine import workspace
                with s.lock:
                    ix=EvidenceIndex(s);protected=protected_orders(s);ids=[i for i in ix.pending_targets(workspace(s)) if i not in protected];return self.send({'total':len(ids),'order_ids':ids,'warehouse_groups':sum(i in ix.group_targets for i in ids)})
            if route=='/api/agent/status':return self.send(self.server.agent.status())
            if route=='/api/agent/history':
                from agent_history import history
                return self.send(history(s))
            if route=='/api/agent/session':
                with s.lock:
                    r=s.db.execute('SELECT messages FROM agent_sessions WHERE id=?',(q.get('id'),)).fetchone()
                    return self.send(json.loads(r[0]) if r else [])
            if route=='/api/agent/evidence':
                from agent_evidence import EvidenceIndex
                with s.lock:
                    ix=EvidenceIndex(s);e=ix.facts.get(q.get('id'))
                    if not e:raise ValueError('证据已移除或不存在，请重新核对')
                    return self.send(ix.public(e))
            if route=='/api/overview':return self.send(s.overview())
            if route=='/api/document-impact':
                from document_management import impact
                return self.send(impact(s,q.get('id')))
            if route=='/api/workspace':
                from workspace_engine import workspace
                return self.send(workspace(s))
            if route=='/api/customer':return self.send(s.customer_detail(q.get('id','')))
            if route=='/api/record':return self.send(s.record_detail(q.get('id','')))
            if route=='/api/issue':
                found=next((i for i in s.review_list(status='all') if i['id']==q.get('id')),None)
                if not found:raise ValueError('核对项不存在')
                return self.send(found)
            if route=='/api/reviews':
                allrows=s.review_list(q.get('customer'),q.get('status','pending'),q.get('q',''),q.get('group'));offset=max(0,int(q.get('offset','0')));return self.send({'total':len(allrows),'items':allrows[offset:offset+60]})
            if route=='/api/sheet':return self.send(s.sheet_view(q.get('id',''),int(q.get('start','1')),int(q.get('limit','40')),q.get('q',''),q.get('errors')=='1'))
            if route=='/api/audit':
                with s.lock:return self.send([dict(r) for r in s.db.execute('SELECT * FROM audit ORDER BY id DESC LIMIT 200')])
            if route=='/api/chat':
                with s.lock:
                    r=s.db.execute('SELECT * FROM chats WHERE id=?',(q.get('id'),)).fetchone()
                    if not r:raise ValueError('聊天记录不存在')
                    return self.send(dict(r))
            if route=='/api/original':
                with s.lock:r=s.db.execute('SELECT name,path FROM documents WHERE id=?',(q.get('id'),)).fetchone()
                if not r:raise ValueError('原始文件不存在')
                p=(s.data/r['path']).resolve();p.relative_to(s.data.resolve());return self.send(p.read_bytes(),kind=mimetypes.guess_type(p.name)[0] or 'application/octet-stream',filename=r['name'])
            if route=='/api/report':return self.send(s.overview(),filename='迁移核对清单.json')
            if route=='/api/backup':
                with s.lock:
                    temp=s.data/('backup-'+uuid.uuid4().hex+'.sqlite3');dest=sqlite3.connect(temp)
                    try:s.db.backup(dest)
                    finally:dest.close()
                    buf=io.BytesIO()
                    try:
                        with zipfile.ZipFile(buf,'w',zipfile.ZIP_DEFLATED) as z:
                            z.write(temp,'data/cfid.sqlite3')
                            for p in (s.data/'originals').glob('*'):z.write(p,'data/originals/'+p.name)
                            z.writestr('恢复说明.txt','关闭工作台后，用本备份的 data 文件夹替换程序内的 data 文件夹。原始文件与核对记录均包含在备份中。')
                    finally:temp.unlink(missing_ok=True)
                return self.send(buf.getvalue(),kind='application/zip',filename='CFID完整数据备份.zip')
            if route=='/api/export':
                c=s.customer_detail(q.get('customer',''));buf=io.StringIO();w=csv.writer(buf);w.writerow(['客户','日期','类型','单据号','币种','金额','数量','型号','状态','来源'])
                for r in c['orders']+c['transactions']:
                    vals=[c['name'],r.get('date'),r['kind'],r.get('ref'),r.get('currency'),r.get('amount'),r.get('qty'),r.get('model'),r['state'],'; '.join(x['filename']+' / '+x['sheet']+' '+str(x['row']) for x in r['sources'])]
                    vals=["'"+v if isinstance(v,str) and v.startswith(('=','+','@')) else v for v in vals];w.writerow(vals)
                return self.send(('\ufeff'+buf.getvalue()).encode('utf-8'),kind='text/csv; charset=utf-8',filename=c['name']+'客户台账.csv')
            file=(CODE/'web'/urllib.parse.unquote(route.lstrip('/') or 'index.html')).resolve()
            file.relative_to((CODE/'web').resolve())
            if not file.is_file():return self.send({'error':'页面不存在'},404)
            return self.send(file.read_bytes(),kind=mimetypes.guess_type(file.name)[0] or 'application/octet-stream')
        except (ValueError,KeyError) as e:self.send({'error':str(e)},400)
        except (BrokenPipeError,ConnectionResetError):pass
        except Exception as e:self.send({'error':'读取失败：'+str(e)},500)
    def mutation_allowed(self):
        expected='http://'+self.headers.get('Host','')
        if self.headers.get('Host','').split(':')[0] not in ['127.0.0.1','localhost'] or self.headers.get('Origin')!=expected:
            self.send({'error':'操作需从本机工作台发起'},403);return False
        return True
    def do_POST(self):
        if not self.mutation_allowed():return
        try:
            length=int(self.headers.get('Content-Length','0'))
            if length>3_000_000:raise ValueError('提交内容过大')
            data=json.loads(self.rfile.read(length));route,_=self.request_parts();s=self.store
            if route=='/api/shutdown':
                import threading
                self.send({'ok':True});threading.Thread(target=self.server.shutdown,daemon=True).start();return
            elif route in ['/api/document-remove','/api/document-restore']:
                from document_management import change
                result=change(s,data.get('id'),restore=route.endswith('restore'));self.server.agent.after_import();return self.send(result)
            elif route=='/api/agent/settings':
                from agent_provider import save_settings
                return self.send(save_settings(s,data))
            elif route=='/api/business-memory':
                from business_memory import save
                result=save(s,data);self.server.agent.after_import();return self.send(result)
            elif route=='/api/customer-followup':
                from business_insights import save_followup
                return self.send(save_followup(s,data))
            elif route=='/api/agent/forget-key':
                from agent_provider import forget_key
                return self.send(forget_key(s))
            elif route=='/api/agent/run':return self.send(self.server.agent.start('review',data.get('order_ids')))
            elif route=='/api/agent/chat':return self.send(self.server.agent.start('chat',message=data.get('message'),session_id=data.get('session_id')))
            elif route=='/api/agent/followups':
                from followup_agent import start
                return self.send(start(self.server.agent,data.get('customer_ids')))
            elif route=='/api/agent/followup-undo':
                from followup_agent import undo
                with self.server.agent.guard:
                    if self.server.agent.active:raise ValueError('请先等待助手完成或停止，再撤回建议')
                    return self.send(undo(s,data.get('id')))
            elif route=='/api/agent/test':return self.send(self.server.agent.start('test'))
            elif route=='/api/agent/stop':return self.send(self.server.agent.cancel())
            elif route=='/api/agent/rollback':return self.send(self.server.agent.rollback(data.get('to_step',0)))
            elif route=='/api/intake-preview':
                from intake import stage
                return self.send(stage(s,name=data.get('name'),text=data.get('text','')))
            elif route=='/api/intake-commit':
                from intake import commit
                result=commit(s,data.get('token'));self.server.agent.after_import();return self.send(result)
            elif route=='/api/intake-cancel':
                with s.lock:
                    item=getattr(s,'intake_stages',{}).pop(data.get('token'),None)
                    if item and item.get('path'):item['path'].unlink(missing_ok=True)
                return self.send({'ok':True})
            elif route=='/api/review':s.resolve_issue(data['id'],data['action'],data.get('note',''),data.get('target'))
            elif route=='/api/record':
                if not str(data.get('note','')).strip():raise ValueError('修改需要填写依据')
                s.update_record(data['id'],data['changes'],data['note'])
            elif route=='/api/allocate':s.allocate(data['receipt'],data['order'],data['amount'],data.get('note',''))
            elif route=='/api/revoke':s.remove_allocation(data['id'],data.get('note',''))
            elif route=='/api/chat':return self.send({'id':s.save_chat(data.get('name'),data.get('text',''),data.get('customer_id'),data.get('order_id'))})
            elif route=='/api/chat-link':s.link_chat(data['id'],data.get('customer_id'),data.get('order_id'))
            elif route=='/api/opening':s.set_opening(data['customer_id'],data['currency'],data['date'],data['amount'],data.get('note',''))
            else:return self.send({'error':'操作不存在'},404)
            self.server.agent.after_import();self.send({'ok':True})
        except (ValueError,KeyError,TypeError) as e:
            with self.store.lock:self.store.db.rollback();self.store.invalidate()
            self.send({'error':str(e)},400)
        except Exception as e:
            with self.store.lock:self.store.db.rollback();self.store.invalidate()
            self.send({'error':'保存失败：'+str(e)},500)
    def do_PUT(self):
        if not self.mutation_allowed():return
        stage=None
        try:
            route,q=self.request_parts()
            if route not in ['/api/import','/api/intake-preview']:return self.send({'error':'操作不存在'},404)
            name=pathlib.Path(q.get('name','')).name
            if pathlib.Path(name).suffix.lower() not in (['.xlsx','.xlsm','.docx'] if route=='/api/intake-preview' else ['.xlsx','.xlsm']):raise ValueError('请选择 .xlsx、.xlsm 或 .docx 文件')
            size=int(self.headers.get('Content-Length','0'))
            if not 0<size<=40_000_000:raise ValueError('文件应大于零且不超过 40 MB')
            stage=self.store.data/('upload-'+uuid.uuid4().hex+pathlib.Path(name).suffix);stage.write_bytes(self.rfile.read(size))
            if route=='/api/intake-preview':
                from intake import stage as prepare
                result=prepare(self.store,path=stage,name=name)
            else:
                result=self.store.import_file(stage,name);self.server.agent.after_import()
            self.send(result)
        except (ValueError,KeyError,zipfile.BadZipFile) as e:self.send({'error':str(e)},400)
        except Exception as e:self.send({'error':'文件未导入：'+str(e)},400)
        finally:
            if stage:stage.unlink(missing_ok=True)

def main():
    parser=argparse.ArgumentParser();parser.add_argument('--port',type=int,default=8777);parser.add_argument('--data-root',type=pathlib.Path,default=CODE);parser.add_argument('--open',action='store_true');args=parser.parse_args()
    root=args.data_root.resolve();root.mkdir(parents=True,exist_ok=True);store=Store(root)
    from workspace_policy import apply_policy
    apply_policy(store)
    from agent_engine import AgentRuntime
    agent=AgentRuntime(store)
    ident=hashlib.sha256(str(root).encode()).hexdigest()[:12]
    for port in range(args.port,args.port+10):
        try:server=ThreadingHTTPServer(('127.0.0.1',port),Handler);break
        except OSError:
            try:
                with urllib.request.urlopen(f'http://127.0.0.1:{port}/api/health',timeout=1) as resp:health=json.load(resp)
                if health.get('app')=='cfid-full-v1' and health.get('root')==ident:
                    if args.open:webbrowser.open(f'http://127.0.0.1:{port}')
                    print('工作台已在运行：http://127.0.0.1:'+str(port),flush=True);return
            except Exception:pass
    else:raise RuntimeError('本地端口不可用')
    server.store=store;server.agent=agent;url=f'http://127.0.0.1:{port}';(store.data/'runtime.json').write_text(jdump({'url':url}),encoding='utf-8')
    print('CFID 客户工作台 '+url,flush=True)
    if args.open:webbrowser.open(url)
    try:server.serve_forever()
    except KeyboardInterrupt:pass
    finally:
        server.server_close();agent.shutdown()
        with store.lock:store.db.close()
if __name__=='__main__':main()
