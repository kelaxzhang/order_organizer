"""Typed workbook archival and a conservative, provenance-preserving local ledger."""
from __future__ import annotations
import collections
import datetime as dt
import difflib
import hashlib
import json
import pathlib
import re
import shutil
import sqlite3
import threading
import uuid
import zlib
from decimal import Decimal, InvalidOperation

NOW=lambda:dt.datetime.now().isoformat(timespec='seconds')
def norm(x):return ' '.join(str(x or '').upper().split())
def dec(x):
    try:
        v=Decimal(str(x)) if x is not None and str(x).strip()!='' and not isinstance(x,bool) else None
        return v if v is not None and v.is_finite() else None
    except (InvalidOperation,ValueError):return None
def amount(x):
    v=dec(x);return str(v.quantize(Decimal('.01'))) if v is not None else None
def scalar(x):return x.isoformat() if isinstance(x,(dt.date,dt.datetime)) else x
def iso_date(x):
    if isinstance(x,(dt.date,dt.datetime)):return x.strftime('%Y-%m-%d')
    if x is None:return None
    s=str(x).strip().replace('/','-')
    try:return dt.date.fromisoformat(s.split('T')[0]).isoformat()
    except ValueError:return None
def packed(x):return zlib.compress(json.dumps(x,ensure_ascii=False,separators=(',',':'),default=scalar).encode(),6)
def unpacked(x):return json.loads(zlib.decompress(x))
def jload(x):return json.loads(x) if x else {}
def jdump(x):return json.dumps(x,ensure_ascii=False,separators=(',',':'),default=scalar)

def read_workbook(path):
    from openpyxl import load_workbook
    original=load_workbook(path,read_only=False,data_only=False,keep_links=False)
    values=load_workbook(path,read_only=True,data_only=True,keep_links=False)
    result=[]
    try:
        for index,s in enumerate(original.worksheets):
            vs=values[s.title]; cached={c.coordinate:c.value for row in vs.iter_rows() for c in row if c.value is not None}
            cells={};rows=collections.defaultdict(dict)
            for row in s.iter_rows():
                for cell in row:
                    if cell.value is None:continue
                    formula=str(cell.value) if cell.data_type=='f' else None
                    v=cached.get(cell.coordinate) if formula else cell.value
                    item={'v':scalar(v),'t':'date' if isinstance(v,(dt.date,dt.datetime)) else cell.data_type,'format':cell.number_format}
                    if formula:item['f']=formula
                    if cell.comment:item['comment']=cell.comment.text
                    if cell.hyperlink:item['link']=cell.hyperlink.target
                    cells[cell.coordinate]=item;rows[cell.row][cell.column_letter]=item
            meta={'name':s.title,'index':index,'state':s.sheet_state,'max_row':s.max_row,'max_col':s.max_column,
                  'date_epoch':original.epoch.isoformat(),
                  'merges':[str(m) for m in s.merged_cells.ranges],'filter':s.auto_filter.ref,
                  'hidden_rows':[i for i,d in s.row_dimensions.items() if d.hidden],
                  'columns':{k:{'width':d.width,'hidden':d.hidden} for k,d in s.column_dimensions.items()},
                  'validations':str(s.data_validations),'freeze':str(s.freeze_panes or '')}
            result.append({'meta':meta,'cells':cells,'rows':dict(rows)})
    finally:original.close();values.close()
    return result

class Store:
    def __init__(self,root):
        self.root=pathlib.Path(root);self.data=self.root/'data';self.data.mkdir(parents=True,exist_ok=True)
        (self.data/'originals').mkdir(exist_ok=True);self.lock=threading.RLock();self.cache=None
        self.db=sqlite3.connect(self.data/'cfid.sqlite3',check_same_thread=False)
        self.db.row_factory=sqlite3.Row;self.db.execute('PRAGMA journal_mode=WAL');self.db.execute('PRAGMA foreign_keys=ON')
        self.db.executescript('''
        CREATE TABLE IF NOT EXISTS documents(id TEXT PRIMARY KEY,name TEXT,kind TEXT,hash TEXT UNIQUE,created TEXT,path TEXT,meta TEXT);
        CREATE TABLE IF NOT EXISTS sheets(id TEXT PRIMARY KEY,document_id TEXT,name TEXT,position INTEGER,state TEXT,row_count INTEGER,col_count INTEGER,cell_count INTEGER,formula_count INTEGER,error_count INTEGER,archive BLOB);
        CREATE TABLE IF NOT EXISTS customers(id TEXT PRIMARY KEY,name TEXT,norm TEXT UNIQUE,merged_into TEXT,originals TEXT DEFAULT '[]');
        CREATE TABLE IF NOT EXISTS records(id TEXT PRIMARY KEY,kind TEXT,customer_id TEXT,order_id TEXT,date TEXT,currency TEXT,amount TEXT,qty TEXT,state TEXT,duplicate_of TEXT,payload TEXT);
        CREATE TABLE IF NOT EXISTS record_sources(record_id TEXT,sheet_id TEXT,row_no INTEGER,PRIMARY KEY(record_id,sheet_id,row_no));
        CREATE TABLE IF NOT EXISTS allocations(id TEXT PRIMARY KEY,receipt_id TEXT,order_id TEXT,amount TEXT,currency TEXT,state TEXT,source TEXT);
        CREATE TABLE IF NOT EXISTS issues(id TEXT PRIMARY KEY,code TEXT,title TEXT,customer_id TEXT,record_id TEXT,related TEXT,source TEXT,status TEXT DEFAULT 'pending',note TEXT DEFAULT '',created TEXT);
        CREATE TABLE IF NOT EXISTS audit(id INTEGER PRIMARY KEY AUTOINCREMENT,created TEXT,action TEXT,target TEXT,before_json TEXT,after_json TEXT,note TEXT);
        CREATE TABLE IF NOT EXISTS chats(id TEXT PRIMARY KEY,name TEXT,text TEXT,customer_id TEXT,order_id TEXT,created TEXT);
        CREATE TABLE IF NOT EXISTS openings(customer_id TEXT,currency TEXT,date TEXT,amount TEXT,note TEXT,PRIMARY KEY(customer_id,currency));
        CREATE INDEX IF NOT EXISTS rec_customer ON records(customer_id,kind);
        CREATE INDEX IF NOT EXISTS rec_order ON records(order_id,kind);
        CREATE INDEX IF NOT EXISTS issue_customer ON issues(customer_id,status);
        ''');self.db.commit()

    def invalidate(self):self.cache=None;self.workspace_cache=None
    def all_orders_paid(self):
        return bool(self.db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='workspace_meta'").fetchone() and self.db.execute("SELECT 1 FROM workspace_meta WHERE key='order_payment_mode'").fetchone())
    def customer(self,name):
        name=str(name or '').strip()
        if not name:return None
        key=norm(name);r=self.db.execute('SELECT id,merged_into FROM customers WHERE norm=?',(key,)).fetchone()
        if r:return self.root_customer(r['merged_into'] or r['id'])
        ident='c-'+hashlib.sha256(key.encode()).hexdigest()[:14]
        self.db.execute('INSERT INTO customers(id,name,norm) VALUES(?,?,?)',(ident,name,key));return ident
    def root_customer(self,ident):
        seen=set()
        while ident and ident not in seen:
            seen.add(ident);r=self.db.execute('SELECT merged_into FROM customers WHERE id=?',(ident,)).fetchone()
            if not r or not r[0]:break
            ident=r[0]
        return ident
    def issue(self,code,title,customer=None,record=None,related=None,source=None):
        ident='i-'+hashlib.sha256(jdump([code,record,source,related]).encode()).hexdigest()[:20]
        self.db.execute('INSERT OR IGNORE INTO issues(id,code,title,customer_id,record_id,related,source,created) VALUES(?,?,?,?,?,?,?,?)',
                        (ident,code,title,customer,record,jdump(related or []),jdump(source or {}),NOW()))
        return ident
    def source(self,sheet,row):return {'sheet_id':sheet['id'],'sheet':sheet['meta']['name'],'row':row,'document_id':sheet['document_id']}
    def record(self,ident,kind,cid,payload,source,state='confirmed'):
        self.db.execute('INSERT INTO records VALUES(?,?,?,?,?,?,?,?,?,?,?)',(ident,kind,cid,None,payload.get('date'),payload.get('currency'),payload.get('amount'),str(payload['qty']) if payload.get('qty') is not None else None,state,None,jdump(payload)))
        self.db.execute('INSERT INTO record_sources VALUES(?,?,?)',(ident,source['sheet_id'],source['row']))
    def record_issue(self,rid,code,title,source=None,related=None,block=True):
        r=self.db.execute('SELECT customer_id,state FROM records WHERE id=?',(rid,)).fetchone()
        ident=self.issue(code,title,r['customer_id'],rid,related,source)
        pending=self.db.execute('SELECT status FROM issues WHERE id=?',(ident,)).fetchone()[0]=='pending'
        if block and pending and r['state'] not in ['held','excluded']:self.db.execute("UPDATE records SET state='review' WHERE id=?",(rid,))
        return ident

    def import_file(self,path,name=None):
        path=pathlib.Path(path);name=pathlib.Path(name or path.name).name;digest=hashlib.sha256(path.read_bytes()).hexdigest();docid='d-'+digest[:20]
        with self.lock:
            existing=self.db.execute('SELECT id FROM documents WHERE hash=?',(digest,)).fetchone()
            if existing:return {'id':existing[0],'duplicate':True,'message':'这份文件已完整导入，未重复添加。'}
            sheets=read_workbook(path)
            from intake import schema,import_erp,rebuild_warehouse
            kind='erp' if any(schema(s) for s in sheets) else 'checking' if any(s['meta']['name'].endswith('Sales Order') for s in sheets) else 'congo' if any(s['meta']['name']=='Data Entry' for s in sheets) else 'reference'
            archive=self.data/'originals'/(digest+path.suffix.lower());shutil.copy2(path,archive)
            try:
                self.db.execute('BEGIN')
                self.db.execute('INSERT INTO documents VALUES(?,?,?,?,?,?,?)',(docid,name,kind,digest,NOW(),str(archive.relative_to(self.data)),jdump({'size':path.stat().st_size,'sheets':len(sheets)})))
                for index,s in enumerate(sheets):
                    s['id']=docid+':s'+str(index);s['document_id']=docid
                    errors=[a for a,c in s['cells'].items() if c.get('t')=='e' or '#REF' in c.get('f','')]
                    self.db.execute('INSERT INTO sheets VALUES(?,?,?,?,?,?,?,?,?,?,?)',(s['id'],docid,s['meta']['name'],index,s['meta']['state'],s['meta']['max_row'],s['meta']['max_col'],len(s['cells']),sum('f' in c for c in s['cells'].values()),len(errors),packed(s)))
                    if errors:self.issue('formula_error',f"{s['meta']['name']} 有 {len(errors)} 个错误值或失效引用",source={'sheet_id':s['id'],'sheet':s['meta']['name'],'cells':errors})
                if kind=='erp':import_erp(self,sheets)
                elif kind=='checking':self.import_checking(sheets)
                elif kind=='congo':self.import_congo(sheets)
                else:self.issue('unknown_workbook','工作簿已完整归档，需要确认业务表头后再映射',source={'document_id':docid})
                self.reconcile();self.db.commit();self.invalidate()
                from workspace_policy import VERSION,apply_policy
                self.db.execute('DELETE FROM workspace_meta WHERE key=?',(VERSION,));self.db.commit()
                apply_policy(self)
                rebuild_warehouse(self);self.db.commit();self.invalidate()
            except Exception:self.db.rollback();raise
            return {'id':docid,'duplicate':False,'kind':kind,'sheets':len(sheets)}

    def import_checking(self,sheets):
        for s in sheets:
            name=s['meta']['name']
            def v(row,col):return row.get(col,{}).get('v')
            if name.endswith('Sales Order'):
                headers=s['rows'].get(3,{})
                sku_cols={col:str(c['v']).strip() for col,c in headers.items() if re.fullmatch(r'(N\d+(\.\d+)?|M\d+)-[A-Z]',str(c.get('v','')).strip())}
                for rn,row in s['rows'].items():
                    if rn<4 or not v(row,'D'):continue
                    cid=self.customer(v(row,'D'));ref=str(v(row,'B') or '').strip();rid=s['id']+':r'+str(rn);src=self.source(s,rn)
                    lines=[{'model':sku,'qty':str(dec(v(row,col)))} for col,sku in sku_cols.items() if dec(v(row,col)) not in [None,0]]
                    p={'ref':ref,'date':iso_date(v(row,'A')),'customer_name':v(row,'D'),'currency':norm(v(row,'U')),'amount':amount(v(row,'V')),'qty':str(sum((dec(x['qty']) for x in lines),Decimal(0))),
                       'lines':lines,'rep':v(row,'C'),'oa':v(row,'AA'),'notes':v(row,'AB'),'recorded_qty':v(row,'T'),'original_paid':amount(v(row,'AE')),'original_outstanding':amount(v(row,'Y')),'original_pay_state':v(row,'AF'),'original_ship_state':v(row,'Z'),'payment_type':v(row,'W'),'balance_used':v(row,'X'),'confirmed_qty':v(row,'AH'),'review_lines':v(row,'AI')}
                    self.record(rid,'order',cid,p,src)
                    if not ref:self.record_issue(rid,'missing_order_ref','订单缺少 SO 编号',src,block=False)
                    if not p['date']:self.record_issue(rid,'invalid_date','订单日期缺失或格式异常',src,block=False)
                    if p['original_paid'] is None:self.record_issue(rid,'missing_formula','原订单的收款或余额联动缺失，已保留原值',src,block=False)
                    if dec(v(row,'T')) is not None and dec(v(row,'T'))!=dec(p['qty']):self.record_issue(rid,'quantity_mismatch','型号数量合计与原订单总数量不一致',src,block=False)
            elif 'collection' in name.lower():
                for rn,row in s['rows'].items():
                    if rn<5 or not any(c.get('v') not in [None,''] and not c.get('f') for col,c in row.items() if col in list('ABCDEFGHIJKLM')):continue
                    cid=self.customer(v(row,'E'));rid=s['id']+':r'+str(rn);src=self.source(s,rn);cur=norm(v(row,'G'));h=dec(v(row,'H'));i=dec(v(row,'I'))
                    value=h if cur=='UGX' else i if cur=='USD' else None
                    p={'ref':str(v(row,'B') or ''),'order_ref':str(v(row,'J') or v(row,'C') or ''),'date':iso_date(v(row,'A')),'currency':cur,'amount':amount(value),'customer_name':v(row,'E'),'rep':v(row,'D'),'payment_type':v(row,'F'),'method':v(row,'K'),'verified':v(row,'L'),'notes':v(row,'M'),'original_status':v(row,'N'),'raw_ugx':v(row,'H'),'raw_usd':v(row,'I'),
                       'proposed_allocations':[{'ref':str(v(row,oc)),'amount':amount(v(row,ac)),'slot':oc} for oc,ac in [('O','P'),('Q','R'),('S','T'),('U','V'),('W','X')] if v(row,oc) and dec(v(row,ac)) not in [None,0]]}
                    self.record(rid,'receipt',cid,p,src)
                    if not cid or not p['date'] or value is None:self.record_issue(rid,'incomplete_receipt','收款缺客户、日期、币种或金额',src)
                    if (h is not None and i is not None) or (cur=='UGX' and i is not None) or (cur=='USD' and h is not None):self.record_issue(rid,'currency_mismatch','收款币种与金额所在列不一致，需要核对',src)
                    if str(v(row,'F') or '').startswith('Payment Type'):self.record_issue(rid,'payment_type','付款类型填成了表头文字',src,block=False)
            elif name=='stock out':
                for rn,row in s['rows'].items():
                    if rn<3 or not any(c.get('v') not in [None,''] and not c.get('f') for col,c in row.items() if col in list('BCDEFGHIJKLMN') or col in ['R','S','T','U','V','W','X','Y','Z','AA']):continue
                    legacy=dec(v(row,'H')) is None and dec(v(row,'I')) is not None
                    cname=v(row,'J') if legacy else v(row,'I');q=dec(v(row,'I') if legacy else v(row,'H'));cid=self.customer(cname if not isinstance(cname,(int,float)) else None)
                    flag=str(v(row,'N') or '');review=str(v(row,'R') or '');ref=str(v(row,'AC') or v(row,'K') or v(row,'T') or '')
                    day=iso_date(v(row,'Q'))
                    if not day:
                        try:day=dt.date(int(v(row,'B')),dt.datetime.strptime(str(v(row,'C')),'%B').month,int(v(row,'D'))).isoformat()
                        except (ValueError,TypeError):pass
                    state='held' if flag=='装车待放行' else 'confirmed' if review!='待核对' and (v(row,'AC') or flag=='ERP Delivered') else 'review'
                    rid=s['id']+':r'+str(rn);src=self.source(s,rn)
                    p={'ref':ref,'order_ref':ref,'date':day,'currency':None,'amount':None,'qty':str(q) if q is not None else None,'model':str(v(row,'G') or '').strip(),'customer_name':cname,'location':v(row,'J') if not legacy else None,'truck':v(row,'M'),'recorder':v(row,'L'),'flag':flag,'review':review,'type1':v(row,'E'),'type2':v(row,'F'),'notes':v(row,'V'),'warehouse_notes':v(row,'Z'),'warehouse_row':v(row,'U'),'checking_row':v(row,'AA'),'group_qty':v(row,'W'),'group_order':v(row,'X'),'group_record':v(row,'Y'),'source_ref':v(row,'T'),'source_qty':v(row,'S'),'original_qty':v(row,'AB'),'original_link':v(row,'AC'),'matched_order_amount':v(row,'O')}
                    self.record(rid,'shipment',cid,p,src,state)
                    if state!='confirmed':self.record_issue(rid,'warehouse_pending','装车待放行' if state=='held' else '仓库出库尚未完成核对或联动',src,block=False)
                    if not cid or q is None or not p['model'] or not day:self.record_issue(rid,'incomplete_shipment','出库记录字段不完整，包含原表零散行',src)
                    self.record_issue(rid,'unpriced_shipment','仓库明细未提供本批货值，整单金额不作本批货值',src,block=False)

    def import_congo(self,sheets):
        de=next((s for s in sheets if s['meta']['name']=='Data Entry'),None);de_records={};de_keys={}
        def v(row,col):return row.get(col,{}).get('v')
        if de:
            for rn,row in de['rows'].items():
                if rn<7 or not any(v(row,c) not in [None,''] for c in list('ABCDEFGHI')+['L']):continue
                rid=self.congo_row(de,rn,row,False);de_records[rn]=rid
                if v(row,'O'):de_keys[norm(v(row,'O'))]=rid
        for s in sheets:
            if v(s['rows'].get(3,{}),'A')!='Customer':continue
            cname=v(s['rows'].get(3,{}),'B');cid=self.customer(cname)
            if not cid:continue
            customer=self.db.execute('SELECT originals FROM customers WHERE id=?',(cid,)).fetchone();originals=json.loads(customer[0])
            originals.append({'sheet_id':s['id'],'document_id':s['document_id'],'sheet':s['meta']['name'],'received':amount(v(s['rows'].get(3,{}),'E')),'out':amount(v(s['rows'].get(3,{}),'G')),'balance':amount(v(s['rows'].get(3,{}),'I'))})
            self.db.execute('UPDATE customers SET originals=? WHERE id=?',(jdump(originals),cid))
            for rn,row in s['rows'].items():
                if rn<7 or norm(v(row,'C')) not in ['COLLECTION','STOCK OUT']:continue
                formula=row.get('A',{}).get('f','');m=re.search(r'\$B\$3\s*&\s*"\|(\d+)"',formula)
                linked=de_keys.get(norm(str(cname)+'|'+m.group(1))) if m else None
                if linked:
                    self.db.execute('INSERT OR IGNORE INTO record_sources VALUES(?,?,?)',(linked,s['id'],rn))
                else:self.congo_row(s,rn,row,True,cname)

    def congo_row(self,s,rn,row,statement,cname=None):
        def v(col):return row.get(col,{}).get('v')
        kind='receipt' if norm(v('C'))=='COLLECTION' else 'shipment' if norm(v('C'))=='STOCK OUT' else 'unclassified'
        cid=self.customer(cname or v('B'));rid=s['id']+':r'+str(rn);src=self.source(s,rn);h=dec(v('H'));out=dec(v('I' if statement else 'J'))
        notes=str(v('K' if statement else 'L') or '');cur='UGX' if 'UGX' in norm(notes) else 'USD'
        cash=h if h is not None else out if kind=='receipt' else None
        value=cash if kind=='receipt' else out
        date=iso_date(v('A'))
        if date is None and isinstance(v('A'),(int,float)) and 40000<v('A')<60000:
            epoch=dt.datetime.fromisoformat(s['meta'].get('date_epoch','1899-12-30T00:00:00'));date=(epoch+dt.timedelta(days=v('A'))).strftime('%Y-%m-%d')
        if statement and norm(v('L'))=='UGX':cur='UGX'
        p={'ref':str(v('D') or ''),'order_ref':str(v('D') or '') if kind=='shipment' else '', 'date':date,'currency':cur,'amount':amount(value),'qty':str(dec(v('F'))) if dec(v('F')) is not None else None,'price':str(dec(v('G'))) if dec(v('G')) is not None else None,'model':str(v('E') or '').strip(),'customer_name':cname or v('B'),'notes':notes,'original_balance':amount(v('J' if statement else 'K')),'data_check':v('M') if not statement else None,'included_helper':v('N') if not statement else None,'link_helper':v('O') if not statement else None,'stock_status':None if statement else v('I'),'ledger_source':True,'statement':statement,'raw_collection':v('H'),'raw_stock_amount':v('I' if statement else 'J')}
        state='confirmed'
        if kind=='shipment' and not statement and v('I')!='Stocked Out':state='held' if v('I')=='Not Stocked Out' else 'review'
        self.record(rid,kind,cid,p,src,state)
        if not cid or not p['date'] or (value is None and not (kind=='shipment' and state=='held')):self.record_issue(rid,'incomplete_ledger','客户流水缺客户、有效日期或金额',src)
        if kind=='receipt' and ((h is not None and abs(h)>=1000000) or cur!='USD'):self.record_issue(rid,'ledger_currency','客户账收款的币种或大额需要确认',src)
        if kind=='receipt' and h is not None and out not in [None,0]:self.record_issue(rid,'two_amounts','收款行的两个金额栏均有数字，需要确认',src)
        if kind=='receipt' and h is None and out is not None:self.record_issue(rid,'legacy_amount_column','收款金额位于旧出库金额列，已保留原值待确认',src)
        if kind=='shipment' and (p['qty'] is None or p['price'] is None):self.record_issue(rid,'missing_price','出库缺数量或单价',src)
        if kind=='shipment' and not statement and v('I') not in ['Stocked Out','Not Stocked Out']:self.record_issue(rid,'stock_status','出库状态未填写',src)
        check=str(p['data_check'] or '')
        if check and check!='OK':self.record_issue(rid,'source_check',self.translate_check(check),src,block=True)
        return rid
    @staticmethod
    def translate_check(text):
        for k,v in [('Earlier record','早期记录与客户分表不同'),('Possible duplicate','疑似重复或变更出库'),('Possible split','疑似拆分或截止差异'),('Missing quantity/price','缺数量或单价'),('Missing stock-out status','缺出库状态'),('UGX','UGX 币种待核对'),('collection amount entered','出库行含收款金额'),('collection amount is in','收款金额列错位')]:
            if k.lower() in text.lower():return v
        return '原表提示需要核对：'+text

    def reconcile(self):
        records=[dict(r) for r in self.db.execute('SELECT * FROM records')]
        orders=collections.defaultdict(list)
        for r in records:
            r['p']=jload(r['payload'])
            if r['kind']=='order' and not r['duplicate_of'] and r['state']!='excluded':orders[norm(r['p'].get('ref'))].append(r)
        for ref,group in orders.items():
            if ref and len(group)>1:
                for r in group:self.record_issue(r['id'],'duplicate_so','SO 编号重复，必须结合客户和 OA 编号识别',related=[x['id'] for x in group if x['id']!=r['id']],block=False)
        for r in records:
            if r['kind'] not in ['receipt','shipment'] or r['duplicate_of'] or r['state']=='excluded':continue
            p=r['p'];cid=r['customer_id'];ref=norm(p.get('order_ref'))
            if r['kind']=='shipment' and r['order_id']:
                linked=next((o for group in orders.values() for o in group if o['id']==r['order_id']),None)
                if linked and r['currency'] and r['currency']!=linked['currency']:
                    self.db.execute('UPDATE records SET order_id=NULL WHERE id=?',(r['id'],));r['order_id']=None
            candidates=[o for o in orders.get(ref,[]) if o['customer_id']==cid] if ref else []
            if r['kind']=='shipment' and not r['order_id']:
                if len(candidates)==1:
                    order=candidates[0]
                    if p.get('currency') and p['currency']!=order['currency']:
                        self.record_issue(r['id'],'shipment_currency','出库币种与匹配订单不同，未自动关联',related=[order['id']]);continue
                    self.db.execute('UPDATE records SET order_id=? WHERE id=?',(order['id'],r['id']))
                    if not p.get('currency'):
                        p['currency']=order['currency'];self.db.execute('UPDATE records SET currency=?,payload=? WHERE id=?',(p['currency'],jdump(p),r['id']));r['currency']=p['currency']
                elif ref:self.record_issue(r['id'],'unmatched_order','出库单号无法唯一匹配到同一客户的销售订单',related=[o['id'] for o in orders.get(ref,[])],block=False)
            if r['kind']=='receipt' and not self.all_orders_paid():
                proposed=p.get('proposed_allocations',[])
                total=sum((dec(a['amount']) or Decimal(0) for a in proposed),Decimal(0))
                excessive=dec(r['amount']) is not None and total>dec(r['amount'])
                if excessive:self.record_issue(r['id'],'overallocated','原表分配金额超过本笔收款',block=True)
                for a in proposed:
                    matches=[o for o in orders.get(norm(a['ref']),[]) if o['customer_id']==cid]
                    ident='a-'+hashlib.sha256((r['id']+a['slot']).encode()).hexdigest()[:20]
                    if self.db.execute('SELECT 1 FROM allocations WHERE id=?',(ident,)).fetchone():continue
                    if len(matches)==1:
                        order=matches[0];state='confirmed' if order['currency']==r['currency'] and not excessive else 'review'
                        self.db.execute('INSERT INTO allocations VALUES(?,?,?,?,?,?,?)',(ident,r['id'],order['id'],a['amount'],r['currency'],state,jdump({'slot':a['slot'],'source':'原表分配'})))
                        if state=='review':self.record_issue(r['id'],'allocation_currency','收款分配币种或金额与订单不一致',related=[order['id']],block=False)
                    else:self.record_issue(r['id'],'unmatched_allocation','原表收款分配无法唯一匹配到同一客户订单',related=[o['id'] for o in orders.get(norm(a['ref']),[])],block=False)

        # Only direct formula ancestry is auto-merged. Same-looking independent
        # rows are candidates, not proof of a shared physical transaction.
        groups=collections.defaultdict(list)
        for r in records:
            if r['kind'] not in ['receipt','shipment'] or r['duplicate_of'] or r['state']=='excluded' or not r['customer_id'] or r['p'].get('warehouse_authoritative'):continue
            p=r['p'];ref=norm(p.get('ref'))
            if r['kind']=='receipt':
                if not r['date'] or r['amount'] is None:continue
                k=(r['kind'],r['customer_id'],r['date'],r['currency'],amount(r['amount']))
            else:
                if not ref or not p.get('model') or r['qty'] is None:continue
                k=(r['kind'],r['customer_id'],ref,norm(p.get('model')),str(dec(r['qty'])))
            groups[k].append(r)
        for group in groups.values():
            if len(group)<2:continue
            group.sort(key=lambda r:(not r['p'].get('statement'),not r['p'].get('ledger_source'),r['id']))
            primary=group[0]
            for r in group[1:]:self.record_issue(r['id'],'possible_duplicate','存在相似业务记录，请确认是同一笔还是独立交易',related=[primary['id']],block=True)

        customers=[dict(c) for c in self.db.execute('SELECT id,name,norm FROM customers WHERE merged_into IS NULL')]
        # Conservative short-name suggestions, never automatic alias merging.
        stop={'LTD','LIMITED','GENERAL','HARDWARE','ENTERPRISES','COMPANY','INVESTMENTS','INTERNATIONAL','CONSTRUCTION','GROUP','CO','UGANDA'}
        for i,c in enumerate(customers):
            tokens=set(c['norm'].split())-stop
            if len(tokens)!=1:continue
            token=next(iter(tokens))
            if len(token)<4:continue
            for other in customers:
                if c['id']==other['id'] or token not in other['norm'].split() or other['norm']==c['norm']:continue
                self.issue('customer_alias','客户简称可能对应另一份客户档案',c['id'],related=[other['id']],source={'name':c['name'],'candidate':other['name']})

    def snapshot(self):
        if self.cache is not None:return self.cache
        cs={c['id']:dict(c) for c in self.db.execute('SELECT * FROM customers')}
        rec={}
        sources=collections.defaultdict(list)
        for s in self.db.execute('SELECT rs.*,s.name,d.name AS filename,d.id AS document_id FROM record_sources rs JOIN sheets s ON s.id=rs.sheet_id JOIN documents d ON d.id=s.document_id'):
            sources[s['record_id']].append({'sheet_id':s['sheet_id'],'sheet':s['name'],'row':s['row_no'],'filename':s['filename'],'document_id':s['document_id']})
        for r in self.db.execute('SELECT * FROM records'):
            item=dict(r);item.update(jload(item.pop('payload')));item['sources']=sources[item['id']];item['customer_name']=cs.get(item['customer_id'],{}).get('name',item.get('customer_name') or '未归属客户');rec[item['id']]=item
        issues=[]
        for row in self.db.execute('SELECT * FROM issues ORDER BY status,created,id'):
            i=dict(row);i['related']=jload(i['related']);i['source']=jload(i['source']);i['customer_name']=cs.get(i['customer_id'],{}).get('name','未归属 / 原表');issues.append(i)
        from business_memory import project_customers
        project_customers(self,rec,cs)
        for i in issues:
            linked=rec.get(i['record_id'])
            if linked and linked.get('rule_original_customer_id'):i.update(customer_id=linked['customer_id'],customer_name=linked['customer_name'])
        from agent_engine import project_snapshot
        rec,issues=project_snapshot(self,rec,issues)
        allocations=[dict(a) for a in self.db.execute('SELECT * FROM allocations')];all_paid=self.all_orders_paid()
        for o in rec.values():
            if o['kind']!='order':continue
            own=[] if all_paid else [a for a in allocations if a['order_id']==o['id'] and a['state']!='revoked']
            valid=[a for a in own if a['state']=='confirmed' and a['receipt_id'] in rec and rec[a['receipt_id']]['state']=='confirmed' and not rec[a['receipt_id']]['duplicate_of']]
            order_amount=dec(o.get('amount'));paid=(order_amount or Decimal(0)) if all_paid else sum((dec(a['amount']) or Decimal(0) for a in valid),Decimal(0))
            o['paid']=amount(paid);o['outstanding']=amount(max(Decimal(0),order_amount-paid)) if order_amount is not None else None;o['overpaid']=amount(max(Decimal(0),paid-order_amount)) if order_amount is not None else None
            o['allocations']=[dict(a,receipt=rec.get(a['receipt_id'])) for a in own]
            shipments=[r for r in rec.values() if r['kind']=='shipment' and r['order_id']==o['id']]
            o['shipments']=shipments;confirmed=[r for r in shipments if r['state']=='confirmed' and not r['duplicate_of']]
            total=Decimal(0);lines=[]
            for line in o.get('lines',[]):
                matches=[s for s in confirmed if norm(s.get('model'))==norm(line['model'])];shipped=sum((dec(s['qty']) or Decimal(0) for s in matches),Decimal(0));total+=shipped
                lines.append(dict(line,shipped=str(shipped),remaining=str(max(Decimal(0),dec(line['qty'])-shipped))))
            o['lines']=lines;o['shipped']=str(total);o['remaining']=str(max(Decimal(0),(dec(o.get('qty')) or Decimal(0))-total))
            moneyrows=[s for s in confirmed if s.get('currency')==o.get('currency') and dec(s.get('amount')) is not None]
            o['out_value']=amount(sum((dec(s['amount']) for s in moneyrows),Decimal(0))) if moneyrows else None
            o['unpriced']=sum(s.get('amount') is None for s in confirmed)
            pending_alloc=any(a not in valid for a in own)
            o['pay_state']='待核对分配' if pending_alloc else '未分配收款' if paid==0 else '部分收款' if order_amount is not None and paid<order_amount else '超额收款' if order_amount is not None and paid>order_amount else '已收齐'
            if all_paid:o.update(payment_status='paid',pay_state='已收齐',outstanding='0.00',overpaid='0.00')
            o['ship_state']='出库待核对' if any(s['state'] in ['review','held'] and not s['duplicate_of'] for s in shipments) else '未见出库记录' if total==0 else '部分出库' if total<(dec(o.get('qty')) or 0) else '超量出库' if total>(dec(o.get('qty')) or 0) else '已记出齐'
        for r in rec.values():
            if r['kind']=='receipt':
                if all_paid:r['allocated']=None;r['unallocated']=None;continue
                used=sum((dec(a['amount']) or Decimal(0) for a in allocations if a['receipt_id']==r['id'] and a['state']=='confirmed'),Decimal(0))
                r['allocated']=amount(used);r['unallocated']=amount(max(Decimal(0),(dec(r.get('amount')) or Decimal(0))-used)) if r.get('amount') is not None else None
        openings=[dict(o) for o in self.db.execute('SELECT * FROM openings')]
        for c in cs.values():
            c['originals']=jload(c['originals']);own=[r for r in rec.values() if r['customer_id']==c['id']]
            c['agent_hidden']=bool(own and all(r['state']=='excluded' or r['duplicate_of'] for r in own) and any(r.get('superseded_by_agent') for r in own) and not any(o['customer_id']==c['id'] for o in openings))
            c['orders_count']=sum(r['kind']=='order' and r['state']!='excluded' and not r['duplicate_of'] for r in own)
            c['pending_count']=sum(i['status']=='pending' and i['customer_id']==c['id'] for i in issues)
            c['record_count']=len(own);c['accounts']=[]
            c['search']=' '.join(str(r.get('ref') or '')+' '+str(r.get('oa') or '') for r in own)
            for currency in sorted({r['currency'] for r in own if r.get('currency')}|{o['currency'] for o in openings if o['customer_id']==c['id']}):
                opening=next((o for o in openings if o['customer_id']==c['id'] and o['currency']==currency),None)
                eligible=[r for r in own if r['kind'] in ['receipt','shipment'] and r['state']=='confirmed' and not r['duplicate_of'] and r['currency']==currency and r.get('amount') is not None and (not opening or (r.get('date') and r['date']>opening['date']))]
                cash=sum((dec(r['amount']) for r in eligible if r['kind']=='receipt'),Decimal(0));out=sum((dec(r['amount']) for r in eligible if r['kind']=='shipment'),Decimal(0))
                c['accounts'].append({'currency':currency,'received':amount(cash),'out':amount(out),'net':amount((dec(opening['amount']) if opening else Decimal(0))+cash-out),'opening':opening,'unpriced':sum(r['kind']=='shipment' and r.get('amount') is None and r['state']=='confirmed' and not r['duplicate_of'] for r in own)})
        self.cache={'customers':cs,'records':rec,'issues':issues,'allocations':allocations,'openings':openings}
        return self.cache

    def overview(self):
        with self.lock:
            snap=self.snapshot();counts=collections.Counter(r['kind'] for r in snap['records'].values());sources=[]
            for d in self.db.execute('SELECT * FROM documents ORDER BY created,id'):
                doc=dict(d);doc.pop('path');doc['meta']=jload(doc['meta']);doc['sheets']=[dict(s) for s in self.db.execute('SELECT id,name,position,state,row_count,col_count,cell_count,formula_count,error_count FROM sheets WHERE document_id=? ORDER BY position',(doc['id'],))]
                doc['source_rows']=self.db.execute('SELECT COUNT(*) FROM (SELECT DISTINCT rs.sheet_id,rs.row_no FROM record_sources rs JOIN sheets s ON s.id=rs.sheet_id WHERE s.document_id=?)',(doc['id'],)).fetchone()[0];sources.append(doc)
            from review_engine import GROUPS,group_for
            review_groups=[{'key':k,'title':title,'count':sum(i['status']=='pending' and group_for(i['code'])==k for i in snap['issues'])} for k,(title,codes) in GROUPS.items()]
            from document_management import removed
            return {'documents':sources,'removed_documents':removed(self),'customers':[{'id':c['id'],'name':c['name'],'orders_count':c['orders_count'],'pending_count':c['pending_count'],'record_count':c['record_count'],'has_statement':bool(c['originals']),'search':c['search']} for c in snap['customers'].values() if not c['merged_into'] and not c.get('agent_hidden')],
                    'counts':dict(counts),'pending':sum(i['status']=='pending' for i in snap['issues']),'sheets':sum(len(d['sheets']) for d in sources),'cells':sum(s['cell_count'] for d in sources for s in d['sheets']),
                    'formulas':sum(s['formula_count'] for d in sources for s in d['sheets']),'review_groups':review_groups,'chats':[dict(r) for r in self.db.execute('SELECT id,name,customer_id,order_id,created,length(text) AS length FROM chats ORDER BY created DESC')]}

    def customer_detail(self,cid):
        with self.lock:
            cid=self.root_customer(cid);s=self.snapshot()
            if cid not in s['customers']:raise ValueError('客户不存在')
            c=dict(s['customers'][cid]);own=[r for r in s['records'].values() if r['customer_id']==cid]
            c['orders']=[r for r in own if r['kind']=='order'];c['transactions']=[r for r in own if r['kind']!='order'];c['issues']=[i for i in s['issues'] if i['customer_id']==cid]
            c['aliases']=[x['name'] for x in s['customers'].values() if x['merged_into']==cid]
            c['chats']=[dict(r) for r in self.db.execute('SELECT * FROM chats WHERE customer_id=?',(cid,))]
            return c

    def record_detail(self,rid):
        with self.lock:
            s=self.snapshot()
            if rid not in s['records']:raise ValueError('业务记录不存在')
            r=dict(s['records'][rid]);r['issues']=[i for i in s['issues'] if i['record_id']==rid];return r

    def review_list(self,cid=None,status='pending',search='',group=None):
        with self.lock:
            s=self.snapshot();found=[i for i in s['issues'] if (status=='all' or i['status']==status) and (not cid or i['customer_id']==cid) and (not search or norm(search) in norm(i['title']+' '+i['customer_name']+' '+i['code']))]
            if group and group!='all':
                from review_engine import group_for
                found=[i for i in found if group_for(i['code'])==group]
            return found

    def audit(self,action,target,before,after,note):
        self.db.execute('INSERT INTO audit(created,action,target,before_json,after_json,note) VALUES(?,?,?,?,?,?)',(NOW(),action,target,jdump(before),jdump(after),note))

    def update_record(self,rid,changes,note):
        if not str(note or '').strip():raise ValueError('修改需要填写依据')
        with self.lock:
            r=self.db.execute('SELECT * FROM records WHERE id=?',(rid,)).fetchone()
            if not r:raise ValueError('记录不存在')
            before=dict(r);p=jload(r['payload']);cid=changes.get('customer_id',r['customer_id']);cid=self.root_customer(cid)
            if p.get('warehouse_authoritative'):p['warehouse_manual_override']=True
            if not cid or not self.db.execute('SELECT 1 FROM customers WHERE id=?',(cid,)).fetchone():raise ValueError('请选择有效客户')
            for k in ['ref','order_ref','date','currency','model','qty','price','amount','notes','rep','oa','payment_type']:
                if k in changes:p[k]=changes[k] if changes[k]!='' else None
            p['currency']=norm(p.get('currency'))
            if p['currency'] not in ['USD','UGX']:raise ValueError('币种需为 USD 或 UGX')
            p['date']=iso_date(p.get('date'))
            if not p['date']:raise ValueError('需要有效的业务日期')
            if p.get('amount') not in [None,''] and dec(p['amount']) is None:raise ValueError('金额必须为数字')
            p['amount']=amount(p.get('amount'))
            if r['kind']=='receipt' and (p['amount'] is None or dec(p['amount'])<0):raise ValueError('收款金额不能缺失或为负')
            if r['kind']=='order' and p['amount'] is not None and dec(p['amount'])<0:raise ValueError('订单金额不能为负')
            if r['kind']=='order' and any(k.startswith('line_qty_') for k in changes):
                lines=[]
                for idx,line in enumerate(p.get('lines',[])):
                    q=dec(changes.get('line_qty_'+str(idx),line['qty']));price=dec(changes.get('line_price_'+str(idx),line.get('price')))
                    if q is None or q<0 or (price is not None and price<0):raise ValueError('商品数量与单价需为非负数字')
                    lines.append(dict(line,qty=str(q),code=changes.get('line_code_'+str(idx),line.get('code')),price=str(price) if price is not None else None,subtotal=amount(q*price) if price is not None else None,price_basis='人工核对：'+note))
                p['lines']=lines;p['qty']=str(sum((dec(l['qty']) for l in lines),Decimal(0)))
                if lines and all(l['subtotal'] is not None for l in lines) and p['amount'] is not None and abs(sum((dec(l['subtotal']) for l in lines),Decimal(0))-dec(p['amount']))>Decimal('.02'):raise ValueError('商品明细小计与订单金额不一致，请核实数量、单价和订单金额')
            if r['kind']=='order':
                for k in ['customer_code','customer_phone']:
                    if k in changes:p[k]=str(changes[k]).strip() or None
                for field in ['code','name','keeper']:
                    if 'warehouse_'+field in changes:p.setdefault('warehouse',{})[field]=str(changes['warehouse_'+field]).strip()
                if 'tax_amount' in changes:
                    if changes['tax_amount'] and (dec(changes['tax_amount']) is None or dec(changes['tax_amount'])<0):raise ValueError('税额需为非负数字')
                    p.setdefault('tax',{})['amount']=amount(changes['tax_amount'])
                if 'invoice_issued' in changes:
                    if changes['invoice_issued'] not in ['','Yes','No']:raise ValueError('开票状态无效')
                    p.setdefault('tax',{})['invoice_issued']=changes['invoice_issued']
            active=[] if self.all_orders_paid() else [dict(a) for a in self.db.execute("SELECT * FROM allocations WHERE receipt_id=? AND state='confirmed'",(rid,))]
            if active and (cid!=r['customer_id'] or p['currency']!=r['currency'] or dec(p['amount'])<sum((dec(a['amount']) for a in active),Decimal(0))):raise ValueError('请先撤销已有收款分配，再修改客户、币种或调低收款金额')
            if r['kind']=='order' and (cid!=r['customer_id'] or p['currency']!=r['currency']):
                linked=self.db.execute('SELECT 1 FROM records WHERE order_id=? LIMIT 1',(rid,)).fetchone() if self.all_orders_paid() else self.db.execute("SELECT 1 FROM allocations WHERE order_id=? AND state!='revoked' UNION SELECT 1 FROM records WHERE order_id=? LIMIT 1",(rid,rid)).fetchone()
                if linked:raise ValueError('订单已有出库关联，请先核实关联记录后再修改客户或币种')
            if r['kind']=='shipment':
                if dec(p.get('qty')) is None or dec(p['qty'])<=0 or not p.get('model'):raise ValueError('出库需要有效型号和正数量')
                if p.get('price') not in [None,'']:
                    if dec(p['price']) is None or dec(p['price'])<0:raise ValueError('单价必须是非负数')
                    p['amount']=amount(dec(p['qty'])*dec(p['price']))
            orderid=changes.get('order_id',r['order_id']) or None
            if orderid:
                o=self.db.execute("SELECT * FROM records WHERE id=? AND kind='order'",(orderid,)).fetchone()
                if not o or o['customer_id']!=cid or o['currency']!=p['currency']:raise ValueError('订单必须属于同一客户且币种一致')
                p['order_ref']=jload(o['payload']).get('ref')
            state=changes.get('state',r['state'])
            if r['kind']=='receipt' and state!='excluded':state='confirmed';p['receipt_status']='received'
            if state not in ['confirmed','review','held','excluded']:raise ValueError('记录状态无效')
            self.db.execute('UPDATE records SET customer_id=?,order_id=?,date=?,currency=?,amount=?,qty=?,state=?,payload=? WHERE id=?',(cid,orderid,p['date'],p['currency'],p['amount'],p.get('qty'),state,jdump(p),rid))
            if state in ['confirmed','excluded']:
                for issue in self.db.execute("SELECT id,code FROM issues WHERE record_id=? AND status='pending'",(rid,)).fetchall():
                    code=issue['code'];fixed=state=='excluded'
                    if state=='confirmed':
                        if code in ['missing_price','unpriced_shipment','unpriced_after_review']:fixed=p['amount'] is not None
                        elif code=='unknown_order_customer':fixed='NEED TO ADD' not in norm(self.db.execute('SELECT name FROM customers WHERE id=?',(cid,)).fetchone()[0]) and norm(self.db.execute('SELECT name FROM customers WHERE id=?',(cid,)).fetchone()[0])!='待核客户'
                        elif code=='missing_order_rep':fixed=bool(p.get('rep'))
                        elif code=='order_amount_missing':fixed=p['amount'] is not None
                        elif code=='quantity_mismatch':fixed=any(k.startswith('line_qty_') for k in changes)
                        elif code in ['duplicate_so','possible_duplicate','unmatched_order','unmatched_allocation','allocation_cap']:fixed=False
                        elif code in ['order_identifier','missing_order_ref']:fixed=bool(re.fullmatch(r'SO\d{8}(?:-\d+)?',p.get('ref') or ''))
                        else:fixed=True
                    if fixed:self.db.execute("UPDATE issues SET status='resolved',note=? WHERE id=?",(note,issue['id']))
                if r['kind']=='shipment' and p['amount'] is None:self.issue('unpriced_after_review','出库数量已确认，货值仍待补',cid,rid)
            self.audit('edit_record',rid,before,dict(p,state=state,customer_id=cid),note);self.db.commit();self.invalidate()

    def resolve_issue(self,ident,action,note,target=None):
        if not str(note or '').strip():raise ValueError('请填写核对依据或处理说明')
        with self.lock:
            row=self.db.execute('SELECT * FROM issues WHERE id=?',(ident,)).fetchone()
            if not row:raise ValueError('核对项不存在')
            issue=dict(row);rid=issue['record_id']
            if action=='merge_customer':
                source=self.root_customer(issue['customer_id']);dest=self.root_customer(target)
                if not source or not dest or source==dest:raise ValueError('请选择另一位目标客户')
                a=self.db.execute('SELECT * FROM customers WHERE id=?',(source,)).fetchone();b=self.db.execute('SELECT * FROM customers WHERE id=?',(dest,)).fetchone()
                if not b:raise ValueError('目标客户不存在')
                if self.db.execute('SELECT 1 FROM openings a JOIN openings b ON a.currency=b.currency WHERE a.customer_id=? AND b.customer_id=?',(source,dest)).fetchone():raise ValueError('两位客户都有同币种期初，请先核对期初再合并')
                self.db.execute('UPDATE customers SET merged_into=? WHERE id=?',(dest,source));self.db.execute('UPDATE customers SET originals=? WHERE id=?',(jdump(jload(b['originals'])+jload(a['originals'])),dest))
                self.db.execute('UPDATE records SET customer_id=? WHERE customer_id=?',(dest,source));self.db.execute('UPDATE issues SET customer_id=? WHERE customer_id=?',(dest,source));self.db.execute('UPDATE chats SET customer_id=? WHERE customer_id=?',(dest,source))
                self.db.execute('UPDATE openings SET customer_id=? WHERE customer_id=?',(dest,source))
            elif action=='merge_record':
                a=self.db.execute('SELECT * FROM records WHERE id=?',(rid,)).fetchone();b=self.db.execute('SELECT * FROM records WHERE id=?',(target,)).fetchone()
                if not a or not b or a['id']==b['id'] or a['kind']!=b['kind'] or a['customer_id']!=b['customer_id'] or b['duplicate_of']:raise ValueError('合并目标必须为同一客户、同类且未合并的独立记录')
                if a['currency'] and b['currency'] and a['currency']!=b['currency']:raise ValueError('币种不同，不能合并')
                if self.db.execute("SELECT 1 FROM allocations WHERE receipt_id=? AND state!='revoked'",(rid,)).fetchone():raise ValueError('该记录已有收款分配，请先在记录详情中撤销分配，再合并重复')
                self.db.execute('UPDATE records SET duplicate_of=? WHERE id=?',(target,rid))
                self.db.execute('INSERT OR IGNORE INTO record_sources SELECT ?,sheet_id,row_no FROM record_sources WHERE record_id=?',(target,rid))
                self.db.execute("UPDATE issues SET status='resolved',note=? WHERE record_id=?",(note,rid))
            elif action=='exclude':
                if not rid:raise ValueError('该项没有可排除的业务记录')
                self.db.execute("UPDATE records SET state='excluded' WHERE id=?",(rid,));self.db.execute("UPDATE issues SET status='resolved',note=? WHERE record_id=?",(note,rid))
            elif action=='independent':
                if issue['code']!='possible_duplicate':raise ValueError('仅相似记录可直接确认为独立交易；字段问题请修改记录')
                other=self.db.execute("SELECT COUNT(*) FROM issues WHERE record_id=? AND status='pending' AND id<>? AND code NOT IN ('unpriced_shipment','unmatched_order','missing_formula','quantity_mismatch','duplicate_so','payment_type')",(rid,ident)).fetchone()[0]
                if not other:self.db.execute("UPDATE records SET state='confirmed' WHERE id=? AND state='review'",(rid,))
            elif action!='acknowledge':raise ValueError('处理方式无效')
            elif issue['code'] in ['incomplete_receipt','currency_mismatch','incomplete_ledger','missing_price','stock_status','incomplete_shipment','ledger_currency','two_amounts','possible_duplicate']:
                raise ValueError('请先修正记录、合并重复或排除，不能只关闭此项')
            self.db.execute("UPDATE issues SET status='resolved',note=? WHERE id=?",(note,ident));self.audit(action,ident,issue,{'target':target},note);self.db.commit();self.invalidate()

    def allocate(self,receipt,order,value,note):
        if self.all_orders_paid():raise ValueError('当前订单统一按已收齐处理，已移除收款分配操作')
        if not str(note or '').strip():raise ValueError('请填写收款分配依据')
        with self.lock:
            s=self.snapshot();r=s['records'].get(receipt);o=s['records'].get(order);v=dec(value)
            if not r or not o or r['kind']!='receipt' or o['kind']!='order':raise ValueError('请选择收款和订单')
            if r['state']!='confirmed' or r['duplicate_of']:raise ValueError('这笔收款需先完成核对')
            if o['state']=='excluded' or o['duplicate_of']:raise ValueError('订单已排除或合并')
            if r['customer_id']!=o['customer_id'] or r['currency']!=o['currency']:raise ValueError('只能分配给同客户、同币种订单')
            if v is None or v<=0 or dec(r['unallocated']) is None or v>dec(r['unallocated']):raise ValueError('分配金额必须大于零且不超过未分配金额')
            ident='a-'+uuid.uuid4().hex;self.db.execute('INSERT INTO allocations VALUES(?,?,?,?,?,?,?)',(ident,receipt,order,amount(v),r['currency'],'confirmed',jdump({'source':'人工核对','note':note})))
            self.audit('allocate',ident,{},dict(receipt=receipt,order=order,amount=amount(v)),note);self.db.commit();self.invalidate();return ident

    def remove_allocation(self,ident,note):
        if self.all_orders_paid():raise ValueError('当前订单统一按已收齐处理，已移除收款分配操作')
        if not note.strip():raise ValueError('请填写撤销原因')
        with self.lock:
            a=self.db.execute('SELECT * FROM allocations WHERE id=?',(ident,)).fetchone()
            if not a:raise ValueError('分配不存在')
            self.db.execute("UPDATE allocations SET state='revoked' WHERE id=?",(ident,))
            if not self.db.execute("SELECT 1 FROM allocations WHERE receipt_id=? AND state!='revoked'",(a['receipt_id'],)).fetchone():self.db.execute("UPDATE issues SET status='resolved',note=? WHERE record_id=? AND code='allocation_cap' AND status='pending'",(note,a['receipt_id']))
            self.audit('revoke_allocation',ident,dict(a),{},note);self.db.commit();self.invalidate()

    def save_chat(self,name,text,cid=None,order=None):
        if not text.strip():raise ValueError('聊天原文不能为空')
        cid=self.root_customer(cid)
        if cid and not self.db.execute('SELECT 1 FROM customers WHERE id=?',(cid,)).fetchone():raise ValueError('客户不存在')
        if order and not self.db.execute("SELECT 1 FROM records WHERE id=? AND customer_id=? AND kind='order'",(order,cid)).fetchone():raise ValueError('聊天关联订单需属于所选客户')
        ident='chat-'+uuid.uuid4().hex
        with self.lock:
            self.db.execute('INSERT INTO chats VALUES(?,?,?,?,?,?)',(ident,name or '聊天记录',text,self.root_customer(cid),order or None,NOW()))
            self.issue('chat_review','聊天记录已保存，请核对客户及单据归属',self.root_customer(cid),source={'chat_id':ident,'name':name or '聊天记录'})
            self.audit('save_chat',ident,{},dict(name=name or '聊天记录',customer_id=cid,order_id=order),'保存原文，待单据核对，未计入资金')
            self.db.commit();self.invalidate()
        return ident

    def set_opening(self,cid,currency,date,value,note):
        cid=self.root_customer(cid);currency=norm(currency);date=iso_date(date)
        if not cid or not self.db.execute('SELECT 1 FROM customers WHERE id=?',(cid,)).fetchone() or currency not in ['USD','UGX'] or not date or dec(value) is None or not note.strip():raise ValueError('期初需要客户、币种、有效日期、金额和依据')
        with self.lock:
            before=self.db.execute('SELECT * FROM openings WHERE customer_id=? AND currency=?',(cid,currency)).fetchone()
            self.db.execute('INSERT OR REPLACE INTO openings VALUES(?,?,?,?,?)',(cid,currency,date,amount(value),note));self.audit('opening',cid,dict(before) if before else {},{'currency':currency,'date':date,'amount':amount(value)},note);self.db.commit();self.invalidate()

    def link_chat(self,ident,cid=None,order=None):
        with self.lock:
            cid=self.root_customer(cid) or None;order=order or None
            before=self.db.execute('SELECT * FROM chats WHERE id=?',(ident,)).fetchone()
            if not before:raise ValueError('聊天不存在')
            if cid and not self.db.execute('SELECT 1 FROM customers WHERE id=?',(cid,)).fetchone():raise ValueError('客户不存在')
            if order and not self.db.execute("SELECT 1 FROM records WHERE id=? AND customer_id=? AND kind='order'",(order,cid)).fetchone():raise ValueError('订单需属于所选客户')
            self.db.execute('UPDATE chats SET customer_id=?,order_id=? WHERE id=?',(cid,order,ident))
            self.db.execute("UPDATE issues SET customer_id=? WHERE code='chat_review' AND json_extract(source,'$.chat_id')=?",(cid,ident))
            self.audit('link_chat',ident,{'customer_id':before['customer_id'],'order_id':before['order_id']},{'customer_id':cid,'order_id':order},'确认聊天资料归属，未计入资金');self.db.commit();self.invalidate()

    def sheet_view(self,ident,start=1,limit=40,search='',errors=False):
        with self.lock:
            row=self.db.execute('SELECT archive FROM sheets WHERE id=?',(ident,)).fetchone()
            if not row:raise ValueError('工作表不存在')
            s=unpacked(row[0]);rr=[]
            for rn,cols in s['rows'].items():
                if search and not any(norm(search) in norm(str(c.get('v') or '')+' '+c.get('f','')+' '+c.get('comment','')) for c in cols.values()):continue
                if errors and not any(c.get('t')=='e' or '#REF' in c.get('f','') for c in cols.values()):continue
                rr.append({'row':int(rn),'cells':cols})
            rr.sort(key=lambda r:r['row']);filtered=[r for r in rr if r['row']>=start]
            page=filtered[:min(limit,100)];return {'meta':s['meta'],'rows':page,'total_rows':len(rr),'next_row':filtered[len(page)]['row'] if len(filtered)>len(page) else None}
