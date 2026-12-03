"""Synthetic customer statement demo. No live workspace or model writes."""
from decimal import Decimal
from collections import defaultdict

D=lambda x: Decimal(str(x)) if x is not None else None
def calculate(rows,as_of='2026-12-02'):
    groups=defaultdict(list)
    for n,raw in enumerate(rows,8):
        r=dict(raw,row=n,source='预转入账单',state='计入',reason='')
        groups[(r['customer'],r['currency'])].append(r)
    result=[]
    transfers=defaultdict(list)
    for rs in groups.values():
        for r in rs:
            if r['type'] in ('转入','转出'):transfers[r['document']].append(r)
    for rs in groups.values():
        seen={};running=Decimal(0);missing=[];totals=dict(opening=Decimal(0),received=Decimal(0),transfer_in=Decimal(0),transfer_out=Decimal(0),out=Decimal(0))
        opening=[r for r in rs if r['type']=='期初']
        if len(opening)!=1:missing.append('缺少唯一的已确认期初及截止日期')
        cutoff=opening[0]['date'] if len(opening)==1 else None
        rs.sort(key=lambda r:(r['date'],r['row']))
        for r in rs:
            key=r['document'];signature=tuple(r.get(k) for k in ['date','currency','type','credit','out','transfer_out','ref'])
            if r['date']>as_of:r.update(state='截止日之后',reason='不属于本次对账期间')
            elif r['type']!='期初' and cutoff and r['date']<=cutoff:r.update(state='期初已覆盖',reason='期初日终之前的流水不再累加')
            elif key in seen:
                if seen[key]==signature:r.update(state='重复凭证',reason='同一客户、币种、凭证及金额一致，只计一次')
                else:r.update(state='凭证冲突',reason='同一凭证的日期、金额或业务类型不同');missing.append(r['reason'])
            elif r['type']=='装车待放行':r.update(state='暂不扣账',reason='尚无明确放行依据，不扣减客户余额')
            elif r['type'] in ('转入','转出'):
                pair=transfers[key];ins=[x for x in pair if x['type']=='转入'];outs=[x for x in pair if x['type']=='转出']
                if len(ins)!=1 or len(outs)!=1 or ins[0]['currency']!=outs[0]['currency'] or ins[0].get('credit')!=outs[0].get('transfer_out'):
                    r.update(state='转账待核对',reason='缺少同币种、同金额的一进一出配对');missing.append(r['reason'])
            required={'期初':'credit','预付款':'credit','转入':'credit','转出':'transfer_out','出库':'out'}.get(r['type'])
            if r['state']=='计入' and required and r.get(required) is None:
                r.update(state='缺少金额依据',reason=r.get('note') or '该笔金额尚未提供');missing.append(r['reason'])
            if r['state']=='计入':
                seen[key]=signature
                credit=D(r.get('credit')) or Decimal(0);out=D(r.get('out')) or Decimal(0);transfer=D(r.get('transfer_out')) or Decimal(0)
                running+=credit-out-transfer
                field={'期初':'opening','预付款':'received','转入':'transfer_in','转出':'transfer_out','出库':'out'}.get(r['type'])
                if field:totals[field]+=credit if field in ('opening','received','transfer_in') else transfer if field=='transfer_out' else out
            r['balance']=None if missing else str(running)
        result.append(dict(customer=rs[0]['customer'],currency=rs[0]['currency'],cutoff=cutoff,as_of=as_of,**{k:str(v) for k,v in totals.items()},balance=None if missing else str(running),known_net=str(running),status='待补依据' if missing else '依据齐全',problems=list(dict.fromkeys(missing)),rows=rs))
    return result

def fixture(customers):
    a,b,_,_,_,f,g,_,i,*_=customers
    rows=[]
    def add(customer,currency,date,kind,doc,credit=None,out=None,transfer_out=None,ref='',note=''):
        rows.append(dict(customer=customer,currency=currency,date=date,type=kind,document=doc,credit=credit,out=out,transfer_out=transfer_out,ref=ref,note=note))
    add(a,'UGX','2026-11-30','期初','DEMO-OPEN-01',1000000,note='日终已确认结余，包含11月30日及以前流水')
    add(a,'UGX','2026-12-01','预付款','DEMO-RCPT-001',12000000,note='模拟银行入账凭证，预付款可覆盖后续订单')
    add(a,'UGX','2026-12-01','预付款','DEMO-RCPT-001',12000000,note='同一凭证再次导出，保留原行但不重复增加余额')
    add(a,'UGX','2026-12-01','转入','DEMO-TR-001',3000000,note='由 DEMO RIVERSTONE 转入；同号转出已配对，不是新增银行收款')
    add(a,'UGX','2026-12-01','出库','DEMO-OUT-001',out=9000000,ref='SO26120101',note='500件，账单确认货值9,000,000 UGX')
    add(a,'USD','2026-11-30','期初','DEMO-OPEN-02',100,note='独立USD账户，不与UGX换算或相加')
    add(a,'USD','2026-12-01','预付款','DEMO-RCPT-002',1000,note='模拟美元预付款')
    add(a,'USD','2026-12-02','出库','DEMO-OUT-002',out=800,note='已确认的美元历史账单；本期ERP未覆盖该单')
    add(b,'UGX','2026-11-30','期初','DEMO-OPEN-03',8000000)
    add(b,'UGX','2026-12-01','预付款','DEMO-RCPT-003',4000000)
    add(b,'UGX','2026-12-01','转出','DEMO-TR-001',transfer_out=3000000,note='转给 DEMO SUNRISE，同币种同金额的内部转账')
    add(b,'UGX','2026-12-01','出库','DEMO-OUT-003',out=9000000,ref='SO26120102',note='300件加200件，共500件；账单确认货值9,000,000 UGX')
    add(i,'UGX','2026-11-30','期初','DEMO-OPEN-04',0,note='明确的零期初')
    add(i,'UGX','2026-12-01','预付款','DEMO-RCPT-004',3600000)
    add(i,'UGX','2026-12-01','装车待放行','DEMO-HOLD-001',ref='SO26120104',note='200件装车，尚未明确放行，保留余额3,600,000 UGX')
    add(f,'UGX','2026-11-30','期初','DEMO-OPEN-05',2000000)
    add(f,'UGX','2026-12-01','预付款','DEMO-RCPT-005',5400000)
    add(f,'UGX','2026-12-01','出库','DEMO-OUT-005',ref='SO26120106',note='确认出库260件，缺少可核验的本批单价或货值，最终余额留空')
    add(g,'USD','2026-11-30','期初','DEMO-OPEN-06',300)
    add(g,'USD','2026-12-01','预付款','DEMO-RCPT-006',2000)
    add(g,'USD','2026-12-02','出库','DEMO-OUT-006',out=1800,note='独立美元出库账单，货值已确认')
    return rows
