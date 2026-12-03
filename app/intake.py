"""Selected-field ERP intake and deterministic warehouse message reconciliation."""
from __future__ import annotations
import collections,csv,datetime as dt,difflib,hashlib,io,json,pathlib,re,shutil,time,uuid,zipfile
from decimal import Decimal
from xml.etree import ElementTree as ET
from domain import amount,dec,iso_date,jdump,jload,norm,packed,read_workbook,NOW
from workspace_policy import business_key,order_key

Z=Decimal(0)
FIELD_SCOPE=['客户编码与新客户资料','商品编码','仓库编码、名称与仓管员','税额与是否开票','审批过程']
RULES=['同一批次的重复确认合并，保留每条原文','明确追加另计；同车不同订单分别归属','每日累计只作核对，不产生出库','暂不放行持续有效，明确放行后才计入确认出库']
HEADER=re.compile(r'^(.*?)\s+(20\d{2})年(\d{1,2})月(\d{1,2})日\s+(\d{1,2}):(\d{2})\s*$')
REF=re.compile(r'\bS[O0][\dO]{8,9}(?:-\d+)?\b',re.I)
MODEL=re.compile(r'\b([NM]\s*(?>\d+(?:\.\d+)?))\s*[- ]?\s*([A-C])?\s*[:：-]?\s*(\d[\d,]*(?:\.\d+)?)\s*(?:pcs?|pieces?|张|件)?\b',re.I)
TRUCK=re.compile(r'\b(?:U[A-Z]{1,2}\s*\d{2,3}\s*[A-Z]{1,3}|UMA\s*\d+[A-Z]+|CGO\s*\d+[A-Z]*\d*|K[A-Z]{1,2}\s*\d+[A-Z]*)\b',re.I)
HOLD=re.compile(r'\bhold\b|\bd\s*hold\b|暂不放行|待放行|暂扣|先装.*不.*放',re.I)
RELEASE=re.compile(r'\b(?:released?|stock\s*out|stocked\s*out|gate\s*pass|departed)\b|(?<!不)放行|已出库',re.I)
CONFIRM=re.compile(r'finished\s*loading|loading\s*(?:completed|finished)|已装完|装车完成',re.I)
ADD=re.compile(r'\b(?:we\s+add|add(?:ed|itional)?|extra)\b|追加|再加|加装',re.I)
TOTAL=re.compile(r'total(?:ly)?\s*stock\s*out|totalstockout|^stockout\s*[:：]|累计|今日合计|每日合计',re.I)

def digest(value):return hashlib.sha256(value.encode()).hexdigest()[:24]
def matching_line(order,model):
    lines=[line for line in order['lines'] if line['model']==model]
    if not lines and '-' not in model:lines=[line for line in order['lines'] if line['model'].startswith(model+'-')]
    return lines[0] if len(lines)==1 else None
def schema(s):
    h=dict(s['rows'].get(1,s['rows'].get('1',{})));h.update(s['rows'].get(2,s['rows'].get('2',{})))
    return norm(h.get('C',{}).get('v'))=='DOC NO.' and norm(h.get('M',{}).get('v'))=='MATERIAL CODE' and norm(h.get('BB',{}).get('v'))=='审批编号'

def expanded_rows(s):
    from openpyxl.utils.cell import range_boundaries,get_column_letter
    rows={int(rn):dict(row) for rn,row in s['rows'].items()}
    for area in s['meta'].get('merges',[]):
        a,b,c,d=range_boundaries(area)
        if b<3:continue
        anchor=rows.get(b,{}).get(get_column_letter(a))
        if anchor is not None:
            for rn in range(b,d+1):
                for cn in range(a,c+1):rows.setdefault(rn,{}).setdefault(get_column_letter(cn),anchor)
    return rows

def erp_orders(sheets):
    groups=collections.defaultdict(list)
    for s in sheets:
        if not schema(s):continue
        for rn,row in expanded_rows(s).items():
            if int(rn)<3:continue
            v=lambda col:str(row.get(col,{}).get('v') or '').strip()
            if v('C') and v('E'):groups[(id(s),v('C'))].append((s,int(rn),row))
    versions=collections.defaultdict(list)
    for (_,oa),rows in groups.items():
        s,rn,row=rows[0];v=lambda col:str(row.get(col,{}).get('v') or '').strip()
        name=v('L') if 'NEED TO ADD' in norm(v('K')) and v('L') else v('K')
        code=v('J') if v('J') not in ['None','--',''] else None
        lines=collections.defaultdict(lambda:{'qty':Z,'codes':set()})
        for _,_,rr in rows:
            model=str(rr.get('O',{}).get('v') or '').strip();q=dec(rr.get('Q',{}).get('v'))
            if model and q is not None:
                lines[model]['qty']+=q
                if rr.get('M',{}).get('v'):lines[model]['codes'].add(str(rr['M']['v']))
        approval={'oa':oa,'number':v('BB'),'created':v('BC'),'creator':v('BD'),'owner':v('BE'),'result':v('BF'),'status':v('BG'),'updated':v('BH'),'completed':v('BI'),'department':v('BJ'),'approvers':v('BL'),'duration':v('BM'),'history':v('BN'),'rejected':v('BF')=='审批未通过'}
        p={'import_profile':'erp_selected','ref':order_key(v('E')),'oa':oa,'date':iso_date(v('I')),'customer_name':name,'customer_code':code,'new_customer_name':v('L') or None,'currency':norm(v('W')),'amount':amount(v('X')),'rep':v('H'),'notes':v('BA') or '',
           'lines':[{'model':m,'qty':str(a['qty']),'code':' / '.join(sorted(a['codes']))} for m,a in lines.items()],
           'warehouse':{'code':v('AK'),'name':v('AL'),'keeper':v('AM')},
           'tax':{'amount':amount(sum((dec(rr.get('T',{}).get('v')) or Z for _,_,rr in rows),Z)),'invoice_issued':v('AW')},
           'approval':approval,'_source_rows':rows}
        p['qty']=str(sum((dec(x['qty']) for x in p['lines']),Z));p['recorded_qty']=p['qty']
        phone=re.search(r'\b0\d{8,11}\b',name);p['customer_phone']=phone[0] if phone else None
        versions[(p['ref'],code or business_key(name) or norm(name))].append(p)
    result=[]
    for items in versions.values():
        valid=[p for p in items if not p['approval']['rejected']]
        if not valid:continue
        p=max(valid,key=lambda p:(p['approval']['updated'],p['approval']['created'],p['oa']))
        p['approval_versions']=[x['approval'] for x in sorted(items,key=lambda p:p['approval']['created'],reverse=True)]
        p['_source_rows']=[row for item in items for row in item['_source_rows']];result.append(p)
    return result,{'orders':len(result),'oa_documents':len(groups),'rejected':sum(p['approval']['rejected'] for items in versions.values() for p in items),'lines':sum(len(v) for v in groups.values())}

def text_sheet(text):
    table=list(csv.reader(io.StringIO(text),delimiter='\t'))
    # A pasted range may contain one or both ERP header rows.
    start=next((i for i,r in enumerate(table[:6]) if len(r)>=54 and norm(r[2])=='DOC NO.' and norm(r[12])=='MATERIAL CODE'),None)
    if start is None:return None
    from openpyxl.utils import get_column_letter
    table=table[start:]
    if start==0 or table[0][12]=='Material Code':table.insert(0,list(table[0]))
    rows={rn:{get_column_letter(i+1):{'v':x,'t':'s','format':'General'} for i,x in enumerate(row) if x} for rn,row in enumerate(table,1)}
    return {'meta':{'name':'粘贴的 ERP 表格','index':0,'state':'visible','max_row':len(table),'max_col':max(map(len,table))},'rows':rows,'cells':{f'{c}{rn}':x for rn,row in rows.items() for c,x in row.items()}}

def docx_text(path):
    with zipfile.ZipFile(path) as z:
        info=z.getinfo('word/document.xml')
        if info.file_size>15_000_000:raise ValueError('文档文字过大，请分批导入')
        ns={'w':'http://schemas.openxmlformats.org/wordprocessingml/2006/main'};root=ET.fromstring(z.read(info))
        return '\n'.join(''.join('\n' if n.tag.endswith('}br') else '\t' if n.tag.endswith('}tab') else n.text or '' for n in p.iter() if n.tag in {f'{{{ns["w"]}}}t',f'{{{ns["w"]}}}br',f'{{{ns["w"]}}}tab'}).strip() for p in root.findall('.//w:body//w:p',ns))

def messages(text):
    out=[];sender='';stamp=None;buf=[]
    def flush():
        if buf:
            content='\n'.join(buf).strip()
            if content:out.append({'sender':sender,'timestamp':stamp,'text':content})
    for line in text.splitlines():
        m=HEADER.fullmatch(line.strip())
        if m:
            flush();buf=[];sender=m[1]
            try:stamp=dt.datetime(*map(int,m.groups()[1:])).isoformat(timespec='minutes')
            except ValueError:stamp=None
        else:buf.append(line)
    flush()
    return out

def parsed_message(m):
    from business_memory import normalize_text
    text,normalizations=normalize_text(m['text'],m.get('_vocabulary'),m.get('_scope',''));refs=[];items=[];cumulative=[];truck=None;names=[];in_total=False;body=[];current_refs=[]
    for line in text.splitlines():
        line=line.strip()
        if not line:continue
        found=REF.findall(line);refs.extend(order_key(x) for x in found)
        if found:current_refs=[order_key(x) for x in found]
        plate=TRUCK.search(line)
        if plate:truck=re.sub(r'\s+','',plate[0]).upper()
        total_label=TOTAL.search(line)
        if total_label:in_total=True
        if not in_total:body.append(line)
        pairs=[]
        cargo_line=line[total_label.end():].lstrip(':： ') if total_label else line
        for x in MODEL.finditer(cargo_line):
            model=re.sub(r'\s','',x[1]).upper()+('-'+x[2].upper() if x[2] else '')
            q=dec(x[3].replace(',',''))
            if q is not None:pairs.append({'model':model,'qty':str(q),'line':line,'refs':list(current_refs),'index':len(items)+len(pairs)})
        (cumulative if in_total else items).extend(pairs)
        if not pairs and not found and not plate and not re.fullmatch(r'\d{1,2}[./-]\d{1,2}[./-]20\d{2}',line) and not re.search(r'finished|loading|\bload\b|stock|truck|total|hold|^we\s+add\b|^add(?:itional)?\b|^extra\b|^@|workers|原消息|装车群|good morning',line,re.I):names.append(line)
    # The first export may include its title before the first timestamp.
    action='\n'.join(body)
    per_truck_summary=bool(cumulative and items and re.search(r'Truck\s*(?:no\.?\s*)?\d+',action,re.I))
    return dict(m,refs=list(dict.fromkeys(refs)),items=items,cumulative=cumulative,truck=truck,customer=' '.join(names),hold=bool(HOLD.search(action)),release=bool(RELEASE.search(action)) and not bool(HOLD.search(action)),confirmed=bool(CONFIRM.search(action)) or per_truck_summary,addition=bool(ADD.search(action)))

def warehouse_batches(all_messages,orders,vocabulary=None,scope=''):
    byref=collections.defaultdict(list)
    for o in orders:byref[order_key(o['ref'])].append(o)
    parsed=[]
    for raw in sorted(all_messages,key=lambda m:(m.get('timestamp') or '',m.get('sequence',0),m.get('id',''))):
        m=parsed_message(dict(raw,_vocabulary=vocabulary,_scope=raw.get('_scope',scope)));parts=collections.defaultdict(list)
        for item in m['items']:parts[tuple(item['refs'] or m['refs'])].append(item)
        if len(parts)>1:
            for refs,items in parts.items():parsed.append(dict(m,refs=list(refs),items=items))
        else:parsed.append(m)
    batches=[];stats=collections.Counter(messages=len(all_messages));summary_series={}
    # Validate only a reporter's complete numbered sequence. A partial export
    # or another reporter's cargo cannot be assumed to cover the same scope.
    for m in parsed:
        if not m['cumulative']:continue
        num=re.search(r'Truck\s*(?:no\.?\s*)?(\d+)',m['text'],re.I)
        if not num:continue
        number=int(num[1]);key=((m['timestamp'] or '')[:10],m['sender']);series=summary_series.get(key)
        if number==1:series={'next':1,'totals':collections.defaultdict(lambda:Z),'complete':True,'seen':set()};summary_series[key]=series
        if not series:continue
        signature=(number,m['truck'],tuple((x['model'],x['qty']) for x in m['items']))
        if signature in series['seen']:continue
        series['seen'].add(signature)
        if series['next']!=number:series['complete']=False
        series['next']=number+1
        for x in m['items']:series['totals'][x['model']]+=dec(x['qty'])
        if series['complete']:
            for x in m['cumulative']:
                stats['summary_checks']+=1
                if series['totals'][x['model']]!=dec(x['qty']):
                    m['summary_warning']=f"同一汇报人的连续车辆明细合计 {x['model']} {series['totals'][x['model']]}，累计填写 {x['qty']}；保留逐车数量，不用累计数覆盖。";stats['summary_mismatches']+=1
    def order_candidates(ref):
        exact=byref.get(ref,[])
        return exact or byref.get(re.sub(r'-\d+$','',ref),[])
    # Explicit SO-only follow-up messages attach to an earlier unnumbered batch
    # only with a unique customer match, or the immediately preceding cargo.
    for i,m in enumerate(parsed):
        if not m['refs'] or m['items']:continue
        candidates=[]
        for prev in parsed[max(0,i-25):i]:
            if prev['refs'] or not prev['items']:continue
            if not m['timestamp'] or not prev['timestamp']:continue
            delay=(dt.datetime.fromisoformat(m['timestamp'])-dt.datetime.fromisoformat(prev['timestamp'])).total_seconds()
            if not 0<=delay<=7200:continue
            target=[o for ref in m['refs'] for o in order_candidates(ref)]
            key=business_key(prev['customer']);matching=bool(key) and any(key.replace(' ','')==business_key(o['customer_name']).replace(' ','') for o in target)
            candidates.append((matching,prev))
        strong=[p for yes,p in candidates if yes]
        chosen=strong[-1] if strong else candidates[-1][1] if candidates and parsed[i-1] is candidates[-1][1] else None
        if chosen:
            chosen['refs']=m['refs'];chosen.setdefault('followups',[]).append(m);stats['reference_followups']+=1
    for m in parsed:
        stats['daily_summaries']+=bool(m['cumulative'])
        if not m['items']:
            if m['release'] and (m['truck'] or m['refs']):
                matching=[b for b in batches if b['held'] and (not m['truck'] or b['truck']==m['truck']) and (not m['refs'] or set(b['refs'])&set(m['refs']))]
                if m['truck'] and matching:
                    latest=max((b['timestamp'] or '')[:10] for b in matching);matching=[b for b in matching if (b['timestamp'] or '')[:10]==latest]
                if m['truck'] or len(matching)==1:
                    for b in matching:b['held']=False;b['confirmed']=True;b['messages'].append(m);stats['releases']+=1
            continue
        if not m['timestamp']:stats['missing_dates']+=1
        keyitems=tuple(sorted((x['model'],str(dec(x['qty']))) for x in m['items']))
        same=[];uncertain_cross=[]
        for b in batches:
            # No date/truck/ref identity means repeated quantities alone are insufficient.
            if not m['timestamp'] or not b['timestamp']:continue
            hours=abs((dt.datetime.fromisoformat(m['timestamp'])-dt.datetime.fromisoformat(b['timestamp'])).total_seconds())/3600
            if hours>30:continue
            plate=bool(m['truck'] and b['truck']==m['truck'])
            refs=bool(set(b['refs'])&set(m['refs']))
            client=business_key(m['customer']) and business_key(m['customer'])==business_key(b['customer'])
            same_day=m['timestamp'][:10]==b['timestamp'][:10]
            same_add=not m['addition'] or (b['addition'] and m['sender'] not in {x['sender'] for x in b['messages']})
            identity=(plate and (refs or client or not m['refs'] or not b['refs'])) or (refs and same_day and not (m['truck'] and b['truck'] and not plate))
            if b['keyitems']==keyitems and identity and same_add:
                targets=[o for ref in (m['refs'] or b['refs']) for o in order_candidates(ref)]
                full_order=len(targets)==1 and {x['model']:dec(x['qty']) for x in m['items']}=={x['model']:dec(x['qty']) for x in targets[0]['lines']}
                cross_confirmation=full_order and m['sender'] not in {x['sender'] for x in b['messages']} and (m['confirmed'] or b['confirmed'])
                if same_day or cross_confirmation:same.append(b)
                elif m['sender']!=b['messages'][0]['sender']:uncertain_cross.append(b)
        if len(same)==1:
            b=same[0];b['messages'].append(m);b['messages'].extend(m.get('followups',[]));b['refs']=list(dict.fromkeys(b['refs']+m['refs']));b['truck']=b['truck'] or m['truck'];b['customer']=b['customer'] or m['customer']
            if m['hold']:b['held']=True
            elif m['release']:b['held']=False
            b['confirmed']|=m['confirmed'] or m['release'];stats['duplicate_confirmations']+=1;continue
        for prev in uncertain_cross:prev['ambiguous']=True
        b={'timestamp':m['timestamp'],'truck':m['truck'],'customer':m['customer'],'refs':m['refs'],'items':m['items'],'keyitems':keyitems,'messages':[m]+m.get('followups',[]),'addition':m['addition'],'held':m['hold'],'confirmed':m['confirmed'] or m['release'],'ambiguous':len(same)>1 or bool(uncertain_cross)}
        # Carry a hold forward to additions for the same truck. Confirming loading
        # or citing a cumulative total never releases a held truck.
        recent=[p for p in batches if p['truck'] and p['truck']==b['truck'] and (p['timestamp'] or '')[:10]==(b['timestamp'] or '')[:10]]
        if b['addition'] and recent and recent[-1]['held'] and not m['release']:b['held']=True
        counts=collections.Counter(x['model'] for x in b['items'])
        if any(n>1 for n in counts.values()) and not m['addition']:b['ambiguous']=True
        batches.append(b);stats['additions']+=m['addition']
    stats['batches']=len(batches);stats['held_batches']=sum(b['held'] for b in batches);stats['unclear_batches']=sum(b['ambiguous'] for b in batches)
    # Totals are retained solely as evidence; never inserted as physical rows.
    return batches,dict(stats)

def preview_payload(store,prepared):
    kind=prepared['kind']
    if kind=='erp':
        orders,stats=erp_orders(prepared['sheets'])
        return {'kind':kind,'title':'文员订单表','counts':stats,'scope':FIELD_SCOPE,'rows':[{'ref':p['ref'],'customer':p['customer_name'],'date':p['date'],'detail':' / '.join(x['model']+' '+x['qty'] for x in p['lines']),'amount':p['amount'],'currency':p['currency']} for p in orders[:8]],'rules':['同一订单的驳回版本保留在审批历史，不重复计入订单','只新增已选字段；ERP 出库登记供助手核对，首都同批实际数量优先']}
    if kind=='warehouse':
        orders=[r for r in store.snapshot()['records'].values() if r['kind']=='order' and not r['duplicate_of'] and r['state']!='excluded']
        from business_memory import rules
        batches,stats=warehouse_batches(prepared['messages'],orders,rules(store,True),prepared.get('name',''))
        return {'kind':kind,'title':'首都仓库出库记录','counts':stats,'scope':['订单、客户、车牌、型号、数量、消息时间与原文'],'rows':[{'ref':' / '.join(b['refs']) or '单号待关联','customer':b['customer'] or '按订单关联','date':(b['timestamp'] or '')[:10],'detail':' / '.join(x['model']+' '+x['qty'] for x in b['items']),'status':'待核对' if b['ambiguous'] else '待放行' if b['held'] else '已确认' if b['confirmed'] else '仅指令'} for b in batches[:8]],'rules':RULES}
    return {'kind':'legacy','title':'原有格式 Excel','counts':{'sheets':len(prepared['sheets'])},'scope':['按原有总表或客户分表结构录入'],'rows':[],'rules':['完整保留原表与来源']}

def stage(store,path=None,name=None,text=None):
    from business_memory import rules
    with store.lock:
        if not hasattr(store,'intake_stages'):store.intake_stages={}
        for old,x in list(store.intake_stages.items()):
            if time.time()-x['created']>3600:
                if x.get('path'):x['path'].unlink(missing_ok=True)
                del store.intake_stages[old]
        if text is not None:
            if not text.strip():raise ValueError('请先粘贴订单表格或仓库记录')
            if len(text)>2_000_000:raise ValueError('文字超过 200 万字节，请分批导入')
            sheet=text_sheet(text)
            p={'kind':'erp','sheets':[sheet],'text':text} if sheet else {'kind':'warehouse','messages':messages(text),'text':text}
        else:
            suffix=pathlib.Path(name).suffix.lower()
            if suffix=='.docx':
                text=docx_text(path);p={'kind':'warehouse','messages':messages(text),'text':text}
            elif suffix in ['.xlsx','.xlsm']:
                ss=read_workbook(path);p={'kind':'erp' if any(schema(s) for s in ss) else 'legacy','sheets':ss}
            else:raise ValueError('请选择 Excel、DOCX，或粘贴文字')
        if p['kind']=='warehouse' and not any(parsed_message(dict(m,_vocabulary=rules(store,True),_scope=name or ''))['items'] for m in p['messages']):raise ValueError('未识别到仓库货物记录；请保留消息日期及货物文字，普通聊天可选择“保存沟通原文”')
        token=uuid.uuid4().hex;p.update(name=name or '粘贴的仓库记录',created=time.time())
        if path:
            target=store.data/('intake-'+token+pathlib.Path(name).suffix.lower());shutil.copy2(path,target);p['path']=target
        store.intake_stages[token]=p
        return dict(preview_payload(store,p),token=token,name=p['name'])

def archive_text(store,p,docid,hashvalue):
    name=p['name'];path=store.data/'originals'/(hashvalue+('.docx' if p.get('path') and p['path'].suffix.lower()=='.docx' else '.txt'))
    if p.get('path'):shutil.copy2(p['path'],path)
    else:path.write_text(p.get('text',''),encoding='utf-8',newline='')
    store.db.execute('INSERT INTO documents VALUES(?,?,?,?,?,?,?)',(docid,name,'warehouse',hashvalue,NOW(),str(path.relative_to(store.data)),jdump({'text_only':True,'images_ignored':True,'size':path.stat().st_size})))
    rows={i:{'A':{'v':m['timestamp'] or '日期缺失','t':'s'},'B':{'v':m['sender'],'t':'s'},'C':{'v':m['text'],'t':'s'}} for i,m in enumerate(p['messages'],1)}
    s={'id':docid+':s0','document_id':docid,'meta':{'name':'仓库消息原文','index':0,'state':'visible','max_row':len(rows),'max_col':3},'rows':rows,'cells':{f'{c}{rn}':v for rn,row in rows.items() for c,v in row.items()}}
    store.db.execute('INSERT INTO sheets VALUES(?,?,?,?,?,?,?,?,?,?,?)',(s['id'],docid,s['meta']['name'],0,'visible',len(rows),3,len(s['cells']),0,0,packed(s)))
    return s

def import_erp(store,sheets):
    orders,stats=erp_orders(sheets)
    for p in orders:
        srcrows=p.pop('_source_rows');cid=None
        if p['customer_code']:
            for r in store.db.execute("SELECT customer_id,payload FROM records WHERE kind='order'"):
                if jload(r['payload']).get('customer_code')==p['customer_code']:cid=store.root_customer(r['customer_id']);break
        cid=cid or store.customer(p['customer_name'])
        existing=[]
        for r in store.db.execute("SELECT * FROM records WHERE kind='order' AND duplicate_of IS NULL AND state!='excluded'"):
            old=jload(r['payload'])
            if old.get('oa')==p['oa'] or (order_key(old.get('ref'))==p['ref'] and store.root_customer(r['customer_id'])==cid):existing.append(dict(r))
        s,rn,_=srcrows[0];src=store.source(s,rn)
        if len(existing)==1:
            r=existing[0];rid=r['id'];before=jload(r['payload']);merged=dict(before)
            # Existing quantities/amounts are not overwritten on a real conflict.
            conflict=any(dec(before.get(k)) is not None and dec(before.get(k))!=dec(p.get(k)) for k in ['amount','qty'])
            if conflict:
                for k in ['customer_code','new_customer_name','customer_phone','warehouse','tax','approval','approval_versions']:merged[k]=p[k]
                merged['erp_conflicting_order']={k:p[k] for k in ['ref','oa','date','customer_name','amount','qty','lines']}
                store.record_issue(rid,'erp_order_conflict','文员表与已录订单金额或数量不同，保留原值与新表依据',src,block=False)
            else:
                merged.update(p)
                # Preserve any established prices; only the code is newly added.
                for line in merged['lines']:
                    previous=next((l for l in before.get('lines',[]) if l['model']==line['model']),{})
                    for k in ['price','subtotal','price_basis']:
                        if k in previous:line[k]=previous[k]
            store.db.execute('UPDATE records SET date=?,currency=?,amount=?,qty=?,payload=? WHERE id=?',(merged.get('date'),merged.get('currency'),merged.get('amount'),merged.get('qty'),jdump(merged),rid));store.audit('erp_fields',rid,before,merged,'按已选范围补充文员订单资料')
        else:
            rid='erp-'+digest(p['ref']+'|'+str(cid)+'|'+p['oa']);store.record(rid,'order',cid,p,src)
        for sheet,row,_ in srcrows:store.db.execute('INSERT OR IGNORE INTO record_sources VALUES(?,?,?)',(rid,sheet['id'],row))
    return stats

def rebuild_warehouse(store):
    db=store.db
    db.execute('CREATE TABLE IF NOT EXISTS warehouse_messages(id TEXT PRIMARY KEY,payload TEXT)')
    db.execute('CREATE TABLE IF NOT EXISTS warehouse_message_sources(message_id TEXT,sheet_id TEXT,row_no INTEGER,PRIMARY KEY(message_id,sheet_id,row_no))')
    ms=[]
    message_scopes=collections.defaultdict(list)
    for source in db.execute('SELECT w.message_id,d.name FROM warehouse_message_sources w JOIN sheets sh ON sh.id=w.sheet_id JOIN documents d ON d.id=sh.document_id'):message_scopes[source['message_id']].append(source['name'])
    for row in db.execute('SELECT * FROM warehouse_messages'):
        m=jload(row['payload']);m['id']=row['id'];m['_scope']=' '.join(message_scopes[row['id']]);ms.append(m)
    orders=[]
    for row in db.execute("SELECT * FROM records WHERE kind='order' AND duplicate_of IS NULL AND state!='excluded'"):
        r=dict(row);r.update(jload(r.pop('payload')));r['customer_id']=store.root_customer(r['customer_id']);orders.append(r)
    from business_memory import rules
    vocabulary=rules(store,True)
    batches,stats=warehouse_batches(ms,orders,vocabulary,'首都仓库');seen=set()
    def current_issue(code,title,cid,rid,source=None):
        ident=store.issue(code,title,cid,rid,source=source)
        db.execute("UPDATE issues SET status='pending',note='' WHERE id=?",(ident,))
    manual=[dict(r) for r in db.execute("SELECT * FROM records WHERE kind='shipment'") if jload(r['payload']).get('warehouse_manual_override')]
    for b in batches:
        refs=b['refs'];candidates=[o for o in orders if order_key(o['ref']) in refs]
        if not candidates and len(refs)==1 and '-' in refs[0]:candidates=[o for o in orders if order_key(o['ref'])==re.sub(r'-\d+$','',refs[0])]
        if not refs and b['customer']:
            key=business_key(b['customer']).replace(' ','')
            candidates=[o for o in orders if key and business_key(o['customer_name']).replace(' ','')==key and all(matching_line(o,x['model']) for x in b['items'])]
        # Multiple orders in one message must be divided by the original text,
        # never allocated by the order in an unrelated exported table.
        for ix,item in enumerate(b['items']):
            itemrefs=item.get('refs') or refs
            matches=[o for o in candidates if (not itemrefs or any(order_key(o['ref']) in [ref,re.sub(r'-\d+$','',ref)] for ref in itemrefs)) and matching_line(o,item['model'])]
            o=matches[0] if len(matches)==1 else None
            if o and b['customer']:
                a=business_key(b['customer']);full=business_key(o['customer_name']);tokens=set(a.split())&set(full.split())
                compatible=a==full or bool(tokens) or (min(len(a),len(full))>=5 and difflib.SequenceMatcher(None,a,full).ratio()>=.88)
                if a and not compatible:o=None
            ref=o['ref'] if o else ' / '.join(itemrefs or refs)
            original_model=item['model'];model=matching_line(o,item['model'])['model'] if o else item['model']
            cid=o['customer_id'] if o else store.customer(b['customer'])
            message_ids=[m.get('id') for m in b['messages'] if m.get('id')]
            rid='wh-'+digest(b['messages'][0].get('id',jdump(b['messages'][0]))+'|'+str(item.get('index',ix)))
            overrides=[r for r in manual if jload(r['payload']).get('model')==item['model'] and set(jload(r['payload']).get('message_ids',[]))&set(message_ids)]
            if len(overrides)==1:rid=overrides[0]['id']
            seen.add(rid)
            state='held' if b['held'] else 'confirmed' if b['confirmed'] and not b['ambiguous'] and b['timestamp'] and cid else 'review'
            ambiguities=[]
            bymodel=collections.defaultdict(list)
            for x in b['items']:bymodel[x['model']].append(x['qty'])
            for m,values in bymodel.items():
                if len(values)>1:ambiguities.append(f"同一条消息中 {m} 写有 {'、'.join(values)} 件，未明确说明这些数字是重复、替换还是追加。")
            if not b['confirmed']:ambiguities.append('只见装货指令，尚未见明确的装车完成或实际出库确认。')
            if b['ambiguous'] and not ambiguities:ambiguities.append('相同车辆和货物的跨日确认缺少足够依据，尚不能区分重复汇报与独立批次。')
            p={'import_profile':'warehouse_text','ref':ref,'order_ref':ref,'source_ref':' / '.join(itemrefs or refs),'date':(b['timestamp'] or '')[:10] or None,'currency':o.get('currency') if o else None,'amount':None,'qty':item['qty'],'model':model,'original_model':original_model if model!=original_model else None,'truck':b['truck'],'customer_name':o['customer_name'] if o else b['customer'],'notes':'\n\n'.join(x['text'] for x in b['messages']),'flag':'仓库文字记录','warehouse_authoritative':True,'batch_key':rid,'message_ids':message_ids,'addition':b['addition'],'deduplicated_messages':len(b['messages']),'hold':b['held'],'warehouse_reason':'含暂不放行指示，装车确认和累计数不视为放行' if b['held'] else '仓库明确确认' if b['confirmed'] else '仅有装货指令，尚未确认完成'}
            existing=db.execute('SELECT * FROM records WHERE id=?',(rid,)).fetchone()
            p['intake_ambiguities']=ambiguities
            if existing:
                old=jload(existing['payload'])
                # A deliberate manual correction survives deterministic replay.
                if old.get('warehouse_manual_override'):
                    for m in b['messages']:
                        for src in db.execute('SELECT sheet_id,row_no FROM warehouse_message_sources WHERE message_id=?',(m.get('id'),)).fetchall():db.execute('INSERT OR IGNORE INTO record_sources VALUES(?,?,?)',(rid,*src))
                    continue
                db.execute('UPDATE records SET customer_id=?,order_id=?,date=?,currency=?,amount=NULL,qty=?,state=?,duplicate_of=NULL,payload=? WHERE id=?',(cid,o['id'] if o else None,p['date'],p['currency'],p['qty'],state,jdump(p),rid))
            else:
                db.execute('INSERT INTO records VALUES(?,?,?,?,?,?,?,?,?,?,?)',(rid,'shipment',cid,o['id'] if o else None,p['date'],p['currency'],None,p['qty'],state,None,jdump(p)))
            db.execute("UPDATE issues SET status='resolved',note='仓库记录已重新识别与关联' WHERE record_id=? AND code LIKE 'warehouse_%'",(rid,))
            for m in b['messages']:
                for src in db.execute('SELECT sheet_id,row_no FROM warehouse_message_sources WHERE message_id=?',(m.get('id'),)).fetchall():db.execute('INSERT OR IGNORE INTO record_sources VALUES(?,?,?)',(rid,*src))
            if state=='held':current_issue('warehouse_hold','本批已装车但暂不放行，不计入确认出库',cid,rid,source={'basis':p['warehouse_reason']})
            elif state=='review':current_issue('warehouse_unclear','仓库记录缺日期、存在数量歧义或仅为装货指令，暂不计入出库',cid,rid)
            elif state=='confirmed' and o:
                line=next((l for l in o['lines'] if l['model']==p['model']),{})
                if len(o['lines'])==1 and dec(p['qty'])==dec(o.get('qty')) and o.get('amount') is not None:
                    p.update(amount=o['amount'],valuation_basis='本批仓库数量与整单唯一型号的全部订购数量一致，货值等于订单金额')
                    db.execute('UPDATE records SET amount=?,payload=? WHERE id=?',(p['amount'],jdump(p),rid))
                elif line.get('price') is not None and '单规格订单金额' not in str(line.get('price_basis')):
                    p.update(price=line['price'],amount=amount(dec(p['qty'])*dec(line['price'])))
                    db.execute('UPDATE records SET amount=?,payload=? WHERE id=?',(p['amount'],jdump(p),rid))
                else:store.issue('unpriced_shipment','仓库数量已确认，对应货值缺少可靠依据，金额留空',cid,rid)
            if state!='confirmed' or not o or p.get('amount') is not None:db.execute("UPDATE issues SET status='resolved',note='本批不再属于已确认但缺货值的情况' WHERE record_id=? AND code='unpriced_shipment'",(rid,))
            if not o:current_issue('warehouse_order_link','仓库记录尚无唯一对应订单；补入订单后会自动重试关联',cid,rid)
            for m in b['messages']:
                if m.get('summary_warning'):current_issue('warehouse_total_check',m['summary_warning'],cid,rid)
            if o:
                # An ERP-derived shipment for this exact order/model cannot be
                # added to the actual warehouse figure. Keep it as superseded evidence.
                for old in db.execute("SELECT * FROM records WHERE kind='shipment' AND order_id=? AND id!=?",(o['id'],rid)).fetchall():
                    oldp=jload(old['payload'])
                    if oldp.get('warehouse_authoritative') or oldp.get('model')!=p['model']:continue
                    same_physical=old['date']==p['date'] and bool(oldp.get('truck') and b['truck']) and re.sub(r'\W','',str(oldp['truck'])).upper()==b['truck']
                    if oldp.get('flag')=='ERP Delivered' or oldp.get('import_profile')=='erp' or same_physical:
                        oldp['superseded_by_warehouse']=True;db.execute("UPDATE records SET state='excluded',payload=? WHERE id=?",(jdump(oldp),old['id']))
    for row in db.execute("SELECT id,payload FROM records WHERE kind='shipment'").fetchall():
        p=jload(row['payload'])
        if p.get('import_profile')=='warehouse_text' and row['id'] not in seen and not p.get('warehouse_manual_override'):
            db.execute("UPDATE records SET state='excluded' WHERE id=?",(row['id'],));db.execute("UPDATE issues SET status='resolved',note='已合并到同一仓库批次' WHERE record_id=?",(row['id'],))
    db.execute('INSERT OR REPLACE INTO workspace_meta VALUES(?,?)',('warehouse_intake_stats',jdump(stats)))
    return stats

def commit(store,token):
    with store.lock:
        p=getattr(store,'intake_stages',{}).get(token)
        if not p:raise ValueError('预览已过期，请重新选择资料')
        if time.time()-p['created']>3600:raise ValueError('预览已过期，请重新选择资料')
        try:
            if p.get('path') and p['kind'] in ['erp','legacy']:return store.import_file(p['path'],p['name'])
            if p['kind']=='erp':
                h=hashlib.sha256(p['text'].encode()).hexdigest();docid='d-'+h[:20]
                if store.db.execute('SELECT id FROM documents WHERE hash=?',(h,)).fetchone():return {'id':docid,'duplicate':True,'message':'这份资料已导入，未重复添加。'}
                path=store.data/'originals'/(h+'.txt');path.write_text(p['text'],encoding='utf-8',newline='')
                store.db.execute('INSERT INTO documents VALUES(?,?,?,?,?,?,?)',(docid,p['name'],'erp',h,NOW(),str(path.relative_to(store.data)),jdump({'text_only':True})))
                for i,s in enumerate(p['sheets']):
                    s['id']=docid+':s'+str(i);s['document_id']=docid
                    store.db.execute('INSERT INTO sheets VALUES(?,?,?,?,?,?,?,?,?,?,?)',(s['id'],docid,s['meta']['name'],i,'visible',s['meta']['max_row'],s['meta']['max_col'],len(s['cells']),0,0,packed(s)))
                stats=import_erp(store,p['sheets']);store.db.commit();store.invalidate()
                from workspace_policy import VERSION,apply_policy
                store.db.execute('DELETE FROM workspace_meta WHERE key=?',(VERSION,));store.db.commit();apply_policy(store)
                rebuild_warehouse(store);store.db.commit();store.invalidate()
                return {'id':docid,'kind':'erp','duplicate':False,'stats':stats}
            h=hashlib.sha256(p['path'].read_bytes() if p.get('path') else p['text'].encode()).hexdigest();docid='d-'+h[:20]
            if store.db.execute('SELECT id FROM documents WHERE hash=?',(h,)).fetchone():return {'id':docid,'duplicate':True,'message':'这份资料已导入，未重复添加。'}
            s=archive_text(store,p,docid,h)
            store.db.execute('CREATE TABLE IF NOT EXISTS warehouse_messages(id TEXT PRIMARY KEY,payload TEXT)')
            store.db.execute('CREATE TABLE IF NOT EXISTS warehouse_message_sources(message_id TEXT,sheet_id TEXT,row_no INTEGER,PRIMARY KEY(message_id,sheet_id,row_no))')
            for i,m in enumerate(p['messages'],1):
                mid='msg-'+digest(jdump([m['sender'],m['timestamp'],norm(m['text'])]));m=dict(m,sequence=i)
                store.db.execute('INSERT OR IGNORE INTO warehouse_messages VALUES(?,?)',(mid,jdump(m)))
                store.db.execute('INSERT OR IGNORE INTO warehouse_message_sources VALUES(?,?,?)',(mid,s['id'],i))
            stats=rebuild_warehouse(store);store.audit('warehouse_intake',docid,{},stats,'仅识别文档文字；保留消息原文并按批次去重、追加和放行状态整理')
            store.db.commit();store.invalidate()
            from workspace_policy import assume_orders_paid
            assume_orders_paid(store)
            return {'id':docid,'kind':'warehouse','duplicate':False,'stats':stats}
        except Exception:store.db.rollback();store.invalidate();raise
        finally:
            if p.get('path'):p['path'].unlink(missing_ok=True)
            store.intake_stages.pop(token,None)
