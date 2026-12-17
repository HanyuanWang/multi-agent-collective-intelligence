'use strict';
/* Extends the existing library and detail dialog; leaves preanalysis.js intact. */
(() => {
  const fallback=[
    {id:'rsi',label:'递归自我改进（RSI）',aliases:['RSI','recursive self-improvement','递归自我改进'],children:[]},
    {id:'robotics',label:'具身智能与机器人',aliases:['具身智能','embodied intelligence','embodied AI'],children:[]},
    {id:'science',label:'AI for Science',aliases:['AI for Science','AIforScience','AI4Science','人工智能科学发现'],children:[]}
  ];
  let catalog=fallback,subtopicParent='',lastDiscoveryKey='',discoverySequence=0;
  const attempted=new Set();
  const norm=s=>String(s||'').normalize('NFKC').toLocaleLowerCase().replace(/[^\p{L}\p{N}]+/gu,' ').trim();
  function identify(query) {
    const q=norm(query);
    for(const t of catalog){
      if([t.label,...t.aliases||[]].some(a=>norm(a)===q))return {topic:t,child:null};
    }
    for(const t of catalog){
      for(const c of t.children||[])if([c.label,...c.aliases||[]].some(a=>norm(a)===q))return {topic:t,child:c};
    }
    return {topic:null,child:null};
  }
  function selection(){
    const inferred=identify($('library-query').value),selected=catalog.find(t=>t.id===$('library-topic').value);
    return {topic:selected||inferred.topic,child:selected?null:inferred.child};
  }
  function isMode(){
    return $('library-layer').value==='indexed'&&
      ($('library-field').value==='topic'||$('library-field').value==='all'&&Boolean(selection().topic));
  }
  function fillTopics(){
    const select=$('library-topic'),chosen=select.value;
    clear(select);const all=el('option','','按搜索词识别');all.value='';select.append(all);
    for(const t of catalog){const o=el('option','',t.label);o.value=t.id;select.append(o);}
    select.value=catalog.some(t=>t.id===chosen)?chosen:'';
  }
  function sync(){
    const enabled=isMode(),pick=selection(),acquired=$('library-layer').value==='acquired';
    $('library-topic').disabled=acquired;
    const parent=pick.topic?.id||'';
    if(parent!==subtopicParent){
      const select=$('library-subtopic'),selected=select.value;clear(select);
      const all=el('option','','全部子方向');all.value='';select.append(all);
      for(const c of pick.topic?.children||[]){const o=el('option','',c.label);o.value=c.id;select.append(o);}
      select.value=[...select.options].some(o=>o.value===selected)?selected:'';
      subtopicParent=parent;
    }
    $('library-subtopic').disabled=!enabled||!pick.topic?.children?.length;
    $('library-year').disabled=!enabled;$('library-min-citations').disabled=!enabled;
    $('library-stage').disabled=acquired||enabled;
    if(enabled&&$('library-year').value)$('library-unknown-dates').disabled=false;
    const sort=$('library-sort');
    for(const option of sort.options){
      if(option.value==='citations')option.disabled=!enabled;
      if(option.value==='updated')option.disabled=enabled;
    }
    if(enabled&&sort.value==='updated')sort.value='newest';
    if(!enabled&&sort.value==='citations')sort.value='relevance';
    $('topic-mode-note').textContent=enabled
      ?'主题模式：标题、摘要与关键词联合召回；处理状态暂不参与筛选。中文主题使用可核对的双语词典。'
      :'选择研究主题或“主题与语义相关”可跨标题检索；作者、标识符与标题搜索沿用原规则。';
    $('topic-latest').disabled=state.readOnly||!enabled||!$('library-query').value.trim()&&!pick.topic;
    $('topic-latest').title=state.readOnly?'共享空间仅能浏览已有资料':'查询 arXiv、OpenAlex、Semantic Scholar 的公开元数据';
    if(enabled)$('library-search-help').textContent='已启用主题混合检索；标题未包含原关键词的研究也可按摘要关联召回。相似性需要结合原文核对。';
    const discoveryKey=norm($('library-query').value)+'|'+(pick.topic?.id||'');
    if(lastDiscoveryKey&&lastDiscoveryKey!==discoveryKey){discoverySequence++;$('topic-discovery').classList.add('hidden');lastDiscoveryKey='';}
  }
  function enrichRequest(request){
    request.topicMode=isMode();
    if(request.topicMode){
      const pick=selection();request.topicId=pick.topic?.id||'';
      request.subtopic=$('library-subtopic').value||pick.child?.id||'';
      request.year=$('library-year').value;request.minCitations=$('library-min-citations').value;
      request.stage='all';
    }
  }
  function normalized(item){
    return {...item,index_date:item.publish_date||item.index_date,content_status:'处理状态待读取',
      metadata:{...(item.metadata||{}),abstract:item.abstract||item.metadata?.abstract,
        authors:item.authors||item.metadata?.authors||[],categories:item.categories||item.metadata?.categories||[]}};
  }
  function citations(item){return Number.isInteger(item.citation_count)&&item.citation_count>=0?'来源报告 '+item.citation_count+' 次引用':'引用次数未知';}
  function reasonText(item){
    const labels={bm25:'关键词相关',latent_semantic:'语料语义相似',topic_dictionary:'主题词典'};
    return (item.match_channels||[]).map(c=>labels[c]||c).join(' · ');
  }
  function appendEvidence(card,item){
    const notes=el('div','topic-card-meta');
    notes.append(badge(citations(item)),el('span','small muted',reasonText(item)));
    card.append(notes);
    card.append(el('p','small muted',item.abstract
      ?'材料：来源摘要 · 非全文分析'+(item.metadata_version_id?' · 版本 '+String(item.metadata_version_id).slice(0,12):'')
      :'材料：仅元数据 · 摘要未取得'));
    const evidence=item.topic_evidence;
    if(evidence&&Object.keys(evidence).length){
      const d=el('details','evidence-details');d.append(el('summary','','查看主题命中原文'));
      for(const [key,value] of Object.entries(evidence).slice(0,6)){
        for(const ev of Array.isArray(value)?value:[value]){
          if(ev&&typeof ev==='object'&&ev.quote){const joined=(item.title||'')+'\n'+(item.abstract||''),start=Number(ev.start),field=Number.isFinite(start)?start<(item.title||'').length?'标题':start<joined.length?'摘要':'关键词':'来源文本';const excerpt=Number.isFinite(start)&&start<joined.length?joined.slice(Math.max(0,start-75),Math.min(joined.length,start+180)):ev.quote;d.append(el('blockquote','',excerpt),el('p','small muted','主题：'+key+' · '+(ev.field||field)));}
        }
      }
      card.append(d);
    }
    const actions=el('div','topic-card-actions');
    for(const [label,fn] of [['找相似论文',()=>showSimilar(item)],['引用、被引与代码',()=>showRelations(item)]]){
      const b=el('button','text-button',label);b.type='button';b.addEventListener('click',fn);actions.append(b);
    }
    if(item.code_url&&['official_implementation','third_party_reproduction'].includes(item.code_status))actions.append(safeLink(item.code_url,'已核实代码 ↗'));
    else if(item.code_url)actions.append(el('span','small muted','有代码线索 · 待核实'));
    card.append(actions);
    // The topic index does not know the fulltext/analysis state; avoid inferring absence.
    const foot=card.querySelector('.artifact-footer .small.muted');
    if(foot)foot.textContent='全文与分析状态请打开原研究记录核对';
  }
  async function load(run,request,options){
    const p=new URLSearchParams({q:request.query,limit:String(request.limit),offset:String(request.offset),
      sort:request.sort,kind:request.kind,stage:'all'});
    for(const [key,value] of [['topic_id',request.topicId],['subtopic',request.subtopic],['year',request.year],
      ['min_citations',request.minCitations],['category',request.category],['start_date',request.bounds[0]],['end_date',request.bounds[1]]])
      if(value!==''&&value!==undefined)p.set(key,value);
    if(request.includeUnknownDates)p.set('include_unknown_dates','true');
    const started=performance.now(),data=await api('/api/topic-search/search?'+p,{...options,timeoutMs:45000});
    if(!currentRun(run))return;
    if(data.state==='index_not_ready')throw new Error('主题索引正在准备；现有标题、作者和标识符搜索仍可使用。');
    const records=(data.items||[]).map(normalized),display={...data,items:records};
    renderCandidates(display,{...request,query:request.topicId?'':request.query});
    const visible=records.filter(a=>withinLibraryBounds(a,request));
    [...$('artifact-list').querySelectorAll('.artifact-card')].forEach((card,i)=>{if(visible[i])appendEvidence(card,visible[i]);});
    $('library-count').textContent='主题相关候选 '+(data.total??'未知')+' 项 · 本页 '+visible.length+' 项';
    const ctx=clear($('library-context'));
    ctx.append(el('span','status-dot teal'),el('span','',
      (data.topic?.label||'自定义主题')+' · 关键词 + 语料语义相关 · 0 次生成模型调用'));
    if(data.ambiguity_note){
      const note=el('div','inline-note',data.ambiguity_note),b=el('button','text-button','按原词搜索 RSI');
      b.type='button';b.addEventListener('click',()=>{$('library-topic').value='';$('library-field').value='title';runLibrarySearch('push');});
      note.append(b);$('artifact-list').prepend(note);
    }
    const details=el('details','evidence-details topic-method');details.append(el('summary','','检索范围与方法'));
    details.style.gridColumn='1 / -1';
    details.append(el('p','small muted','检索标题、摘要和关键词；BM25 与本地 TF-IDF/SVD 语义向量融合。中文主题由双语词典扩展。此索引未检索论文全文，也未使用预训练语言编码器。候选总量是本轮多路召回去重数。'));
    if(data.expansions?.length)details.append(el('p','small muted','主题扩展：'+data.expansions.slice(0,24).join('、')));
    details.append(el('p','small muted','生成模型调用：'+(data.metrics?.llm_calls??'未记录')+'；embedding API tokens：'+(data.metrics?.embedding_api_tokens??'未记录')+'；缓存：'+(data.metrics?.result_cache_hit?'命中':'本次计算')));
    $('artifact-list').prepend(details);
    const stamp=data.index?.completed_at||data.index?.built_at||data.index?.created_at;
    $('data-as-of').textContent='主题索引版本 '+(data.index?.generation||'未记录')+(stamp?' · '+date(stamp):'');
    libraryActivity(false,'主题检索已更新 · '+Math.round(performance.now()-started)+' 毫秒'+(data.metrics?.result_cache_hit?' · 缓存命中':'')+' · 引用未知不计作 0');
    sync();
    if(data.total<5&&request.offset===0&&!state.readOnly&&(request.query||request.topicId)){
      const key=norm(request.query)+'|'+request.topicId;
      if(!attempted.has(key)){attempted.add(key);startDiscovery(false,request).catch(()=>{});}
    }
  }
  function dialogTitle(title){
    const root=clear($('artifact-detail')),h=el('h2','detail-title',title);h.id='artifact-dialog-title';root.append(h);
    return root;
  }
  function compactPaper(item){
    const row=el('article','topic-related-paper');row.append(el('h3','',item.title||'标题未取得'));
    if(item.abstract)row.append(el('p','small',item.abstract.slice(0,650)));
    row.append(el('p','small muted',[item.publish_date||'',citations(item)].filter(Boolean).join(' · ')));
    if(item.canonical_url||item.source_url||item.url)row.append(safeLink(item.canonical_url||item.source_url||item.url,'原始来源 ↗'));
    if(item.id||item.candidate_id){const b=el('button','text-button','查看已索引记录');b.type='button';b.addEventListener('click',()=>openCandidate(item.candidate_id||item.id));row.append(b);}
    return row;
  }
  function showSimilar(item){
    return loadResearchDetail('/api/topic-search/papers/'+encodeURIComponent(item.id)+'/similar?limit=10','正在按本地向量寻找相似研究…',data=>{
      const root=dialogTitle('与本篇相关的研究');
      root.append(el('p','small muted',item.title+' · 本地语料相似性 · 0 次生成模型调用'));
      if(!data.items?.length)root.append(el('p','inline-note',data.state==='index_not_ready'?'主题索引尚未就绪。':'尚无可展示的相似结果。'));
      for(const paper of data.items||[])root.append(compactPaper(paper));
    });
  }
  function showRelations(item){
    return loadResearchDetail('/api/topic-search/papers/'+encodeURIComponent(item.id)+'/relations','正在读取已保存的引用与代码证据…',data=>{
      const root=dialogTitle('引用、被引与代码');
      root.append(el('p','',item.title),el('p','inline-note','以下为已有来源记录的关系样本，不代表完整引用图谱。读取本窗口不请求外部网站。'),el('p','',citations(data)));
      for(const count of data.citation_count_evidence||[]){const line=el('p','small muted',count.provider+' · '+count.value+' 次 · '+date(count.checked_at)+' ');if(count.source_url)line.append(safeLink(count.source_url,'计数来源 ↗'));root.append(line);}
      for(const [key,title] of [['references','本篇引用'],['cited_by','引用本篇']]){
        const part=section(title);
        if(!data[key]?.length)part.append(el('p','small muted','尚未取得该类关系样本；不表示数量为 0。'));
        for(const edge of data[key]||[]){const p=edge.target||{},row=el('div','topic-related-paper');row.append(safeLink(p.url,p.title||p.id||'关系目标'),el('p','small muted','来源：'+(edge.provider||'待核')+' · '+date(edge.checked_at)));if(edge.evidence?.source_url)row.append(safeLink(edge.evidence.source_url,'关系原始证据 ↗'));part.append(row);}
        root.append(part);
      }
      const codes=section('代码与实现');
      for(const c of data.code||[]){
        if(c.verified&&c.code_url)codes.append(safeLink(c.code_url,c.status==='official_implementation'?'已核实官方实现 ↗':'已核实第三方复现 ↗'));
        else codes.append(el('p','small muted','记录了未核实代码线索 · '+(c.status||'待核实')));
      }
      if(!data.code?.length)codes.append(el('p','small muted','尚无已核实代码关系。'));root.append(codes);
      if(!state.readOnly){
        const b=el('button','button secondary','补查公开元数据与引用 ↗');b.type='button';
        b.addEventListener('click',async()=>{
          b.disabled=true;const target=el('div','topic-discovery');root.append(target);
          await submitDiscovery({query:item.title||'',candidate_id:item.id,max_results:5},target,()=>document.contains(target));
          b.disabled=false;
          const reload=el('button','text-button','重新读取已保存关系');reload.type='button';reload.addEventListener('click',()=>showRelations(item));target.append(reload);
        });root.append(b,el('p','small muted','按需联网读取公开元数据；不下载 PDF、不调用生成模型。'));
      }
    });
  }
  async function submitDiscovery(body,target,valid){
    target.classList.remove('hidden');clear(target).append(el('p','','正在提交公开元数据查询…'));
    try{
      const submitted=await api('/api/topic-search/discover',{method:'POST',body:JSON.stringify(body)});
      if(!valid())return;
      if(submitted.status==='local_sufficient'){target.textContent='本地相关资料已足够，本次未请求外部来源。';return;}
      const id=submitted.job_id;
      if(!id)throw new Error('未取得外补任务标识。');
      for(let attempt=0;attempt<45&&valid();attempt++){
        const job=await api('/api/topic-search/jobs/'+encodeURIComponent(id));
        if(!valid())return;
        clear(target).append(el('p','','公开元数据补充：'+label(job.state,STATUS)+' · 不下载全文 · 0 次生成模型调用'));
        for(const source of job.cursor?.sources||[]){
          const line=el('p','small muted',(source.provider||'来源')+' · '+(source.status==='ok'?'已取得':source.reason||source.status||'等待')+(source.cached?' · 缓存':''));
          if(source.source_url)line.append(document.createTextNode(' '),safeLink(source.source_url,'来源 ↗'));target.append(line);
        }
        for(const item of (job.cursor?.items||[]).slice(0,10)){
          const b=el('button','text-button',item.title||item.candidate_id);b.type='button';b.addEventListener('click',()=>openCandidate(item.candidate_id));target.append(b);
        }
        if(['completed','completed_with_gaps','needs_review','failed','cancelled','retry_wait'].includes(job.state)){
          target.append(el('p','small muted',job.cursor?.items?.length?'外部记录可从以上入口查看；主题索引按下一次索引更新纳入。':'本次尚无可展示的新记录；来源状态见上方，等待或失败不视为取得资料。'));
          return;
        }
        await new Promise(resolve=>setTimeout(resolve,2000));
      }
      if(valid())target.append(el('p','small muted','任务仍在后台运行；保留任务编号 '+id+'，可稍后重试查看。'));
    }catch(error){if(valid())target.append(el('p','notice error','公开资料补充未完成：'+error.message));}
  }
  async function startDiscovery(latest=false,request=libraryRequestState()){
    if(state.readOnly)return;
    const key=norm(request.query)+'|'+(request.topicId||''),seq=++discoverySequence;lastDiscoveryKey=key;
    return submitDiscovery({query:request.query||selection().topic?.label||'',topic_id:request.topicId||undefined,latest,min_local_results:5,max_results:5},$('topic-discovery'),()=>seq===discoverySequence&&state.view==='library');
  }
  window.TopicSearch={enrichRequest,active:r=>r.topicMode===true,sync,load,identify};
  Object.assign(LIBRARY_DEFAULTS,{'library-topic':'','library-subtopic':'','library-year':'','library-min-citations':''});
  Object.assign(LIBRARY_URL_KEYS,{'library-topic':'topic','library-subtopic':'subtopic','library-year':'year','library-min-citations':'min_citations'});
  fillTopics();
  const examples=document.querySelector('.search-examples');
  const clearTopicSelection=()=>{$('library-topic').value='';$('library-subtopic').value='';};
  examples?.addEventListener('click',event=>{if(event.target.closest('[data-query]'))clearTopicSelection();},true);
  for(const query of ['RSI','AIforScience']){
    const button=el('button','query-example',query);button.type='button';button.dataset.query=query;
    button.addEventListener('click',()=>{clearTopicSelection();$('library-query').value=query;$('library-field').value='all';runLibrarySearch('push');});
    examples?.append(button);
  }
  for(const id of ['library-topic','library-subtopic','library-year','library-min-citations']){
    $(id).addEventListener('change',()=>{
      if(id==='library-topic'){$('library-field').value=$('library-topic').value?'topic':'all';$('library-subtopic').value='';}
      runLibrarySearch('push');
    });
  }
  $('topic-latest').addEventListener('click',()=>startDiscovery(true));
  const css=el('style');
  css.textContent='.topic-controls{margin-top:12px;grid-template-columns:repeat(4,minmax(0,1fr))}.topic-controls input{min-width:0;width:100%}.topic-actions,.topic-card-actions,.topic-card-meta{display:flex;align-items:center;gap:12px;flex-wrap:wrap}.topic-actions{margin:12px 0}.topic-discovery{padding:12px 16px;margin:12px 0;border:1px solid #d5e4e1;border-radius:10px;background:#f5faf8}.topic-discovery>.text-button{display:block;text-align:left;margin:8px 0}.topic-card-meta{margin:12px 0 6px}.topic-card-actions{margin-top:10px}.topic-related-paper{padding:14px 0;border-bottom:1px solid #e5eae8}.topic-related-paper h3{margin:4px 0 8px}.topic-related-paper .text-button{margin-left:12px}.topic-method{margin-bottom:16px}.topic-method p{line-height:1.7}.shared-mode #topic-latest{display:none}@media(max-width:1000px){.topic-controls{grid-template-columns:repeat(2,minmax(0,1fr))}}@media(max-width:600px){.topic-controls{grid-template-columns:1fr}}';
  document.head.append(css);
  window.TopicSearch.ready=api('/api/topic-search/topics',{timeoutMs:8000}).then(data=>{
    const incoming=Array.isArray(data)?data:data.topics||data.catalog?.topics;
    if(!incoming?.length)return;
    const before=state.view==='library'?libraryRequestState().key:null;
    catalog=incoming;fillTopics();subtopicParent='';sync();
    // Preserve topic/subtopic deep links after the catalog has supplied the options.
    const url=new URLSearchParams(location.search),topic=url.get('topic'),subtopic=url.get('subtopic');
    if(topic&&catalog.some(t=>t.id===topic)){$('library-topic').value=topic;sync();}
    if(subtopic&&[...$('library-subtopic').options].some(o=>o.value===subtopic))$('library-subtopic').value=subtopic;
    if(before&&before!==libraryRequestState().key)runLibrarySearch('replace',false);
  }).catch(()=>{ /* The three established topic aliases remain usable offline. */ });
})();

