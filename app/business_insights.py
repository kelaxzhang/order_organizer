"""Explainable customer trends, local follow-up records, and source timelines."""
from __future__ import annotations
import collections,datetime as dt,statistics,uuid
from decimal import Decimal
from domain import NOW,dec,amount,jdump,jload

def today():return dt.datetime.now(dt.timezone(dt.timedelta(hours=8))).date()
def date(value):
 try:return dt.date.fromisoformat(str(value or '')[:10])
 except ValueError:return None

def init(s):
 s.db.execute('CREATE TABLE IF NOT EXISTS customer_followups(id TEXT PRIMARY KEY,customer_id TEXT,contact_date TEXT,next_date TEXT,outcome TEXT,note TEXT,created TEXT,state TEXT)');s.db.commit()

def followups(s,cid=None):
 if not s.db.execute("SELECT 1 FROM sqlite_master WHERE name='customer_followups'").fetchone():return []
 result=[]
 for row in s.db.execute('SELECT * FROM customer_followups ORDER BY created DESC,rowid DESC'):
  r=dict(row);r['customer_id']=s.root_customer(r['customer_id'])
  if cid is None or r['customer_id']==s.root_customer(cid):result.append(r)
 return result

def save_followup(s,data):
 with s.lock:
  init(s)
  if data.get('undo'):
   r=s.db.execute('SELECT * FROM customer_followups WHERE id=?',(data['undo'],)).fetchone()
   if not r or r['state']!='active':raise ValueError('联系记录已撤回或不存在')
   s.db.execute("UPDATE customer_followups SET state='undone' WHERE id=?",(r['id'],));s.db.commit();return {'undone':r['id']}
  cid=s.root_customer(str(data.get('customer_id') or ''))
  if not s.db.execute('SELECT 1 FROM customers WHERE id=?',(cid,)).fetchone():raise ValueError('客户不存在，请刷新后重试')
  contact=date(data.get('contact_date'));nextday=date(data.get('next_date'));outcome=data.get('outcome','已联系');note=str(data.get('note') or '').strip()
  if not contact or contact>today():raise ValueError('请填写有效的联系日期，不能晚于今天')
  if data.get('next_date') and not nextday:raise ValueError('下次跟进日期无效')
  if nextday and nextday<contact:raise ValueError('下次跟进日期不能早于本次联系日期')
  if outcome not in ['已联系','待回复','已约定下单','暂缓跟进']:raise ValueError('请选择联系结果')
  if not note or len(note)>2000:raise ValueError('请填写联系说明，最多2000字')
  row=dict(id='follow-'+uuid.uuid4().hex,customer_id=cid,contact_date=contact.isoformat(),next_date=nextday.isoformat() if nextday else None,outcome=outcome,note=note,created=NOW(),state='active')
  s.db.execute('INSERT INTO customer_followups VALUES(?,?,?,?,?,?,?,?)',tuple(row.values()));s.db.commit();return row

def task_plan(t):
 text='；'.join(t.get('problems',[]));fields=t.get('fields',[]);ref=t.get('ref') or '该批货物'
 if '客户' in fields or '单号' in fields and not t.get('ref'):
  owner='仓库记录员';missing='客户名称或对应销售单号';steps=['按原文中的日期、车牌和货物定位装车人。','补充客户或单号后重新核对，不按相近数量猜配订单。'];category='缺归属资料'
 elif 'ERP' in text and ('没有这个单号' in text or '没有此单号' in text) or 'ERP订单来源' in fields:
  owner='销售文员';missing=f'{ref} 对应的 ERP 订单资料';steps=['在 ERP 按完整单号及客户查询，检查导出时间范围。','补导对应订单；已有仓库实际数量继续保留，避免再次增加一笔出库。'];category='缺订单资料'
 elif any(x in text for x in ['放行','hold','暂扣']):
  owner='仓库文员 / 放行负责人';missing='差额货物的装完记录及本单明确放行依据';steps=['对照逐型号订单数量和本车实际装货，确认是否仍有待装差额。','查询本单后续明确放行记录；仅有 Finished loading 不解除暂扣。'];category='数量与放行'
 elif any(x in text for x in ['差额','尚差','订购','冲突']):
  owner='销售文员 / 仓库文员';missing='冲突字段的实际装货凭证或更正说明';steps=['对照原表列出的两个具体数值及来源。','确认实物数量后补充原始凭证；不能只用“全部出库”覆盖数量差额。'];category='实际差额'
 elif any(x in text for x in ['单价','货值','金额']):
  owner='销售文员';missing='对应订单的价格或货值依据';steps=['补充原始订单或商品价格明细。','在记录中填写可核实的价格，未知金额继续留空。'];category='缺价格依据'
 else:
  owner='对应资料经办人';missing='原表中标明的缺失字段或相互冲突的凭证';steps=[t.get('action') or '补充原始凭证后重新核对。'];category='资料核实'
 return {'category':category,'owner':owner,'problem':text,'missing':missing,'steps':steps,'request_text':f'请核实 {ref}：{text} 请补充{missing}，并注明原始记录日期。','confidence':'需要原始凭证确认' if t.get('priority')=='high' else '可以补资料后自动重核'}

def enrich_tasks(tasks):
 for t in tasks:t['handling']=task_plan(t)
 return tasks

def series(orders,start,end,coverage,granularity='day'):
 buckets={};cursor=start
 while cursor<=end:
  key=cursor.isoformat() if granularity=='day' else (cursor-dt.timedelta(days=cursor.weekday())).isoformat() if granularity=='week' else cursor.replace(day=1).isoformat()
  b=buckets.setdefault(key,{'date':key,'start':cursor.isoformat(),'end':cursor.isoformat(),'observed':False,'order_ids':[],'count':0,'qty':Decimal(0),'qty_missing':0,'amounts':{},'amount_missing':0})
  b['end']=cursor.isoformat();b['observed']|=bool(coverage[0] and coverage[0]<=cursor<=coverage[1]);cursor+=dt.timedelta(days=1)
 for o in orders:
  day=date(o.get('date'))
  if not day or not start<=day<=end:continue
  key=day.isoformat() if granularity=='day' else (day-dt.timedelta(days=day.weekday())).isoformat() if granularity=='week' else day.replace(day=1).isoformat();b=buckets[key];b['count']+=1;b['order_ids'].append(o['id']);q=dec(o.get('qty'))
  if q is None:b['qty_missing']+=1
  else:b['qty']+=q
  value=dec(o.get('amount'));cur=o.get('currency')
  if value is not None and cur:b['amounts'][cur]=b['amounts'].get(cur,Decimal(0))+value
  else:b['amount_missing']+=1
 result=[]
 for b in buckets.values():
  b['amounts']={c:amount(v) for c,v in b['amounts'].items()};b['qty']=str(b['qty']) if b['observed'] and not b['qty_missing'] else None
  if not b['observed']:b['count']=None
  result.append(b)
 return result

def analyze(workbench,as_of=None,contacts=None):
 asof=date(as_of) if as_of else today()
 if not asof:raise ValueError('分析日期无效')
 allorders=[o for o in workbench['orders'] if date(o.get('date')) and date(o['date'])<=asof];dates=[date(o['date']) for o in allorders];first=min(dates) if dates else None;last=max(dates) if dates else None;span=(last-first).days+1 if first else 0
 rawcontacts=contacts or [];customers=[];lookback=asof-dt.timedelta(days=55)
 for c in workbench['customers']:
  own=sorted([o for o in allorders if o['customer_id']==c['id']],key=lambda o:(o['date'],o['id']));days=sorted({date(o['date']) for o in own});intervals=[(b-a).days for a,b in zip(days,days[1:])];cadence=round(statistics.median(intervals),1) if intervals else None
  stable=len(days)>=3 and span>=14 and (days[-1]-days[0]).days>=max(14,2*(cadence or 0))
  latest=days[-1] if days else None;silence=(asof-latest).days if latest else None;nextorder=latest+dt.timedelta(days=round(cadence)) if stable else None
  older=[];recent=[];comparison=None
  if last and first<=last-dt.timedelta(days=55):
   recent=[o for o in own if last-dt.timedelta(days=27)<=date(o['date'])<=last];older=[o for o in own if last-dt.timedelta(days=55)<=date(o['date'])<last-dt.timedelta(days=27)]
   def total(rows):return sum((dec(o['qty']) for o in rows),Decimal(0)) if rows and all(dec(o.get('qty')) is not None for o in rows) else None
   a=total(older);b=total(recent);comparison={'window_days':28,'end':last.isoformat(),'previous_count':len(older),'recent_count':len(recent),'previous_qty':str(a) if a is not None else None,'recent_qty':str(b) if b is not None else None,'qty_change':round(float((b-a)/a)*100,1) if a is not None and a>0 and b is not None else None}
  contact=next((r for r in rawcontacts if r['customer_id']==c['id'] and r['state']=='active'),None);due=date(contact.get('next_date')) if contact else None
  tasks=[t for t in workbench['todos'] if t.get('customer_id')==c['id']];high=[t for t in tasks if t.get('priority')=='high'];status='observe';priority=5;reasons=[];action='继续积累不同日期的订单，再判断固定下单周期。'
  if not own:status='no_orders';reasons=['当前只有流水或仓库资料，没有可分析的销售订单。'];action='先补入该客户的历史销售订单。'
  elif not stable:reasons=[f'已导入 {len(own)} 笔订单、{len(days)} 个下单日期；尚不足以确定惯常周期。']
  else:status='regular';priority=4;reasons=[f'历史下单间隔中位数约 {cadence:g} 天，距末次下单 {silence} 天。'];action='按既有周期观察，并及时补入新订单。'
  declining=bool(comparison and len(older)>=2 and len({o['date'] for o in older})>=2 and (len(recent)<=len(older)*.7 or comparison['qty_change'] is not None and comparison['qty_change']<=-30))
  overdue=bool(stable and silence>cadence*1.5 and silence-cadence>=3)
  if declining:status='declining';priority=2;reasons=[f'截至 {last} 的近28天 {len(recent)} 单，前28天 {len(older)} 单。'+(f" 数量变化 {comparison['qty_change']:+g}%。" if comparison['qty_change'] is not None else ' 数量资料不完整，不计算降幅。')];action='了解近期需求或采购节奏变化；先核实有无新单未导入。'
  if overdue:
   status='due';priority=2;reasons=[f'历史间隔约 {cadence:g} 天，距上次下单 {silence} 天，已超过惯常周期。'];action='确认客户是否已有新单，再询问下一批采购计划。'
   if last and nextorder>last and (asof-last).days>2:status='data_gap';priority=3;reasons.append(f'订单资料仅到 {last}；之后的缺口不能当作客户未下单。');action='先导入新订单，或询问销售员是否有尚未录入的订单。'
  if contact and contact['outcome']=='暂缓跟进':status='paused';priority=7;reasons=[f"已于 {contact['contact_date']} 人工暂缓跟进。"]
  elif due:
   if due<=asof:status='due';priority=1;reasons=[f'已约定 {due} 跟进'+('，目前已到期。' if due==asof else '，目前已逾期。')];action='按上次联系记录继续跟进，并记录本次结果。'
   else:status='scheduled';priority=6;reasons=[f'已安排 {due} 再联系。'];action='到约定日期再联系，可查看上次沟通说明。'
  if tasks:
   reasons.append(f'另有 {len(tasks)} 项业务资料需要处理。')
   if high:status='urgent';priority=0;action='先核实交付或数量问题，再讨论后续采购。';reasons.insert(0,high[0]['problems'][0])
   elif not own or status=='observe':status='data_gap';priority=3;action='向销售文员补齐订单资料后再判断采购变化。';reasons.insert(0,tasks[0]['problems'][0])
  labels={'urgent':'先核实交付','due':'需要跟进','declining':'下单减少','data_gap':'先补资料','observe':'历史待观察','no_orders':'暂无下单历史','regular':'按周期观察','scheduled':'已安排联系','paused':'暂缓跟进'}
  customers.append({'id':c['id'],'name':c['name'],'aliases':c.get('aliases',[]),'reps':c.get('reps',[]),'search':c.get('search',c['name']),'order_count':len(own),'dated_orders':len(days),'first_order':days[0].isoformat() if days else None,'last_order':latest.isoformat() if latest else None,'days_since_order':silence,'cadence_days':cadence,'cadence_reliable':stable,'expected_next_order':nextorder.isoformat() if nextorder else None,'status':status,'label':labels[status],'priority':priority,'reasons':reasons,'action':action,'comparison':comparison,'task_ids':[t['id'] for t in tasks],'last_contact':contact,'contact_history':[r for r in rawcontacts if r['customer_id']==c['id']],'orders':[{'id':o['id'],'ref':o['ref'],'date':o['date'],'qty':o['qty'],'currency':o['currency'],'amount':o['amount']} for o in own],
   'series':{g:series(own,lookback,asof,(first,last),g) for g in ['day','week','month']}})
 customers.sort(key=lambda c:(c['priority'],-(c['days_since_order'] or 0),c['name']))
 return {'as_of':asof.isoformat(),'coverage':{'start':first.isoformat() if first else None,'end':last.isoformat() if last else None,'days':span,'gap_days':(asof-last).days if last else None},'customers':customers,'counts':dict(collections.Counter(c['status'] for c in customers)),'method':'周期至少需要3个不同下单日及14天历史；取间隔中位数。超过1.5倍周期且至少晚3天时提示核实。趋势比较两个完整28天窗口；次数或数量减少30%时提示。资料缺口不按零下单处理；金额按原币种分开。','undated_orders':sum(not date(o.get('date')) for o in workbench['orders'])}

def customer_insights(s,as_of=None):
 from workspace_engine import workspace
 from followup_agent import overlay
 with s.lock:return overlay(s,analyze(workspace(s),as_of,followups(s)))

def order_timeline(s,ident):
 from agent_evidence import EvidenceIndex
 with s.lock:
  ix=EvidenceIndex(s)
  if ident not in ix.orders:raise ValueError('销售订单不存在')
  o=ix.orders[ident];bundle=ix.bundle(ident);result=[]
  result.append({'id':'order-'+ident,'timestamp':o.get('date'),'kind':'order','label':'销售订单','text':f"{o['ref']} · {o['customer_name']} · 订购 {o.get('qty') or '待核实'} 件",'sources':o['sources']})
  for n,c in enumerate(bundle['erp']['comments']):result.append({'id':f'approval-{n}','timestamp':c.get('timestamp'),'kind':'release' if 'stock out' in c['text'].lower() else 'approval','label':'ERP 出库登记' if 'stock out' in c['text'].lower() else 'ERP 审批备注','text':c['text'],'sources':bundle['erp']['sources']})
  for e in bundle['warehouse_events']:
   kind='hold' if e.get('hold') else 'release' if e.get('released') else 'addition' if e.get('addition') else 'loaded' if e.get('actual') else 'instruction'
   labels={'hold':'装货 / 暂不放行','release':'明确放行','addition':'追加装货','loaded':'装货确认','instruction':'装货指示 / 补充资料'}
   result.append({'id':e['id'],'timestamp':e.get('timestamp'),'kind':kind,'label':labels[kind],'text':e['text'],'normalization_notes':e.get('normalization_notes',[]),'sources':e.get('sources',[])})
  snap=s.snapshot()['records'].get(ident,{});resolution=snap.get('agent_resolution')
  if resolution:result.append({'id':'decision-'+ident,'timestamp':resolution.get('created'),'kind':'assessment','label':'助手核对结果','text':resolution['summary'],'sources':[]})
  result.sort(key=lambda e:(e.get('timestamp') or '9999',e['id']))
  return {'order_id':ident,'ref':o['ref'],'events':result,'current':resolution['status'] if resolution else 'not_reviewed','summary':resolution['summary'] if resolution else '按原始时间展示；尚未完成助手核对。'}
