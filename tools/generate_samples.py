"""Entirely invented ERP and warehouse examples. No production input is read."""
from pathlib import Path
import collections,datetime as dt,json,sys
REPO=Path(__file__).resolve().parents[1];OUT=REPO/'samples'
AS_OF='2026-12-02'
NAMES=['DEMO SUNRISE HARDWARE LIMITED','DEMO RIVERSTONE BUILDERS LTD','DEMO CEDAR TRADING LTD','DEMO ORBIT CONSTRUCTION LTD','DEMO NEW LEAF STORES LTD','DEMO LAKEVIEW MATERIALS LTD','DEMO SILVERLINE EXPORTS LTD','DEMO HORIZON HARDWARE LIMITED','DEMO MAPLE PROJECTS LTD','DEMO NORTHSTAR SUPPLIES LTD','DEMO BRIGHTFIELD WORKSHOP LTD','DEMO SEABREEZE INTERIORS LTD']
REPS=['演示销售林','演示销售陈','演示销售王']
def col(value):
    n=0
    for c in value:n=n*26+ord(c)-64
    return n-1
def main():
    OUT.mkdir(parents=True,exist_ok=True);orders=[];counters=collections.Counter();messages=[];cases=[]
    def add(customer,date,qty,case='normal',loaded=None,currency=None):
        counters[date]+=1;d=dt.date.fromisoformat(date);ref='SO'+d.strftime('%y%m%d')+f'{counters[date]:02}';currency=currency or ('USD' if customer in [6,11] else 'UGX');price=12 if currency=='USD' else 18000;ident=len(orders)+1
        o=dict(ref=ref,date=date,customer=customer,name=NAMES[customer],code=f'DEMO-C{customer+1:03}',rep=REPS[customer%3],qty=qty,model='M18-A' if customer%2==0 else 'N12-A',currency=currency,amount=qty*price,case=case,loaded=qty if loaded is None else loaded,oa='OA-DEMO-'+str(ident).zfill(5),truck=f'UAZ {ident%900+100:03}A');orders.append(o)
        if case!='normal':cases.append(dict(ref=ref,customer=o['name'],scenario=case,qty=qty))
        return o
    def days(start,end,step):
        d=dt.date.fromisoformat(start);last=dt.date.fromisoformat(end)
        while d<=last:yield d.isoformat();d+=dt.timedelta(days=step)
    for date in days('2026-09-01','2026-11-24',7):add(0,date,400)
    for date in days('2026-09-03','2026-10-29',4):add(1,date,600)
    for date in ['2026-11-09','2026-11-27']:add(1,date,150)
    for date in days('2026-09-02','2026-11-04',7):add(2,date,350)
    for i,date in enumerate(days('2026-09-05','2026-11-28',12)):add(3,date,150+i*40)
    add(4,'2026-11-30',80)
    for date in ['2026-09-10','2026-10-10','2026-11-10']:add(5,date,200)
    for date in ['2026-09-12','2026-10-12','2026-11-12']:add(6,date,180)
    for i,date in enumerate(days('2026-09-06','2026-11-29',14)):o=add(7,date,250);o['name']='DEMO HORIZON HARDWARE LTD' if i%2 else NAMES[7]
    for customer in [8,9,10,11]:
        for date in ['2026-10-15','2026-11-15']:add(customer,date,100)
    normal=add(0,'2026-12-01',500,'normal_demo');addition=add(1,'2026-12-01',500,'addition');duplicate=add(7,'2026-12-01',120,'duplicate');held=add(8,'2026-12-01',200,'hold');released=add(9,'2026-12-01',180,'released');conflict=add(5,'2026-12-01',300,'conflict');kpk=add(6,'2026-12-01',90,'kpk_erp');typo=add(10,'2026-12-01',250,'typo');anchor=add(11,'2026-12-02',160,'normal_demo')
    def msg(o,qty=None,time='10:00',action='Finished loading',ref=None,name=None):
        d=dt.date.fromisoformat(o['date']);messages.append(f'演示仓管 {d.year}年{d.month}月{d.day}日 {time}\n{ref or o["ref"]}\n{name or o["name"]}\n{o["truck"]}\n{o["model"]} {o["qty"] if qty is None else qty}pcs\n{action}')
    for o in orders:
        case=o['case']
        if case=='kpk_erp':continue
        if case=='addition':msg(o,300);msg(o,200,'11:00','We add\nFinished loading')
        elif case=='duplicate':msg(o);msg(o,time='10:15')
        elif case=='hold':msg(o,action='Load and hold');msg(o,time='11:00')
        elif case=='released':msg(o,action='Load and hold');msg(o,time='12:00',action='Released')
        elif case=='conflict':msg(o,260)
        elif case=='typo':msg(o,ref=o['ref'].replace('SO','S0'),name='DEMO BRIGHTFIELD WORKSHOP LIMITED')
        else:msg(o)
    messages.append('演示仓管 2026年12月1日 17:00\nTotal stock out:\nM18-A 1330pcs\nN12-A 980pcs\n每日累计，仅作为汇报，不能再加一遍。')
    headers=['']*66
    mapping={'A':'No.','C':'Doc No.','D':'Sales Document No.','E':'Sales Order No.','H':'Salesperson','I':'Date','J':'Customer Code','K':'Customer Name','L':'New Customer Name','M':'Material Code','O':'Model','Q':'Quantity','T':'Tax Amount','W':'Currency','X':'Amount','AJ':'Delivery Status','AK':'Warehouse Code','AL':'Warehouse Name','AM':'Keeper','AN':'Plate','AP':'Loaded Material','AQ':'Loaded Model','AT':'Loaded Qty','AW':'Invoice Issued','BA':'Notes','BB':'审批编号','BC':'创建时间','BD':'创建人','BE':'所属人','BF':'审批结果','BG':'审批状态','BH':'更新时间','BI':'完成时间','BJ':'部门','BL':'审批人','BM':'耗时','BN':'审批记录'}
    for c,v in mapping.items():headers[col(c)]=v
    rows=[]
    for n,o in enumerate(orders,1):
        r=['']*66;date=o['date'];warehouse='KPK' if o['case']=='kpk_erp' else 'CAPITAL';values={'A':n,'C':o['oa'],'D':date[:4]+date[5:7]+str(o['customer']%3+1)+f'{n:03}','E':o['ref'],'H':o['rep'],'I':date,'J':o['code'],'K':o['name'],'M':'DEMO-'+o['model'],'O':o['model'],'Q':o['qty'],'T':0,'W':o['currency'],'X':o['amount'],'AJ':'Stock out all','AK':warehouse,'AL':'演示KPK仓' if warehouse=='KPK' else '演示首都仓','AM':'演示仓管','AN':o['truck'],'AP':'DEMO-'+o['model'],'AQ':o['model'],'AT':o['loaded'],'AW':'No','BA':'全部为虚构演示数据','BB':o['oa']+'-APP','BC':date+' 08:00','BD':'演示文员','BE':o['rep'],'BF':'审批通过','BG':'已完成','BH':date+' 09:00','BI':date+' 09:00','BJ':'演示销售部','BL':'演示经理','BM':'1小时','BN':'演示经理|comments|'+date+' 09:00|approved|模拟审批通过'}
        for c,v in values.items():r[col(c)]=v
        rows.append(r)
    payload=dict(as_of=AS_OF,fictional=True,customers=NAMES,orders=orders,headers=headers,rows=rows,cases=cases,messages=messages)
    (OUT/'dataset.json').write_text(json.dumps(payload,ensure_ascii=False,indent=2),encoding='utf-8');(OUT/'模拟首都出库记录.txt').write_text('\n\n'.join(messages),encoding='utf-8');(OUT/'模拟订单粘贴.tsv').write_text('\t'.join(headers)+'\n'+'\t'.join(headers)+'\n'+'\n'.join('\t'.join(str(v) for v in row) for row in rows),encoding='utf-8')
    print(json.dumps({'orders':len(orders),'customers':len(NAMES),'messages':len(messages),'cases':len(cases)}))
if __name__=='__main__':main()
