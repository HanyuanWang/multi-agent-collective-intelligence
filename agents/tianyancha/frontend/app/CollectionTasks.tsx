'use client';
import {useCallback,useEffect,useState} from 'react';
import type {CSSProperties} from 'react';
import Link from 'next/link';

type Tyc={configured:boolean;authorized:boolean;path:string;has_refresh_token?:boolean;
  access_expires_at?:string|null;access_valid?:boolean;updated_at?:string|null;message:string};
type Job={id:string;kind:string;status:string;phase:string|null;window_start:string|null;window_end:string|null;
  started_at:string|null;finished_at:string|null;progress:{done?:number;total?:number;phase?:string};
  log_tail:string|null;stats:Record<string,number>;error:string|null;run_id:string|null};
type Status={storage_ready?:boolean;tyc:Tyc;node:{available:boolean;path?:string|null};
  job:Job|null;agencies_total:number};

const PHASES:Record<string,string>={queued:'排队中',fetch:'抓取机构投资事件',classify:'AI 相关性判定',
  enrich:'补全工商档案',ingest:'写入数据库',done:'完成',quota:'配额不足',error:'失败'};
const STATUS_TEXT:Record<string,string>={queued:'等待开始',running:'正在采集',succeeded:'已完成',
  partial:'未完成（配额不足）',failed:'失败'};

const S_DATE:CSSProperties={fontSize:13,padding:'6px 9px',border:'1px solid #d7e0ea',borderRadius:6,
  background:'#fff',color:'#2b4160',outline:'none',lineHeight:1.5,fontFamily:'inherit',
  width:'auto',flex:'0 0 auto',maxWidth:178,boxSizing:'border-box'};

function dot(ok:boolean,idle=false){
  return {display:'inline-block' as const,width:8,height:8,borderRadius:'50%',marginRight:8,
    background:idle?'#c3ccd8':ok?'#2f7d5f':'#a8493a'};
}
function fmt(v?:string|null){return v?v.slice(0,16).replace('T',' '):'—';}
// 本地日期不能走 toISOString：东八区凌晨会被 UTC 拉回前一天
function iso(d:Date){return d.getFullYear()+'-'+String(d.getMonth()+1).padStart(2,'0')+'-'+String(d.getDate()).padStart(2,'0')}
function shift(base:string,deltaDays:number){const d=new Date(base+'T00:00:00');d.setDate(d.getDate()+deltaDays);return iso(d);}
function spanOf(a:string,b:string){
  if(!a||!b)return 0;
  return Math.round((new Date(b+'T00:00:00').getTime()-new Date(a+'T00:00:00').getTime())/86400000)+1;
}

export default function CollectionTasks(){
  const [status,setStatus]=useState<Status|null>(null);
  const [error,setError]=useState('');
  const [startDate,setStartDate]=useState('');
  const [endDate,setEndDate]=useState('');
  const [preset,setPreset]=useState<number|null>(30);
  const [busy,setBusy]=useState(false);
  const [job,setJob]=useState<Job|null>(null);

  const load=useCallback(async()=>{
    try{
      const r=await fetch('/api/venture/collection/status',{cache:'no-store'});
      const b=await r.json();
      if(!r.ok)throw new Error(typeof b.detail==='string'?b.detail:'采集状态不可用');
      setStatus(b as Status);setJob((b as Status).job);setError('');
    }catch(e){setError(e instanceof Error?e.message:'读取失败')}
  },[]);

  useEffect(()=>{void load()},[load]);

  // 默认窗口：最近 30 天（含今天）。放在 effect 里初始化，避免服务端渲染与客户端日期不一致。
  useEffect(()=>{
    const today=iso(new Date());
    setEndDate(today);
    setStartDate(shift(today,-29));
  },[]);

  useEffect(()=>{
    if(!job||!['queued','running'].includes(job.status))return;
    const timer=setInterval(async()=>{
      try{
        const r=await fetch('/api/venture/collection/jobs/'+encodeURIComponent(job.id),{cache:'no-store'});
        if(!r.ok)return;
        const next=await r.json() as Job;
        setJob(next);
        if(!['queued','running'].includes(next.status)){void load()}
      }catch{/* 轮询失败不打断页面 */}
    },2000);
    return()=>clearInterval(timer);
  },[job?.id,job?.status,load]);

  function applyPreset(days:number){
    const today=iso(new Date());
    setEndDate(today);
    setStartDate(shift(today,-(days-1)));
    setPreset(days);
  }
  function onDate(field:'start'|'end',value:string){
    setPreset(null);
    if(field==='start')setStartDate(value);else setEndDate(value);
  }

  const span=spanOf(startDate,endDate);
  const todayStr=iso(new Date());
  const invalid=!startDate||!endDate? '请选择采集的开始与结束日期'
    :startDate>endDate? '开始日期不能晚于结束日期'
    :endDate>todayStr? '结束日期不能晚于今天'
    :span>366? '采集区间不能超过 366 天，请拆成多次'
    :'';
  const tooLong=span>90;

  async function start(){
    if(invalid){setError(invalid);return}
    setBusy(true);setError('');
    try{
      const r=await fetch('/api/venture/collection/run',{method:'POST',
        headers:{'Content-Type':'application/json','X-Local-Request':'1'},
        body:JSON.stringify({start_date:startDate,end_date:endDate,trigger:'manual'})});
      const b=await r.json();
      if(!r.ok)throw new Error(typeof b.detail==='string'?b.detail:'启动采集失败');
      setJob(b as Job);await load();
    }catch(e){setError(e instanceof Error?e.message:'启动采集失败')}
    finally{setBusy(false)}
  }

  const tyc=status?.tyc;
  const running=!!job&&['queued','running'].includes(job.status);
  // 续跑只在「同一区间曾被配额打断」时成立：窗口日期完全一致才算，改了日期就不能再叫续跑。
  const resumable=job?.status==='partial'&&!!job.window_start&&!!job.window_end
    &&job.window_start.slice(0,10)===startDate&&job.window_end.slice(0,10)===endDate;
  const pct=job&&job.progress?.total?Math.min(100,Math.round((job.progress.done||0)*100/job.progress.total)):0;
  const staleJob=!!job&&!running&&job.started_at&&job.started_at.slice(0,10)!==todayStr;

  return <section className="panel" style={{marginBottom:20}}>
    <div style={{display:'flex',alignItems:'center',justifyContent:'space-between',gap:12,flexWrap:'wrap'}}>
      <h2 style={{margin:0}}>天眼查 VC 融资事件采集 <span className="badge">{status?.agencies_total||0} 家白名单机构</span></h2>
      <Link href="/agencies" style={{fontSize:13}}>查看白名单 →</Link>
    </div>
    <p className="muted" style={{marginTop:8}}>
      自选融资日期区间 → 按白名单逐家拉取天眼查公开投资事件 → 按事件日期筛选 → 判定 AI 相关性与初创口径 →
      补全信用代码 / 注册地 / 法人 → 归入 A1–C5 唯一主赛道 → 去重入库。采集在后台独立进程执行，可随时离开本页。
    </p>

    <div style={{display:'grid',gridTemplateColumns:'1fr',gap:12,margin:'14px 0'}}>
      <div style={{border:'1px solid #e3e9f2',borderRadius:8,padding:'13px 15px'}}>
        <div style={{display:'flex',alignItems:'center',justifyContent:'space-between'}}>
          <b style={{fontSize:14,color:'#22364d'}}>天眼查授权</b>
          <span className="badge" style={tyc?.authorized?{background:'#eaf4ef',color:'#2f7d5f'}:{background:'#fdeeeb',color:'#a8493a'}}>
            {tyc?(tyc.authorized?'已接入':'未接入'):'检查中'}
          </span>
        </div>
        <p style={{fontSize:13,margin:'8px 0 0',lineHeight:1.8}}>
          <span style={dot(!!tyc?.authorized,!tyc)}/>{tyc?.message||'读取授权状态…'}
        </p>
        {tyc?.access_expires_at&&<small>access token 到期 {fmt(tyc.access_expires_at)} · 采集前自动续期</small>}
        {tyc&&!tyc.authorized&&<small>授权文件：{tyc.path}</small>}
      </div>
    </div>

    {!status?.node?.available&&<p className="notice" style={{borderLeftColor:'#c98a3a'}}>
      未找到 node 运行环境，采集任务无法启动。请确认本机已安装 Node.js。
    </p>}

    <div style={{border:'1px solid #e6ecf4',borderRadius:8,padding:'13px 15px',margin:'4px 0 14px',background:'#fbfcfe'}}>
      <div style={{display:'flex',gap:8,alignItems:'center',flexWrap:'wrap'}}>
        <span style={{fontSize:13,color:'#3f566e',fontWeight:600}}>采集窗口</span>
        <input type="date" style={S_DATE} value={startDate} max={endDate||todayStr}
          onChange={e=>onDate('start',e.target.value)} aria-label="开始日期"/>
        <span style={{fontSize:13,color:'#6b8098'}}>至</span>
        <input type="date" style={S_DATE} value={endDate} min={startDate||undefined} max={todayStr}
          onChange={e=>onDate('end',e.target.value)} aria-label="结束日期"/>
        <span style={{fontSize:12.5,color:'#7288a0',marginLeft:2}}>
          {span>0?`共 ${span} 天`:'—'}
        </span>
        <span style={{width:1,height:18,background:'#dde5ef',margin:'0 4px'}}/>
        <span style={{fontSize:12.5,color:'#7288a0'}}>快捷</span>
        {[7,30,90].map(d=><button key={d} className={preset===d?'primary':''} onClick={()=>applyPreset(d)}
          style={{padding:'5px 11px',fontSize:12.5}}>{'最近 '+d+' 天'}</button>)}
      </div>
      <p style={{fontSize:12.5,color:'#7b8ea6',margin:'9px 0 0',lineHeight:1.7}}>
        同一区间重复点击不会重复入库（企业、融资事件、证据均按天眼查标识幂等）。
        上次被配额打断的区间，再点会接着补没采完的机构。区间越长翻页越多、消耗的天眼查调用次数越多。
        {tooLong&&<b style={{color:'#a2701c'}}>当前区间超过 90 天，预计需要跨日分次才能跑完。</b>}
      </p>
    </div>

    <div style={{display:'flex',gap:8,alignItems:'center',flexWrap:'wrap',marginTop:6}}>
      <button className="primary" disabled={busy||running||!status?.node?.available||!!invalid}
        onClick={()=>void start()} style={{fontWeight:600}}>
        {running?'采集中…':resumable?'继续采集（同一区间续跑）':`采集 ${startDate||'—'} 至 ${endDate||'—'}`}
      </button>
      <button onClick={()=>void load()} disabled={busy} style={{fontSize:13}}>刷新状态</button>
      {running&&<small>任务 {job?.id}</small>}
      {!running&&!staleJob&&status?.job?.finished_at&&<small style={{color:'#8b9bb0'}}>
        {status.job.status==='partial'?'上次中断':'上次完成'} {fmt(status.job.finished_at)}
        {status.job.window_start&&status.job.window_end?' · 窗口 '+status.job.window_start.slice(0,10)+' 至 '+status.job.window_end.slice(0,10):''}
      </small>}
    </div>
    {invalid&&!running&&<p style={{fontSize:12.5,color:'#a2701c',margin:'8px 0 0'}}>{invalid}</p>}

    {error&&<div className="error" role="alert" style={{marginTop:14}}>{error}</div>}

    {staleJob&&<p className="muted" style={{marginTop:12}}>
      上次尝试 {fmt(job.started_at)} 未完成（{job.phase==='quota'?'配额不足':STATUS_TEXT[job.status]||job.status}）
      {job.window_start&&job.window_end?'，当时窗口 '+job.window_start.slice(0,10)+' 至 '+job.window_end.slice(0,10):''}。
      现在按上面选择的区间重新采集。
    </p>}

    {job&&!staleJob&&<div style={{marginTop:16,borderTop:'1px solid #edf1f7',paddingTop:14}}>
      <div style={{display:'flex',alignItems:'center',justifyContent:'space-between',flexWrap:'wrap',gap:8}}>
        <div style={{fontSize:14,color:'#22364d'}}>
          <b>{STATUS_TEXT[job.status]||job.status}</b>
          <span style={{color:'#5f7288',marginLeft:10,fontSize:12.5}}>
            {job.window_start&&job.window_end?job.window_start+' → '+job.window_end:''}
            {job.phase?' · '+(PHASES[job.phase]||job.phase):''}
          </span>
        </div>
        <small>{job.started_at?'开始 '+fmt(job.started_at):''}{job.finished_at?' · 结束 '+fmt(job.finished_at):''}</small>
      </div>
      {job.progress?.total?<div style={{margin:'10px 0 4px',height:5,background:'#eef2f7',borderRadius:3,overflow:'hidden'}}>
        <div style={{width:pct+'%',height:'100%',background:job.status==='partial'?'#b07b32':job.status==='failed'?'#a8493a':'#2d6485',transition:'width .4s'}}/>
      </div>:null}
      {job.progress?.total?<small>{job.progress.done||0} / {job.progress.total} · {pct}%</small>:null}

      {job.error&&<p style={{fontSize:13,color:job.status==='partial'?'#8a5f22':'#a8493a',marginTop:10,lineHeight:1.9}}>{job.error}</p>}

      {job.status==='succeeded'&&<div style={{marginTop:12,background:'#f7faf8',border:'1px solid #e2ede7',borderRadius:8,padding:'12px 14px'}}>
        <div style={{fontSize:14,color:'#2f6b52',marginBottom:6}}>本轮已入库</div>
        <div style={{display:'flex',gap:20,flexWrap:'wrap',fontSize:13,color:'#4a6b5c'}}>
          {[['入库企业',job.stats?.companies],['融资事件',job.stats?.events],
            ['已定主赛道',job.stats?.sector_classified],['待分类',job.stats?.sector_pending],
            ['人员记录',job.stats?.people]].map(([k,v])=><span key={String(k)}>{k} <b style={{color:'#2f6b52'}}>{v??0}</b></span>)}
        </div>
        <Link href="/companies" style={{fontSize:13,display:'inline-block',marginTop:8}}>在初创公司数据库查看结果 →</Link>
      </div>}

      {job.log_tail&&<details style={{marginTop:12}}><summary style={{fontSize:13}}>执行日志（最近 {job.log_tail.split('\n').length} 行）</summary>
        <pre style={{fontSize:12.5,lineHeight:1.8,color:'#6b7d92',background:'#fafbfd',border:'1px solid #eef1f6',borderRadius:6,padding:10,maxHeight:220,overflow:'auto',marginTop:8}}>{job.log_tail}</pre>
      </details>}
    </div>}
  </section>;
}
