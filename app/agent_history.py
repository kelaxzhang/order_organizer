"""Agent decisions are a reversible layer, never destructive edits to sources."""
from __future__ import annotations
import hashlib,uuid
from domain import jdump,jload,NOW

def init(store):
 with store.lock:
  store.db.executescript('''
  CREATE TABLE IF NOT EXISTS agent_decisions(order_id TEXT PRIMARY KEY,payload TEXT,fingerprint TEXT,step_id INTEGER);
  CREATE TABLE IF NOT EXISTS agent_steps(id INTEGER PRIMARY KEY AUTOINCREMENT,created TEXT,run_id TEXT,order_id TEXT,ref TEXT,summary TEXT,before_json TEXT,after_json TEXT,fingerprint TEXT,status TEXT DEFAULT 'active');
  CREATE TABLE IF NOT EXISTS agent_sessions(id TEXT PRIMARY KEY,created TEXT,messages TEXT);
  CREATE TABLE IF NOT EXISTS agent_runs(id TEXT PRIMARY KEY,created TEXT,kind TEXT,status TEXT,payload TEXT);
  ''');store.db.commit()

def fingerprint(store):
 h=hashlib.sha256()
 for table,query in [('documents','SELECT id,hash FROM documents ORDER BY id'),('records','SELECT id,kind,customer_id,order_id,date,currency,amount,qty,state,duplicate_of,payload FROM records ORDER BY id'),('customers','SELECT id,name,merged_into FROM customers ORDER BY id'),('shipment_allocations','SELECT * FROM shipment_allocations ORDER BY id')]:
  for row in store.db.execute(query):h.update(jdump(list(row)).encode())
 from business_memory import digest
 vocabulary=digest(store)
 if vocabulary:h.update(vocabulary.encode())
 return h.hexdigest()

def apply(store,order_id,payload,run_id,expected):
 with store.lock:
  if fingerprint(store)!=expected:raise ValueError('核对期间资料发生了变化，请重新核对；尚未写入本次结果。')
  before=store.db.execute('SELECT * FROM agent_decisions WHERE order_id=?',(order_id,)).fetchone();before=dict(before) if before else None
  after={'order_id':order_id,'payload':jdump(payload),'fingerprint':expected}
  if before and before['payload']==after['payload'] and before['fingerprint']==expected:return None
  try:
   cur=store.db.execute('INSERT INTO agent_steps(created,run_id,order_id,ref,summary,before_json,after_json,fingerprint) VALUES(?,?,?,?,?,?,?,?)',(NOW(),run_id,order_id,payload.get('display_ref') or payload['ref'],payload['summary'],jdump(before),jdump(after),expected))
   step=cur.lastrowid;store.db.execute('INSERT OR REPLACE INTO agent_decisions VALUES(?,?,?,?)',(order_id,after['payload'],expected,step));store.db.commit();store.invalidate();return step
  except Exception:store.db.rollback();raise

def history(store):
 with store.lock:
  current=fingerprint(store)
  return [dict({k:r[k] for k in ['id','created','run_id','order_id','ref','summary','status']},effective=r['fingerprint']==current) for r in store.db.execute('SELECT * FROM agent_steps ORDER BY id DESC LIMIT 300')]

def rollback(store,to_step):
 """Undo all active agent changes after an exact retained step; 0 = initial."""
 with store.lock:
  to_step=int(to_step)
  if to_step<0:raise ValueError('还原位置不正确')
  if to_step and not store.db.execute("SELECT 1 FROM agent_steps WHERE id=? AND status='active'",(to_step,)).fetchone():raise ValueError('该步骤已撤回或不存在，请刷新操作记录。')
  rows=store.db.execute("SELECT * FROM agent_steps WHERE status='active' AND id>? ORDER BY id DESC",(to_step,)).fetchall()
  try:
   for row in rows:
    current=store.db.execute('SELECT * FROM agent_decisions WHERE order_id=?',(row['order_id'],)).fetchone()
    if not current or current['step_id']!=row['id']:raise ValueError('处理记录已变化，请刷新后重试；业务资料未被覆盖。')
    before=jload(row['before_json'])
    if before:store.db.execute('INSERT OR REPLACE INTO agent_decisions VALUES(?,?,?,?)',(before['order_id'],before['payload'],before['fingerprint'],before['step_id']))
    else:store.db.execute('DELETE FROM agent_decisions WHERE order_id=?',(row['order_id'],))
    store.db.execute("UPDATE agent_steps SET status='undone' WHERE id=?",(row['id'],))
   store.db.commit();store.invalidate()
  except Exception:store.db.rollback();raise
  return {'undone':len(rows),'to_step':to_step}
