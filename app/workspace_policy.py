"""Small, auditable corrections and document links. Never edit source archives."""
from __future__ import annotations
import collections,datetime as dt,hashlib,json,re,unicodedata,difflib
from decimal import Decimal
from domain import norm,dec,amount,jload,jdump,unpacked

VERSION='2026-12-01-workbench-5'
Z=Decimal(0)
def order_key(value):
 s=norm(value).replace(' ','')
 if s.startswith('S0'):s='SO'+s[2:]
 if s.startswith('SO'):s='SO'+s[2:].replace('O','0')
 return s

def business_key(value):
 s=unicodedata.normalize('NFKC',norm(value))
 s=re.sub(r'\((?:P\d+|0\d[\d\s-]+)\)','',s)
 s=re.sub(r'[^A-Z0-9 ]',' ',s)
 drop={'LTD','LIMITED','LT','CO','COMPANY','U','UGANDA','GENERAL','HARDWARE','ENTERPRISE','ENTERPRISES','INVESTMENT','INVESTMENTS','GROUP','MR','ENG','ENGINEER','SERVICE','SERVICES'}
 return ' '.join(t for t in s.split() if t not in drop)

def cash_cap(r):
 """An explicit ERP unallocated amount limits how much can be posted to SOs."""
 total=dec(r.get('amount'))
 if total is None:return None
 text=(r.get('notes') or '')+' '+str(r.get('source_finance_evidence') or '')
 residual=[]
 for pat in [r'ERP未核销金额\s*[:：]\s*([\d,.]+)',r'Unallocated\s*:\s*([\d,.]+)']:
  residual += [dec(x.replace(',','')) for x in re.findall(pat,text,re.I)]
 residual=[x for x in residual if x is not None]
 if residual:return max(Z,total-max(residual)) if all(Z<=x<=total for x in residual) else None
 if re.search(r'ERP核销状态\s*[:：]\s*(?:未核销|未核|空)',text):return Z
 return total

def quote_lines(o):
 lines=[dict(x) for x in o.get('lines',[])]
 pairs=re.findall(r'((?:N\d+(?:\.\d+)?|M\d+)-[A-Z])\s+([\d,]+(?:\.\d+)?)\s*[×x*]\s*([\d,]+(?:\.\d+)?)',o.get('notes') or '')
 q=collections.defaultdict(lambda:Z);prices=collections.defaultdict(set);total=Z
 for model,qty,price in pairs:
  a=dec(qty.replace(',',''));p=dec(price.replace(',',''));q[model]+=a;prices[model].add(p);total+=a*p
 exact=bool(pairs) and set(q)=={x['model'] for x in lines} and all(q[x['model']]==dec(x['qty']) for x in lines) and abs(total-(dec(o.get('amount')) or Z))<=Decimal('.02')
 for line in lines:
  if exact and len(prices[line['model']])==1:
   line.update(price=str(next(iter(prices[line['model']]))),price_basis='原 OA 明细逐规格与订单数量、金额核平')
  elif len(lines)==1 and dec(line['qty']) and dec(o.get('amount')) is not None:
   line.update(price=str(dec(o['amount'])/dec(line['qty'])),price_basis='单规格订单金额 ÷ 该规格订购数量')
  else:line.update(price=None,price_basis=None)
  line['subtotal']=amount(dec(line['price'])*dec(line['qty'])) if line['price'] is not None else None
 return lines

def apply_policy(s,reference=None):
 db=s.db
 db.executescript('CREATE TABLE IF NOT EXISTS workspace_meta(key TEXT PRIMARY KEY,value TEXT); CREATE TABLE IF NOT EXISTS shipment_allocations(id TEXT PRIMARY KEY,shipment_id TEXT,order_id TEXT,model TEXT,qty TEXT,state TEXT,source TEXT);')
 if db.execute('SELECT 1 FROM workspace_meta WHERE key=?',(VERSION,)).fetchone():
  assume_receipts_received(s)
  return jload(db.execute('SELECT value FROM workspace_meta WHERE key=?',(VERSION,)).fetchone()[0])
 from review_engine import EvidenceReview
 e=EvidenceReview(s);before=len(e.initial);merged=[]
 # Strong brand identity: legal suffixes, generic business words and typography.
 groups=collections.defaultdict(list)
 for c in e.cs.values():
  if not c['merged_into']:
   key=business_key(c['name']).replace(' ','')
   if len(key)>=4:groups[key].append(c)
 for key,items in groups.items():
  if len(items)<2:continue
  items.sort(key=lambda c:(-c['orders_count'],-len(c['name']),c['id']));target=items[0]
  for old in items[1:]:
   if db.execute('SELECT 1 FROM openings a JOIN openings b ON a.currency=b.currency WHERE a.customer_id=? AND b.customer_id=?',(old['id'],target['id'])).fetchone():continue
   note=f"自主归一客户：{old['name']} → {target['name']}；独特名称主体 {key} 相同，差异仅公司后缀、通用行业称谓、标点或空格。保留全部原写法及来源。"
   db.execute('UPDATE customers SET merged_into=? WHERE id=?',(target['id'],old['id']))
   db.execute('UPDATE customers SET originals=? WHERE id=?',(jdump(jload(db.execute('SELECT originals FROM customers WHERE id=?',(target['id'],)).fetchone()[0])+jload(old['originals'] if isinstance(old['originals'],str) else jdump(old['originals']))),target['id']))
   for table in ['records','issues','chats','openings']:db.execute(f'UPDATE {table} SET customer_id=? WHERE customer_id=?',(target['id'],old['id']))
   s.audit('auto_customer_identity',old['id'],{'name':old['name']},{'merged_into':target['id'],'name':target['name']},note);merged.append({'from':old['name'],'to':target['name'],'basis':note})
 # Generic name similarity is not itself a business discrepancy. Decide to keep
 # distinct names apart; mismatched actual transactions remain actionable below.
 e.refresh()
 # A unique short/full-name pair sharing an actual SO is stronger than a word
 # overlap. Several people with the same given name stay independent.
 current=[c for c in e.cs.values() if not c['merged_into']]
 refs=collections.defaultdict(set)
 for r in e.rs.values():
  if not r['duplicate_of']:
   for field in ['ref','order_ref']:
    refs[r['customer_id']].update(re.findall(r'SO\d{8}',norm(r.get(field))))
 for short in sorted(current,key=lambda c:len(business_key(c['name']))):
  if s.root_customer(short['id'])!=short['id']:continue
  key=business_key(short['name']);tokens=key.split()
  if len(tokens)!=1 or len(key)<4 or key in {'FAMILY','CONSTRUCTION','HARDWARE','WOODS','GENERAL'}:continue
  candidates=[c for c in current if c['id']!=short['id'] and s.root_customer(c['id'])==c['id'] and key in business_key(c['name']).split() and len(business_key(c['name']).split())>1]
  if len(candidates)!=1:continue
  dest=candidates[0];shared=refs[short['id']]&refs[dest['id']]
  if not shared:continue
  note=f"自主判断简称：{short['name']} 与 {dest['name']} 具有相同独特名称主体，只有一个对应全名，且实际业务共同指向 {', '.join(sorted(shared)[:4])}。保留原名和凭证。"
  db.execute('UPDATE customers SET merged_into=? WHERE id=?',(dest['id'],short['id']))
  db.execute('UPDATE customers SET originals=? WHERE id=?',(jdump(jload(db.execute('SELECT originals FROM customers WHERE id=?',(dest['id'],)).fetchone()[0])+short['originals']),dest['id']))
  for table in ['records','issues','chats','openings']:db.execute(f'UPDATE {table} SET customer_id=? WHERE customer_id=?',(dest['id'],short['id']))
  refs[dest['id']]|=refs[short['id']];s.audit('auto_customer_identity',short['id'],{'name':short['name']},{'merged_into':dest['id'],'name':dest['name']},note);merged.append({'from':short['name'],'to':dest['name'],'basis':note})
 for i in e.pending(code='customer_alias'):
  a=s.root_customer(i['customer_id']);others={s.root_customer(x) for x in jload(i['related'])}
  note='名称主体及公司后缀已自主归一，候选双方现属同一客户。' if a in others else '自主判断：仅共有一个词不足以合并，现保留为独立客户；不再要求人工逐项审查名称相似建议。真实订单归属冲突另列待办。'
  e.resolve([i],note,'decide_name_identity')
 e.refresh()
 # A unique five-digit-year correction supported by surrounding source dates.
 for r in list(e.rs.values()):
  if r.get('date') or r['duplicate_of']:continue
  row=e.row(r);raw=e.v(row,'A');m=re.fullmatch(r'(\d{5})[-/](\d{1,2})[-/](\d{1,2})',str(raw or '').strip())
  if not m:continue
  src=r['sources'][0];sheet=e.ss[src['sheet_id']];rn=src['row'];near=[]
  for nr in range(max(1,rn-2),rn+3):
   value=e.v(sheet['rows'].get(str(nr),{}),'A')
   try:near.append(dt.date.fromisoformat(str(value)[:10]))
   except ValueError:pass
  possibilities=set()
  for pos in range(5):
   try:
    y=int(m[1][:pos]+m[1][pos+1:]);date=dt.date(y,int(m[2]),int(m[3]))
    if near and min(x.year for x in near)<=y<=max(x.year for x in near):possibilities.add(date.isoformat())
   except ValueError:pass
  if len(possibilities)==1:
   day=next(iter(possibilities));note=f"明显年份多录一位：{raw} → {day}。删除多余一位后，只有此年份与相邻原表日期一致；原文本保留在归档和修正依据中。"
   e.change(r['id'],{'date':day,'original_date_text':str(raw),'date_inferred':True},note,'obvious_date_typo');e.resolve(e.pending(r['id'],'incomplete_ledger'),note,'obvious_date_typo')
 e.refresh()
 # Read all joined source evidence, rather than losing the checking sheet's
 # verification flag when a customer statement became the surviving record.
 for r in list(e.rs.values()):
  if r['kind']!='receipt' or r['duplicate_of'] or r['state']=='excluded':continue
  checking=[];notes=[]
  for src in r['sources']:
   raw=e.ss[src['sheet_id']]['rows'].get(str(src['row']),{})
   if src['sheet']=='💵 collection':checking.append(str(e.v(raw,'L') or ''));notes.append(str(e.v(raw,'M') or ''))
   elif src['sheet']=='Data Entry':notes.append(str(e.v(raw,'L') or ''))
   else:notes.append(str(e.v(raw,'K') or ''))
  evidence=' | '.join(dict.fromkeys(x for x in notes if x))
  changes={'source_finance_evidence':evidence}
  if evidence:e.change(r['id'],changes,'保留原备注和 ERP 未核销信息，仅用于金额及分配；所有收款按用户指示统一已收到。','joined_receipt_evidence')
 e.refresh()
 for o in list(e.rs.values()):
  if o['kind']!='order':continue
  if dec(o.get('amount'))==0 and not re.search(r'(?:免费|赠品已确认|free of charge|zero price approved)',o.get('notes') or '',re.I):
   e.change(o['id'],{'amount':None,'original_amount':o['amount']},'原表订单金额为 0，但没有明确零价或免费凭证；按资料缺失留空，不据此显示已收齐。','zero_without_price_evidence');s.issue('order_amount_missing','原订单金额为零且缺少价格依据',o['customer_id'],o['id'],source=o['sources'][0]);o=dict(o,amount=None)
  key=order_key(o.get('ref'));old=o.get('ref') or ''
  if old!=key and re.fullmatch(r'SO\d{8}(?:-\d+)?',key) and not any(x['id']!=o['id'] and x['kind']=='order' and order_key(x.get('ref'))==key for x in e.rs.values()):
   e.change(o['id'],{'ref':key,'original_ref':old},f'订单号字符笔误 {old} → {key}；将 SO 前缀中的 0 和编号中的 O 统一，原号保留，未补猜缺失数字。','obvious_so_typo')
  elif not re.fullmatch(r'SO\d{8}(?:-\d+)?',key):s.issue('order_identifier','订单号缺失或位数异常，无法可靠关联',o['customer_id'],o['id'],source=o['sources'][0])
  if 'NEED TO ADD' in norm(o['customer_name']) or norm(o['customer_name'])=='待核客户':s.issue('unknown_order_customer','订单客户仍为占位名称，需要实际客户',o['customer_id'],o['id'],source=o['sources'][0])
  if not o.get('rep'):s.issue('missing_order_rep','订单未填写销售员',o['customer_id'],o['id'],source=o['sources'][0])
  lines=quote_lines(o)
  e.change(o['id'],{'lines':lines},'逐规格保存订购数量、可验证的单价及其依据；多规格缺价格的项目保持空白。','normalize_order_lines')
 e.refresh();orders=[x for x in e.rs.values() if x['kind']=='order' and not x['duplicate_of'] and x['state']!='excluded'];byref=collections.defaultdict(list)
 for o in orders:byref[order_key(o.get('ref'))].append(o)
 # Resolve an abbreviated payer/client for this exact document without merging
 # every transaction of a common personal name into one guessed global person.
 for r in list(e.rs.values()):
  if r['kind'] not in ['receipt','shipment'] or r['duplicate_of'] or not r['customer_id']:continue
  refs={order_key(r.get('order_ref'))}|{order_key(a['ref']) for a in r.get('proposed_allocations',[])}
  if r['kind']=='shipment':refs.add(order_key(r.get('ref')))
  candidates=[o for ref in refs if ref for o in byref.get(ref,[]) if not r.get('currency') or r['currency']==o['currency']]
  targets={o['customer_id'] for o in candidates}
  if len(targets)!=1:continue
  dest=next(iter(targets))
  if dest==r['customer_id']:continue
  full=e.cs[dest]['name'];a=business_key(r['customer_name']);b=business_key(full);compact_a=a.replace(' ','');compact_b=b.replace(' ','')
  meaningful=set(a.split())&set(b.split())-{'FAMILY','GENERAL','WOOD','WOODS','CONSTRUCTION','TRADING'}
  similar=compact_a==compact_b or (meaningful and (len(a.split())==1 or len(b.split())==1)) or (min(len(compact_a),len(compact_b))>=7 and difflib.SequenceMatcher(None,compact_a,compact_b).ratio()>=.9)
  if not similar:continue
  note=f"本条业务明确指向唯一销售客户 {full} 的原 SO；原名称 {r['customer_name']} 与全名主体一致或为明显拼写差异。仅归属这条明确单据，实际原名称及其他同名历史记录保留。"
  e.change(r['id'],{'customer_id':dest,'original_customer_name':r['customer_name'],'identity_basis':note},note,'document_specific_customer_identity');db.execute('UPDATE issues SET customer_id=? WHERE record_id=?',(dest,r['id']))
 e.refresh()
 # A single redundant digit in a warehouse SO can be corrected when exactly
 # one existing same-client, same-SKU order supports deleting that digit.
 for r in list(e.rs.values()):
  key=order_key(r.get('order_ref'))
  if r['kind']!='shipment' or r['duplicate_of'] or len(key)!=11 or not re.fullmatch(r'SO\d{9}',key):continue
  options={key[:i]+key[i+1:] for i in range(2,len(key))};possible=[o for ref in options for o in byref.get(ref,[]) if o['customer_id']==r['customer_id'] and any(l['model']==r.get('model') for l in o.get('lines',[])) and r.get('date') and o.get('date') and o['date']<=r['date']]
  if len(possible)==1:
   o=possible[0];e.change(r['id'],{'order_ref':o['ref'],'original_order_ref':r.get('order_ref')},f"原仓库号 {r.get('order_ref')} 多一位；删除多余位后，只有 {o['ref']} 同时匹配客户、型号和日期，原号仍保留。",'obvious_shipment_so_digit')
 e.refresh()
 minimum=min((o['date'] for o in orders if o.get('date')),default=None)
 for r in list(e.rs.values()):
  if r['kind'] not in ['receipt','shipment'] or r['duplicate_of'] or r['state']=='excluded':continue
  key=order_key(r.get('order_ref') or (r.get('ref') if r['kind']=='shipment' else ''));matches=[o for o in byref.get(key,[]) if o['customer_id']==r['customer_id'] and (not r.get('currency') or r['currency']==o['currency'])]
  if r['kind']=='shipment' and len(matches)==1:
   o=matches[0]
   if not r['order_id'] or not r.get('currency'):e.change(r['id'],{'order_id':o['id'],'currency':r.get('currency') or o['currency'],'order_ref':o['ref']},'名称归一后，客户、单号、币种唯一一致，关联原订单。','unique_order_after_identity')
   e.resolve(e.pending(r['id'],'unmatched_order'),'客户归一后唯一匹配到原销售订单。','unique_order_after_identity')
  elif r['kind']=='shipment' and not matches and minimum and r.get('date') and r['date']<minimum:
   e.resolve(e.pending(r['id'],'unmatched_order'),f'历史出库发生于 {minimum} 之前，不在本次销售订单的覆盖范围；保留客户历史流水，不补造旧订单，也不列为当前错账。','historical_order_outside_scope')
  if r['kind']=='receipt' and not s.all_orders_paid():
   for candidate in r.get('proposed_allocations',[]):
    found=[o for o in byref.get(order_key(candidate['ref']),[]) if o['customer_id']==r['customer_id'] and o['currency']==r['currency']]
    if len(found)!=1:continue
    o=found[0];v=dec(candidate['amount']);cap=cash_cap(r)
    used=sum((dec(a[0]) for a in db.execute("SELECT amount FROM allocations WHERE receipt_id=? AND state!='revoked'",(r['id'],))),Z)
    if v and cap is not None and used+v<=cap and not db.execute("SELECT 1 FROM allocations WHERE receipt_id=? AND order_id=? AND state!='revoked'",(r['id'],o['id'])).fetchone():
     aid='a-identity-'+hashlib.sha256((r['id']+o['id']).encode()).hexdigest()[:18]
     db.execute('INSERT OR IGNORE INTO allocations VALUES(?,?,?,?,?,?,?)',(aid,r['id'],o['id'],amount(v),r['currency'],'confirmed',jdump({'source':'原分配槽位经客户归一','slot':candidate['slot']})))
     s.audit('auto_allocation_identity',aid,{},dict(receipt=r['id'],order=o['id'],amount=amount(v)),'原表分配槽位、客户和币种唯一匹配，且未超过 ERP 核销上限。')
   refs=[order_key(x['ref']) for x in r.get('proposed_allocations',[])]
   if refs and all(len([o for o in byref.get(ref,[]) if o['customer_id']==r['customer_id'] and o['currency']==r['currency']])==1 for ref in refs) and db.execute("SELECT 1 FROM allocations WHERE receipt_id=? AND state='confirmed'",(r['id'],)).fetchone():e.resolve(e.pending(r['id'],'unmatched_allocation'),'名称归一后，原分配已唯一匹配同客户同币种订单。','unique_allocation_after_identity')
 e.refresh()
 # Two independently stored customer views of one fully identical document.
 exact=collections.defaultdict(list)
 for r in e.rs.values():
  if r.get('ledger_source') and not r['duplicate_of'] and r.get('ref') and r.get('date'):
   key=(r['kind'],r['customer_id'],norm(r['ref']),r['date'],r['currency'],amount(r.get('amount')),r.get('model'),str(dec(r.get('qty'))),str(dec(r.get('price'))))
   exact[key].append(r)
 for group in exact.values():
  main=[r for r in group if not r.get('statement')];statements=[r for r in group if r.get('statement')]
  if len(main)==1 and len(statements)==1:
   a,b=main[0],statements[0]
   if a['state']=='held' or b['state']=='held':continue
   e.merge(b['id'],a['id'],'客户总录入与客户分表的客户、完整单号、日期、币种、金额、型号、数量及单价全部一致，各视图组合唯一，归为同一笔实物或收款。')
 for i in e.pending(code='possible_duplicate'):
  if i['record_id'] and any(e.root_record(i['record_id'])==e.root_record(x) for x in jload(i['related']) if x in e.rs):e.resolve([i],'两条提示记录已归为同一原始业务，来源全部保留。','same_document_after_merge')
 e.refresh()
 # Compound source SOs can be split only when all order-line quantities sum
 # exactly to the batch and the currency and unit prices agree.
 for r in list(e.rs.values()):
  if r['kind']!='shipment' or r['duplicate_of'] or r['state']=='held':continue
  if r['state']!='confirmed' and {i['code'] for i in e.pending(r['id'])}-{'unmatched_order','unpriced_shipment'}:continue
  refs=list(dict.fromkeys(re.findall(r'SO\d{8}',str(r.get('ref') or ''))))
  if len(refs)<2:continue
  candidates=[]
  for ref in refs:
   oo=[o for o in e.rs.values() if o['kind']=='order' and o['customer_id']==r['customer_id'] and o['currency']==r['currency'] and o.get('ref')==ref]
   if len(oo)!=1:candidates=[];break
   o=oo[0];line=next((l for l in o.get('lines',[]) if l['model']==r.get('model')),None)
   if not line or dec(line.get('price'))!=dec(r.get('price')):candidates=[];break
   other=sum((dec(x.get('qty')) or Z for x in e.rs.values() if x['kind']=='shipment' and x.get('order_id')==o['id'] and x.get('model')==r.get('model') and x['state']=='confirmed' and not x['duplicate_of']),Z)
   candidates.append((o,max(Z,dec(line['qty'])-other)))
  if candidates and sum((q for o,q in candidates),Z)==dec(r.get('qty')):
   if r['state']!='confirmed':e.change(r['id'],{'state':'confirmed'},'同批实物在客户总表和分表一致，重复提示已消除；数量独立确认。','compound_batch_quantity')
   for o,q in candidates:
    ident='split-'+hashlib.sha256((r['id']+o['id']).encode()).hexdigest()[:20];note=f"原批次 {r['ref']} 的客户、币种、型号、单价一致；各 SO 剩余订购量合计恰为 {r['qty']} 件，其中 {o['ref']} 分摊 {q} 件。"
    db.execute('INSERT OR IGNORE INTO shipment_allocations VALUES(?,?,?,?,?,?,?)',(ident,r['id'],o['id'],r['model'],str(q),'confirmed',jdump({'note':note,'sources':r['sources']})));s.audit('auto_shipment_split',ident,{},dict(shipment=r['id'],order=o['id'],qty=str(q)),note)
   e.resolve(e.pending(r['id'],'unmatched_order'),'复合 SO 按逐型号剩余订购量完成唯一分摊，数量与本批实物完全一致。','compound_order_split')
 e.refresh()
 # Confirm only the amount which can actually offset an order. Surplus stays
 # on the customer's receipt as unallocated cash, with the source proposal kept.
 order_used=collections.defaultdict(lambda:Z)
 for a in sorted([] if s.all_orders_paid() else [dict(x) for x in db.execute("SELECT * FROM allocations WHERE state='confirmed'")],key=lambda a:(e.rs.get(a['receipt_id'],{}).get('date') or '9999',a['id'])):
  r=e.rs.get(a['receipt_id']);o=e.rs.get(a['order_id'])
  if not r or not o or r['state']!='confirmed' or r['duplicate_of']:continue
  cap=cash_cap(r);used_cash=sum((dec(x[0]) for x in db.execute("SELECT amount FROM allocations WHERE receipt_id=? AND state='confirmed'",(r['id'],))),Z)
  if cap is None or used_cash>cap:continue
  if dec(o.get('amount')) is None:continue
  remaining=max(Z,dec(o['amount'])-order_used[o['id']]);value=dec(a['amount']);posted=min(value,remaining)
  if posted<value:
   source=jload(a['source']);source['original_proposed_amount']=a['amount'];source['surplus_policy']='超过本单应收的金额保留客户未分配预收'
   db.execute('UPDATE allocations SET amount=?,state=?,source=? WHERE id=?',(amount(posted),'confirmed' if posted>0 else 'revoked',jdump(source),a['id']));s.audit('auto_surplus_to_credit',a['id'],a,{'amount':amount(posted),'surplus':amount(value-posted)},'同一 SO 的明确收款分配按本单应收封顶，余款回到客户未分配预收；保留原分配提议，不制造负待收。')
  order_used[o['id']]+=posted
 e.refresh()
 for r in list(e.rs.values()):
  if r['kind']!='receipt' or r['duplicate_of'] or s.all_orders_paid():continue
  cap=cash_cap(r);aa=[dict(a) for a in db.execute("SELECT * FROM allocations WHERE receipt_id=? AND state='confirmed'",(r['id'],))]
  if aa and (cap is None or sum((dec(a['amount']) for a in aa),Z)>cap):
   for a in aa:
    db.execute("UPDATE allocations SET state='review' WHERE id=?",(a['id'],));s.audit('allocation_cap_check',a['id'],a,{'state':'review'},f'原表 ERP 未核销信息限制可核销金额为 {amount(cap)}，候选分配超限，暂停计入本单实收。')
   s.issue('allocation_cap','原分配超过 ERP 可核销金额，需要核销依据',r['customer_id'],r['id'],related=[a['order_id'] for a in aa],source=r['sources'][0])
 # A missing price does not by itself invalidate a known physical quantity.
 e.refresh()
 for r in list(e.rs.values()):
  if r['kind']!='shipment' or r['duplicate_of']:continue
  if r.get('date') and r['customer_id'] and dec(r.get('qty')) is not None and r.get('model'):
   for i in e.pending(r['id']):
    if (i['code']=='incomplete_ledger' and r.get('amount') is None) or (i['code']=='source_check' and i['title']=='缺数量或单价'):
     e.resolve([i],'日期、客户、型号及数量均完整，实际缺失的是单价或货值；转由补价待办跟进，不阻塞已知数量。','price_gap_not_quantity_gap')
  codes={i['code'] for i in e.pending(r['id'])}
  blockers=codes-{'unpriced_shipment','missing_price','unmatched_order','incomplete_ledger'}
  if r['state']=='review' and not blockers and r.get('date') and dec(r.get('qty')) is not None and r.get('model') and (r.get('statement') or r.get('stock_status')=='Stocked Out' or r.get('flag')=='ERP Delivered'):
   e.change(r['id'],{'state':'confirmed'},'原表已明确实际出库、型号和数量；单价缺失仅影响货值，数量单独计入。','separate_quantity_from_value')
  if r.get('amount') is None and r.get('order_id') and not (codes-{'unpriced_shipment','missing_price','unmatched_order','incomplete_ledger'}):
   o=e.rs.get(r['order_id']);line=next((x for x in (o or {}).get('lines',[]) if x['model']==r.get('model') and x.get('price') is not None),None)
   if line and r.get('currency')==o['currency'] and dec(r.get('qty')) is not None and dec(r['qty'])<=dec(line['qty']):
    val=amount(dec(r['qty'])*dec(line['price']));note=f"同客户、同 SO、同币种和同型号；依据{line['price_basis']}，本批数量 {r['qty']} × 单价 {line['price']} = {val}。这不是直接引用整单金额。"
    e.change(r['id'],{'price':line['price'],'amount':val,'valuation_basis':note},note,'verified_order_sku_value');e.resolve(e.pending(r['id'],'unpriced_shipment')+e.pending(r['id'],'missing_price'),note,'verified_order_sku_value')
 e.refresh()
 for r in list(e.rs.values()):
  if r['state']=='review' and not r['duplicate_of'] and not e.pending(r['id']):e.change(r['id'],{'state':'confirmed'},'影响本条记录的实际问题均已解决。','all_blockers_cleared')
 # All public-facing financial views derive from these preserved records. The
 # independent reference is used only as a locator, never as a totals import.
 result={'version':VERSION,'before':before,'after':len(s.review_list()),'customer_merges':merged,'rules':dict(collections.Counter(x['rule'] for x in e.log))}
 db.execute('INSERT INTO workspace_meta VALUES(?,?)',(VERSION,jdump(result)));db.commit();s.invalidate();assume_receipts_received(s);return result

def assume_receipts_received(s):
 """User decision: receipt existence is accepted; amounts and allocation remain independent."""
 note='用户于 2026-12-01 明确要求：不再判断有没有收到钱，所有收款记录统一标注已收到；金额、币种和订单分配另行保留。'
 with s.lock:
  changed=0
  for row in s.db.execute("SELECT * FROM records WHERE kind='receipt' AND state!='excluded'").fetchall():
   r=dict(row);p=jload(r['payload'])
   if r['state']=='confirmed' and p.get('receipt_status')=='received':continue
   p.setdefault('original_receipt_state',r['state']);p['receipt_status']='received';p['receipt_status_basis']=note
   s.db.execute("UPDATE records SET state='confirmed',payload=? WHERE id=?",(jdump(p),r['id']))
   s.audit('user_assume_received',r['id'],{'state':r['state']},{'state':'confirmed','receipt_status':'received'},note);changed+=1
  removed=0
  for issue in s.db.execute("SELECT * FROM issues WHERE code IN ('receipt_clearance','receipt_unverified') AND status='pending'").fetchall():
   s.db.execute("UPDATE issues SET status='resolved',note=? WHERE id=?",(note,issue['id']));s.audit('remove_receipt_verification',issue['id'],dict(issue),{'status':'resolved'},note);removed+=1
  s.db.execute('INSERT OR REPLACE INTO workspace_meta VALUES(?,?)',('receipt_mode',jdump({'mode':'all_received','basis':note})))
  s.db.commit();s.invalidate();orders=assume_orders_paid(s);return {'changed':changed,'verification_tasks_removed':removed,'mode':'all_received','orders':orders}

PAYMENT_ISSUES={'unmatched_allocation','overallocated','allocation_currency','allocation_cap','receipt_clearance','receipt_unverified'}

def assume_orders_paid(s):
 note='用户于 2026-12-01 明确要求：所有订单按已收齐处理，删除收款进度、未分配收款及相关判断；原始凭证和旧分配仅保留归档，不再用于订单付款状态。'
 with s.lock:
  changed=0;removed=0
  for row in s.db.execute("SELECT id,payload FROM records WHERE kind='order'").fetchall():
   p=jload(row['payload'])
   if p.get('payment_status')=='paid':continue
   p['payment_status']='paid';p['payment_status_basis']=note
   s.db.execute('UPDATE records SET payload=? WHERE id=?',(jdump(p),row['id']));s.audit('user_assume_order_paid',row['id'],{}, {'payment_status':'paid'},note);changed+=1
  for issue in s.db.execute("SELECT * FROM issues WHERE status='pending'").fetchall():
   if issue['code'] not in PAYMENT_ISSUES:continue
   s.db.execute("UPDATE issues SET status='resolved',note=? WHERE id=?",(note,issue['id']));s.audit('remove_payment_tracking',issue['id'],dict(issue),{'status':'resolved'},note);removed+=1
  s.db.execute('INSERT OR REPLACE INTO workspace_meta VALUES(?,?)',('order_payment_mode',jdump({'mode':'all_paid','basis':note})))
  s.db.commit();s.invalidate();return {'orders_updated':changed,'payment_issues_removed':removed,'mode':'all_paid'}
