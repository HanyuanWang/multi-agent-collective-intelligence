'use client';
import {useEffect,useMemo,useState} from 'react';
import Link from 'next/link';

type Agency={idx:number;name:string;group:string;aliases:string[];resolved_name:string|null;
  last_status:string|null;note:string|null;enabled:boolean;records_total:number;
  last_in_window:number|null;last_checked_at:string|null};
type Run={id:string;window_start:string;window_end:string;executed_at:string;agencies_total:number;
  agencies_matched:number;records_in_window:number;ai_companies:number;window_days:number|null};
type Payload={total:number;groups:number;agencies:Agency[];run:Run|null;limitations:string[]};

const STATUS:Record<string,{label:string;tone:string}>={
  OK:{label:'已命中',tone:'ok'},
  PAGED_LIMIT:{label:'分页到上限',tone:'warn'},
  NAME_UNRESOLVED:{label:'名称未匹配',tone:'bad'},
  EMPTY:{label:'无公开事件',tone:'warn'},
  ERROR:{label:'抓取失败',tone:'bad'}
};

function dot(tone:string){return {display:'inline-block' as const,width:7,height:7,borderRadius:'50%',marginRight:7,
  background:tone==='ok'?'#2f7d5f':tone==='warn'?'#b07b32':tone==='bad'?'#a8493a':'#b9c4d2'};}

export default function AgenciesView(){
  const [data,setData]=useState<Payload|null>(null);
  const [error,setError]=useState('');
  const [group,setGroup]=useState('all');
  const [query,setQuery]=useState('');

  useEffect(()=>{
    let active=true;
    fetch('/api/venture/agencies',{cache:'no-store'})
      .then(async r=>{const b=await r.json();if(!r.ok)throw new Error(typeof b.detail==='string'?b.detail:'机构库暂不可用');return b as Payload})
      .then(b=>{if(active)setData(b)})
      .catch(e=>{if(active)setError(e instanceof Error?e.message:'读取失败')});
    return()=>{active=false};
  },[]);

  const shown=useMemo(()=>{
    if(!data)return [];
    const q=query.trim().toLowerCase();
    return data.agencies.filter(a=>(group==='all'||a.group===group)
      && (!q||[a.name,a.resolved_name,...a.aliases].some(v=>String(v||'').toLowerCase().includes(q))));
  },[data,group,query]);

  const counts=useMemo(()=>{
    const base={all:data?.agencies.length||0,A:0,B:0};
    for(const a of data?.agencies||[])if(a.group==='A')base.A++;else if(a.group==='B')base.B++;
    return base;
  },[data]);

  const run=data?.run||null;

  return <><header><span>工作空间 / 白名单机构</span><div className="header-right">
      <span className="badge">本地机构库</span>
      <Link href="/research" className="button">＋ 新建采集任务</Link>
    </div></header>
    <section className="page">
      <div className="page-heading"><div>
        <small>WHITELIST · VC COVERAGE</small>
        <h1>白名单创投机构</h1>
        <p>定向采集只覆盖这份名单：{counts.all} 家机构，按公开投资事件反查被投 AI 初创企业。</p>
      </div><Link href="/companies" className="button">查看采集结果 →</Link></div>

      {error&&<div className="error" role="alert">{error}</div>}
      {!data&&!error&&<div className="panel" style={{marginBottom:20}}><p className="muted">正在读取机构库…</p></div>}

      <div className="metrics">
        <div><span>白名单机构</span><strong>{counts.all}</strong><small>A 组 {counts.A} 家 · B 组 {counts.B} 家</small></div>
        <div><span>最近一次采集</span><strong>{run?Math.min(run.agencies_matched,data?.agencies.length||run.agencies_total)+'/'+(data?.agencies.length||run.agencies_total):'—'}</strong><small>{run?'命中机构 / 当前名单机构':'尚未执行定向采集'}</small></div>
        <div><span>窗口内投资事件</span><strong>{run?run.records_in_window:'—'}</strong><small>{run?run.window_start+' → '+run.window_end:'按投资事件日期筛选'}</small></div>
        <div><span>AI 初创企业</span><strong>{run?run.ai_companies:'—'}</strong><small>{run?'已去重并入库':'采集后回填'}</small></div>
      </div>

      <div className="toolbar">
        <input placeholder="搜索机构名称 / 天眼查收录名称 / 别名" value={query} onChange={e=>setQuery(e.target.value)}/>
        {['all','A','B'].map(key=><button key={key} className={group===key?'primary':''} onClick={()=>setGroup(key)}>
          {key==='all'?'全部':key+' 组'} {counts[key as 'all'|'A'|'B']}
        </button>)}
      </div>

      <section className="panel">
        <h2>机构清单 <span className="badge">{shown.length}</span></h2>
        <div style={{overflowX:'auto'}}>
          <table>
            <thead><tr><th style={{width:44}}>#</th><th>白名单机构</th><th style={{width:56}}>分组</th>
              <th>天眼查收录名称</th><th>名称变体</th><th style={{width:96}}>本轮窗口内</th>
              <th style={{width:96}}>累计抓取</th><th style={{width:128}}>状态</th></tr></thead>
            <tbody>{shown.map(a=>{
              const st=STATUS[a.last_status||'']||{label:a.last_status||'未采集',tone:'idle'};
              return <tr key={a.idx} style={{cursor:'default'}}>
                <td>{String(a.idx).padStart(2,'0')}</td>
                <td><b>{a.name}</b>{a.note&&<small>{a.note}</small>}</td>
                <td><span className="badge">{a.group}</span></td>
                <td>{a.resolved_name||'—'}</td>
                <td><small>{a.aliases.join(' / ')||'—'}</small></td>
                <td>{a.last_in_window===null?'—':a.last_in_window}</td>
                <td>{a.records_total||0}</td>
                <td style={{whiteSpace:'nowrap'}}><span style={dot(st.tone)}/>{st.label}</td>
              </tr>;
            })}</tbody>
          </table>
        </div>
        {!shown.length&&!error&&<p className="muted" style={{padding:'18px 4px'}}>没有匹配的机构。</p>}
      </section>

      <details style={{marginTop:18}}><summary>口径与已知限制</summary>
        <div className="panel" style={{marginTop:12}}>
          <ul style={{margin:0,paddingLeft:20,lineHeight:1.9,fontSize:13.5,color:'#4b6079'}}>
            <li>名单为固定白名单（A 组 15 家 + B 组 14 家），不做自动扩充；新增机构需要改名单后重新采集。</li>
            <li>天眼查机构库与名单名称不完全一致，采集时按「名称变体」逐个试探，命中后会记录实际收录名称。</li>
            <li>绿洲资本目前在天眼查机构库查不到对应主体，状态会显示「名称未匹配」，属于数据源缺失，不是采集失败。</li>
            <li>「累计抓取」是本机构历史采集到的投资事件条数（含窗口外），「本轮窗口内」只统计最近一次采集的时间窗口。</li>
            {(data?.limitations||[]).map(item=><li key={item}>{item}</li>)}
          </ul>
        </div>
      </details>
    </section>
  </>;
}
