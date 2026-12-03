"""Field-level, currency-separated views for the customer/order workbench."""
from __future__ import annotations
import collections,datetime as dt
from decimal import Decimal
from domain import dec,amount,norm,jload
from workspace_policy import order_key,quote_lines,VERSION,PAYMENT_ISSUES
Z=Decimal(0)

def rep_name(value):
 v=str(value or '').strip()
 return 'Chris' if norm(v) in ['CHRIS','MR.CHRIS','MR. CHRIS'] else v.title() if v else None

def workspace(s):
 with s.lock:
  if getattr(s,'workspace_cache',None) is not None:return s.workspace_cache
  snap=s.snapshot();records=snap['records'];pending=[i for i in snap['issues'] if i['status']=='pending'];byissue=collections.defaultdict(list)
  for i in pending:
   if i['record_id']:byissue[i['record_id']].append(i)
  customers={c['id']:{'id':c['id'],'name':c['name'],'aliases':[x['name'] for x in snap['customers'].values() if s.root_customer(x['id'])==c['id'] and x['id']!=c['id']],'orders_count':c['orders_count'],'originals':c['originals']} for c in snap['customers'].values() if not c['merged_into'] and not c.get('agent_hidden') and not c.get('business_rule_hidden')}
  from business_memory import rules
  for rule in rules(s,True):
   if rule['kind']=='customer' and rule['target_id'] in customers:customers[rule['target_id']]['aliases'].append(rule['alias'])
  active=[r for r in records.values() if not r['duplicate_of'] and r['state']!='excluded'];orders={r['id']:dict(r) for r in active if r['kind']=='order'};byref=collections.defaultdict(list)
  for o in orders.values():byref[order_key(o.get('ref'))].append(o)
  tasks={};missing_prices=[]
  def task(r,problems,fields=None,priority='normal',action=None,issue_ids=None):
   ident='task-'+r['id'];t=tasks.setdefault(ident,{'id':ident,'record_id':r['id'],'customer_id':r['customer_id'],'customer_name':r['customer_name'],'ref':r.get('ref') or r.get('order_ref'),'kind':r['kind'],'problems':[],'fields':[],'issue_ids':[],'priority':priority,'action':action or '补充原单或凭证后，在对应记录中修正。','sources':r['sources']})
   t['problems']=list(dict.fromkeys(t['problems']+problems));t['fields']=list(dict.fromkeys(t['fields']+(fields or [])));t['issue_ids']=list(dict.fromkeys(t['issue_ids']+(issue_ids or [])))
   if priority=='high':t['priority']='high'
   return t
  for i in pending:
   r=records.get(i['record_id'])
   if not r or r['duplicate_of'] or r['state']=='excluded' or i['code'] in (PAYMENT_ISSUES|{'customer_alias'}):continue
   if i['code'] in ['unpriced_shipment','missing_price','unpriced_after_review']:
    missing_prices.append(r['id']);continue
   fields=[];priority='normal'
   if i['code'] in ['currency_mismatch','ledger_currency','two_amounts','shipment_currency','conflicting_order_notes','allocation_cap','order_amount_missing']:fields=['金额 / 币种'];priority='high'
   elif i['code']=='quantity_mismatch':fields=['总数量'];priority='high'
   elif i['code'] in ['duplicate_so','order_identifier','missing_order_ref']:fields=['订单归属'];priority='high'
   elif i['code']=='unknown_order_customer':fields=['客户'];priority='high'
   elif i['code']=='missing_order_rep':fields=['销售员']
   elif i['code'] in ['warehouse_pending','stock_status']:fields=['实际出库状态']
   elif i['code'] in ['unmatched_order','unmatched_allocation']:fields=['订单归属']
   elif i['code']=='agent_missing_order':fields=['ERP订单来源']
   elif i['code']=='agent_unassigned':fields=['客户 / 单号'];priority='high'
   elif i['code']=='possible_duplicate':fields=['重复计数'];priority='high'
   else:
    if not r.get('date'):fields.append('日期')
    if r.get('amount') is None:fields.append('金额')
    if not fields:fields=['原表差异'];priority='high'
   task(r,[i['title']],fields,priority,issue_ids=[i['id']])
  transaction_rows=[]
  for r in active:
   if r['kind'] not in ['receipt','shipment']:continue
   codes={i['code'] for i in byissue[r['id']]};valid=r['state']=='confirmed';val=dec(r.get('amount')) if valid else None
   if codes&{'currency_mismatch','ledger_currency','two_amounts','shipment_currency','conflicting_order_notes'}:val=None
   if r['kind']=='receipt' and (codes&{'possible_duplicate','source_check'} or r.get('currency') not in ['USD','UGX']):val=None
   related_orders=[o for o in orders.values() if o['id']==r.get('order_id')]
   reps=sorted({rep_name(o.get('rep')) for o in related_orders if rep_name(o.get('rep'))}|({rep_name(r.get('rep'))} if r.get('rep') else set()))
   row={k:r.get(k) for k in ['id','kind','customer_id','customer_name','date','ref','order_ref','currency','model','qty','price','notes','flag','stock_status','state','order_id','truck','method','verified','recorder','location','sources','data_check','warehouse_reason','addition','deduplicated_messages','agent_basis','agent_evidence_ids']}
   row.update(amount=amount(val),reported_amount=r.get('amount'),confirmed_qty=r.get('qty') if valid else None,rep=' / '.join(reps) or None,order_refs=list(dict.fromkeys(o.get('ref') for o in related_orders)),has_problem=r['id'] in byissue and bool(byissue[r['id']]))
   if r['kind']=='receipt':row['receipt_status']='received'
   row['search']=' '.join(str(x or '') for x in [r['customer_name'],*customers.get(r['customer_id'],{}).get('aliases',[]),r.get('ref'),r.get('order_ref'),*row['order_refs'],row['rep'],r.get('oa'),r.get('truck'),r.get('model')])
   transaction_rows.append(row)
  tr={r['id']:r for r in transaction_rows};splits=[dict(x) for x in s.db.execute("SELECT * FROM shipment_allocations WHERE state='confirmed'")]
  result_orders=[]
  for raw in orders.values():
   codes={i['code'] for i in byissue[raw['id']]};o={k:raw.get(k) for k in ['id','customer_id','customer_name','ref','original_ref','date','currency','amount','qty','oa','notes','payment_type','state','sources','recorded_qty','original_ship_state','import_profile','customer_code','customer_phone','new_customer_name','warehouse','tax','approval','approval_versions']};o['rep']=rep_name(raw.get('rep'));o['raw_amount']=raw.get('original_amount',raw.get('amount'));o['raw_qty']=raw.get('qty')
   if 'conflicting_order_notes' in codes:o['amount']=None
   if 'quantity_mismatch' in codes:o['qty']=None
   if 'unknown_order_customer' in codes:o['customer_display']=None
   else:o['customer_display']=o['customer_name']
   o.update(payment_status='paid',payment_label='已收齐')
   own_splits=[a for a in splits if a['order_id']==o['id']];split_ids={a['shipment_id'] for a in splits};ships=[r for r in active if r['kind']=='shipment' and r.get('order_id')==o['id'] and r['id'] not in split_ids];confirmed=[r for r in ships if tr[r['id']]['confirmed_qty'] is not None];waiting=[r for r in ships if tr[r['id']]['confirmed_qty'] is None];lines=[];out_qty=Z
   for line in raw.get('lines',[]):
    q=sum((dec(r['qty']) or Z for r in confirmed if norm(r.get('model'))==norm(line['model'])),Z)+sum((dec(a['qty']) for a in own_splits if norm(a['model'])==norm(line['model']) and tr.get(a['shipment_id'],{}).get('confirmed_qty') is not None),Z);out_qty+=q
    lines.append(dict(line,shipped=str(q),remaining=str(max(Z,(dec(line['qty']) or Z)-q)),over=str(max(Z,q-(dec(line['qty']) or Z)))))
   unknown_model=[r for r in confirmed if norm(r.get('model')) not in {norm(x['model']) for x in lines}]
   if unknown_model:task(raw,['关联出库型号不在订单商品明细中。'],['出库归属'],'high')
   ship_problem=bool(waiting or unknown_model or codes&{'quantity_mismatch','duplicate_so'});priced=[r for r in confirmed if tr[r['id']]['amount'] is not None and r.get('currency')==o['currency']];known_value=sum((dec(r['amount']) for r in priced),Z)
   for a in own_splits:
    r=tr.get(a['shipment_id'])
    if r and r['confirmed_qty'] is not None and r.get('price') is not None:known_value+=dec(a['qty'])*dec(r['price'])
   missing=sum(tr[r['id']]['amount'] is None for r in confirmed)
   o.update(lines=lines,shipped=str(out_qty) if not ship_problem else None,known_shipped=str(out_qty),remaining=str(sum((dec(l['remaining']) for l in lines),Z)) if o['qty'] is not None and not ship_problem else None,out_value=amount(known_value) if not (missing or ship_problem) else None,known_out_value=amount(known_value),unpriced=missing,ship_state='出库待确认' if ship_problem else '未见出库记录' if out_qty==0 else '部分出库' if any(dec(l['remaining'])>0 for l in lines) else '已出齐',shipment_ids=[r['id'] for r in ships]+[a['shipment_id'] for a in own_splits],splits=own_splits,problem_fields=list(dict.fromkeys(f for t in tasks.values() if t['record_id']==o['id'] for f in t['fields'])))
   if missing:o['problem_fields'].append('出库货值')
   if ship_problem:o['problem_fields'].append('出库总量')
   resolution=raw.get('agent_resolution')
   if resolution:
    o['agent_resolution']=resolution;o['agent_step_id']=raw.get('agent_step_id');o['evidence_label']={'erp':'ERP 依据','warehouse':'仓库确认','mixed':'综合核对','unknown':'依据不足'}.get(resolution['basis'],'综合核对')
    if resolution['status'] in ['unknown','review']:
     o.update(shipped=None,remaining=None,out_value=None,ship_state='出库情况未知' if resolution['status']=='unknown' else '出库待核对')
    elif resolution['status']=='held':o.update(ship_state='已装车 · 待放行')
    elif resolution['status']=='complete' and not ship_problem:
     o.update(out_value=o['amount'],known_out_value=o['amount'],unpriced=0)
     o['problem_fields']=[f for f in o['problem_fields'] if f!='出库货值']
   elif out_qty==0 and not ships:
    o.update(shipped=None,remaining=None,out_value=None,ship_state='未见出库依据')
   o['search']=' '.join(str(x or '') for x in [o['customer_name'],*customers.get(o['customer_id'],{}).get('aliases',[]),o.get('ref'),o.get('original_ref'),o.get('oa'),o['rep'],o.get('customer_code'),*[l['model']+' '+str(l.get('code') or '') for l in lines]])
   result_orders.append(o)
  # Complete customer folders, including customers with historical ledger only.
  for c in customers.values():
   own=[o for o in result_orders if o['customer_id']==c['id']];transactions=[r for r in transaction_rows if r['customer_id']==c['id']]
   c.update(orders_count=len(own),reps=sorted({o['rep'] for o in own if o['rep']}),latest=max((x['date'] for x in own+transactions if x.get('date')),default=None),transaction_count=len(transactions),task_count=sum(t['customer_id']==c['id'] for t in tasks.values()))
   c['search']=' '.join([c['name'],*c['aliases'],*c['reps'],*[o['search'] for o in own],*[r['search'] for r in transactions]])
  taskrows=sorted(tasks.values(),key=lambda t:(t['priority']!='high',t['customer_name'],t.get('ref') or ''))
  price_ids=sorted(set(missing_prices))
  if price_ids:taskrows.append({'id':'bulk-prices','kind':'prices','title':'补齐尚无依据的出库单价','priority':'normal','record_ids':price_ids,'count':len(price_ids),'problems':['这些出库缺少可验证的单价。已确认的数量正常展示，货值留空。'],'action':'补充对应订单明细价格或这批货的原始货值凭证。','fields':['出库货值'],'issue_ids':[]})
  order_price_ids=[o['id'] for o in result_orders if o.get('import_profile')!='erp_selected' and any(l.get('price') is None and dec(l['qty'])>0 for l in o['lines'])]
  if order_price_ids:taskrows.append({'id':'bulk-order-prices','kind':'order_prices','title':'补齐多规格订单的商品单价','priority':'normal','record_ids':order_price_ids,'count':len(order_price_ids),'problems':['订单总金额保留，但原表没有足够依据拆出各规格单价。商品单价与相应批次货值继续留空。'],'action':'提供这些订单的商品明细价格，再在订单信息中填写。','fields':['商品单价'],'issue_ids':[]})
  from todo_explanations import enrich
  taskrows=enrich(s,taskrows,records,pending)
  from business_insights import enrich_tasks
  taskrows=enrich_tasks(taskrows)
  dates=[o['date'] for o in result_orders if o.get('date')] or [r['date'] for r in transaction_rows if r.get('date')];period={'start':min(dates) if dates else None,'end':max(dates) if dates else None}
  summary=[]
  for cur in ['UGX','USD']:
   oo=[o for o in result_orders if o['currency']==cur];rr=[r for r in transaction_rows if r['currency']==cur and r['kind']=='receipt' and (not r.get('date') or period['start']<=r['date']<=period['end'])];ww=[r for r in transaction_rows if r['currency']==cur and r['kind']=='shipment' and (not r.get('date') or period['start']<=r['date']<=period['end'])];known_o=[o for o in oo if o['amount'] is not None];known_r=[r for r in rr if r['amount'] is not None and r.get('date')];known_w=[r for r in ww if r['amount'] is not None and r.get('date')]
   summary.append({'currency':cur,'orders':len(oo),'sales':amount(sum((dec(o['amount']) for o in known_o),Z)),'sales_missing':len(oo)-len(known_o),'received':amount(sum((dec(r['amount']) for r in known_r),Z)),'receipts_missing':len(rr)-len(known_r),'out_value':amount(sum((dec(r['amount']) for r in known_w),Z)),'out_value_missing':sum(r['amount'] is None and r['confirmed_qty'] is not None for r in ww),'shipped':str(sum((dec(r['confirmed_qty']) or Z for r in ww),Z)),'pending_release':sum(r['confirmed_qty'] is None for r in ww)})
  versions=[jload(x[0]) for x in s.db.execute('SELECT value FROM workspace_meta WHERE key=?',(VERSION,))]
  generation=s.db.execute("SELECT value FROM workspace_meta WHERE key='workspace_generation'").fetchone()
  data={'generation':generation[0] if generation else 'initial','payment_mode':'all_paid','orders':result_orders,'customers':sorted(customers.values(),key=lambda c:(-c['orders_count'],c['name'])),'transactions':sorted(transaction_rows,key=lambda r:r.get('date') or '',reverse=True),'todos':taskrows,'summary':summary,'period':period,'corrections':versions[-1] if versions else {},'counts':{'orders':len(result_orders),'customers':len(customers),'receipts':sum(r['kind']=='receipt' for r in transaction_rows),'shipments':sum(r['kind']=='shipment' for r in transaction_rows),'todos':len(taskrows),'price_gaps':len(price_ids),'source_issues':len(pending)}}
  s.workspace_cache=data;return data
