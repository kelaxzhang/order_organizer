"""Turn review flags into field-level evidence, without inventing counterparts."""
from __future__ import annotations
import collections,re
from domain import dec,jload,norm,unpacked,iso_date
from workspace_policy import order_key

LABELS={'date':'日期','ref':'单号','customer_name':'客户','currency':'币种','amount':'金额','qty':'数量','price':'单价','model':'型号','stock_status':'出库状态','rep':'销售员','oa':'OA 编号'}
def shown(v):return '空白' if v is None or str(v).strip()=='' else str(v)

class Explainer:
    def __init__(self,s,records):
        self.s=s;self.records=records;self.archives={};self.byref=collections.defaultdict(list)
        for r in records.values():
            if r.get('ref'):self.byref[order_key(r['ref'])].append(r)
    def location(self,r,field=None,src=None):
        src=src or (r.get('sources') or [{}])[0];sheet=src.get('sheet','');row=src.get('row');col=None
        if sheet.endswith('Sales Order'):col={'date':'A','ref':'B','rep':'C','customer_name':'D','qty':'T','currency':'U','amount':'V'}.get(field)
        elif r.get('ledger_source'):col={'date':'A','ref':'D','model':'E','qty':'F','price':'G','amount':'H' if r['kind']=='receipt' else 'I' if r.get('statement') else 'J','stock_status':None if r.get('statement') else 'I','customer_name':None if r.get('statement') else 'B'}.get(field)
        elif r.get('import_profile')=='erp_selected':col={'date':'I','ref':'E','rep':'H','customer_name':'K','qty':'Q','amount':'X','currency':'W'}.get(field)
        elif r.get('warehouse_authoritative'):col='C'
        cell=f'{col}{row}' if col and row else None
        return {'text':' / '.join(str(v) for v in [src.get('filename'),sheet,cell or ('第 '+str(row)+' 行' if row else None)] if v),'cell':cell,**src}
    def raw(self,r,field):
        if not r.get('sources'):return None
        src=r['sources'][0];sid=src['sheet_id']
        if sid not in self.archives:
            row=self.s.db.execute('SELECT archive FROM sheets WHERE id=?',(sid,)).fetchone();self.archives[sid]=unpacked(row[0]) if row else {}
        loc=self.location(r,field);cell=loc.get('cell')
        return self.archives[sid].get('cells',{}).get(cell,{}).get('v') if cell else None
    def detail(self,r,field,kind='missing',value=None,other=None,other_record=None,explanation=None,action=None):
        label=LABELS.get(field,field);a=r.get(field) if value is None else value
        loc=self.location(r,field);comp=self.location(other_record,field) if other_record else None
        summary=f'{label}缺失' if kind=='missing' else f'{label}不一致：{shown(a)} / {shown(other)}' if kind=='conflict' else explanation or label
        return {'type':kind,'field':label,'summary':summary,'value':shown(a),'comparison':shown(other) if kind=='conflict' else '未提供' if kind=='missing' else None,'location':loc,'comparison_location':comp,'explanation':explanation or (f'此来源的{label}为空，无法据此完成对应计算或关联。' if kind=='missing' else '两个来源给出的值不同，暂未任选一方覆盖。'),'action':action or f'补充正确的{label}及对应凭证，再修正这条记录。'}
    def missing(self,r):
        fields=[]
        if not r.get('date'):fields.append('date')
        if not r.get('customer_id'):fields.append('customer_name')
        if r['kind']=='shipment':
            if dec(r.get('qty')) is None:fields.append('qty')
            if not r.get('model'):fields.append('model')
            if r.get('amount') is None and r.get('price') is None:fields.append('price')
        elif r.get('amount') is None:fields.append('amount')
        out=[]
        for field in fields:
            raw=self.raw(r,field);extra=f'原单元格内容为“{raw}”，未能识别为有效{LABELS[field]}。' if raw not in [None,''] else None
            out.append(self.detail(r,field,explanation=extra))
        return out
    def comparisons(self,r,others):
        result=[]
        for other in others[:6]:
            for field in ['ref','customer_name','date','currency','model','qty','price','amount','oa']:
                a=r.get(field);b=other.get(field)
                if field=='model' and r['kind']=='receipt':continue
                if a in [None,''] or b in [None,'']:continue
                equal=dec(a)==dec(b) if field in ['qty','price','amount'] else iso_date(a)==iso_date(b) if field=='date' else norm(a)==norm(b)
                if not equal:result.append(self.detail(r,field,'conflict',other=b,other_record=other))
        return result
    def issue(self,i,r):
        if i['code']=='agent_conflict':
            return [self.detail(r,'出库数量 / 状态','status',value=i['title'],explanation=i['title'],action='根据列出的型号、数量和状态差异补充原始凭证；导入后助手会重新核对。')]
        if i['code'] in ['agent_missing_order','agent_unassigned']:
            return [self.detail(r,'ERP订单来源' if i['code']=='agent_missing_order' else '客户 / 单号','status',value=i['title'],explanation=i['title'],action='补入对应的ERP订单或能确认客户、单号的仓库文字；助手会重新关联，原出库不重复计入。')]
        code=i['code'];details=[];same=[x for x in self.byref.get(order_key(r.get('ref')),[]) if x['id']!=r['id'] and x['kind']==r['kind'] and (x['customer_id']==r['customer_id'] or code=='duplicate_so')]
        related=[self.records[x] for x in i.get('related',[]) if x in self.records]
        if code=='erp_order_conflict':
            other=dict(r,**r.get('erp_conflicting_order',{}));erp_sources=[]
            for src in r['sources']:
                doc=self.s.db.execute('SELECT kind FROM documents WHERE id=?',(src.get('document_id'),)).fetchone()
                if doc and doc[0]=='erp':erp_sources.append(src)
            if erp_sources:other['sources']=erp_sources
            details=self.comparisons(r,[other])
        elif code in ['duplicate_so','possible_duplicate','conflicting_order_notes','source_check']:
            counterparts=related or same
            if code=='source_check':
                origin=lambda x:(x.get('sources') or [{}])[0].get('sheet_id')
                counterparts=[x for x in counterparts if origin(x)!=origin(r) and (r['kind']!='shipment' or (r.get('model') and norm(x.get('model'))==norm(r.get('model'))))]
                if len(counterparts)>1:
                    exact=[x for x in counterparts if all(shown(x.get(k))==shown(r.get(k)) for k in ['date','qty','amount'])]
                    dated=[x for x in counterparts if x.get('date') and x['date']==r.get('date')]
                    if len(exact)==1:counterparts=exact
                    elif len(dated)==1:counterparts=dated
                    else:
                        locations='；'.join(f"{self.location(x)['text']}（{shown(x.get('model'))}，{shown(x.get('qty'))} 件，{shown(x.get('date'))}）" for x in counterparts[:5])
                        d=self.detail(r,'对照对应关系','reference',explanation=f"同客户、同单号、同型号找到 {len(counterparts)} 条跨表候选，尚不能确定哪一条对应本批，不能把不同批次或型号直接当作数值冲突。候选：{locations}",action='先核实批次对应关系，再对同一批次比较数量、单价和金额。');d['summary']='存在多个对照批次：'+shown(r.get('ref'));details=[d];counterparts=[]
            if not details:details=self.comparisons(r,counterparts)
            if not details and code=='possible_duplicate':
                for other in related or same:
                    if r['kind']=='receipt':
                        fact=f"日期 {shown(r.get('date'))}、币种 {shown(r.get('currency'))}、金额 {shown(r.get('amount'))}";action='核实是否为同一张收款凭证；同笔归并来源，独立收款分别保留。';summary=f"疑似重复收款：{shown(r.get('date'))}，{shown(r.get('currency'))} {shown(r.get('amount'))}"
                    else:
                        fact=f"单号 {shown(r.get('ref'))}、型号 {shown(r.get('model'))}、数量 {shown(r.get('qty'))}";action='确认是否为同一批货；同批归并来源，独立批次分别保留。';summary=f"疑似重复出库：{shown(r.get('model'))} {shown(r.get('qty'))} 件"
                    d=self.detail(r,'重复计数','status',explanation=f"同客户的两条记录具有相同{fact}；当前来源 {self.location(r)['text']}，另一条来源 {self.location(other)['text']}。",action=action);d['summary']=summary;details.append(d)
            if not details and code=='duplicate_so':details=[self.detail(r,'订单归属','reference',explanation=f"单号 {shown(r.get('ref'))} 对应 {len(related or same)+1} 条订单，请结合客户和 OA 编号区分。",action='核实这些单据是否共用了单号，保留各自客户与 OA 依据。')]
            if not details and code=='source_check':
                details=self.missing(r)
                if not details:
                    if counterparts:
                        details=[self.detail(r,'原表校验标记','status',explanation=f"原表提示“{shown(r.get('data_check') or i['title'])}”，但目前可比的日期、型号、数量、单价和金额未发现数值差异，尚未证实具体冲突。对照来源：{self.location(counterparts[0])['text']}。",action='确认原表旧标记是否仍适用；若无其他独立差异，可核对后保留现有业务。')]
                        details[0]['summary']='原表旧提示未复现数值冲突：'+shown(r.get('ref'))
                    else:
                        details=[self.detail(r,'缺少对照记录','reference',explanation=f"原表提示“{shown(r.get('data_check') or i['title'])}”；当前已导入资料中，没有找到同客户、同单号、同业务类型的可比记录（出库还需同型号），暂不能确认哪一个数值有冲突。",action='补入该客户对应分表或原始单据，或确认这条记录确为独立历史业务。')]
                        details[0]['summary']='缺少分表对照记录：'+shown(r.get('ref'))
        elif code=='quantity_mismatch':
            total=sum((dec(l.get('qty')) or 0 for l in r.get('lines',[])),0)
            details=[self.detail(r,'qty','conflict',value=r.get('recorded_qty'),other=str(total),explanation='订单总数量栏与逐型号数量合计不同。',action='核实原订单总数量和各型号数量，修正有误的一项。')]
            details[0]['comparison_label']='型号明细合计'
            details[0]['comparison_location']={'text':self.location(r)['text'].rsplit(' / ',1)[0]+' / 同一行各型号数量栏'}
        elif code in ['currency_mismatch','ledger_currency','two_amounts']:
            details=[self.detail(r,'currency','status',explanation=f"原记币种 {shown(r.get('currency'))}；收款栏 {shown(r.get('raw_collection',r.get('raw_ugx')))}，出库/另一币种金额栏 {shown(r.get('raw_stock_amount',r.get('raw_usd')))}。{i['title']}。",action='核实币种及金额所在列；到账状态仍按已收到处理。')]
        elif code=='shipment_currency':
            o=self.records.get(r.get('order_id'));details=[self.detail(r,'currency','conflict',other=(o or {}).get('currency'),other_record=o,action='核实出库与订单币种后重新关联。')]
        elif code in ['warehouse_hold','warehouse_pending','stock_status']:
            missing=not r.get('stock_status') and not r.get('warehouse_reason') and r['state']!='held'
            details=[self.detail(r,'stock_status','missing' if missing else 'status',value=r.get('stock_status') or r.get('warehouse_reason') or '装车待放行',explanation=f"本批 {shown(r.get('model'))} {shown(r.get('qty'))} 件，车辆 {shown(r.get('truck'))}。"+('出库状态栏为空，不能判断是否已实际出库。' if missing else '原文/状态标明暂不放行；装车完成和每日累计不能作为放行依据。'),action='补充实际出库或明确放行的记录；未放行前继续保留待放行。')]
            if not missing:details[0]['summary']=f"{shown(r.get('model'))} {shown(r.get('qty'))} 件装车待放行"
        elif code=='warehouse_unclear':
            details=self.missing(r)
            for text in r.get('intake_ambiguities',[]):details.append(self.detail(r,'数量或指令','status',explanation=text,action='明确这些数字是替换、重复还是追加，或补充装车完成记录。'))
            if not details:details=[self.detail(r,'装车完成依据','missing',value='未见明确完成记录',explanation=r.get('warehouse_reason') or i['title'],action='补充明确的装车完成或放行记录，原始指令先保留。')]
        elif code in ['warehouse_order_link','unmatched_order']:
            candidates=[o for o in self.records.values() if o['kind']=='order' and order_key(o.get('ref')) in [order_key(r.get('order_ref')),re.sub(r'-\d+$','',order_key(r.get('order_ref')))]]
            if len(candidates)==1 and candidates[0]['customer_id']!=r['customer_id']:details=[d for d in self.comparisons(r,candidates) if d['field'] in ['客户','币种']]
            if not details:
                message=f"出库单号 {shown(r.get('order_ref') or r.get('ref'))}、客户 {shown(r.get('customer_name'))}、型号 {shown(r.get('model'))}；已导入销售订单中"+('没有此单号。' if not candidates else f'有 {len(candidates)} 个候选，但客户或型号不能唯一匹配。')
                details=[self.detail(r,'对应销售订单','reference',explanation=message,action='补入对应销售订单；如原单号或客户写错，依据原单修正后重新关联。')]
        elif code=='warehouse_total_check':details=[self.detail(r,'每日累计','conflict',value=i['title'],other='逐车明细合计',explanation=i['title'],action='核实累计汇报，保留逐车货物数量，不将累计数作为新出库。')]
        elif code in ['missing_order_ref','order_identifier']:details=[self.detail(r,'ref','missing' if not r.get('ref') else 'status',explanation=f"原单号为“{shown(r.get('original_ref') or r.get('ref'))}”，缺少有效完整的 SO 编号。",action='补充完整 SO 编号，不猜填缺失数字。')]
        elif code=='missing_order_rep':details=[self.detail(r,'rep')]
        elif code=='unknown_order_customer':details=[self.detail(r,'customer_name','missing',value=r.get('customer_name'),explanation='客户仍是占位名称，尚未填入实际客户。')]
        elif code in ['incomplete_ledger','incomplete_receipt','incomplete_shipment','missing_price','unpriced_shipment','unpriced_after_review','order_amount_missing','invalid_date']:
            details=self.missing(r)
        if not details:details=[self.detail(r,'原表标记','status',explanation=i['title']+('；原始提示：'+str(r['data_check']) if r.get('data_check') else ''),action='打开下方来源，确认这项原始标记对应的具体业务事实后修正。')]
        return details

def enrich(s,tasks,records,issues):
    e=Explainer(s,records);byid={i['id']:i for i in issues}
    for t in tasks:
        if t['kind'] in ['prices','order_prices']:
            t['items']=[]
            for rid in t['record_ids']:
                r=records.get(rid)
                if not r:continue
                details=e.missing(r)
                if t['kind']=='order_prices':details=[e.detail(r,'price',explanation=f"型号 {l['model']}、数量 {shown(l.get('qty'))} 未提供可验证的独立单价，整单金额无法唯一拆分。") for l in r.get('lines',[]) if l.get('price') is None]
                if not details:details=[e.detail(r,'出库货值','missing',explanation='已知数量，但没有可靠单价或本批货值，不能直接套用整单金额。')]
                t['items'].append({'record_id':rid,'customer_name':r['customer_name'],'ref':r.get('ref'),'date':r.get('date'),'model':r.get('model'),'qty':r.get('qty'),'details':details,'sources':r['sources']})
            t['title']='补齐出库货值依据' if t['kind']=='prices' else '补齐订单各型号的计价依据'
            t['fields']=list(dict.fromkeys(d['field'] for item in t['items'] for d in item['details']))
            if '数量' in t['fields']:t['title']='补齐出库数量与计价依据'
            continue
        r=records.get(t.get('record_id'))
        if not r:continue
        details=[]
        for iid in t.get('issue_ids',[]):
            if iid in byid:details.extend(e.issue(byid[iid],r))
        if not details:details=[e.detail(r,'业务关联','status',explanation=p) for p in t['problems']]
        unique={};
        for d in details:unique.setdefault((d['field'],d['value'],d['comparison'],d['explanation']),d)
        t['details']=list(unique.values());t['problems']=[d['summary'] for d in t['details']];t['fields']=list(dict.fromkeys(d['field'] for d in t['details']));t['title']=t['problems'][0]+(f"，另有 {len(t['details'])-1} 项" if len(t['details'])>1 else '')
        t['action']='；'.join(dict.fromkeys(d['action'] for d in t['details']))
    return tasks
