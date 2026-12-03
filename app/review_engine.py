"""Evidence-only reconciliation. Source worksheets and originals are immutable."""
from __future__ import annotations
import collections,copy,datetime as dt,json,re
from decimal import Decimal
from domain import unpacked,jload,jdump,norm,dec,amount,iso_date

GROUPS={
 'valuation':('出库货值与单价',['unpriced_shipment','missing_price','unpriced_after_review']),
 'links':('订单归属与收款分配',['unmatched_order','unmatched_allocation','missing_order_ref']),
 'duplicates':('疑似重复与 SO 重号',['possible_duplicate','duplicate_so']),
 'customers':('客户名称与档案合并',['customer_alias']),
 'release':('出库及到账状态',['warehouse_pending','stock_status','receipt_clearance']),
 'currency':('币种与金额列冲突',['currency_mismatch','ledger_currency','shipment_currency']),
 'incomplete':('日期、金额等资料缺失',['incomplete_ledger','incomplete_receipt','incomplete_shipment']),
 'source':('原表校验、公式和其他字段',['source_check','two_amounts','legacy_amount_column','missing_formula','formula_error','quantity_mismatch','payment_type','conflicting_order_notes'])}
def group_for(code):return next((k for k,(_,codes) in GROUPS.items() if code in codes),'source')

class EvidenceReview:
 def __init__(self,store):
  self.s=store;self.db=store.db;self.ss={x['id']:unpacked(x['archive']) for x in self.db.execute('SELECT * FROM sheets')};self.initial=store.review_list(status='pending');self.initial_ids={i['id'] for i in self.initial};self.log=[];self.changed_receipts=set();self.refresh()
 def refresh(self):
  self.s.invalidate();snap=self.s.snapshot();self.rs=snap['records'];self.cs=snap['customers'];self.issues=snap['issues']
 def row(self,r):
  src=r['sources'][0];return self.ss[src['sheet_id']]['rows'][str(src['row'])]
 @staticmethod
 def v(row,col):return row.get(col,{}).get('v')
 def pending(self,rid=None,code=None):
  sql="SELECT * FROM issues WHERE status='pending'";args=[]
  if rid is not None:sql+=' AND record_id=?';args.append(rid)
  if code is not None:sql+=' AND code=?';args.append(code)
  return [dict(i) for i in self.db.execute(sql,args)]
 def root_record(self,rid):
  seen=set()
  while rid not in seen:
   seen.add(rid);r=self.db.execute('SELECT duplicate_of FROM records WHERE id=?',(rid,)).fetchone()
   if not r or not r[0]:return rid
   rid=r[0]
  raise ValueError('重复链存在循环')
 def resolve(self,items,note,rule):
  for item in items:
   ident=item['id'] if isinstance(item,dict) else item;old=self.db.execute('SELECT * FROM issues WHERE id=?',(ident,)).fetchone()
   if not old or old['status']!='pending':continue
   self.db.execute("UPDATE issues SET status='resolved',note=? WHERE id=?",(note,ident));self.s.audit('source_review',ident,dict(old),{'status':'resolved','rule':rule},note)
   self.log.append({'kind':'resolve','rule':rule,'issue_id':ident,'code':old['code'],'record_id':old['record_id'],'note':note})
 def change(self,rid,changes,note,rule):
  old=dict(self.db.execute('SELECT * FROM records WHERE id=?',(rid,)).fetchone());p=jload(old['payload']);after=dict(old)
  for k,v in changes.items():
   if k in ['customer_id','order_id','state','duplicate_of']:after[k]=v
   else:p[k]=v
  for k in ['date','currency','amount','qty']:after[k]=p.get(k)
  p.setdefault('source_review_evidence',[]).append(note);after['payload']=jdump(p)
  self.db.execute('UPDATE records SET customer_id=?,order_id=?,date=?,currency=?,amount=?,qty=?,state=?,duplicate_of=?,payload=? WHERE id=?',tuple(after[k] for k in ['customer_id','order_id','date','currency','amount','qty','state','duplicate_of','payload'])+(rid,))
  self.s.audit('source_correction',rid,old,after,note);self.log.append({'kind':'edit','rule':rule,'record_id':rid,'changes':changes,'note':note})
 def merge(self,source,target,note):
  source=self.root_record(source);target=self.root_record(target)
  if source==target:return True
  a=dict(self.db.execute('SELECT * FROM records WHERE id=?',(source,)).fetchone());b=dict(self.db.execute('SELECT * FROM records WHERE id=?',(target,)).fetchone())
  if a['customer_id']!=b['customer_id'] or a['kind']!=b['kind'] or (a['currency'] and b['currency'] and a['currency']!=b['currency']):return False
  aa=[dict(x) for x in self.db.execute("SELECT * FROM allocations WHERE receipt_id=? AND state!='revoked'",(source,))];bb=[dict(x) for x in self.db.execute("SELECT * FROM allocations WHERE receipt_id=? AND state!='revoked'",(target,))]
  unique=[]
  for x in aa:
   same=next((y for y in bb if y['order_id']==x['order_id'] and y['currency']==x['currency'] and y['amount']==x['amount'] and y['state']==x['state']),None)
   if not same:unique.append(x)
  total=sum((dec(x['amount']) for x in bb+unique if x['state']=='confirmed'),Decimal(0))
  if a['kind']=='receipt' and (dec(b['amount']) is None or total>dec(b['amount'])):return False
  for x in aa:
   if x in unique:self.db.execute('UPDATE allocations SET receipt_id=? WHERE id=?',(target,x['id']))
   else:self.db.execute("UPDATE allocations SET state='revoked' WHERE id=?",(x['id'],))
   self.s.audit('source_allocation_merge',x['id'],x,{'receipt_id':target,'coalesced':x not in unique},note)
  self.db.execute('UPDATE records SET duplicate_of=? WHERE id=?',(target,source))
  self.db.execute('INSERT OR IGNORE INTO record_sources SELECT ?,sheet_id,row_no FROM record_sources WHERE record_id=?',(target,source))
  # Keep independent business conflicts, attaching them to the surviving record.
  for i in self.pending(source):
   redundant=i['code'] in ['possible_duplicate','unpriced_shipment','incomplete_receipt','incomplete_ledger','ledger_currency','legacy_amount_column','currency_mismatch','two_amounts']
   if i['code']=='unmatched_order':redundant=bool(b['order_id']) or bool(self.pending(target,'unmatched_order'))
   if redundant:self.resolve([i],note,'exact_source_duplicate')
   else:
    self.db.execute('UPDATE issues SET record_id=? WHERE id=?',(target,i['id']));self.s.audit('source_issue_transfer',i['id'],i,{'record_id':target},note)
  if not b['order_id'] and a['order_id']:
   o=self.db.execute('SELECT * FROM records WHERE id=?',(a['order_id'],)).fetchone()
   if o and o['customer_id']==b['customer_id'] and o['currency']==b['currency']:self.db.execute('UPDATE records SET order_id=? WHERE id=?',(a['order_id'],target))
  self.s.audit('source_duplicate_merge',source,a,{'duplicate_of':target},note);self.log.append({'kind':'merge','rule':'exact_source_duplicate','record_id':source,'target':target,'note':note});return True
 def run(self):
  # Repair parsing/representation issues without choosing any uncertain value.
  for r in list(self.rs.values()):
   if not r.get('ledger_source'):continue
   raw=self.row(r);a=self.v(raw,'A')
   if not r.get('date') and isinstance(a,(int,float)) and 40000<a<60000:
    date=(dt.datetime(1899,12,30)+dt.timedelta(days=a)).strftime('%Y-%m-%d');note=f"{r['sources'][0]['sheet']}!A{r['sources'][0]['row']} 是 Excel 日期序号 {a}，按该工作簿 1900 日期系统还原为 {date}。不修改原单元格。"
    self.change(r['id'],{'date':date},note,'excel_serial_date');self.resolve(self.pending(r['id'],'incomplete_ledger'),note,'excel_serial_date')
   if r['kind']=='receipt' and dec(r.get('raw_collection')) is not None and dec(r.get('raw_stock_amount'))==0:
    col='I' if r.get('statement') else 'J';cell=raw.get(col,{})
    if cell.get('f') and dec(r['raw_collection'])>0:
     note=f"收款列有 {r['raw_collection']}，另一金额栏仅为公式 {cell['f']} 计算出的 0；不是第二笔款。保留原收款金额。";self.resolve(self.pending(r['id'],'two_amounts'),note,'formula_zero_not_second_cash')
   if r['kind']=='shipment' and r.get('stock_status')=='Not Stocked Out':
    note='原 Data Entry 明确标记 Not Stocked Out；货值公式只在 Stocked Out 时返回金额，当前空白是预期结果。保留未出库/待放行状态，不计入出库数量和货值。';self.resolve(self.pending(r['id'],'incomplete_ledger'),note,'explicit_not_stocked_out')
   if r['kind']=='receipt' and r.get('statement') and norm(self.v(raw,'L'))=='UGX':
    note=f"原客户分表 L{r['sources'][0]['row']} 明确写 UGX；原导入只读取 K 栏，漏读了此标记。按原标记改为 UGX，不做换汇。"
    self.change(r['id'],{'currency':'UGX'},note,'explicit_ugx_annotation');self.resolve(self.pending(r['id'],'ledger_currency'),note,'explicit_ugx_annotation')
   if r['kind']=='receipt' and r.get('amount') is None:
    m=re.search(r'Original collection amount:\s*(USD|UGX)\s*([\d,]+(?:\.\d+)?)',r.get('notes') or '')
    if m:
     value=amount(m[2].replace(',',''));note=f"原表备注明确记载 Original collection amount: {m[1]} {value}，空金额栏用于排除 USD 汇总。工作台按备注恢复原币金额，币种独立核算，不换汇。"
     self.change(r['id'],{'currency':m[1],'amount':value},note,'explicit_original_cash_note');self.resolve(self.pending(r['id'],'incomplete_ledger')+self.pending(r['id'],'ledger_currency'),note,'explicit_original_cash_note')
     if r.get('data_check')=='Review currency: UGX (excluded)':self.resolve(self.pending(r['id'],'source_check'),note,'explicit_original_cash_note')
  self.refresh()
  for i in list(self.pending(code='currency_mismatch')):
   r=self.rs[i['record_id']];raw=self.row(r);h=dec(self.v(raw,'H'));us=dec(self.v(raw,'I'))
   values=[x for x in [h,us] if x is not None and x!=0]
   if len(values)!=1 or r.get('amount') is not None:continue
   val=values[0]
   orders=[o for o in self.rs.values() if o['kind']=='order' and o['customer_id']==r['customer_id'] and norm(o.get('ref'))==norm(r.get('order_ref')) and o['currency']==r['currency']]
   peers=[x for x in self.rs.values() if x.get('ledger_source') and x['kind']=='receipt' and x['customer_id']==r['customer_id'] and x.get('ref') and x.get('ref')==r.get('ref') and x.get('date')==r.get('date') and x['currency']==r['currency'] and dec(x.get('amount'))==val]
   if not orders and not peers:continue
   proof=(f"销售订单 {orders[0]['ref']} 的币种同为 {r['currency']}" if orders else f"客户分表/总录入中同客户、同单号、同日期、同金额的币种同为 {r['currency']}")
   note=f"收款原表 G 栏明确为 {r['currency']}，金额 {val} 误放另一币种列；{proof}。按该币种恢复金额，不做换汇、不改变原数值。"
   self.change(r['id'],{'amount':amount(val)},note,'corroborated_currency_column');self.changed_receipts.add(r['id']);self.resolve(self.pending(r['id'],'currency_mismatch')+self.pending(r['id'],'incomplete_receipt'),note,'corroborated_currency_column')
  # Direct sheet-name / B3 evidence proves this alias; similar words do not.
  self.refresh();byname={norm(c['name']):c for c in self.cs.values() if not c['merged_into']}
  for sh in self.ss.values():
   h=sh['rows'].get('3',{});alias=byname.get(norm(sh['meta']['name']));full=byname.get(norm(self.v(h,'B')))
   if self.v(h,'A')!='Customer' or not alias or not full or alias['id']==full['id']:continue
   note=f"原客户分表名为 {sh['meta']['name']}，A3=Customer、B3={self.v(h,'B')}，明确给出简称与客户全名关系。按此原表关系合并档案。";source=alias['id'];target=full['id']
   if self.db.execute('SELECT 1 FROM openings WHERE customer_id IN (?,?)',(source,target)).fetchone():continue
   self.db.execute('UPDATE customers SET merged_into=? WHERE id=?',(target,source));self.db.execute('UPDATE customers SET originals=? WHERE id=?',(jdump(jload(self.db.execute('SELECT originals FROM customers WHERE id=?',(target,)).fetchone()[0])+jload(self.db.execute('SELECT originals FROM customers WHERE id=?',(source,)).fetchone()[0])),target))
   self.db.execute('UPDATE records SET customer_id=? WHERE customer_id=?',(target,source));self.db.execute('UPDATE issues SET customer_id=? WHERE customer_id=?',(target,source));self.db.execute('UPDATE chats SET customer_id=? WHERE customer_id=?',(target,source))
   for i in self.pending(code='customer_alias'):
    related=jload(i['related'])
    if i['customer_id']==target and target in [self.s.root_customer(x) for x in related]:self.resolve([i],note,'explicit_customer_header')
   self.s.audit('source_customer_alias',source,{'name':alias['name']},{'merged_into':target,'name':full['name']},note);self.log.append({'kind':'customer_merge','rule':'explicit_customer_header','source':source,'target':target,'note':note})
  self.refresh()
  # Typographic spacing is not a different spelling. Preserve both originals.
  folded=collections.defaultdict(list)
  for c in self.cs.values():
   if not c['merged_into']:folded[re.sub(r'\s+','',norm(c['name']))].append(c)
  for group in folded.values():
   if len(group)<2:continue
   group.sort(key=lambda c:(-c['orders_count'],c['name']));target=group[0]
   for old in group[1:]:
    if self.db.execute('SELECT 1 FROM openings WHERE customer_id IN (?,?)',(old['id'],target['id'])).fetchone():continue
    note=f"原客户名 {old['name']} 与 {target['name']} 的所有字母、数字、标点均相同，仅空格位置不同（含不间断空格）。仅统一排版差异，不按简称或相似词猜测身份。两种原名继续保留。"
    self.db.execute('UPDATE customers SET merged_into=? WHERE id=?',(target['id'],old['id']));self.db.execute('UPDATE records SET customer_id=? WHERE customer_id=?',(target['id'],old['id']));self.db.execute('UPDATE issues SET customer_id=? WHERE customer_id=?',(target['id'],old['id']));self.db.execute('UPDATE chats SET customer_id=? WHERE customer_id=?',(target['id'],old['id']))
    self.s.audit('source_customer_alias',old['id'],{'name':old['name']},{'merged_into':target['id'],'name':target['name']},note);self.log.append({'kind':'customer_merge','rule':'format_only_customer_name','source':old['id'],'target':target['id'],'note':note})
  self.refresh()
  # Restore a legacy cash-column value only where the source formulas explicitly
  # classify it as Collection and include that legacy column in the cash balance.
  for i in list(self.pending(code='legacy_amount_column')):
   r=self.rs[i['record_id']];raw=self.row(r);f=raw.get('K' if not r.get('statement') else 'J',{}).get('f','')
   if r['kind']=='receipt' and r.get('amount') and 'SUMIFS($J$7:' in f and '"Collection"' in f:
    note=f"原表 C 栏=Collection，旧 J 栏金额为 {r['amount']}，K 栏余额公式明确把 Collection 的 J 栏计入收款；客户分表也引用同一 J 栏。保留为收款，不作为出库。";self.resolve(self.pending(r['id'],'legacy_amount_column')+self.pending(r['id'],'source_check'),note,'explicit_legacy_cash_formula')
  # Different receipt document numbers are separate source transactions. Bank
  # deposit slips explicitly awaiting clearance remain unconfirmed.
  self.refresh()
  for i in list(self.pending(code='possible_duplicate')):
   r=self.rs.get(i['record_id']);related=jload(i['related']);o=self.rs.get(related[0]) if related else None
   if not r or not o or r['kind']!='receipt':continue
   if r['sources'][0]['sheet']=='💵 collection' and o['sources'][0]['sheet']=='💵 collection' and r.get('ref') and o.get('ref') and norm(r['ref'])!=norm(o['ref']):
    note=f"同日同金额但收款凭证编号分别为 {r['ref']} 与 {o['ref']}；原 ERP 列为两条独立记录，不能仅凭日期金额判为重复。保留独立凭证。";self.resolve([i],note,'distinct_receipt_documents')
  for r in list(self.rs.values()):
   if r['kind']=='receipt' and '到账待核' in (r.get('notes') or '') and not r.get('duplicate_of'):
    note='原收款备注明确“银行盖章存票单…到账待核”，存票凭证不能直接认定已到账。已保留凭证、暂停计入确认收款，待银行到账凭证。';self.change(r['id'],{'state':'review'},note,'explicit_bank_clearance_pending');self.s.issue('receipt_clearance','存票凭证已提供，银行实际到账仍待确认',r['customer_id'],r['id'],source=r['sources'][0])
   if r['kind']=='order' and '待核对：同订单号 ERP 客户' in (r.get('notes') or ''):
    self.s.issue('conflicting_order_notes','订单与原备注中的 ERP 客户、日期或金额不一致',r['customer_id'],r['id'],source=r['sources'][0])
  for i in self.pending(code='warehouse_pending'):
   r=self.rs[i['record_id']]
   if r.get('flag')=='装车待放行':
    note='仓库原 N 栏明确标记“装车待放行”，此状态本身已有依据，并非状态缺失。保留待放行，继续不计入确认出库数量和货值；后续放行需凭实际出库记录更新。';self.resolve([i],note,'explicit_held_status')
  # Coalesce unique complete document-level matches across independent views.
  # Blank IDs, date differences, amount/price differences and unresolved release
  # statuses are never inferred away.
  self.refresh();active=[r for r in self.rs.values() if not r['duplicate_of'] and r['state']!='excluded'];groups=collections.defaultdict(list)
  for r in active:
   if r['kind'] not in ['receipt','shipment'] or not r.get('ref') or not r.get('date') or dec(r.get('amount')) is None:continue
   if not re.fullmatch(r'SO\d+(?:-\d+)?',str(r['ref']),re.I):continue
   key=(r['kind'],r['customer_id'],norm(r['ref']),r['date'],r['currency'],amount(r['amount']))
   if r['kind']=='shipment':key+=(norm(r.get('model')),str(dec(r.get('qty'))),str(dec(r.get('price'))))
   groups[key].append(r)
  for group in groups.values():
   byorigin=collections.Counter(r['sources'][0]['sheet'] for r in group)
   if any(v>1 for v in byorigin.values()):continue
   group.sort(key=lambda r:(not r.get('statement'),not r.get('ledger_source'),r['id']));primary=group[0]
   for r in group[1:]:
    if not (r.get('ledger_source') or primary.get('ledger_source')):continue
    if r.get('stock_status')=='Not Stocked Out' or primary.get('stock_status')=='Not Stocked Out':continue
    note=f"原表同一客户、{r['ref']}、{r['date']}、{r['currency']} {r['amount']} 完全一致"+(f"，型号 {r.get('model')}、数量 {r.get('qty')}、单价 {r.get('price')} 也一致" if r['kind']=='shipment' else '')+'；各来源中该完整组合均唯一。关联为同一笔业务，保留全部原行与单据来源；已有收款分配随凭证保留，不重复计入。'
    self.merge(r['id'],primary['id'],note)
  self.refresh()
  for r in list(self.rs.values()):
   if r['kind']!='shipment' or r.get('ledger_source') or r['duplicate_of']:continue
   codes={i['code'] for i in self.pending(r['id'])}
   if codes-{'possible_duplicate','unpriced_shipment','unmatched_order'}:continue
   raw=self.row(r)
   if self.v(raw,'N')=='装车待放行' or self.v(raw,'R')=='待核对':continue
   peers=[x for x in self.rs.values() if x.get('ledger_source') and x['kind']=='shipment' and not x['duplicate_of'] and x['state']!='held' and x['customer_id']==r['customer_id'] and x.get('ref')==r.get('ref') and x.get('date')==r.get('date') and norm(x.get('model'))==norm(r.get('model')) and dec(x.get('qty'))==dec(r.get('qty')) and dec(x.get('amount')) is not None and dec(x.get('price')) is not None]
   siblings=[x for x in self.rs.values() if not x.get('ledger_source') and x['kind']=='shipment' and not x['duplicate_of'] and x['customer_id']==r['customer_id'] and x.get('ref')==r.get('ref') and x.get('date')==r.get('date') and norm(x.get('model'))==norm(r.get('model')) and dec(x.get('qty'))==dec(r.get('qty'))]
   if len(peers)!=1 or len(siblings)!=1:continue
   peer=peers[0]
   if r.get('currency') and r['currency']!=peer['currency']:continue
   note=f"仓库原行已核对，且客户、SO {r.get('ref')}、日期 {r.get('date')}、型号 {r.get('model')}、数量 {r.get('qty')} 与客户流水唯一对应。流水明确单价 {peer.get('price')}、货值 {peer.get('amount')} {peer.get('currency')}；将仓库证据关联到同一出库，避免计两次。"
   self.merge(r['id'],peer['id'],note)
  self.refresh()
  # A quote supplies a SKU price only when approved, line quantities and the
  # complete quote total reconcile to the original order. No blended-SKU price.
  quote={}
  for o in self.rs.values():
   if o['kind']!='order':continue
   notes=o.get('notes') or ''
   if '审批通过' not in notes or any(t in notes for t in ['待核','审批中','原记录保留']):continue
   pairs=re.findall(r'(N\d+(?:\.\d+)?-[A-Z]|M\d+-[A-Z])\s+(\d+(?:\.\d+)?)\s*[×x*]\s*(\d+(?:\.\d+)?)',notes)
   if not pairs:continue
   q=collections.defaultdict(lambda:Decimal(0));prices=collections.defaultdict(set);value=Decimal(0)
   for model,qty,price in pairs:q[model]+=dec(qty);prices[model].add(dec(price));value+=dec(qty)*dec(price)
   expected={l['model']:dec(l['qty']) for l in o.get('lines',[])}
   if dict(q)!=expected or abs(value-(dec(o.get('amount')) or 0))>Decimal('.01'):continue
   quote[o['id']]={m:next(iter(p)) for m,p in prices.items() if len(p)==1}
  for r in list(self.rs.values()):
   if r['kind']!='shipment' or r['duplicate_of'] or r.get('amount') is not None or r.get('qty') is None:continue
   price=quote.get(r['order_id'],{}).get(r.get('model'));o=self.rs.get(r['order_id'])
   if price is None or not o or r['currency']!=o['currency']:continue
   potential=[x for x in self.rs.values() if x['id']!=r['id'] and x.get('ledger_source') and not x['duplicate_of'] and x['kind']=='shipment' and x['customer_id']==r['customer_id'] and x.get('ref')==r.get('ref') and x.get('model')==r.get('model')]
   if potential:continue
   note=f"销售订单 {o['ref']} 的已审批 OA 明细明确 {r['model']} 单价 {price} {o['currency']}；全部型号数量及 OA 总金额与该订单逐项核平。本批 {r['qty']}×{price}={amount(dec(r['qty'])*price)}，按对应型号单价计算，不取整单金额，不跨币种。"
   self.change(r['id'],{'price':str(price),'amount':amount(dec(r['qty'])*price)},note,'approved_exact_sku_quote');self.resolve(self.pending(r['id'],'unpriced_shipment'),note,'approved_exact_sku_quote')
  self.refresh()
  # Re-link only unique same-customer same-currency orders after explicit aliases.
  for r in list(self.rs.values()):
   if r['kind']!='shipment' or r['duplicate_of'] or r['order_id'] or not r.get('order_ref'):continue
   matches=[o for o in self.rs.values() if o['kind']=='order' and not o['duplicate_of'] and o['state']!='excluded' and o['customer_id']==r['customer_id'] and norm(o.get('ref'))==norm(r['order_ref']) and (not r.get('currency') or r['currency']==o['currency'])]
   if len(matches)==1:
    o=matches[0];note=f"按原 SO {r['order_ref']} 与已确认客户名称重新匹配，只有一个同客户同币种销售订单；未使用近似姓名或金额猜测。";self.change(r['id'],{'order_id':o['id'],'currency':r.get('currency') or o['currency']},note,'unique_order_link');self.resolve(self.pending(r['id'],'unmatched_order'),note,'unique_order_link')
  for i in list(self.pending(code='unmatched_order')):
   rid=i['record_id'];r=self.rs.get(rid)
   if not r or r['duplicate_of']:continue
   if r.get('date') and r['date']<'2026-08-01' and not any(o['kind']=='order' and norm(o.get('ref'))==norm(r.get('order_ref')) for o in self.rs.values()):
    note=f"这笔 {r['date']} 的原客户历史流水早于本次销售订单表的起始日 2026-08-01，原销售表未提供此 SO。保留历史流水及原单号，不生成虚构订单；缺单价等独立问题仍保留。";self.resolve([i],note,'pre_coverage_historical_ledger')
  # Distinct approved OA identifiers disambiguate one reused SO.
  self.refresh()
  for i in list(self.pending(code='duplicate_so')):
   r=self.rs[i['record_id']];related=jload(i['related']);peers=[self.rs[x] for x in related if x in self.rs]
   if r.get('oa') and peers and all(o.get('oa') and o['oa']!=r['oa'] and o['customer_id']!=r['customer_id'] for o in peers):
    note=f"同 SO {r['ref']} 但客户与 OA 明确不同（本条 OA {r['oa']}）。按客户+SO+OA 保留为独立订单，仍禁止仅凭 SO 跨客户分配。";self.resolve([i],note,'distinct_oa_documents')
  for i in list(self.pending(code='missing_formula')):
   note='原收款/出库联动公式缺失。网站已从原始收款分配与出库明细单独重算，原单元格空值与结果并列保留；未分配不等于实收为零。业务字段与单号等问题由独立核对项继续跟踪。';self.resolve([i],note,'independent_web_calculation')
  for i in list(self.pending(code='formula_error')):
   note='原表错误公式已保留在原表追溯中，不把错误值或 IFERROR 后的零当作新业务事实。网站订单、收款分配及出库数量从原始明细独立计算。原 Excel 未改写；原报表不作为实时业务账。';self.resolve([i],note,'isolate_broken_source_formulas')
  # One row contains only a stray date, without document, customer or amount.
  for i in list(self.pending(code='incomplete_receipt')):
   r=self.rs[i['record_id']];raw=self.row(r)
   substantive=[c for c in 'BCDEFGHIJKLM' if self.v(raw,c) not in [None,'']]
   if not substantive:
    note='原收款行仅有一个日期，客户、单据、币种、金额、备注均空白，没有可记账的业务内容。作为空白模板残留排除，保留整行原档。';self.change(r['id'],{'state':'excluded'},note,'date_only_template_row');self.resolve([i],note,'date_only_template_row')
  # Mark representation-only errors resolved before restoring confirmation.
  self.refresh()
  blocking={'incomplete_receipt','currency_mismatch','incomplete_ledger','missing_price','stock_status','incomplete_shipment','ledger_currency','two_amounts','possible_duplicate','source_check','shipment_currency','legacy_amount_column','warehouse_pending','receipt_clearance','conflicting_order_notes'}
  for r in list(self.rs.values()):
   codes=set(i['code'] for i in self.pending(r['id']))&blocking
   if r['state']=='confirmed' and not r['duplicate_of'] and codes:
    note='合并来源后仍有独立的业务冲突未解决，暂停计入确认金额与出库，避免将“已消除重复”误当成“金额已核实”。';self.change(r['id'],{'state':'review'},note,'remaining_source_conflict')
   elif r['state']=='review' and not r['duplicate_of'] and not codes:
    note='本条阻塞确认的提示均已按原表证据消除；保留仍需补充的非阻塞资料提示。';self.change(r['id'],{'state':'confirmed'},note,'source_issues_cleared')
  self.refresh()
  for i in list(self.pending(code='unmatched_allocation')):
   r=self.rs.get(i['record_id'])
   if not r or r['duplicate_of'] or r['state']!='confirmed' or dec(r.get('amount')) is None:continue
   srcs=[src for src in r['sources'] if src['sheet']=='💵 collection']
   if len(srcs)!=1:continue
   src=srcs[0];raw=self.ss[src['sheet_id']]['rows'][str(src['row'])];proposed=[]
   for rc,ac in [('O','P'),('Q','R'),('S','T'),('U','V'),('W','X')]:
    ref=self.v(raw,rc);val=dec(self.v(raw,ac))
    if not ref or val is None or val<=0:continue
    orders=[o for o in self.rs.values() if o['kind']=='order' and not o['duplicate_of'] and o['customer_id']==r['customer_id'] and o['currency']==r['currency'] and norm(o.get('ref'))==norm(ref)]
    if len(orders)!=1:proposed=[];break
    proposed.append((orders[0],val,rc))
   if not proposed:continue
   used=sum((dec(x[0]) for x in self.db.execute("SELECT amount FROM allocations WHERE receipt_id=? AND state='confirmed'",(r['id'],))),Decimal(0))
   residuals=set()
   for evidence in r['sources']:
    row=self.ss[evidence['sheet_id']]['rows'][str(evidence['row'])]
    for col in ['K','L','M']:
     m=re.search(r'Unallocated:\s*([\d,]+(?:\.\d+)?)',str(self.v(row,col) or ''))
     if m:residuals.add(dec(m[1].replace(',','')))
   note='原收款明确的订单分配槽位在客户排版/简称修正后，可以唯一匹配同客户同币种订单。'
   if len(proposed)==1 and used==0 and len(residuals)==1:
    residual=next(iter(residuals));allocated=dec(r['amount'])-residual;o,val,slot=proposed[0]
    if residual>=0 and allocated>0 and allocated==dec(o['amount']) and val==dec(r['amount']):
     proposed=[(o,allocated,slot)];note+=f"客户流水 ERP 备注明确未核销 {residual}，收款 {r['amount']} 减此余额正好等于订单应收 {o['amount']}，仅恢复 {allocated}，余款保留未分配。"
   missing=[(o,val,slot) for o,val,slot in proposed if not self.db.execute("SELECT 1 FROM allocations WHERE receipt_id=? AND order_id=? AND amount=? AND state='confirmed'",(r['id'],o['id'],amount(val))).fetchone()]
   if used+sum((v for o,v,slot in missing),Decimal(0))>dec(r['amount']):continue
   for o,val,slot in missing:
    ident='a-review-slot-'+r['id']+'-'+slot;self.db.execute('INSERT OR IGNORE INTO allocations VALUES(?,?,?,?,?,?,?)',(ident,r['id'],o['id'],amount(val),r['currency'],'confirmed',jdump({'source':'原表明确分配经客户名称修复','slot':slot,'note':note})));self.s.audit('source_allocation_repair',ident,{},dict(receipt_id=r['id'],order_id=o['id'],amount=amount(val)),note);self.log.append({'kind':'allocation','rule':'explicit_named_allocation','record_id':r['id'],'amount':amount(val),'note':note})
   self.resolve([i],note,'explicit_named_allocation')
  self.refresh()
  # Rebuild main allocations only for corrected wrong-column rows and the
  # broken P1062 formula, using the original explicit O allocation reference.
  row1062='d-cc4357ddd0a0ac082fc3:s1:r1062';self.changed_receipts.add(row1062)
  for sourceid in sorted(self.changed_receipts):
   original=self.rs.get(sourceid)
   if not original:continue
   r=self.rs[self.root_record(sourceid)];raw=self.row(original);ref=self.v(raw,'O')
   if not ref or r['state']!='confirmed' or r['kind']!='receipt':continue
   matches=[o for o in self.rs.values() if o['kind']=='order' and not o['duplicate_of'] and o['state']!='excluded' and o['customer_id']==r['customer_id'] and o['currency']==r['currency'] and norm(o.get('ref'))==norm(ref)]
   if len(matches)!=1:continue
   if self.db.execute("SELECT 1 FROM allocations WHERE receipt_id=? AND order_id=? AND state!='revoked'",(r['id'],matches[0]['id'])).fetchone():continue
   used=sum((dec(x[0]) for x in self.db.execute("SELECT amount FROM allocations WHERE receipt_id=? AND state='confirmed'",(r['id'],))),Decimal(0));value=(dec(r.get('amount')) or Decimal(0))-used
   if value<=0:continue
   ident='a-review-'+sourceid;note=f"原收款表 O 栏明确关联 {ref}；修正错列金额/失效 P 公式后，按原公式的剩余收款金额 {amount(value)} {r['currency']} 恢复此分配。仅匹配同客户同币种唯一订单。"
   self.db.execute('INSERT OR IGNORE INTO allocations VALUES(?,?,?,?,?,?,?)',(ident,r['id'],matches[0]['id'],amount(value),r['currency'],'confirmed',jdump({'source':'原表明确分配经证据修复','source_record':sourceid,'note':note})));self.s.audit('source_allocation_repair',ident,{},dict(receipt_id=r['id'],order_id=matches[0]['id'],amount=amount(value)),note);self.log.append({'kind':'allocation','rule':'explicit_allocation_repair','record_id':r['id'],'amount':amount(value),'note':note})
  self.refresh();final=self.s.review_list();resolved=[i for i in self.initial if not any(x['id']==i['id'] for x in final)];new=[i for i in final if i['id'] not in self.initial_ids]
  return {'before':len(self.initial),'resolved_original':len(resolved),'remaining_original':len(self.initial)-len(resolved),'new_pending':len(new),'after':len(final),'groups':[{'key':k,'title':title,'before':sum(group_for(i['code'])==k for i in self.initial),'resolved':sum(group_for(i['code'])==k for i in resolved),'remaining':sum(group_for(i['code'])==k for i in final),'new':sum(group_for(i['code'])==k for i in new)} for k,(title,codes) in GROUPS.items()],'rules':dict(collections.Counter(x['rule'] for x in self.log)),'actions':self.log}
