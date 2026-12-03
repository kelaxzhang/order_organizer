'use strict';
let pendingIntake=null;
const countLabels={orders:'订单',oa_documents:'OA 单',rejected:'驳回版本',lines:'原始明细行',messages:'消息',batches:'货物批次',duplicate_confirmations:'重复确认',additions:'追加记录',daily_summaries:'累计汇报',held_batches:'待放行批次',unclear_batches:'数量待核批次',missing_dates:'缺日期消息',reference_followups:'补充单号',summary_checks:'累计核对',summary_mismatches:'累计差异',sheets:'工作表'};
const originalCloseDrawer=closeDrawer;
closeDrawer=function(){
 if(pendingIntake){const p=pendingIntake;pendingIntake=null;api('/api/intake-cancel',{token:p.token}).catch(()=>{});p.resolve(null);}
 originalCloseDrawer();
};
renderHome=function(){
 $('#screen').innerHTML=`<header class="page-heading intake-heading"><div><h1>接收订单与仓库记录</h1><p>导入文员订单表，或接收首都仓库的出库文字。<br>先检查识别结果，再整理到客户名下。</p></div><span class="intake-local">资料保存在本机</span></header>
 <div class="import-grid intake-grid"><section class="import-card"><h2>粘贴资料</h2><p class="muted">支持带表头的 ERP 表格，以及保留日期的仓库聊天记录。</p><textarea class="chat-box" id="chat-text" placeholder="SO26000001\n示例客户\nUAS 001A\nM18-A 100pcs\n\n仓库聊天请一并保留发送人和日期。" aria-label="订单表格或仓库记录">${esc(sessionStorage.getItem('cfid.chatDraft')||'')}</textarea><div class="card-actions">${btn('保存沟通原文','id="save-communication"')}${btn('识别并预览','id="save-chat"','solid-button')}</div></section>
 <section class="import-card excel-card" id="excel-drop"><h2>选择资料文件</h2><p class="muted">文员 Excel、原有总表与客户分表、首都仓库 DOCX。仓库文档只读取文字。</p><div class="intake-file-art" aria-hidden="true"><span>订单表格</span><span>仓库记录</span></div><div class="intake-scope"><b>本次增加</b><p>客户资料、商品编码、仓库资料、税额与开票信息、审批过程。</p></div><div class="card-actions"><span class="text-small">Excel / DOCX · 单份 40 MB 以内</span>${btn('选择文件','id="choose-excel"','solid-button')}</div></section></div>
 <div class="import-progress" id="import-progress" role="status"></div>
 <details class="intake-rules"><summary>仓库记录如何整理</summary><div><p>重复确认合并为同一批，明确追加另计。</p><p>每日累计只作核对，暂不放行的货物不计入确认出库。</p><p>实际出库出现差异时，首都仓库文字记录优先。</p></div></details>
 <section class="intake-documents"><header class="section-head"><h2>已接收的资料</h2><p>${overview.documents.length} 份文件 · ${workbench.counts.orders} 笔订单 · ${workbench.counts.shipments} 条出库</p></header>${overview.documents.length?`<div class="table-wrap"><table class="doc-table"><thead><tr><th>资料</th><th>内容</th><th>操作</th></tr></thead><tbody>${overview.documents.map(d=>`<tr><td><div class="filename">${esc(d.name)}</div></td><td>${esc(({erp:'文员订单与审批',warehouse:'仓库消息原文',checking:'销售总表',congo:'客户分表'})[d.kind]||'原始资料')}</td><td><div class="actions-inline">${btn('查看来源',`data-document="${esc(d.id)}"`)}<a href="/api/original?id=${encodeURIComponent(d.id)}">下载原件</a></div></td></tr>`).join('')}</tbody></table></div>`:'<div class="wb-empty">资料库为空。选择文件或粘贴资料后，可以先预览识别结果。</div>'}</section>
 ${overview.chats.length?`<section class="intake-documents"><header class="section-head"><h2>沟通原文</h2></header>${overview.chats.map(c=>`<div class="detail-flow"><span>${esc(c.name)}</span>${btn('查看原文',`data-chat="${esc(c.id)}"`)}</div>`).join('')}</section>`:''}
 <footer class="workspace-foot"><span>原文、来源与处理依据均可追溯。</span><div class="actions-inline"><a href="/api/backup">备份全部资料</a>${btn('操作记录','id="show-audit"')}</div></footer>`;
 $('#chat-text').oninput=e=>sessionStorage.setItem('cfid.chatDraft',e.target.value);
 const drop=$('#excel-drop');for(const event of ['dragenter','dragover'])drop.addEventListener(event,e=>{e.preventDefault();drop.classList.add('dragging');});
 for(const event of ['dragleave','drop'])drop.addEventListener(event,e=>{e.preventDefault();drop.classList.remove('dragging');});drop.addEventListener('drop',e=>importFiles(e.dataTransfer.files));
};
function showIntakePreview(p){
 const previous=pendingIntake;if(previous){pendingIntake=null;previous.resolve(null);}
 openDrawer('检查识别结果',`<p class="intake-file-name">${esc(p.name)}</p><div class="intake-counts">${Object.entries(p.counts).filter(([k,v])=>k in countLabels&&v).map(([k,v])=>`<div><strong>${fmt(v,0)}</strong><span>${countLabels[k]}</span></div>`).join('')}</div><section class="detail-section"><h3>${esc(p.title)}</h3><p class="muted">${p.scope.map(esc).join('、')}</p>${p.rows.length?`<div class="wb-table-scroll"><table class="wb-table intake-preview-table"><thead><tr><th>订单 / 日期</th><th>客户</th><th>货物</th><th>${p.kind==='erp'?'金额':'识别状态'}</th></tr></thead><tbody>${p.rows.map(r=>`<tr><td>${esc(r.ref)}<small>${esc(r.date||'日期待补')}</small></td><td>${esc(r.customer)}</td><td>${esc(r.detail)}</td><td>${p.kind==='erp'?fmt(r.amount)+' '+esc(r.currency):esc(r.status)}</td></tr>`).join('')}</tbody></table></div><p class="muted">展示前 ${p.rows.length} 条；确认后处理全部记录。</p>`:''}</section><section class="detail-section"><h3>本次处理规则</h3><ul class="intake-rule-list">${p.rules.map(x=>`<li>${esc(x)}</li>`).join('')}</ul></section><div class="form-error" id="intake-error" role="alert"></div><div class="intake-confirm"><p>确认后写入资料库，客户订单与业务追踪会同步更新。</p>${btn('确认导入','id="commit-intake"','solid-button')}</div>`,'资料预览',true);
 return new Promise(resolve=>{pendingIntake={token:p.token,resolve};});
}
importFiles=async function(files){
 if(busy)return notify('正在处理资料，请稍候。');busy=true;
 try{for(const f of files){if(!/\.(xlsx|xlsm|docx)$/i.test(f.name))throw Error('请选择 Excel 或 DOCX 文件');if(f.size>40000000)throw Error('单份文件不能超过 40 MB');const el=$('#import-progress');if(el){el.textContent='正在识别 '+f.name+'…';el.classList.add('working');}const p=await api('/api/intake-preview?name='+encodeURIComponent(f.name),f,'PUT');if(el){el.classList.remove('working');el.textContent='已读取，请检查预览。';}const result=await showIntakePreview(p);if(!result)break;}}
 catch(error){err(error);const el=$('#import-progress');if(el){el.classList.remove('working');el.textContent=error.message;}}
 finally{busy=false;$('#excel-input').value='';}
};
async function previewIntakeText(){
 if(busy)return notify('正在处理资料，请稍候。');const text=$('#chat-text').value.trim();if(!text)return notify('请先粘贴订单表格或仓库记录。');busy=true;
 try{const p=await api('/api/intake-preview',{text,name:'粘贴的业务资料'});const result=await showIntakePreview(p);if(result){sessionStorage.removeItem('cfid.chatDraft');if(view==='home')renderHome();}}
 catch(error){err(error);}finally{busy=false;}
}
document.addEventListener('click',async e=>{
 const el=e.target.closest('button');if(!el)return;
 if(el.id==='save-communication'){const text=$('#chat-text').value.trim();if(text)chatForm(text);else notify('请先粘贴沟通原文。');}
 if(el.id==='commit-intake'&&pendingIntake){const p=pendingIntake;el.disabled=true;
  try{const result=await api('/api/intake-commit',{token:p.token});pendingIntake=null;await reload();renderMain();closeDrawer();p.resolve(result);notify(result.duplicate?result.message:'资料已导入，客户订单与出库已更新。');}
  catch(error){$('#intake-error').textContent=error.message+'。请关闭预览后重新选择资料。';p.resolve(null);}finally{el.disabled=false;}
 }
});
const originalOrderDetail=showWorkbenchOrder;
showWorkbenchOrder=function(o,original){
 originalOrderDetail(o,original);if(!o.customer_code&&!o.warehouse&&!o.approval)return;
 if(o.import_profile==='erp_selected'){
  const section=Array.from($$('#drawer-body .detail-section')).find(s=>$('h3',s)?.textContent==='商品明细');
  if(section)section.innerHTML=`<h3>商品明细</h3><div class="wb-table-scroll"><table class="wb-table"><thead><tr><th>型号</th><th>商品编码</th><th>订购数量</th><th>确认出库</th><th>待出库</th></tr></thead><tbody>${o.lines.map(l=>`<tr><td>${esc(l.model)}</td><td>${esc(l.code||'—')}</td><td>${qty(l.qty)}</td><td>${qty(l.shipped)}</td><td>${qty(l.remaining)}</td></tr>`).join('')}</tbody></table></div>`;
 }
 const w=o.warehouse||{},tax=o.tax||{},a=o.approval||{};
 const markup=`<section class="detail-section"><h3>客户与仓库资料</h3><div class="detail-grid">${[['客户编码',o.customer_code],['联系电话',o.customer_phone],['仓库编码',w.code],['仓库名称',w.name],['仓管员',w.keeper],['税额',tax.amount==null?'—':fmt(tax.amount)+' '+o.currency],['是否开票',tax.invoice_issued==='Yes'?'已开票':tax.invoice_issued==='No'?'未开票':'—']].map(([k,v])=>`<div><label>${k}</label>${esc(v||'—')}</div>`).join('')}</div></section>${o.approval?`<section class="detail-section"><h3>审批过程</h3><div class="approval-current"><strong>${esc(a.result==='--'?a.status:a.result)}</strong><span>当前负责人 ${esc(a.owner||'—')}</span></div>${(o.approval_versions||[a]).map((v,i)=>`<details class="approval-version" ${i===0?'open':''}><summary>${esc(v.oa)} <span>${esc(v.result==='--'?v.status:v.result)}${v.rejected?' · 历史版本':''}</span></summary><div class="detail-grid"><div><label>审批编号</label>${esc(v.number)}</div><div><label>创建人</label>${esc(v.creator)}</div><div><label>创建时间</label>${esc(v.created)}</div><div><label>更新时间</label>${esc(v.updated)}</div>${v.completed?`<div><label>完成时间</label>${esc(v.completed)}</div>`:''}</div><div class="approval-timeline">${(v.history||'').split(/\r?\n/).filter(Boolean).map(line=>{const parts=line.replace(/;$/,'').split('|');return `<div class="approval-step"><strong>${esc(parts[0])}</strong><span>${esc(parts[1]||'')} · ${esc(parts[2]||'')}</span>${parts[4]?`<p>${esc(parts[4])}</p>`:''}</div>`;}).join('')||'<p>未提供审批节点记录。</p>'}</div></details>`).join('')}</section>`:''}`;
 const originalSection=Array.from($$('#drawer-body .detail-section')).find(s=>$('h3',s)?.textContent==='原订单信息');
 if(originalSection)originalSection.insertAdjacentHTML('beforebegin',markup);else $('#drawer-body').insertAdjacentHTML('beforeend',markup);
};
const originalOrderEditFields=orderEditFields;
orderEditFields=function(r){
 if(r.import_profile!=='erp_selected')return originalOrderEditFields(r);
 const w=r.warehouse||{},t=r.tax||{};
 return `${inputField('销售员','rep',r.rep)}${inputField('OA / ERP 编号','oa',r.oa)}${inputField('客户编码','customer_code',r.customer_code)}${inputField('联系电话','customer_phone',r.customer_phone)}${inputField('仓库编码','warehouse_code',w.code)}${inputField('仓库名称','warehouse_name',w.name)}${inputField('仓管员','warehouse_keeper',w.keeper)}${inputField('税额','tax_amount',t.amount,'number','step="any" min="0"')}<label class="field">开票状态<select name="invoice_issued"><option value="">未提供</option><option value="Yes" ${t.invoice_issued==='Yes'?'selected':''}>已开票</option><option value="No" ${t.invoice_issued==='No'?'selected':''}>未开票</option></select></label><div class="field full"><span>商品型号、编码与数量</span><div class="editable-lines">${r.lines.map((l,i)=>`<div><b>${esc(l.model)}</b>${inputField('商品编码','line_code_'+i,l.code)}${inputField('数量','line_qty_'+i,l.qty,'number','step="any" min="0"')}</div>`).join('')}</div></div>`;
};
