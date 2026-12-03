"""Confirmed, reversible vocabulary; original messages and ledger rows stay intact."""
from __future__ import annotations
import hashlib,re,unicodedata,uuid
from domain import NOW,jdump,jload

KINDS={'customer':'客户别名','model':'商品写法','phrase':'业务用语'}
PHRASES={'actual':'Finished loading','addition':'We add','hold':'Load and hold','release':'Released','cumulative':'Total stock out'}
BUILTINS=[
 ('chargement terminé','Finished loading'),('chargement termine','Finished loading'),
 ('chargement effectué','Finished loading'),('sortie de stock','Stock out'),
 ('ne pas libérer','Load and hold'),('ne pas liberer','Load and hold'),('sans autorisation de sortie','Load and hold'),
 ('ajout supplémentaire','We add'),('ajout supplementaire','We add'),('on ajoute','We add'),
 ('total des sorties','Total stock out'),('cumul des sorties','Total stock out'),
 ('autorisé à sortir','Released'),('autorise a sortir','Released'),('plaque immatriculation','Truck'),('camion','Truck'),
 ('已装完','Finished loading'),('装车完成','Finished loading'),('暂不放行','Load and hold'),
 ('待放行','Load and hold'),('已放行','Released'),('追加装货','We add'),
 ('每日累计','Total stock out'),('今日累计','Total stock out')]

def compact(value):return ' '.join(unicodedata.normalize('NFKC',str(value or '')).casefold().split())

def init(s):
 s.db.executescript('''CREATE TABLE IF NOT EXISTS business_rules(id TEXT PRIMARY KEY,kind TEXT,alias TEXT,target TEXT,scope TEXT,note TEXT,status TEXT,created TEXT,updated TEXT);
 CREATE TABLE IF NOT EXISTS business_rule_history(id INTEGER PRIMARY KEY AUTOINCREMENT,rule_id TEXT,created TEXT,before_json TEXT,after_json TEXT);''');s.db.commit()

def rules(s,active=False):
 if not s.db.execute("SELECT 1 FROM sqlite_master WHERE name='business_rules'").fetchone():return []
 result=[]
 for row in s.db.execute('SELECT * FROM business_rules ORDER BY created,id'):
  r=dict(row)
  if active and r['status']!='active':continue
  if r['kind']=='customer':
   target=s.root_customer(r['target']);c=s.db.execute('SELECT name FROM customers WHERE id=?',(target,)).fetchone()
   if not c:
    if active:continue
    r.update(target_id=None,target_name='客户资料已移除')
   else:r.update(target_id=target,target_name=c[0])
  else:r['target_name']=PHRASES.get(r['target'],r['target']) if r['kind']=='phrase' else r['target']
  result.append(r)
 return result

def digest(s):
 entries=[{k:r.get(k) for k in ['id','kind','alias','target','scope','target_id']} for r in rules(s,True)]
 return hashlib.sha256(jdump(entries).encode()).hexdigest() if entries else ''

def save(s,data):
 with s.lock:
  init(s);ident=str(data.get('id') or 'rule-'+uuid.uuid4().hex)
  old=s.db.execute('SELECT * FROM business_rules WHERE id=?',(ident,)).fetchone();before=dict(old) if old else None
  if data.get('toggle') is not None:
   if not old:raise ValueError('业务规则不存在')
   row=dict(old);row.update(status='active' if data['toggle'] is True else 'paused',updated=NOW())
  else:
   kind=data.get('kind');alias=str(data.get('alias') or '').strip();target=str(data.get('target') or '').strip();note=str(data.get('note') or '').strip();scope=str(data.get('scope') or '').strip()
   if kind not in KINDS or not 2<=len(alias)<=100 or not target or not note:raise ValueError('请填写规则类型、原写法、对应含义及确认依据；原写法至少2个字。')
   if len(note)>1000 or len(scope)>100:raise ValueError('说明过长，请缩短后保存')
   if kind=='customer':
    target=s.root_customer(target)
    if not s.db.execute('SELECT 1 FROM customers WHERE id=?',(target,)).fetchone():raise ValueError('请选择已有客户，不能凭别名创建未知客户')
   elif kind=='model':
    target=re.sub(r'\s+','',target).upper()
    if not re.fullmatch(r'[A-Z]+\d+(?:\.\d+)?-[A-Z]',target):raise ValueError('请输入已有格式的型号，例如 M18-A 或 N3.5-A')
   elif target not in PHRASES:raise ValueError('请选择业务含义')
   for r in rules(s):
    if r['id']!=ident and r['kind']==kind and compact(r['alias'])==compact(alias) and compact(r['scope'])==compact(scope) and r['status']=='active':raise ValueError('这个写法已有启用规则，请先暂停旧规则或编辑原规则')
   row=dict(id=ident,kind=kind,alias=alias,target=target,scope=scope,note=note,status='active',created=before['created'] if before else NOW(),updated=NOW())
  try:
   s.db.execute('INSERT OR REPLACE INTO business_rules VALUES(?,?,?,?,?,?,?,?,?)',tuple(row[k] for k in ['id','kind','alias','target','scope','note','status','created','updated']))
   s.db.execute('INSERT INTO business_rule_history(rule_id,created,before_json,after_json) VALUES(?,?,?,?)',(ident,NOW(),jdump(before),jdump(row)))
   s.db.commit();s.invalidate()
  except Exception:s.db.rollback();raise
  return next(r for r in rules(s) if r['id']==ident)

def replace_term(text,alias,target):
 # Latin vocabulary uses word boundaries; Chinese phrases do not need spaces.
 edge=bool(re.fullmatch(r'[\w\s.\-/]+',alias,flags=re.ASCII));pattern=re.escape(unicodedata.normalize('NFKC',alias))
 if edge:pattern=r'(?<!\w)'+pattern+r'(?!\w)'
 return re.sub(pattern,lambda m:target,text,flags=re.I)

def normalize_text(text,entries=None,scope=''):
 raw=str(text or '');value=unicodedata.normalize('NFKC',raw);notes=[]
 # User-confirmed rules take precedence; pause restores the builtin interpretation.
 for r in sorted(entries or [],key=lambda x:-len(x['alias'])):
  if r.get('scope') and compact(r['scope']) not in compact(scope):continue
  target=r.get('target_name') or (PHRASES.get(r['target']) if r['kind']=='phrase' else r['target'])
  changed=replace_term(value,r['alias'],target)
  if changed!=value:notes.append({'rule_id':r['id'],'original':r['alias'],'meaning':target,'basis':r['note']});value=changed
 for alias,target in sorted(BUILTINS,key=lambda x:-len(x[0])):
  changed=replace_term(value,alias,target)
  if changed!=value:notes.append({'rule_id':'builtin','original':alias,'meaning':target,'basis':'内置中英法业务词典'});value=changed
 return value,notes

def customer_target(s,name,scope=''):
 found={r['target_id'] for r in rules(s,True) if r['kind']=='customer' and compact(r['alias'])==compact(name) and (not r['scope'] or compact(r['scope']) in compact(scope))}
 return next(iter(found)) if len(found)==1 else None

def project_customers(s,records,customers):
 if not any(r['kind']=='customer' for r in rules(s,True)):return
 for r in records.values():
  scope=' '.join(str(x.get('filename') or '') for x in r.get('sources',[]));target=customer_target(s,r.get('customer_name'),scope)
  if target and target!=r.get('customer_id'):
   r['rule_original_customer_id']=r['customer_id'];r['customer_id']=target;r['customer_name']=customers[target]['name']
 for cid,c in customers.items():
  moved=[r for r in records.values() if r.get('rule_original_customer_id')==cid]
  c['business_rule_hidden']=bool(moved and not any(r['customer_id']==cid for r in records.values()) and not s.db.execute('SELECT 1 FROM openings WHERE customer_id=?',(cid,)).fetchone())

def catalog(s):
 return {'rules':rules(s),'builtin_languages':['中文','English','Français'],'builtins':[{'alias':a,'meaning':t} for a,t in BUILTINS],
 'confirmed_aliases':[{'alias':r['name'],'target':s.db.execute('SELECT name FROM customers WHERE id=?',(s.root_customer(r['id']),)).fetchone()[0],'basis':'已确认的客户归并'} for r in s.db.execute('SELECT id,name FROM customers WHERE merged_into IS NOT NULL')],
 'kinds':KINDS,'phrase_targets':PHRASES}
