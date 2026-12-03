'use strict';
(()=>{
 const seed=window.CFID_DEMO,copy=x=>structuredClone(x);let phase=0,run=null,serial=0,contacts=[],advice={},session=[],undoneContacts=new Set();
 const work=()=>copy(seed.phases[phase].work),insights=()=>{const a=copy(seed.phases[phase].insights);for(const c of a.customers){for(const r of contacts.filter(r=>r.customer_id===c.id))c.contact_history.unshift(r);for(const r of c.contact_history)if(undoneContacts.has(r.id))r.state='undone';const last=c.contact_history.find(r=>r.state==='active');if(last){c.last_contact=last;if(last.next_date&&last.next_date>=a.as_of&&!['urgent','data_gap'].includes(c.status)){c.status='scheduled';c.label='已安排联系';c.reasons=['已约定 '+last.next_date+' 继续联系。'];}}else if(c._without_contact){Object.assign(c,c._without_contact);c.last_contact=null;}if(advice[c.id])c.assistant_review=copy(advice[c.id]);}a.assistant_reviewed=Object.keys(advice).length;return a;};
 const endpoint=(input,opts={})=>{const u=new URL(typeof input==='string'?input:input.url,location.href);return{u,path:u.pathname,params:u.searchParams,method:opts.method||'GET',body:typeof opts.body==='string'?JSON.parse(opts.body):{}};};
 const result=(x,status=200)=>new Response(JSON.stringify(x),{status,headers:{'Content-Type':'application/json'}});
 const error=()=>result({error:'浏览器演示仅使用虚构资料。完整文件导入、资料编辑和真实模型连接请使用 Windows 版。'},400);
 const progress=(kind,total)=>{run={id:'demo-run-'+(++serial),kind,status:'running',created:seed.common.as_of+'T12:00:00',done:0,total,applied:0,failed:0,events:[],session_id:'demo-session'};return run;};
 window.CFID_DEMO_STATE={work,insights,reset(){if(run)run.status='stopped';phase=0;run=null;contacts=[];advice={};session=[];undoneContacts.clear();}};
 window.fetch=async(input,opts={})=>{
  const {path:p,params:q,method,body:b}=endpoint(input,opts);if(!p.startsWith('/api/'))return result({error:'演示窗口不发起外部请求。'},400);
  if(method==='GET'){
   if(p==='/api/workspace')return result(work());if(p==='/api/overview')return result(copy(seed.common.overview));if(p==='/api/customer-insights')return result(insights());
   if(p==='/api/record')return result(copy(seed.common.records[q.get('id')]));if(p==='/api/customer')return result(copy(seed.common.customers[q.get('id')]));if(p==='/api/order-timeline')return result(copy(seed.common.timelines[q.get('id')]));
   if(p==='/api/business-memory')return result(copy(seed.common.memory));if(p==='/api/audit'||p==='/api/review')return result(p.endsWith('review')?{items:[],total:0}:[]);
   if(p==='/api/sheet'){const s=copy(seed.common.sheets[q.get('id')]);if(!s)return error();let rows=s.rows.filter(r=>r.row>=Number(q.get('start')||1));if(q.get('q'))rows=rows.filter(r=>JSON.stringify(r.cells).toLowerCase().includes(q.get('q').toLowerCase()));const limit=Number(q.get('limit')||40);s.rows=rows.slice(0,limit);s.next_row=rows[limit]?.row||null;return result(s);}
   if(p==='/api/agent/settings')return result({...copy(seed.common.settings),has_key:true,model:'演示预设场景',demo_mode:true});
   if(p==='/api/agent/status')return result(copy(run));if(p==='/api/agent/history')return result(copy(seed.phases[phase].history));if(p==='/api/agent/plan')return result({total:seed.review_steps.length,order_ids:seed.review_steps.map(s=>s.id),warehouse_groups:0});
   if(p==='/api/agent/session')return result(copy(session));if(p==='/api/agent/evidence')return result(copy(seed.common.evidence[q.get('id')]));return error();
  }
  if(p==='/api/agent/chat'){
   if(run?.status==='running')return result({error:'演示助手正在处理上一项，请稍候。'},400);const r=progress('chat',1);const query=String(b.message||'');const ref=query.toUpperCase().match(/S[O0]\d{8}/)?.[0].replace('S0','SO');const o=work().orders.find(o=>o.ref===ref||query.toLowerCase().includes(o.customer_name.toLowerCase()));let answer,citations=[];
   if(/余额|预付|转入|入账/.test(query)&&seed.common.balances){const all=seed.common.balances.accounts;const named=all.filter(a=>query.toUpperCase().includes(a.customer.split(' ')[1])||ref&&a.rows.some(r=>r.ref===ref));let accounts=named.length?named:all;const cur=query.toUpperCase().match(/\b(UGX|USD)\b/)?.[1];if(cur)accounts=accounts.filter(a=>a.currency===cur);answer='预设余额演示回复：\n'+accounts.map(a=>a.customer+' / '+a.currency+'：'+(a.balance===null?'余额暂留空。'+a.problems.join('；'):'余额 '+Number(a.balance).toLocaleString('en-US')+'。期初 '+a.opening+' + 预付款 '+a.received+' + 转入 '+a.transfer_in+' - 转出 '+a.transfer_out+' - 出库货值 '+a.out+'。')).join('\n\n')+'\n\n截至2026-12-02，全部为虚构账单。各币种分别计算；订单已收齐不会自动生成入账。可在业务追踪 → 客户余额查看逐笔来源。';citations=accounts.map(a=>a.evidence_id);}
   else if(o){answer='预设演示回复：'+o.ref+' 属于 '+o.customer_name+'。订购 '+o.qty+' 件，当前确认出库 '+(o.shipped??'待核对')+' 件，状态为“'+o.ship_state+'”。';const c=seed.common.cases.find(c=>c.ref===o.ref);if(c?.scenario==='conflict')answer+=' 原ERP登记300件，首都实际记录260件，存在40件记录差异，需要后续补装或放行凭证，不能直接断言实物短缺。';if(c?.scenario==='hold')answer+=' 装车完成没有解除暂扣，需要明确的放行记录。';if(c?.scenario==='kpk_erp')answer+=' 该单属于KPK仓，首都聊天不覆盖；核对演示采用ERP明确登记。';citations=['erp:'+o.id];}
   else if(/跟进|客户|趋势/.test(query)){const cs=insights().customers.filter(c=>['urgent','due','declining','data_gap'].includes(c.status)).slice(0,4);answer='预设演示回复：\n'+cs.map(c=>c.name+'：'+c.label+'。'+c.reasons.join(' ')+' 下一步：'+c.action).join('\n\n')+'\n\n评估固定在2026-12-02，仅使用这些虚构订单。';citations=cs.map(c=>'customer:'+c.id);}
   else answer='这是预设演示助手，可查询虚构订单与客户趋势。试试“SO26120106 为什么需要核对？”或“哪些客户需要跟进？”。正式 Windows 版接入你自己的模型服务。';
   session.push({role:'user',content:query});setTimeout(()=>{if(run!==r||r.status!=='running')return;r.answer=answer;r.citations=citations;r.status='complete';r.done=1;session.push({role:'assistant',content:answer,evidence_ids:citations});},700);return result(copy(r));
  }
  if(p==='/api/agent/run'){
   if(b.order_ids)return result({error:'此演示固定重放三个核对场景；逐单核对请使用 Windows 版。'},400);
   if(run?.status==='running')return result({error:'演示任务尚未结束。'},400);const r=progress('review',seed.review_steps.length);r.events.push({phase:'演示',text:'以下为预设核对场景，没有调用真实模型。'});phase=0;seed.review_steps.forEach((s,i)=>setTimeout(()=>{if(r.status!=='running')return;phase=i+1;r.done=phase;r.applied=phase;r.events.push({phase:'证据复核',ref:s.ref,text:s.summary});if(phase===seed.review_steps.length)r.status='complete';},700*(i+1)));return result(copy(r));
  }
  if(p==='/api/agent/stop'){if(run)run.status='stopped';return result({ok:true});}
  if(p==='/api/agent/rollback'){if(run?.status==='running')return result({error:'请先停止演示核对。'},400);const target=Number(b.to_step);const found=target===0?0:seed.phases.findIndex(s=>s.history.some(h=>h.id===target&&h.status==='active')&&s.history[0]?.id===target);if(found<0||found>phase)return result({error:'请选择有效步骤。'},400);const undone=phase-found;phase=found;return result({undone,to_step:target});}
  if(p==='/api/agent/followups'){const ids=b.customer_ids||[];const r=progress('followup',ids.length);for(const c of insights().customers.filter(c=>ids.includes(c.id))){advice[c.id]={id:'demo-advice-'+c.id,effective:true,created:seed.common.as_of+'T12:00:00',reason:'预设演示复核：'+c.reasons.join(' '),next_action:c.action,uncertainties:c.cadence_reliable?[]:['历史不足时继续观察，不判断流失。'],evidence_briefs:[seed.common.evidence['customer:'+c.id]].filter(Boolean)};}setTimeout(()=>{r.status='complete';r.done=ids.length;r.applied=ids.length;},650);return result(copy(r));}
  if(p==='/api/agent/followup-undo'){const id=Object.keys(advice).find(id=>advice[id].id===b.id);if(id)delete advice[id];return result({undone:b.id});}
  if(p==='/api/customer-followup'){
   if(b.undo){undoneContacts.add(b.undo);const record=contacts.find(r=>r.id===b.undo);if(record)record.state='undone';return result({undone:b.undo});}
   if(!b.note?.trim()||!/^\d{4}-\d{2}-\d{2}$/.test(b.contact_date||'')||b.contact_date>seed.common.as_of||b.next_date&&b.next_date<b.contact_date)return result({error:'演示评估日为2026-12-02，请填写有效的日期及联系说明。'},400);
   const r={...b,id:'demo-contact-'+(++serial),created:seed.common.as_of+'T12:00:00',state:'active'};contacts.unshift(r);delete advice[b.customer_id];return result(r);
  }
  return error();
 };
})();
