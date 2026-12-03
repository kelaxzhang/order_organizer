"""Reversible source removal: rebuild in isolation, then swap SQLite atomically."""
from __future__ import annotations
import pathlib,shutil,sqlite3,uuid
from domain import Store,jload,jdump,NOW

def ensure(s):
    s.db.execute('CREATE TABLE IF NOT EXISTS removed_documents(id TEXT PRIMARY KEY,document TEXT,removed_at TEXT,backup TEXT)')

def removed(s):
    with s.lock:
        ensure(s)
        active={r[0] for r in s.db.execute('SELECT id FROM documents')}
        return [dict(id=r['id'],name=jload(r['document'])['name'],removed_at=r['removed_at']) for r in s.db.execute('SELECT * FROM removed_documents ORDER BY removed_at DESC') if r['id'] not in active]

def impact(s,docid):
    with s.lock:
        doc=s.db.execute('SELECT * FROM documents WHERE id=?',(docid,)).fetchone()
        if not doc:raise ValueError('这份资料已不存在，请刷新列表')
        rows=s.db.execute('SELECT DISTINCT r.id,r.kind FROM records r JOIN record_sources rs ON r.id=rs.record_id JOIN sheets sh ON sh.id=rs.sheet_id WHERE sh.document_id=?',(docid,)).fetchall()
        shared=sum(bool(s.db.execute('SELECT 1 FROM record_sources rs JOIN sheets sh ON sh.id=rs.sheet_id WHERE rs.record_id=? AND sh.document_id!=? LIMIT 1',(r['id'],docid)).fetchone()) for r in rows)
        return {'id':docid,'name':doc['name'],'records':len(rows),'orders':sum(r['kind']=='order' for r in rows),'shipments':sum(r['kind']=='shipment' for r in rows),'receipts':sum(r['kind']=='receipt' for r in rows),'shared_records':shared,'other_files':s.db.execute('SELECT COUNT(*) FROM documents WHERE id!=?',(docid,)).fetchone()[0],'reversible':True}

def _preserve_manual(old,new):
    """Carry explicit user edits, review decisions and standalone communication."""
    old_customers={r['id']:dict(r) for r in old.db.execute('SELECT * FROM customers')}
    def customer(cid):
        if not cid:return None
        root=old.root_customer(cid);row=old_customers.get(root) or old_customers.get(cid)
        return new.customer(row['name']) if row else None
    # Replay only fields a person actually changed, never stale imported values.
    for a in old.db.execute("SELECT * FROM audit WHERE action='edit_record' ORDER BY id"):
        row=new.db.execute('SELECT * FROM records WHERE id=?',(a['target'],)).fetchone()
        if not row:continue
        before=jload(a['before_json']);before_payload=jload(before.get('payload'));after=jload(a['after_json']);p=jload(row['payload'])
        for k,v in after.items():
            if k in ['customer_id','state']:continue
            if v!=before_payload.get(k):
                if k=='lines':
                    lines=[dict(x) for x in p.get('lines',[])]
                    for i,line in enumerate(v):
                        prior=next((x for x in before_payload.get('lines',[]) if x['model']==line['model']),{})
                        target=next((x for x in lines if x['model']==line['model']),None)
                        if target is not None:
                            for field,value in line.items():
                                if value!=prior.get(field):target[field]=value
                    p['lines']=lines
                else:p[k]=v
        cid=customer(after.get('customer_id')) if after.get('customer_id')!=before.get('customer_id') else row['customer_id']
        state=after.get('state') if after.get('state')!=before.get('state') else row['state']
        new.db.execute('UPDATE records SET customer_id=?,date=?,currency=?,amount=?,qty=?,state=?,payload=? WHERE id=?',(cid,p.get('date'),p.get('currency'),p.get('amount'),p.get('qty'),state,jdump(p),row['id']))
    for a in old.db.execute("SELECT * FROM audit WHERE action IN ('exclude','merge_record','merge_customer') ORDER BY id"):
        after=jload(a['after_json'])
        if a['action']=='exclude':new.db.execute("UPDATE records SET state='excluded' WHERE id=?",(a['target'],))
        elif a['action']=='merge_record':
            target=after.get('duplicate_of')
            if target and new.db.execute('SELECT 1 FROM records WHERE id=?',(target,)).fetchone():new.db.execute('UPDATE records SET duplicate_of=? WHERE id=?',(target,a['target']))
        elif a['action']=='merge_customer':
            dest=after.get('merged_into')
            if dest and new.db.execute('SELECT 1 FROM customers WHERE id=?',(dest,)).fetchone():
                new.db.execute('UPDATE customers SET merged_into=? WHERE id=?',(dest,a['target']))
                for table in ['records','issues']:new.db.execute(f'UPDATE {table} SET customer_id=? WHERE customer_id=?',(dest,a['target']))
    for row in old.db.execute('SELECT * FROM chats'):
        r=dict(row);r['customer_id']=customer(r['customer_id']);r['order_id']=r['order_id'] if new.db.execute('SELECT 1 FROM records WHERE id=?',(r['order_id'],)).fetchone() else None
        new.db.execute('INSERT OR REPLACE INTO chats VALUES(?,?,?,?,?,?)',tuple(r[k] for k in ['id','name','text','customer_id','order_id','created']))
    for row in old.db.execute('SELECT * FROM openings'):
        new.db.execute('INSERT OR REPLACE INTO openings VALUES(?,?,?,?,?)',(customer(row['customer_id']),row['currency'],row['date'],row['amount'],row['note']))
    from intake import rebuild_warehouse
    rebuild_warehouse(new)
    user_issues={r[0] for r in old.db.execute("SELECT target FROM audit WHERE action IN ('acknowledge','independent','exclude','merge_record')")}
    for i in old.db.execute('SELECT * FROM issues'):
        if i['id'] in user_issues:new.db.execute('UPDATE issues SET status=?,note=? WHERE id=?',(i['status'],i['note'],i['id']))

def change(s,docid,restore=False):
    with s.lock:
        ensure(s);s.db.commit()
        documents=[dict(r) for r in s.db.execute('SELECT * FROM documents ORDER BY created,id')]
        tombstones=[dict(r) for r in s.db.execute('SELECT * FROM removed_documents')]
        if restore:
            item=next((r for r in tombstones if r['id']==docid),None)
            if not item:raise ValueError('没有找到可恢复的资料')
            if any(r['id']==docid for r in documents):return {'ok':True,'restored':True,'name':jload(item['document'])['name']}
            selected=jload(item['document']);documents.append(selected)
        else:
            selected=next((r for r in documents if r['id']==docid),None)
            if not selected:raise ValueError('资料已移除，请刷新列表')
            documents=[r for r in documents if r['id']!=docid]
        # No active state is changed until every remaining source was rebuilt.
        folder=s.data/'removals';folder.mkdir(exist_ok=True)
        backup=folder/(uuid.uuid4().hex+'.sqlite3');dest=sqlite3.connect(backup)
        try:s.db.backup(dest)
        finally:dest.close()
        build=(s.data/'rebuilds'/uuid.uuid4().hex).resolve();build.relative_to(s.data.resolve());build.mkdir(parents=True)
        fresh=None
        try:
            fresh=Store(build)
            from workspace_policy import apply_policy
            from intake import stage,commit
            apply_policy(fresh)
            for doc in sorted(documents,key=lambda d:(d['created'],d['id'])):
                path=(s.data/doc['path']).resolve();path.relative_to(s.data.resolve())
                if not path.is_file():raise ValueError('原始资料缺失，未移除任何内容：'+doc['name'])
                if path.suffix.lower() in ['.xlsx','.xlsm']:fresh.import_file(path,doc['name'])
                else:
                    p=stage(fresh,path=path,name=doc['name']) if path.suffix.lower()=='.docx' else stage(fresh,text=path.read_text(encoding='utf-8'),name=doc['name'])
                    commit(fresh,p['token'])
                fresh.db.execute('UPDATE documents SET name=?,created=?,path=? WHERE id=?',(doc['name'],doc['created'],doc['path'],doc['id']));fresh.db.commit()
            _preserve_manual(s,fresh);ensure(fresh)
            for old in tombstones:fresh.db.execute('INSERT OR REPLACE INTO removed_documents VALUES(?,?,?,?)',tuple(old[k] for k in ['id','document','removed_at','backup']))
            if restore:fresh.db.execute('DELETE FROM removed_documents WHERE id=?',(docid,))
            else:fresh.db.execute('INSERT OR REPLACE INTO removed_documents VALUES(?,?,?,?)',(docid,jdump(selected),NOW(),str(backup.relative_to(s.data))))
            # Keep original history and workspace identity across recalculation.
            fresh.db.execute('DELETE FROM audit')
            for a in s.db.execute('SELECT * FROM audit ORDER BY id'):fresh.db.execute('INSERT INTO audit VALUES(?,?,?,?,?,?,?)',tuple(a))
            generation=s.db.execute("SELECT value FROM workspace_meta WHERE key='workspace_generation'").fetchone()
            if generation:fresh.db.execute('INSERT OR REPLACE INTO workspace_meta VALUES(?,?)',('workspace_generation',generation[0]))
            fresh.audit('restore_document' if restore else 'remove_document',docid,{'name':selected['name']},{'active_files':len(documents),'backup':str(backup.relative_to(s.data))},'恢复来源并重新计算业务数据' if restore else '移除指定来源并从其余资料重新计算；原件及移除前备份保留，可恢复')
            fresh.db.commit();fresh.db.backup(s.db);s.invalidate()
            return {'ok':True,'restored':restore,'name':selected['name'],'active_files':len(documents)}
        finally:
            if fresh:fresh.db.close()
            build.relative_to(s.data.resolve())
            shutil.rmtree(build)
