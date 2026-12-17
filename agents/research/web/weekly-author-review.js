/* Show actual weekly investigation receipts alongside the existing author page. */
(() => {
  'use strict';
  let controller;
  const text=(tag,value)=>{const n=document.createElement(tag);n.textContent=value||'';return n;};
  function link(url,label){
    try {const u=new URL(url);if(!['http:','https:'].includes(u.protocol)||u.username)return null;
      const a=text('a',label||u.hostname);a.href=u.href;a.target='_blank';a.rel='noopener noreferrer';return a;
    } catch{return null;}
  }
  async function show(id){
    if(!id)return;controller?.abort();controller=new AbortController();
    try{
      const response=await fetch('/api/weekly-scholars/authors/'+encodeURIComponent(id)+'/latest',{signal:controller.signal,credentials:'same-origin'});
      if(!response.ok)throw Error('调查记录暂不可用');
      const payload=await response.json(),root=document.querySelector('#author-detail');
      if(!payload.found||root?.dataset.authorId!==id)return;
      root.querySelector('#weekly-author-review')?.remove();
      const r=payload.review,s=r.startup||{},card=text('section');card.id='weekly-author-review';card.className='panel author-section';card.style.padding='20px';
      const labels={FOUNDER_CONFIRMED:'已确认创办企业',STARTUP_RELATED:'已披露企业关系；未确认创业',NO_STARTUP_EVIDENCE:'本轮未发现可确认的创业证据',STARTUP_CANDIDATE:'创业关系待核实',IDENTITY_UNCERTAIN:'身份仍需核实'};
      card.append(text('h2','每周采集：本轮创业调查'),text('p',labels[r.startup_status]||r.startup_status),
        text('p','调查时间：'+new Date(s.completed_at||r.completed_at).toLocaleString()),
        text('p',s.review_reused_without_new_search?'本轮复用未变化的有效调查，不计为新检索。':s.mode==='chat_assisted_source_review'?'执行方式：当前对话辅助联网调查。':'执行方式：执行器检索及已存证据复核。'));
      if(s.limitations)card.append(text('p',Array.isArray(s.limitations)?s.limitations.join('；'):s.limitations));
      card.append(text('p','未发现创业证据不等于确定未创业；企业任职、研究合作和创始关系分别记录。'));
      const sources=[...(s.sources||[]),...(s.reviewed_sources||[])];
      if(s.review?.source_url)sources.push({url:s.review.source_url,quote:s.review.quote,note:s.review.relationship_reason});
      const seen=new Set();
      for(const source of sources){
        const url=source.url||source.source_url;if(!url||seen.has(url))continue;seen.add(url);
        const a=link(url,'原始来源');if(!a)continue;
        const d=text('details'),summary=text('summary',source.title||new URL(url).hostname);d.append(summary,a);
        for(const value of [source.quote,source.note,source.summary])if(value)d.append(text('p',value));card.append(d);
      }
      const receipts=s.search_receipts||[];
      const details=text('details');details.append(text('summary','检索记录（'+receipts.length+'条）'));
      for(const receipt of receipts){
        const query=receipt.query||receipt.q||receipt.search_query;
        details.append(text('p',query?String(query):'已保存工具检索回执'));
        if(receipt.result_note)details.append(text('p',receipt.result_note));
        for(const url of receipt.source_urls||[]){const a=link(url);if(a){details.append(a,document.createElement('br'));}}
      }card.append(details);
      for(const cid of r.company?.company_ids||[]){const a=text('a','查看已关联科研创业公司');a.href='/research-startups?id='+encodeURIComponent(cid);card.append(a);}
      (root.querySelector('#author-companies')||root.lastElementChild).after(card);
    }catch(e){if(e.name!=='AbortError')console.warn('weekly author review:',e.message);}
  }
  document.addEventListener('weekly-author-ready',e=>show(e.detail.author_id));
  const id=document.querySelector('#author-detail')?.dataset.authorId;if(id)show(id);
})();
