'use strict';

(() => {
  const button = document.getElementById('preanalysis-open');
  if (!button) return;
  const css = el('style');
  css.textContent = '#preanalysis-open[hidden],.shared-mode #preanalysis-open,.access-pending #preanalysis-open{display:none!important}.preanalysis-controls{display:flex;gap:10px;flex-wrap:wrap;margin:18px 0}.preanalysis-controls label{display:grid;gap:5px;font-size:12px}.preanalysis-controls input{min-width:220px}.preanalysis-results{display:grid;gap:12px}.preanalysis-results .artifact-card{margin:0}.preanalysis-paging{display:flex;align-items:center;gap:14px;margin:18px 0}.preanalysis-source{overflow-wrap:anywhere}.preanalysis-scope{margin:12px 0;line-height:1.7}';
  document.head.append(css);
  const view = {batchId:null, batches:null, q:'', lane:'', qualification:'', offset:0, limit:50, status:null, request:0};
  const laneLabels = {journal_if_ge_10:'期刊 · JIF ≥ 10',journal_if_8_to_10:'期刊 · 8 ≤ JIF ≤ 10',confirmed_journal:'期刊 · 资格已核',confirmed_conference:'会议 · 正式论文集',author_reported_journal:'期刊 · 发表信息待核',author_reported_conference:'会议 · 接收信息待核',journal_metric_pending:'期刊 · JIF 证据待补'};
  function laneLabel(lane){return lane==='journal_if_8_to_10'&&view.status?.batch?.scope?.jif_max_exclusive===true?'期刊 · 8 ≤ JIF < 10':laneLabels[lane]||'类别待核';}
  const qualificationLabels = {confirmed:'资格已确认',qualification_pending:'高影响资格待核',unclassified:'资格待核',excluded:'未纳入高影响范围'};
  const canOpen = () => ['127.0.0.1','localhost','::1','[::1]'].includes(location.hostname) && !document.body.classList.contains('access-pending') && !document.body.classList.contains('shared-mode') && !state.readOnly;
  function gate() {const allowed=canOpen();button.hidden=!allowed;if(allowed)button.style.removeProperty('display');else button.style.display='none';}
  new MutationObserver(gate).observe(document.body,{attributes:true,attributeFilter:['class']});
  gate();
  function heading(root,title) {const h=el('h2','detail-title',title);h.id='artifact-dialog-title';root.append(h);}
  function note(root) {root.append(el('p','inline-note preanalysis-scope','规则抽取初读：按研究问题、方法、作者报告结果和局限线索整理原文证据句。材料包括摘要、官方研究页说明或已取得正文；不代表全文语义复核、实验复现或深度技术分析完成。'));}
  function materialLabel(material,analysis) {return material.source_mode==='official_paper_description'||material.source_locator?.type==='official_paper_description'||analysis.analysis_level==='rule_extractive_official_description'?'官方研究页说明 · 未核对论文全文':material.source_mode==='abstract'?'材料范围：真实摘要':material.source_mode==='acquired_sections'?'材料范围：已取得正文的证据句':'材料范围待核';}
  function eligibilitySection(row) {
    const eligibility=row.eligibility||{},assessment=eligibility.publication_assessment||{},source=eligibility.source_evidence||{},verified=eligibility.doi_verification||{},part=section('入选依据');
    part.append(el('p','',`类别：${laneLabel(eligibility.lane)}；资格：${qualificationLabels[eligibility.status]||'资格待核'}。`));
    const sourceLinks=new Set(),quotes=new Set();
    function link(url,title) {if(url&&!sourceLinks.has(url)){sourceLinks.add(url);const line=el('p','small');line.append(safeLink(url,title));part.append(line);}}
    function quote(text) {if(typeof text==='string'&&text.trim()&&!quotes.has(text.trim())){quotes.add(text.trim());part.append(el('blockquote','',text));}}
    if(eligibility.status==='confirmed'&&['journal_if_ge_10','journal_if_8_to_10','confirmed_journal'].includes(eligibility.lane)) {
      const expected=Array.isArray(verified.expected_journals)?verified.expected_journals:[],matched=expected.filter(j=>{const value=Number(j.jif??j.impact_factor),upperExclusive=view.status?.batch?.scope?.jif_max_exclusive===true;return (j.issn_match===true||j.container_name_match===true)&&Number.isFinite(value)&&(eligibility.lane==='journal_if_8_to_10'?value>=8&&(upperExclusive?value<10:value<=10):eligibility.lane==='journal_if_ge_10'?value>=10:true);});
      for(const journal of matched){const value=journal.jif??journal.impact_factor,year=journal.metric_year;part.append(el('p','',`${journal.journal||journal.canonical_name||'期刊名称待核'} · JIF ${value??'待核'}（${year?year+' 年度':'指标年份待核'}）`));link(journal.jif_source_url||journal.official_url||journal.source_url,'核对期刊官方 JIF 来源 ↗');}
      if(!matched.length)part.append(el('p','small muted','当前记录尚未提供与本批范围匹配的期刊年度指标依据，需要继续核对。'));
      if(verified.doi)part.append(pair('论文 DOI',verified.doi));
      link(verified.doi_evidence?.source_url,'核对 DOI 与期刊发表信息 ↗');
      part.append(el('p','small muted','期刊年度 JIF 用于筛选发表渠道，不代表本文质量或实验已被独立复现。'));
    } else if(eligibility.status==='confirmed'&&eligibility.lane==='confirmed_conference') {
      const names=Array.isArray(assessment.conference_names)?assessment.conference_names:[];
      if(names.length)part.append(pair('正式会议',names.join('、')));
      part.append(el('p','small muted','本批依据正式主会论文记录单列；会议不使用期刊 JIF。'));
      link(assessment.source_url,'核对正式会议论文记录 ↗');
      quote(assessment.evidence_text||source.venue||source.journal_reference);
    } else {
      part.append(el('p','inline-note','当前仅完成材料初读。发表关联、正式接收记录或年度 JIF 仍待核对，尚不能计入本批已确认的期刊或 AI 顶会论文。'));
      const names=Array.isArray(assessment.conference_names)?assessment.conference_names:[];
      if(names.length)part.append(pair('来源声明的会议',names.join('、')));
      if(source.journal_reference||source.comments||assessment.evidence_text)part.append(el('p','small muted','已知来源中的发表或接收声明原文：'));
      quote(assessment.evidence_text);quote(source.journal_reference);quote(source.comments);
      link(assessment.source_url,'查看原发表或接收声明 ↗');
      link(source.source_url,'核对原始元数据来源 ↗');
      link(row.source?.canonical_url||row.canonical_url,'查看论文来源与原声明 ↗');
      if(source.doi)part.append(pair('来源报告的 DOI（发表关联待核）',source.doi));
    }
    return part;
  }
  function selectControl(title,choices,value,change) {
    const wrap=el('label','',title),select=el('select');
    select.setAttribute('aria-label',title);
    for(const [v,t] of choices){const option=el('option','',t);option.value=v;select.append(option);}
    select.value=value;select.addEventListener('change',()=>change(select.value));wrap.append(select);return wrap;
  }
  async function openList(reset=false) {
    if(!canOpen())return;
    if(reset)view.offset=0;
    const requested=++view.request,root=clear(document.getElementById('artifact-detail'));
    heading(root,'本批初步分析');note(root);
    if(!document.getElementById('artifact-dialog').open)document.getElementById('artifact-dialog').showModal();
    const loading=el('p','muted','正在读取已保存的批次与初读记录…');root.append(loading);
    try {
      if(!view.batches||reset){
        const directory=await api('/api/preanalysis/batches');
        if(requested!==view.request)return;
        view.batches=(directory.items||[]).filter(batch=>batch.selectable);
      }
      if(requested!==view.request||!document.getElementById('artifact-dialog').open)return;
      if(!view.batches.length){loading.textContent='尚无可展示的初读批次。历史草稿保留供审计，原科研技术库仍可照常检索。';return;}
      if(!view.batches.some(batch=>batch.id===view.batchId))view.batchId=view.batches[0].id;
      const params=new URLSearchParams({batch_id:view.batchId,limit:String(view.limit),offset:String(view.offset)});
      if(view.q)params.set('q',view.q);if(view.lane)params.set('lane',view.lane);if(view.qualification)params.set('qualification',view.qualification);
      const data=await api('/api/preanalysis/records?'+params);
      if(requested!==view.request||!document.getElementById('artifact-dialog').open)return;
      view.status=data.batch_status;
      loading.remove();renderList(root,data);
    } catch(error) {if(requested===view.request)loading.textContent=error.message;}
  }
  function renderList(root,data) {
    const status=data.batch_status||view.status||{};
    const batchChoices=(view.batches||[]).map(batch=>[batch.id,`${batch.label} · ${batch.records??0}/${batch.total??0} 项已保存`]);
    const batchControl=selectControl('初读批次',batchChoices,view.batchId,id=>{view.batchId=id;view.q='';view.lane='';view.qualification='';view.offset=0;view.status=null;openList();});
    batchControl.classList.add('preanalysis-batch-control');root.append(batchControl);
    root.append(el('p','small muted',`本批计划 ${status.total??'—'} 项 · 已保存初读 ${status.records??0} 项 · 待处理 ${status.pending??0} 项 · 深度分析完成计数保持原口径`));
    const scope=status.batch?.scope||{},start=scope.target_start||scope.start_date,end=scope.target_end||scope.end_date;
    if(scope.jif_min!=null||scope.jif_max!=null){const interval=(scope.jif_min!=null?`${scope.jif_min} ≤ `:'')+'JIF'+(scope.jif_max!=null?` ${scope.jif_max_exclusive?'<':'≤'} ${scope.jif_max}`:'');root.append(el('p','small muted',`本批期刊指标范围：${interval}${scope.include_conferences===false?'；不含会议补选':''}。指标年份与官方依据在每篇入选依据中保留。`));}
    if(start||end)root.append(el('p','small muted',`目标研究日期：${start||'待核对'} — ${end||'待核对'}`));
    const counts=status.qualification_counts||[],completed=counts.filter(row=>row.state==='completed'),qualified=completed.filter(row=>row.qualification==='confirmed').reduce((n,row)=>n+Number(row.n||0),0),pending=completed.filter(row=>row.qualification!=='confirmed').reduce((n,row)=>n+Number(row.n||0),0);
    root.append(el('p','small muted',`已保存初读中的高影响资格：已确认 ${qualified} 项 · 仍待核对 ${pending} 项；内容初读与发表资格分别记录。`));
    const laneChoices=[['','全部类别'],...[...new Set(counts.map(x=>x.lane).filter(Boolean))].map(v=>[v,laneLabel(v)])],qualChoices=[['','全部资格'],...[...new Set(counts.map(x=>x.qualification).filter(Boolean))].map(v=>[v,qualificationLabels[v]||'资格待核'])];
    const controls=el('form','preanalysis-controls'),searchLabel=el('label','','论文标题'),search=el('input');search.type='search';search.maxLength=500;search.value=view.q;search.placeholder='在本批已保存记录中搜索';searchLabel.append(search);
    const go=el('button','button secondary','搜索');go.type='submit';controls.append(searchLabel,selectControl('论文类别',laneChoices,view.lane,v=>{view.lane=v;view.offset=0;openList();}),selectControl('高影响资格',qualChoices,view.qualification,v=>{view.qualification=v;view.offset=0;openList();}),go);
    controls.addEventListener('submit',event=>{event.preventDefault();view.q=search.value.trim();view.offset=0;openList();});root.append(controls);
    const list=el('div','preanalysis-results');
    for(const row of data.items||[]){const card=el('article','artifact-card'),top=el('div','artifact-topline'),eligibility=row.eligibility||{};top.append(badge(row.display_label||'规则抽取初读'),badge(laneLabel(eligibility.lane)),badge(qualificationLabels[eligibility.status]||'资格待核','pending'));const title=el('h3','artifact-title',row.title||row.candidate_id),open=el('button','text-button','查看初读原句与证据 ↗');open.type='button';open.addEventListener('click',()=>openDetail(row.candidate_id));card.append(top,title,safeLink(row.canonical_url,'原始论文来源 ↗'),open);list.append(card);}
    if(!(data.items||[]).length)list.append(el('p','muted','当前筛选没有已保存的初读记录；待处理或来源缺失不会伪装为初读完成。'));root.append(list);
    const paging=el('div','preanalysis-paging'),prev=el('button','button secondary','上一页'),next=el('button','button secondary','下一页');prev.type=next.type='button';prev.disabled=view.offset===0;next.disabled=!data.has_more;prev.addEventListener('click',()=>{view.offset=Math.max(0,view.offset-view.limit);openList();});next.addEventListener('click',()=>{view.offset+=view.limit;openList();});paging.append(prev,el('span','small muted',`第 ${Math.floor(view.offset/view.limit)+1} 页 · 本页 ${(data.items||[]).length} 项`),next);root.append(paging);
  }
  function openDetail(id) {++view.request;const params=view.batchId?'?'+new URLSearchParams({batch_id:view.batchId}):'';return loadResearchDetail('/api/preanalysis/candidates/'+encodeURIComponent(id)+params,'正在读取本批已保存的原句、版本与来源证据…',renderDetail);}
  function renderDetail(data) {
    const root=clear(document.getElementById('artifact-detail')),rows=data.items||[],latest=rows[0]||{},source=latest.source||{};
    heading(root,latest.title||source.title||data.candidate_id);note(root);root.append(eligibilitySection(latest));
    const back=el('button','text-button','← 返回本批列表');back.type='button';back.addEventListener('click',()=>openList());root.append(back);
    for(const row of rows){const analysis=row.analysis||{},material=row.source||{},group=section(analysis.display_label||'规则抽取初读');group.append(el('p','small muted',`保存于 ${date(row.created_at)} · ${row.analyzer_version||'规则版本待核'} · ${materialLabel(material,analysis)}`),safeLink(material.source_url||row.canonical_url,'打开本记录材料来源 ↗'));
      const identity=section('固定版本与材料范围');for(const [key,title] of [['material_version','材料版本'],['metadata_source_version','元数据来源版本'],['metadata_version_id','元数据记录版本'],['artifact_version_id','正文记录版本'],['text_sha256','材料文本 SHA-256']])if(material[key])identity.append(pair(title,material[key]));identity.append(el('p','small muted','未独立复现实验；各证据原句保留作者报告口径。'));group.append(identity);
      for(const kind of ['research_problem','method','author_reported_results','limitation_clues']){const field=analysis.fields?.[kind]||{},part=section(field.label||{research_problem:'研究问题与背景',method:'方法与研究设计',author_reported_results:'作者报告结果',limitation_clues:'局限相关原句'}[kind]);if(kind==='limitation_clues')part.append(el('p','small muted','以下为局限相关原句线索，可能描述背景或基线，作用对象需人工核对。'));for(const finding of field.findings||[]){const evidence=finding.evidence||{},item=el('article','finding');item.append(el('p','finding-statement',finding.statement||evidence.quote||''));const detail=evidenceDetails({quote:evidence.quote,locator:evidence.locator,claim_type:finding.claim_type});detail.append(el('p','small muted','证据版本：'+(evidence.version||'未标明')+' · '+(['exact_pinned_source_substring','exact_pinned_link_value'].includes(evidence.verification_status)?'已匹配固定材料原句或链接':'原文定位待核对')),safeLink(evidence.source_url,'证据原始来源 ↗'));item.append(detail);part.append(item);}if(!(field.findings||[]).length)part.append(el('p','muted','可用材料中未可靠定位，需继续阅读原文。'));group.append(part);}
      if(analysis.code_links?.length){const links=section('原文明确给出的代码与模型链接');links.append(el('p','small muted','来源中的链接不自动证明官方实现或代码审查完成。'));for(const link of analysis.code_links)links.append(safeLink(link.url,link.url));group.append(links);}
      const gaps=section('尚待核对');for(const gap of analysis.unverified_gaps||[])gaps.append(el('p','small muted',typeof gap==='string'?gap:JSON.stringify(gap)));group.append(gaps);root.append(group);
    }
  }
  button.addEventListener('click',()=>openList(true));
  document.getElementById('artifact-dialog').addEventListener('close',()=>{++view.request;});
})();
