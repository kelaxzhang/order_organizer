'use strict';
const intakeHomeWithSources=renderHome;
renderHome=function(){
 intakeHomeWithSources();
 $$('.intake-documents .doc-table tbody tr').forEach((row,i)=>{const doc=overview.documents[i];if(doc)$('.actions-inline',row).insertAdjacentHTML('beforeend',btn('移除',`data-file-remove="${esc(doc.id)}"`,'text-button remove-file'));});
 if(overview.removed_documents?.length){const host=$('.intake-documents');host.insertAdjacentHTML('afterend',`<details class="removed-files"><summary>已移除的资料（${overview.removed_documents.length}）</summary><p>原件保留在本机，恢复后会与当前资料一起重新整理。</p>${overview.removed_documents.map(d=>`<div class="removed-file-row"><div><strong>${esc(d.name)}</strong><small>移除于 ${esc(d.removed_at.replace('T',' '))}</small></div>${btn('恢复',`data-file-restore="${esc(d.id)}"`,'outline-button')}</div>`).join('')}</details>`);}
};
async function previewDocumentRemoval(id){
 const x=await api('/api/document-impact?id='+encodeURIComponent(id));
 openDrawer('移除这份资料',`<p class="intake-file-name">${esc(x.name)}</p><p class="wb-explanation">移除后会从其余 ${x.other_files} 份资料重新计算客户、订单、出库和待办。</p><div class="intake-counts"><div><strong>${fmt(x.records,0)}</strong><span>使用此来源的记录</span></div><div><strong>${fmt(x.shared_records,0)}</strong><span>同时有其他来源</span></div></div><section class="detail-section"><h3>会如何处理</h3><p>仅由这份资料提供的业务会退出当前列表。有其他来源的业务会按剩余资料重新整理，失去依据的关联会重新列入待办。</p><p>人工修改与沟通原文会保留。此操作可在“已移除的资料”中恢复。</p></section><div class="form-error" id="document-error" role="alert"></div><div class="intake-confirm"><p>请核对上方文件名，确认要移除的资料。</p>${btn('移除这份资料',`data-file-remove-confirm="${esc(id)}"`,'solid-button')}</div>`,'资料管理');
}
document.addEventListener('click',async e=>{
 const b=e.target.closest('button');if(!b)return;
 try{
  if(b.dataset.fileRemove)return await previewDocumentRemoval(b.dataset.fileRemove);
  if(b.dataset.fileRemoveConfirm||b.dataset.fileRestore){
   if(busy)return notify('正在整理资料，请稍候。');busy=true;b.disabled=true;const id=b.dataset.fileRemoveConfirm||b.dataset.fileRestore;const restore=!!b.dataset.fileRestore;b.textContent='正在重新整理…';
   try{const result=await api(restore?'/api/document-restore':'/api/document-remove',{id});await reload();renderMain();animateScreen();closeDrawer();notify(result.name+(restore?' 已恢复。':' 已移除，可在已移除资料中恢复。'));}
   catch(error){if($('#document-error'))$('#document-error').textContent=error.message;else err(error);}
   finally{busy=false;b.disabled=false;b.textContent=restore?'恢复':'移除这份资料';}
  }
 }catch(error){err(error);}
});
function evidenceBlock(d){
 const type={missing:'缺失字段',conflict:'数值冲突',reference:'缺少对照',status:'状态与依据'}[d.type]||'待核实';
 return `<article class="problem-evidence"><header><h3>${esc(d.field)}</h3><span>${type}</span></header>${d.type==='conflict'?`<div class="evidence-comparison"><div><label>当前记录</label><strong>${esc(d.value)}</strong><small>${esc(d.location?.text||'当前来源')}</small></div><div><label>${esc(d.comparison_label||'对照记录')}</label><strong>${esc(d.comparison)}</strong><small>${esc(d.comparison_location?.text||'对照依据见说明')}</small></div></div>`:d.type==='missing'?`<div class="evidence-missing"><b>${esc(d.value)}</b><span>${esc(d.location?.text||'原始来源')}</span></div>`:`<p class="evidence-location">${esc(d.location?.text||'')}</p>`}<p>${esc(d.explanation)}</p><div class="evidence-action"><span>需要补充或确认</span><p>${esc(d.action)}</p></div></article>`;
}
showTask=async function(id){
 const t=workbench.todos.find(t=>t.id===id);if(!t)return;
 if(t.items){
  openDrawer(t.title,`<p class="wb-explanation">逐条列出缺失内容与来源；已确认的数量照常展示。</p>${t.items.map(r=>`<section class="task-record-evidence"><header><div><h3>${esc(r.customer_name)}</h3><p>${esc(r.ref||'单号未填写')} · ${esc(r.date||'日期未填写')} · ${esc(r.model||'')} ${r.qty==null?'':fmt(r.qty,0)+' 件'}</p></div>${btn('打开记录',`data-record="${esc(r.record_id)}"`,'outline-button')}</header>${r.details.map(evidenceBlock).join('')}${sourceLinks(r.sources)}</section>`).join('')}`,'待办详情',true);return;
 }
 openDrawer(t.ref||t.customer_name,`<div class="wb-detail-meta"><span>${esc(t.customer_name)}</span><span>${kindName(t.kind)}</span></div>${(t.details||[]).map(evidenceBlock).join('')}<div class="section-actions">${btn('查看业务记录',`data-record="${esc(t.record_id)}"`,'solid-button')}${btn('修正信息',`data-edit="${esc(t.record_id)}"`,'outline-button')}</div><section class="detail-section"><h3>来源位置</h3>${sourceLinks(t.sources)}</section>${t.issue_ids?.length?`<details class="record-fields"><summary>处理原始核对项</summary>${t.issue_ids.map(id=>btn('打开核对项',`data-issue="${esc(id)}"`)).join('')}</details>`:''}`,'待办详情',true);
};
