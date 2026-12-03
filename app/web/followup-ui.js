'use strict';
let followAgentJob=null,followAgentTimer=null,followAgentSeen='',followAgentError='',followAgentStarting=false;
function visibleFollowCustomers(){
 if(!customerInsights)return [];
 return customerInsights.customers.filter(c=>matches(c.search)).filter(c=>followFilter==='all'||followFilter==='suggested'&&followStatuses.has(c.status)||followFilter==='planned'&&['scheduled','paused'].includes(c.status)||followFilter==='observe'&&['observe','no_orders','regular'].includes(c.status)).slice(wbPage*18,(wbPage+1)*18);
}
function followAgentLive(){return followAgentJob&&['queued','running'].includes(followAgentJob.status);}
function followAgentProgress(){
 const r=followAgentJob;
 if(!r||r.kind!=='followup')return '历史不足时继续观察，保留人工联系安排。';
 if(followAgentLive())return `正在判断 ${r.done} / ${r.total} 位 · ${r.events?.at(-1)?.ref||'准备读取资料'}`;
 return `${({complete:'本轮已完成',partial:'本轮部分完成',stopped:'本轮已停止',error:'本轮未完成',interrupted:'上次判断已中断'})[r.status]||'本轮已结束'} · 保存 ${r.applied} 位${r.failed?' · '+r.failed+' 位保留规则建议':''}${r.error?' · '+r.error:''}`;
}
function updateFollowAgentBar(){
 const bar=$('#followup-ai-bar');if(!bar)return;const rows=visibleFollowCustomers(),live=followAgentLive();
 bar.innerHTML=`<div><strong>让助手辅助判断 <span class="follow-agent-count">已判断 ${customerInsights.assistant_reviewed||0} 位</span></strong><p>对照订单、出库依据和联系安排。</p><div class="follow-agent-progress" role="status" aria-live="polite">${esc(followAgentError||followAgentProgress())}</div></div><div class="follow-agent-actions"><button class="outline-button" data-follow-assess-page ${live||followAgentStarting||!rows.length?'disabled':''}>${followAgentStarting?'正在开始…':`判断本页 ${rows.length} 位客户`}</button>${live?'<button class="outline-button" data-follow-assess-stop>停止</button>':''}</div>`;
}
const beforeFollowAgentList=renderFollowups;
renderFollowups=function(){beforeFollowAgentList();if(!customerInsights)return;const note=$('.follow-note');if(note&&customerInsights.coverage.days<56)note.innerHTML=`<span class="full-follow-note">${esc(note.textContent)}</span><span class="compact-follow-note">仅 ${customerInsights.coverage.days} 天记录，暂不据此判断流失。</span>`;const bar=document.createElement('section');bar.id='followup-ai-bar';bar.className='follow-agent-bar';bar.setAttribute('aria-label','助手辅助判断');$('.follow-filters').after(bar);updateFollowAgentBar();
 for(const b of $$('.customer-growth-link')){const c=customerInsights.customers.find(c=>c.id===b.dataset.growthCustomer);if(!c?.assistant_review)continue;const mark=document.createElement('small');mark.className='follow-assistant-mark';mark.textContent=c.assistant_review.effective?'助手已判断':'资料更新 · 待重判';b.closest('td').append(mark);}
};
function assessmentHtml(c){
 const r=c.assistant_review,live=followAgentLive();let text='<p>对照该客户的订单、出库依据、历史节奏和联系安排，辅助决定下一步。</p>';
 if(r?.effective){const seen=new Set();const refs=(r.evidence_briefs||[]).flatMap(b=>b.sources||[]).filter(s=>{const k=s.sheet_id+':'+s.row;if(seen.has(k))return false;seen.add(k);return true;});
 text=`<p class="follow-assessment-date">助手已判断 · ${esc(r.created.replace('T',' '))}</p><p class="follow-assessment-reason">${esc(r.reason)}</p>${r.uncertainties?.length?`<p class="follow-assessment-unknown">仍需确认：${r.uncertainties.map(esc).join('；')}</p>`:''}<details class="follow-assessment-evidence"><summary>查看依据与原规则</summary><p>原规则：${esc(c.rule_label||'—')}。${(c.rule_reasons||[]).map(esc).join(' ')}</p>${(r.evidence_briefs||[]).slice(0,5).map(e=>`<pre>${esc(e.text)}</pre>`).join('')}${sourceLinks(refs.slice(0,10))}</details>`;
 }else if(r)text='<p class="follow-assessment-unknown">订单、规则或联系安排已更新，旧建议暂不采用。可以重新判断，也可以查看原规则。</p>';
 return `<section class="follow-assessment"><h3>助手辅助判断</h3>${text}<div class="follow-agent-actions"><button class="outline-button" data-follow-assess-customer="${esc(c.id)}" ${live||followAgentStarting?'disabled':''}>${live?'助手正在判断…':r?'重新判断这位客户':'判断这位客户'}</button>${r?`<button data-follow-assess-undo="${esc(r.id)}" class="outline-button" ${live?'disabled':''}>撤回建议</button>`:''}</div><div class="profile-agent-progress" role="status">${live?esc(followAgentProgress()):''}</div></section>`;
}
const beforeAgentGrowthDetail=growthDetail;
growthDetail=function(c){return beforeAgentGrowthDetail(c).replace('<section class="detail-section"><h3>建议下一步</h3>',assessmentHtml(c)+'<section class="detail-section"><h3>建议下一步</h3>');};
async function refreshFollowAdvice(){
 const scroll=$('#workspace').scrollTop,drawerScroll=$('#drawer-body').scrollTop,openCustomer=Boolean($('.customer-growth'));
 await reload();renderMain();$('#workspace').scrollTop=scroll;
 if(openCustomer&&customerInsights.customers.some(c=>c.id===growthCustomer)){showCustomerGrowth(growthCustomer);$('#drawer-body').scrollTop=drawerScroll;}
}
async function startFollowAdvice(ids){
 if(followAgentStarting||followAgentLive())return;followAgentStarting=true;followAgentError='';updateFollowAgentBar();
 try{followAgentJob=await api('/api/agent/followups',{customer_ids:ids});followAgentSeen='';pollFollowAdvice();updateFollowAgentBar();const scroll=$('#drawer-body').scrollTop;if($('.customer-growth')){showCustomerGrowth(growthCustomer);$('#drawer-body').scrollTop=scroll;}}
 catch(e){followAgentError=e.message;updateFollowAgentBar();notify(e.message);if(e.message.includes('API Key')){closeDrawer();await assistantOpen('settings');}}
 finally{followAgentStarting=false;updateFollowAgentBar();}
}
function pollFollowAdvice(){
 if(followAgentTimer)return;
 followAgentTimer=setInterval(async()=>{try{
  const r=await api('/api/agent/status');if(!r||r.kind!=='followup'){clearInterval(followAgentTimer);followAgentTimer=null;return;}followAgentJob=r;updateFollowAgentBar();for(const e of $$('.profile-agent-progress'))e.textContent=followAgentProgress();
  if(!followAgentLive()){clearInterval(followAgentTimer);followAgentTimer=null;if(followAgentSeen!==r.id){followAgentSeen=r.id;await refreshFollowAdvice();notify(r.status==='complete'?'助手已给出建议，可查看依据或撤回':'本轮判断已结束，未完成的客户保留原规则建议');}}
 }catch(e){clearInterval(followAgentTimer);followAgentTimer=null;followAgentError='暂时没有读到判断进度，请刷新页面重试。';updateFollowAgentBar();}},1500);
}
document.addEventListener('click',async e=>{const b=e.target.closest('button');if(!b||b.disabled)return;try{
 if(b.hasAttribute('data-follow-assess-page'))await startFollowAdvice(visibleFollowCustomers().map(c=>c.id));
 else if(b.dataset.followAssessCustomer)await startFollowAdvice([b.dataset.followAssessCustomer]);
 else if(b.hasAttribute('data-follow-assess-stop')){await api('/api/agent/stop',{});notify('已请求停止，已保存的建议仍可查看和撤回');}
 else if(b.dataset.followAssessUndo){b.disabled=true;await api('/api/agent/followup-undo',{id:b.dataset.followAssessUndo});await refreshFollowAdvice();notify('已撤回助手建议');}
 }catch(error){b.disabled=false;notify(error.message);}});
api('/api/agent/status').then(r=>{if(r?.kind==='followup'){followAgentJob=r;updateFollowAgentBar();if(followAgentLive())pollFollowAdvice();}}).catch(()=>{});
// The assistant occupies the whole phone viewport, so its focus stays inside.
document.addEventListener('keydown',e=>{if(e.key!=='Tab'||!matchMedia('(max-width:760px)').matches||!$('#assistant-panel')?.classList.contains('is-open'))return;const list=$$('button:not([disabled]),input:not([disabled]),textarea,select,a[href]',$('#assistant-panel')).filter(x=>x.getClientRects().length);const first=list[0],last=list.at(-1);if(e.shiftKey&&document.activeElement===first){e.preventDefault();last?.focus();}else if(!e.shiftKey&&document.activeElement===last){e.preventDefault();first?.focus();}},true);
