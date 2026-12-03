"""Searchable, source-linked facts and conservative shipment candidates."""
from __future__ import annotations
import collections,copy,datetime as dt,difflib,hashlib,re
from decimal import Decimal
from domain import jload,jdump,unpacked,dec,amount
from workspace_policy import order_key,business_key
from intake import expanded_rows,MODEL,TRUCK,REF,HEADER
Z=Decimal(0)
HOLD=re.compile(r'\bhold\b|\bd\s*hold\b|暂不放行|待放行|先装.*不.*放',re.I)
ACTUAL=re.compile(r'finished\s*loading|loading\s*(?:completed|finished)|stock\s*out|stockout|已装完|装车完成|已出库',re.I)
RELEASE=re.compile(r'\breleased?\b|\bgate\s*pass\b|\bdeparted\b|已放行|已出库',re.I)
SUMMARY=re.compile(r'total(?:ly)?\s*stock\s*out|totalstockout|累计|今日合计|每日合计|^stockout\s*:',re.I)
ADD=re.compile(r'\b(?:we\s+add|add(?:ed|itional)?|extra)\b|追加|再加|加装',re.I)
ACTION_LINE=re.compile(r'finished|loading|stock|truck|total|hold|^@|workers|^we\s+add|^add(?:itional)?\b|^extra\b|\bload\b|^good |^\d{1,2}[./-]\d{1,2}[./-]20\d{2}$',re.I)

def key(s):return business_key(s).replace(' ','')
def plate(s):return re.sub(r'[^A-Z0-9]','',str(s).upper())
def plate_transposed(a,b):
 a=plate(a);b=plate(b)
 if len(a)!=len(b):return False
 changed=[i for i,(x,y) in enumerate(zip(a,b)) if x!=y]
 return len(changed)==2 and changed[1]==changed[0]+1 and a[changed[0]]==b[changed[1]] and a[changed[1]]==b[changed[0]]
def compatible(a,b):
 a=key(a);b=key(b)
 return bool(a and b) and (a==b or (min(len(a),len(b))>=5 and difflib.SequenceMatcher(None,a,b).ratio()>=.88))
def model_for(o,m):
 matches=[x['model'] for x in o['lines'] if x['model']==m or ('-' not in m and x['model'].startswith(m+'-'))]
 return matches[0] if len(matches)==1 else None

def parse_event(m,entries=None,scope=''):
 from business_memory import normalize_text
 text,normalizations=normalize_text(m['text'],entries,scope);items=[];names=[];refs=[];trucks=[];in_total=False;body=[];current_refs=[]
 for i,line in enumerate(text.splitlines()):
  line=line.strip()
  if not line:continue
  found=REF.findall(line);refs.extend(order_key(x) for x in found)
  if found:current_refs=[order_key(x) for x in found]
  tr=TRUCK.search(line)
  if tr:trucks.append((i,plate(tr[0])))
  if SUMMARY.search(line):in_total=True
  if not in_total:
   body.append(line)
   pairs=list(MODEL.finditer(line))
   for x in pairs:
    model=re.sub(r'\s','',x[1]).upper()+('-'+x[2].upper() if x[2] else '')
    q=dec(x[3].replace(',',''))
    if q is not None:items.append({'model':model,'qty':str(q),'line':i,'refs':list(current_refs)})
   if not pairs and not tr and not found and not ACTION_LINE.search(line):names.append(line)
 action='\n'.join(body);cargo_first=bool(items and trucks and items[0]['line']<trucks[0][0])
 for item in items:
  candidates=[p for i,p in trucks if i>=item['line']] if cargo_first else [p for i,p in trucks if i<=item['line']]
  item['truck']=(candidates[0] if cargo_first else candidates[-1]) if candidates else (trucks[0][1] if len(trucks)==1 else None)
 return dict(m,normalization_notes=normalizations,refs=list(dict.fromkeys(refs)),items=items,customer=' '.join(names),trucks=list(dict.fromkeys(t for _,t in trucks)),hold=bool(HOLD.search(action)),actual=bool(ACTUAL.search(action)) or bool(in_total and re.search(r'Truck\s*(?:no\.?\s*)?\d+',action,re.I)),released=bool(RELEASE.search(action)) and not bool(HOLD.search(action)),addition=bool(ADD.search(action)))

class EvidenceIndex:
 def __init__(self,store):
  self.s=store;self.orders={};self.events=[];self.facts={};self.scopes=[]
  self.sources=collections.defaultdict(list)
  for r in store.db.execute('SELECT rs.record_id,rs.row_no,s.id sheet_id,s.name sheet,d.id document_id,d.name filename FROM record_sources rs JOIN sheets s ON s.id=rs.sheet_id JOIN documents d ON d.id=s.document_id'):
   self.sources[r['record_id']].append({k:r[k] for k in ['sheet_id','sheet','document_id','filename']}|{'row':r['row_no']})
  self.archives={};self.archive_rows={};self._event_cache={}
  from business_memory import rules,customer_target
  vocabulary=rules(store,True)
  for r in store.db.execute("SELECT id,archive FROM sheets WHERE document_id IN (SELECT id FROM documents WHERE kind='erp')"):
   self.archives[r['id']]=unpacked(r['archive'])
   self.archive_rows[r['id']]=expanded_rows(self.archives[r['id']])
  names={r['id']:r['name'] for r in store.db.execute('SELECT id,name FROM customers')}
  for row in store.db.execute("SELECT * FROM records WHERE kind='order' AND duplicate_of IS NULL AND state!='excluded'"):
   o=dict(row);o.update(jload(o.pop('payload')));o['customer_name']=names.get(o['customer_id'],o.get('customer_name',''));o['sources']=self.sources[o['id']]
   target=customer_target(store,o['customer_name'],' '.join(x['filename'] for x in o['sources']))
   if target:o.update(customer_id=target,customer_name=names[target])
   self.orders[o['id']]=o
   self.add_erp(o)
  if store.db.execute("SELECT 1 FROM sqlite_master WHERE name='warehouse_messages'").fetchone():
   msrc=collections.defaultdict(list)
   for r in store.db.execute('SELECT w.message_id,w.row_no,s.id sheet_id,s.name sheet,d.id document_id,d.name filename FROM warehouse_message_sources w JOIN sheets s ON s.id=w.sheet_id JOIN documents d ON d.id=s.document_id'):
    msrc[r['message_id']].append({k:r[k] for k in ['sheet_id','sheet','document_id','filename']}|{'row':r['row_no']})
   for row in store.db.execute('SELECT * FROM warehouse_messages'):
    m=jload(row['payload']);m.update(id=row['id'],sources=msrc[row['id']]);event=parse_event(m,vocabulary,' '.join(x['filename'] for x in m['sources']));self.events.append(event);self.facts[m['id']]=event
  self.events.sort(key=lambda m:(m.get('timestamp') or '',m.get('sequence',0),m['id']))
  self.byref={order_key(o['ref']):o for o in self.orders.values()};self.link_notes={};self.group_targets={}
  def canonical_ref(ref):
   ref=order_key(ref);base=re.sub(r'-\d+$','',ref)
   return ref if ref in self.byref else base if base in self.byref else ref
  self.canonical_ref=canonical_ref
  self.owners=collections.defaultdict(set)
  for e in self.events:
   if e['items'] and e['refs']:self.owners[e['id']].update(canonical_ref(r) for r in e['refs'])
   if e['refs'] and not e['items'] and e.get('timestamp'):
    targets=[o for o in self.orders.values() if any(r==order_key(o['ref']) or re.sub(r'-\d+$','',r)==order_key(o['ref']) for r in e['refs'])]
    prev=[x for x in self.events if x['items'] and not x['refs'] and x.get('timestamp') and 0<=(dt.datetime.fromisoformat(e['timestamp'])-dt.datetime.fromisoformat(x['timestamp'])).total_seconds()<=7200 and any(all(model_for(o,i['model']) for i in x['items']) for o in targets)]
    strong=[x for x in prev if any(compatible(x['customer'],o['customer_name']) for o in targets)]
    chosen=strong[-1] if strong else prev[-1] if prev and not prev[-1]['customer'] else None
    if chosen:self.owners[chosen['id']].update(order_key(o['ref']) for o in targets)
  def signature(e):
   quantities=collections.defaultdict(lambda:Z)
   for i in e['items']:quantities[(i['truck'],i['model'])]+=dec(i['qty'])
   return tuple(sorted((str(p),m,str(q)) for (p,m),q in quantities.items())),e['addition']
  owned=[e for e in self.events if self.owners[e['id']] and e['items']]
  for e in self.events:
   if e['refs'] or not e['items'] or not e.get('timestamp'):continue
   for x in owned:
    if x.get('timestamp') and signature(x)==signature(e) and abs((dt.datetime.fromisoformat(x['timestamp'])-dt.datetime.fromisoformat(e['timestamp'])).total_seconds())<=36*3600:self.owners[e['id']].update(self.owners[x['id']])
  # A second reporter can confirm the same SO and cargo without repeating its
  # plate. A unique nearby plated confirmation supplies batch identity only.
  for e in self.events:
   if e['trucks'] or not e['items'] or not e.get('timestamp'):continue
   for item in e['items']:
    refs={canonical_ref(r) for r in item.get('refs',[]) or e['refs']};matches=[]
    if not refs:continue
    for x in self.events:
     if not x['actual'] or not x.get('timestamp') or x['timestamp'][:10]!=e['timestamp'][:10] or abs((dt.datetime.fromisoformat(x['timestamp'])-dt.datetime.fromisoformat(e['timestamp'])).total_seconds())>7200:continue
     for other in x['items']:
      otherrefs={canonical_ref(r) for r in other.get('refs',[]) or x['refs']}
      if other.get('truck') and refs&otherrefs and other['model']==item['model'] and dec(other['qty'])==dec(item['qty']):matches.append((x,other['truck']))
    plates={p for x,p in matches}
    if len(plates)==1:
     item['truck']=next(iter(plates));self.link_notes[e['id']]={'anchors':list(dict.fromkeys(x['id'] for x,p in matches)),'reason':'确认消息未重复车牌，通过同单、同货物及临近时间归入唯一已有车辆，不新增出库。'}
  # Recover unnamed per-truck summaries from a unique same-day actual cargo
  # vector, preserving a conflicting plate as a source typo instead of a client.
  def cargo(e):
   q=collections.defaultdict(lambda:Z)
   for i in e['items']:q[i['model']]+=dec(i['qty'])
   return dict(q)
  anchors=[x for x in self.events if x['items'] and x['actual'] and len(self.owners[x['id']])==1]
  for e in self.events:
   if e['refs'] or not e['items'] or self.owners[e['id']] or not e.get('timestamp'):continue
   choices=[]
   for x in anchors:
    if x['id']==e['id'] or not x.get('timestamp') or x['timestamp'][:10]!=e['timestamp'][:10]:continue
    if cargo(x)!=cargo(e) or abs((dt.datetime.fromisoformat(x['timestamp'])-dt.datetime.fromisoformat(e['timestamp'])).total_seconds())>7200:continue
    if e['customer'] and not compatible(e['customer'],x['customer']):continue
    same_plate=bool(set(x['trucks'])&set(e['trucks']))
    nearby_typo=any(plate_transposed(a,b) for a in e['trucks'] for b in x['trucks'])
    if same_plate or (nearby_typo and not e['customer'] and e['actual'] and re.search(r'Truck\s*(?:no\.?\s*)?\d+',e['text'],re.I)):choices.append((x,same_plate))
   owners=set().union(*(self.owners[x['id']] for x,same in choices)) if choices else set()
   if len(owners)==1:
    self.owners[e['id']].update(owners)
    self.link_notes[e['id']]={'anchors':[x['id'] for x,same in choices],'reason':'同日、同型号和数量与装完确认唯一对应；汇总车牌存在笔误，保留两处原文。' if not any(same for x,same in choices) else '同车、同日、同货物的逐车汇总与装完确认相互印证。'}
    if not any(same for x,same in choices):
     anchor_plates={p for x,same in choices for p in x['trucks']}
     if len(anchor_plates)==1:
      e['inferred_plate']=next(iter(anchor_plates))
      for item in e['items']:item['truck']=e['inferred_plate']
  for row in store.db.execute("SELECT id,name FROM documents WHERE kind='warehouse'"):
   times=[e['timestamp'] for e in self.events if e.get('timestamp') and any(s['document_id']==row['id'] for s in e['sources'])]
   self.scopes.append({'document_id':row['id'],'name':row['name'],'start':min(times) if times else None,'end':max(times) if times else None,'coverage':'部分群记录；文件名日期不代表消息覆盖期间'})
  from workspace_engine import workspace
  w=workspace(store)
  self.facts['workspace:overview']={'id':'workspace:overview','kind':'overview','counts':w['counts'],'summary':w['summary'],'orders':[{'id':o['id'],'ref':o['ref'],'customer':o['customer_name'],'rep':o['rep'],'qty':o['qty'],'shipped':o['shipped'],'state':o['ship_state'],'basis':o.get('evidence_label')} for o in w['orders']],'sources':[]}
  self._build_groups()
  self.facts['workspace:overview']['tasks']=[{'ref':t.get('ref'),'customer':t.get('customer_name'),'problems':t['problems']} for t in w['todos']]
  self.facts['workspace:overview']['warehouse_groups']=[{'id':g['id'],'ref':g['ref'],'label':g['display_ref'],'customer':g['customer_name'],'erp_order_present':False} for g in self.group_targets.values()]
  from business_insights import analyze,followups
  activity=analyze(w,contacts=followups(store));self.customer_activity=activity
  self.facts['workspace:overview']['customer_activity']=[{'id':'customer:'+c['id'],'customer':c['name'],'orders':c['order_count'],'last_order':c['last_order'],'status':c['label'],'reasons':c['reasons']} for c in activity['customers']]
  cov=activity['coverage']
  self.facts['workspace:overview']['history_coverage']={'start':cov['start'],'end':cov['end'],'days':cov['days'],'as_of':activity['as_of'],'unimported_days_after_end':cov['gap_days'],'note':'距截止日的天数，不表示历史区间内部缺失；缺某张ERP单也不等于客户完全没有订单。'}
  for c in activity['customers']:
   own=[o for o in w['orders'] if o['customer_id']==c['id']]
   text=f"客户：{c['name']}。已导入 {c['order_count']} 笔订单，{c['dated_orders']} 个下单日；末次下单 {c['last_order'] or '无记录'}。判断：{c['label']}。"+' '.join(c['reasons'])+' 建议：'+c['action']+f" 订单资料覆盖：{activity['coverage']['start']} 至 {activity['coverage']['end']}。"
   if c['comparison']:text+=' 两个28天窗口：'+jdump(c['comparison'])
   if c['last_contact']:text+=' 上次联系记录：'+jdump(c['last_contact'])
   text+=f" 评估日 {activity['as_of']}；资料截止日之后 {cov['gap_days'] or 0} 天尚无本次导入资料，这不是历史区间中间的缺口。客户已导入订单数以本条 {c['order_count']} 笔为准，缺某张单据不代表全部缺失。"
   transactions=[r for r in w['transactions'] if r['customer_id']==c['id']]
   self.facts['customer:'+c['id']]={'id':'customer:'+c['id'],'kind':'customer_activity','text':text,'sources':[source for o in own+transactions for source in o['sources']]}

 def _build_groups(self):
  grouped=collections.defaultdict(list)
  covered=set()
  for oid,o in self.orders.items():
   for e in self.candidate_events(o):
    for i in e['items']:
     if model_for(o,i['model']):covered.add((e['id'],i['model']))
  for e in self.events:
   if not e['items']:continue
   owners=self.owners[e['id']]
   if owners:
    for ref in owners:
     if ref not in self.byref:grouped[ref].append(e)
   elif not e['refs']:
    remaining=[i for i in e['items'] if (e['id'],i['model']) not in covered]
    if remaining:
     tag='未注明单号 / '+(' / '.join(e['trucks']) or e['id'])+' / '+(e.get('timestamp') or '')[:10];grouped[tag].append(dict(e,items=remaining))
  raw=[]
  for r in self.s.db.execute("SELECT * FROM records WHERE kind='shipment' AND duplicate_of IS NULL AND state!='excluded'"):raw.append((dict(r),jload(r['payload'])))
  for ref,events in grouped.items():
   ident='whgroup-'+hashlib.sha256(ref.encode()).hexdigest()[:20];numbered=not ref.startswith('未注明单号');name=next((e['customer'] for e in events if e['customer']),None)
   mids={e['id'] for e in events};related=[(r,p) for r,p in raw if set(p.get('message_ids',[]))&mids]
   named=[(r,p) for r,p in related if p.get('customer_name') and (not name or compatible(p['customer_name'],name))]
   cid=named[0][0]['customer_id'] if named else None
   if cid:
    row=self.s.db.execute('SELECT name FROM customers WHERE id=?',(cid,)).fetchone();name=row[0] if row else name
   self.group_targets[ident]={'id':ident,'ref':ref if numbered else '', 'display_ref':ref,'customer_name':name or '未归属客户','customer_id':cid,'qty':None,'kind':'warehouse_group','events':events,'protected':any(p.get('warehouse_manual_override') for r,p in related)}

 @property
 def targets(self):return dict(self.orders,**self.group_targets)

 def fork(self):
  """Share read-only facts; isolate each order's proposed links and caches."""
  other=copy.copy(self)
  other.owners=collections.defaultdict(set,{k:set(v) for k,v in self.owners.items()})
  other.link_notes=copy.deepcopy(self.link_notes);other._event_cache=dict(self._event_cache)
  return other

 def group_assessment(self,ident):
  g=self.group_targets[ident];ref=g['ref'];by=collections.defaultdict(list)
  for e in g['events']:
   q=collections.defaultdict(lambda:Z)
   for i in e['items']:
    if ref and i.get('refs') and ref not in [self.canonical_ref(x) for x in i['refs']]:continue
    q[(i.get('truck') or '未填车牌',i['model'])]+=dec(i['qty'])
   for k,v in q.items():by[k].append((e,v))
  batches=[]
  for (tr,m),rows in by.items():
   actual=[x for x in rows if x[0]['actual']];e,q=(actual or rows)[-1];held=any(x['hold'] for x,v in rows);state='held' if held else 'confirmed' if actual and g['customer_id'] else 'review'
   batches.append({'model':m,'qty':str(q),'truck':None if tr=='未填车牌' else tr,'date':(e.get('timestamp') or '')[:10] or None,'state':state,'basis':'warehouse','evidence_ids':list(dict.fromkeys(x['id'] for x,v in rows))})
  problem=f'仓库已记录 {ref}（{g["customer_name"]}），但本次 ERP 导出中没有这个单号；已保留实际出库，不编造订单金额或订购数量。' if ref else '仓库文字已确认装货，但未注明客户和单号，ERP 中没有唯一对应订单；需补充客户或单号。'
  return {'order_id':ident,'target_kind':'warehouse_group','ref':ref,'display_ref':g['display_ref'],'customer_id':g['customer_id'],'customer_name':g['customer_name'],'status':'recorded' if ref else 'unassigned','basis':'warehouse','batches':batches,'problems':[problem],'summary':problem,'evidence_ids':list(dict.fromkeys(e['id'] for e in g['events']))}

 def pending_targets(self,workbench):
  targets={o['id'] for o in workbench['orders'] if o.get('import_profile')=='erp_selected' and o['ship_state']!='已出齐'}
  transactions={t['id']:t for t in workbench['transactions']}
  for task in workbench['todos']:
   for rid in [task.get('record_id'),*task.get('record_ids',[])]:
    if rid in self.orders:targets.add(rid)
    related=transactions.get(rid,{}).get('order_id')
    if related in self.orders:targets.add(related)
  active={t['id'] for t in workbench['transactions']};raw=[(dict(r),jload(r['payload'])) for r in self.s.db.execute("SELECT * FROM records WHERE kind='shipment' AND order_id IS NULL AND duplicate_of IS NULL AND state!='excluded'") if r['id'] in active]
  for oid,o in self.orders.items():
   mids={e['id'] for e in self.candidate_events(o)}
   if any(mids&set(p.get('message_ids',[])) and model_for(o,p.get('model','')) for r,p in raw):targets.add(oid)
  from agent_history import fingerprint
  f=fingerprint(self.s);done={r['order_id'] for r in self.s.db.execute('SELECT order_id FROM agent_decisions WHERE fingerprint=?',(f,))}
  targets.update(i for i,g in self.group_targets.items() if not g['protected'] and i not in done)
  # Rechecking unchanged unresolved evidence cannot manufacture missing facts.
  # Explicit order selections can still request a fresh review.
  return sorted(targets-done)

 def link(self,order_id,message_id):
  if order_id not in self.orders or message_id not in self.facts:raise ValueError('需要真实存在的订单和仓库消息。')
  o=self.orders[order_id];e=self.facts[message_id]
  if not e.get('items') or not all(model_for(o,i['model']) for i in e['items']):raise ValueError('此消息的货物不能完整对应目标订单。')
  owners=self.owners[message_id];ref=order_key(o['ref'])
  if owners and ref not in owners:raise ValueError('此消息已有其他明确单号，不能改配到本单。')
  if not owners and not (compatible(e['customer'],o['customer_name']) and sum(compatible(e['customer'],x['customer_name']) and all(model_for(x,i['model']) for i in e['items']) for x in self.orders.values())==1):raise ValueError('缺少唯一的单号、客户或批次依据，不能只凭相近数量强行关联。')
  self.owners[message_id]={ref};self._event_cache.clear();return self.bundle(order_id)

 def add_erp(self,o):
  loaded={};comments=[];delivery=None;warehouses=[];plates=[];cells=[];extra=[]
  for src in o['sources']:
   archive=self.archives.get(src['sheet_id'])
   if not archive:continue
   rr=self.archive_rows[src['sheet_id']].get(src['row'],{});v=lambda c:str(rr.get(c,{}).get('v') or '').strip()
   if v('C')!=o.get('oa'):continue
   delivery=v('AJ') or delivery
   if v('AK'):warehouses.append(v('AK'))
   if v('AN'):plates.append(v('AN'))
   q=dec(rr.get('AT',{}).get('v'));cargo=re.search(r'([NM]\d+(?:\.\d+)?-[ABC])\s*$',v('AP'),re.I)
   model=cargo[1].upper() if cargo else v('AQ')
   if q is not None and q>=0 and model:
    # ERP is a cumulative snapshot. Repeated price rows are not separate trips.
    loaded[model]=max(loaded.get(model,Z),q)
    cells.append({'sheet_id':src['sheet_id'],'range':f'AJ{src["row"]}:AU{src["row"]}','model':model,'loaded':str(q)})
  for line in (o.get('approval') or {}).get('history','').splitlines():
   parts=line.split('|')
   if len(parts)>=5 and parts[1]=='comments':comments.append({'timestamp':parts[2].replace(' ','T'),'text':re.sub(r'\[[^]]*\]\([^)]*\)','',parts[4]).strip()})
  fact={'id':'erp:'+o['id'],'kind':'erp','order_id':o['id'],'ref':o['ref'],'delivery':delivery,'warehouse':sorted(set(warehouses)),'plates':sorted(set(plates)),'loaded':{m:str(q) for m,q in loaded.items()},'comments':comments,'sources':o['sources'],'cells':cells}
  self.facts[fact['id']]=fact;o['_erp']=fact

 def candidate_events(self,o):
  cache=getattr(self,'_event_cache',None)
  if cache is not None and o['id'] in cache:return cache[o['id']]
  ref=order_key(o['ref']);direct=[]
  def refmatch(e):return any(re.sub(r'-\d+$','',r)==ref or r==ref for r in e['refs'])
  direct=[e for e in self.events if refmatch(e)]
  knownplates={p for e in direct for p in e['trucks']}
  selected={e['id']:e for e in direct}
  # Follow a later SO-only reply back to its preceding cargo, allowing a name or an immediate reply.
  for e in direct:
   if e['items'] or not e.get('timestamp'):continue
   prev=[x for x in self.events if x['items'] and not x['refs'] and x.get('timestamp') and 0<=(dt.datetime.fromisoformat(e['timestamp'])-dt.datetime.fromisoformat(x['timestamp'])).total_seconds()<=7200 and all(model_for(o,i['model']) for i in x['items'])]
   strong=[x for x in prev if compatible(x['customer'],o['customer_name'])]
   chosen=strong[-1] if strong else prev[-1] if prev and not prev[-1]['customer'] else None
   if chosen:selected[chosen['id']]=chosen;knownplates.update(chosen['trucks'])
  for e in self.events:
   if e['refs'] or not e['items']:continue
   if self.owners[e['id']] and ref not in self.owners[e['id']]:continue
   if ref in self.owners[e['id']]:selected[e['id']]=e;knownplates.update(e['trucks'])
   if compatible(e['customer'],o['customer_name']):
    peers=[x for x in self.orders.values() if compatible(e['customer'],x['customer_name']) and all(model_for(x,i['model']) for i in e['items'])]
    if len(peers)==1 and peers[0]['id']==o['id']:selected[e['id']]=e;knownplates.update(e['trucks'])
   if set(e['trucks'])&knownplates and (not e['customer'] or compatible(e['customer'],o['customer_name'])):
    if any(x.get('timestamp') and e.get('timestamp') and abs((dt.datetime.fromisoformat(x['timestamp'])-dt.datetime.fromisoformat(e['timestamp'])).total_seconds())<=36*3600 for x in direct):selected[e['id']]=e
  result=sorted(selected.values(),key=lambda e:(e.get('timestamp') or '',e['id']))
  if cache is not None:cache[o['id']]=result
  return result

 def assessment(self,order_id):
  o=self.orders[order_id];erp=o['_erp'];events=self.candidate_events(o);batches=[];problems=[];notes=[];expected={x['model']:dec(x['qty']) for x in o['lines']};erpq={m:dec(q) for m,q in erp['loaded'].items() if m in expected}
  allout=[c for c in erp['comments'] if re.search(r'stock\s*out\s+(?:all|all the balance)',c['text'],re.I)]
  release_time=max((c['timestamp'] for c in allout),default='')
  # Group each truck separately; per-truck totals corroborate item sums, never add daily cumulative quantities.
  bytruck=collections.defaultdict(list);trips={}
  for e in events:
   quantities=collections.defaultdict(lambda:Z)
   for item in e['items']:
    model=model_for(o,item['model'])
    if model:quantities[(item.get('truck') or '未填车牌',model)]+=dec(item['qty'])
   for (tr,model),q in quantities.items():
    identity=(tr,model);trip,start=trips.get(identity,(0,None))
    if start and e['actual'] and e.get('timestamp') and (dt.datetime.fromisoformat(e['timestamp'])-dt.datetime.fromisoformat(start)).total_seconds()>30*3600:trip+=1;start=None
    if not start and e['actual']:start=e.get('timestamp')
    trips[identity]=(trip,start);bytruck[(tr,model,trip)].append((e,q))
  for (tr,model,trip),rows in bytruck.items():
   actual=[(e,q) for e,q in rows if e['actual']]
   chosen=(actual or rows)[-1];e,q=chosen
   additions=[(x,v) for x,v in rows if x['addition']];combined_evidence=None
   if additions:
    first=additions[0][0].get('timestamp') or ''
    base=[(x,v) for x,v in rows if not x['addition'] and (x.get('timestamp') or '')<first]
    if base:
     groups=[]
     for x,v in additions:
      same=next((g for g in reversed(groups) if g['qty']==v and (g['date']==(x.get('timestamp') or '')[:10] or (x['actual'] and not any(p['sender']==x['sender'] for p in g['events'])))),None)
      if same and not (not x['actual'] and any(p['actual'] for p in same['events'])):same['events'].append(x)
      else:groups.append({'qty':v,'date':(x.get('timestamp') or '')[:10],'events':[x]})
     origin=([p for p in base if p[0]['actual']] or base)[-1];combined=origin[1]+sum((g['qty'] for g in groups),Z)
     later=[(x,v) for x,v in rows if not x['addition'] and x['actual'] and (x.get('timestamp') or '')>(additions[-1][0].get('timestamp') or '')]
     if not later or later[-1][1]==combined:
      q=combined;e=(later or additions)[-1][0]
      actual=actual if origin[0]['actual'] and all(any(x['actual'] for x in g['events']) for g in groups) else []
      combined_evidence=[origin[0]['id']]+[x['id'] for x,v in additions]+[x['id'] for x,v in later]
      notes.append('同车明确追加按新增数量计入；后续逐车合计只用于印证，不再次相加。')
   held_rows=[x for x,v in rows if x['hold']]
   # An addition to a held vehicle remains held until a later, order-specific release.
   if e['addition'] and tr!='未填车牌':
    addition_time=min((x.get('timestamp') or '' for x,v in rows if x['addition']),default=e.get('timestamp') or '')
    held_rows += [x for x in self.events if tr in x['trucks'] and x['hold'] and x.get('timestamp','')<=addition_time and addition_time[:10]==x.get('timestamp','')[:10]]
   hold_time=max((x.get('timestamp') or '' for x in held_rows),default='')
   explicit=max((x.get('timestamp') or '' for x,v in rows if x['released']),default='')
   held=bool(hold_time and max(release_time,explicit)<=hold_time)
   evidence=list(dict.fromkeys((combined_evidence or [x['id'] for x,v in rows if v==q or x['id']==e['id']])+[x['id'] for x in held_rows]))
   if hold_time and release_time>hold_time:evidence.append(erp['id']);notes.append('原有暂不放行之后，ERP 对本单明确登记全部出库，按后续依据更新。')
   state='held' if held else 'confirmed' if actual or (release_time and release_time>hold_time) else 'review'
   batches.append({'model':model,'qty':str(q),'truck':None if tr=='未填车牌' else tr,'date':(e.get('timestamp') or '')[:10] or o.get('date'),'state':state,'basis':'mixed' if erp['id'] in evidence else 'warehouse','evidence_ids':list(dict.fromkeys(evidence))})
  if not batches:
   if erpq or allout:
    for model,oq in expected.items():
     q=erpq.get(model,oq if allout else None)
     if q is None:problems.append(f'{model} 订购 {oq} 件，ERP 未给出可验证的该型号出库数量。');continue
     batches.append({'model':model,'qty':str(q),'truck':' / '.join(erp['plates']) or None,'date':release_time[:10] or o.get('date'),'state':'confirmed','basis':'erp','evidence_ids':[erp['id']]})
     if allout and q!=oq:problems.append(f'{model} 订购 {oq} 件，ERP Loaded Qty 为 {q} 件，但审批备注写全部出库，差额 {oq-q} 件。')
    notes.append('仓库文字未找到本单；采用 ERP 已有出库登记。'+('本单属于 KPK 仓，所提供文档为首都装车群。' if 'KPK06' in erp['warehouse'] else '群记录片段不能代表完整出库台账。'))
   else:notes.append('仓库未找到对应记录，ERP 也没有明确出库数量；实际出库情况未知。')
  known=collections.defaultdict(lambda:Z);loaded=collections.defaultdict(lambda:Z)
  for b in batches:
   loaded[b['model']]+=dec(b['qty'])
   if b['state']=='confirmed':known[b['model']]+=dec(b['qty'])
  if any(b['state']=='held' for b in batches):
   for m,oq in expected.items():
    if loaded[m]<oq:problems.append(f'{m} 订单 {oq} 件，仓库文字明确装车 {loaded[m]} 件，尚差 {oq-loaded[m]} 件装货依据；另有暂不放行记录。')
  for m,q in known.items():
   if q>expected[m]:problems.append(f'{m} 确认批次合计 {q} 件，超过订单 {expected[m]} 件；不能直接作为出齐。')
  state='review' if problems else 'held' if any(b['state']=='held' for b in batches) else 'review' if any(b['state']=='review' for b in batches) else 'unknown' if not batches else 'complete' if all(known[m]==q for m,q in expected.items()) else 'partial'
  basis='mixed' if len({b['basis'] for b in batches})>1 or any(b['basis']=='mixed' for b in batches) else batches[0]['basis'] if batches else 'unknown'
  evidence=list(dict.fromkeys([erp['id']]+[e['id'] for e in events]+[x for b in batches for x in b['evidence_ids']]))
  summary={'complete':'已确认出齐','partial':'已确认部分出库','held':'已装车，待放行','review':'存在具体差异，保留待核对','unknown':'未找到明确出库依据'}[state]
  return {'order_id':o['id'],'ref':o['ref'],'status':state,'basis':basis,'batches':batches,'problems':list(dict.fromkeys(problems)),'summary':summary+'；'+('；'.join(list(dict.fromkeys(notes))) if notes else '按逐车确认明细去重并汇总，不把每日累计数另计。'),'evidence_ids':evidence}

 def bundle(self,order_id):
  if order_id in self.group_targets:
   g=self.group_targets[order_id];return {'target_kind':'warehouse_group','order':{k:g.get(k) for k in ['id','ref','display_ref','customer_name','qty']},'warehouse_events':[self.public(e) for e in g['events']],'coverage':self.scopes,'candidate':self.group_assessment(order_id),'erp_order_present':False}
  o=self.orders[order_id];a=self.assessment(order_id)
  return {'order':{k:o.get(k) for k in ['id','ref','oa','customer_name','date','qty','currency','amount','rep','lines','warehouse']},'erp':o['_erp'],'warehouse_events':[self.public(e) for e in self.candidate_events(o)],'link_inferences':[dict(id=e['id'],**self.link_notes[e['id']]) for e in self.candidate_events(o) if e['id'] in self.link_notes],'coverage':self.scopes,'candidate':a}

 def public(self,e):return {k:e.get(k) for k in ['id','kind','timestamp','sender','text','refs','items','customer','trucks','hold','actual','released','addition','sources','delivery','loaded','comments','cells','warehouse','ref','counts','summary','orders','tasks','warehouse_groups','inferred_plate','normalization_notes','customer_activity','history_coverage'] if k in e}

 def search(self,query,limit=12):
  q=str(query or '').strip();tokens=re.findall(r'[A-Za-z0-9.\-]+|[\u4e00-\u9fff]+',q.upper());tokens=[t for t in tokens if t not in ['SO','LTD','HARDWARE','LIMITED']]
  def score(text):
   text=str(text).upper();compact=plate(text);return sum(3 if t in text else 2 if plate(t) in compact else 0 for t in tokens if t)
  found=[]
  for o in self.orders.values():
   n=score(' '.join(str(o.get(k) or '') for k in ['ref','oa','customer_name','rep','warehouse']))
   if n:found.append((n,{'kind':'order','id':o['id'],'ref':o['ref'],'customer':o['customer_name'],'qty':o['qty'],'status':self.assessment(o['id'])['status']}))
  for e in self.events:
   n=score(e['text'])
   if n:found.append((n,self.public(e)))
  for c in self.customer_activity['customers']:
   n=score(' '.join([c['name'],*c['aliases'],*c['reps']]))
   if n:found.append((n,self.public(self.facts['customer:'+c['id']])))
  return [x for n,x in sorted(found,key=lambda t:t[0],reverse=True)[:max(1,min(20,int(limit)))]]
