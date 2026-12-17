'use client';
import {useEffect,useMemo,useState} from 'react';
import type {CSSProperties} from 'react';

type Person={name:string;role:string};
type Source={provider:string;record_id:string;url:string|null};
type Company={company_id:string;name:string;primary_sector:string|null;sector_name:string|null;
  parent_sector:string|null;sector_status:string|null;classification_basis:string|null;
  classification_version:string|null;ai_relevance_status:string|null;industry:string|null;
  technology_tags:string|null;
  product:string|null;location:string|null;founded_on:string|null;website:string|null;
  credit_code:string|null;legal_representative:string|null;registered_address:string|null;
  registered_capital:string|null;district:string|null;business_status:string|null;
  financing_event_id:string|null;financing_date:string|null;announcement_date:string|null;
  financing_round:string|null;financing_amount:string|null;currency:string|null;
  investors:string[];lead_investors:string[];evidence_status:string|null;discovered_at:string|null;
  round_count:number;
  people:Person[];sources:Source[]};
type Metrics={companies:number;without_events:number;classified:number;events:number;agencies:number;
  date_min:string|null;date_max:string|null;last_collected_at:string|null};
type Portfolio={storage_ready:boolean;companies:Company[];metrics:Metrics;runs:number;scope:string};

const PARENT_NAME:Record<string,string>={A:'AI基础支撑层',B:'AI核心技术与平台层',C:'AI产品与应用层'};
const PARENT_ORDER=['A','B','C'];

/* 筛选条：与「AI初创企业总库」保持同一套控件形式——主行只放高频维度，其余收进「更多筛选」 */
const S:CSSProperties={fontSize:13,padding:'6px 9px',border:'1px solid #d7e0ea',borderRadius:6,
  background:'#fff',color:'#2b4160',width:'auto',flex:'0 0 auto',minWidth:118,outline:'none',lineHeight:1.5};
const S_INPUT:CSSProperties={...S,width:248,minWidth:200};
const S_BTN:CSSProperties={fontSize:13,padding:'6px 12px',border:'1px solid #d7e0ea',borderRadius:6,
  background:'#fff',color:'#3d536c',cursor:'pointer',flex:'0 0 auto',lineHeight:1.5};

function principal(people:Person[]){
  if(!people.length)return null;
  const chair=people.find(p=>p.role.includes('董事长'));
  const head=chair||people.find(p=>/执行董事|总经理|经理|CEO/.test(p.role))||people[0];
  return head.name+'（'+head.role.split('；')[0]+'）';
}
function money(c:Company){return c.financing_amount||'未披露';}
function place(c:Company){
  if(c.registered_address)return c.registered_address;
  return (c.location||'')+(c.district||'')||'未披露';
}
function cityOf(c:Company){return (c.location||'').replace(/市$/,'')||c.district||'—';}
function yearOf(c:Company){return c.founded_on?c.founded_on.slice(0,4):'';}
const PROVIDERS:Record<string,string>={tianyancha_mcp:'天眼查'};
function sourceLabel(source:Source){return (PROVIDERS[source.provider]||source.provider)+' · '+source.record_id.split(':')[0];}
function complete(c:Company){
  const need=[c.credit_code,c.legal_representative,c.registered_address,c.founded_on];
  return need.filter(Boolean).length;
}

export default function VcWeeklyPanel(){
  const [data,setData]=useState<Portfolio|null>(null),[error,setError]=useState('');
  const [kw,setKw]=useState('');
  const [parent,setParent]=useState(''),[sector,setSector]=useState(''),[round,setRound]=useState('');
  const [agency,setAgency]=useState(''),[region,setRegion]=useState(''),[year,setYear]=useState('');
  const [onlyComplete,setOnlyComplete]=useState(false);
  const [more,setMore]=useState(false);

  useEffect(()=>{
    let active=true;
    setError('');
    fetch('/api/venture/portfolio',{cache:'no-store'})
      .then(async response=>{const body=await response.json();
        if(!response.ok)throw new Error(typeof body.detail==='string'?body.detail:'融资库暂不可用');
        return body as Portfolio})
      .then(body=>{if(active)setData(body)})
      .catch(e=>{if(active)setError(e instanceof Error?e.message:'读取失败')});
    return()=>{active=false};
  },[]);

  const companies=data?.companies||[];
  const opts=useMemo(()=>{
    const uniq=(arr:string[])=>[...new Set(arr.filter(Boolean))].sort();
    return {
      sectors:uniq(companies.map(c=>c.primary_sector?c.primary_sector+'｜'+(c.sector_name||''):'')),
      rounds:uniq(companies.map(c=>c.financing_round||'')),
      agencies:uniq(companies.flatMap(c=>c.investors)),
      regions:uniq(companies.map(c=>cityOf(c)).filter(x=>x!=='—')),
      years:uniq(companies.map(c=>yearOf(c))).reverse(),
    };
  },[companies]);

  const kwl=kw.trim().toLowerCase();
  const rows=useMemo(()=>companies.filter(c=>{
    if(kwl){
      const hay=[c.name,c.product,c.legal_representative,c.credit_code,...c.investors].join(' ').toLowerCase();
      if(!hay.includes(kwl))return false;
    }
    if(parent&&c.parent_sector!==parent)return false;
    if(sector&&(c.primary_sector||'')!==sector.split('｜')[0])return false;
    if(round&&(c.financing_round||'')!==round)return false;
    if(agency&&!c.investors.includes(agency))return false;
    if(region&&cityOf(c)!==region)return false;
    if(year&&yearOf(c)!==year)return false;
    if(onlyComplete&&complete(c)<4)return false;
    return true;
  }),[companies,kwl,parent,sector,round,agency,region,year,onlyComplete]);

  if(error)return <section className="panel"><h2>融资企业库</h2><p role="alert">{error}</p></section>;
  if(!data)return <section className="panel"><h2>融资企业库</h2><p>正在读取…</p></section>;
  if(!data.storage_ready)return <section className="panel"><h2>融资企业库</h2><p>监控数据表尚未建立，请先执行数据库迁移。</p></section>;
  if(!companies.length)return <section className="panel"><h2>融资企业库</h2>
    <p>库里还没有企业。到「新建采集任务」页选择日期区间后点击采集，白名单机构的投资事件会自动落库。</p></section>;

  const m=data.metrics;
  const classified=m.classified;
  const pending=companies.length-classified;
  const spanDays=(m.date_min&&m.date_max)
    ? Math.round((new Date(m.date_max+'T00:00:00').getTime()-new Date(m.date_min+'T00:00:00').getTime())/86400000)+1
    : null;
  const parentCount=(p:string)=>companies.filter(c=>c.parent_sector===p).length;

  const advanced=[round,agency,region,year,onlyComplete?'1':''].filter(Boolean).length;
  const anyFilter=!!(kw||parent||sector||round||agency||region||year||onlyComplete);
  const clearAll=()=>{setKw('');setParent('');setSector('');setRound('');setAgency('');setRegion('');setYear('');setOnlyComplete(false)};

  const chips:{label:string;clear:()=>void}[]=[];
  if(parent)chips.push({label:parent+' '+PARENT_NAME[parent],clear:()=>{setParent('');setSector('')}});
  if(sector)chips.push({label:opts.sectors.find(s=>s.split('｜')[0]===sector)?.replace('｜',' ')||sector,clear:()=>setSector('')});
  if(round)chips.push({label:round,clear:()=>setRound('')});
  if(agency)chips.push({label:agency,clear:()=>setAgency('')});
  if(region)chips.push({label:region,clear:()=>setRegion('')});
  if(year)chips.push({label:year+' 年成立',clear:()=>setYear('')});
  if(onlyComplete)chips.push({label:'仅看资料齐全',clear:()=>setOnlyComplete(false)});

  return <section className="panel">
    <div style={{display:'flex',alignItems:'center',justifyContent:'space-between',gap:10,flexWrap:'wrap'}}>
      <h2 style={{margin:0}}>融资企业库 <span className="badge">全库累计</span></h2>
      <span style={{fontSize:12.5,color:'#7288a0'}}>
        按最近一次融资日期倒序 · 已归集 {data.runs} 次采集结果
      </span>
    </div>
    <p className="muted">
      不按采集轮次筛选：历次采集入库的企业与融资事件全部保留，一家企业一行，展示其最近一次融资。
      {m.date_min&&m.date_max?`库内融资日期覆盖 ${m.date_min} 至 ${m.date_max}。`:''}
      {m.last_collected_at?` 最近一次采集执行于 ${m.last_collected_at.slice(0,16).replace('T',' ')}。`:''}
    </p>
    <div className="metrics">
      {[['入库企业',m.companies],['融资事件',m.events],['AI 主赛道已定',classified],
        ['覆盖投资机构',m.agencies],['融资时间跨度',spanDays?spanDays+' 天':'—']]
        .map(([label,value])=><div key={String(label)}><span>{label}</span><strong>{value}</strong>
          <small>{label==='入库企业'?(m.without_events?m.without_events+' 家暂无融资事件记录':'全部含融资事件')
            :label==='融资事件'?'历次采集累计，按企业+轮次+日期去重'
            :label==='AI 主赛道已定'?(pending+' 家待分类（证据不足，不强行归类）')
            :label==='覆盖投资机构'?'天眼查投资事件中的机构去重'
            :(m.date_min&&m.date_max?m.date_min+' → '+m.date_max:'库内最早到最新的融资日期')}</small></div>)}
    </div>

    <div style={{display:'flex',flexWrap:'wrap',gap:9,alignItems:'center',margin:'16px 0 12px',
      padding:'12px 14px',background:'#f7f9fc',border:'1px solid #e3eaf3',borderRadius:9}}>
      <span style={{fontSize:13,color:'#435970',fontWeight:600,marginRight:2,flex:'0 0 auto'}}>筛选</span>
      <input style={S_INPUT} value={kw} onChange={e=>setKw(e.target.value)}
        placeholder="搜索企业、产品、创始人、机构"/>
      <select style={S} value={parent} onChange={e=>{setParent(e.target.value);setSector('')}}>
        <option value="">全部一级类别</option>
        {PARENT_ORDER.map(p=><option key={p} value={p}>{p} {PARENT_NAME[p]}（{parentCount(p)}）</option>)}
      </select>
      <select style={{...S,minWidth:176}} value={sector} onChange={e=>setSector(e.target.value)}>
        <option value="">全部二级赛道</option>
        {opts.sectors.filter(s=>!parent||s.startsWith(parent)).map(s=><option key={s} value={s}>{s.replace('｜',' ')}</option>)}
      </select>
      <button type="button" style={advanced?{...S_BTN,borderColor:'#2f5d8a',color:'#2f5d8a',background:'#fff'}:S_BTN}
        onClick={()=>setMore(v=>!v)} aria-expanded={more}>
        更多筛选{advanced?`（${advanced}）`:''} {more?'▴':'▾'}
      </button>
      <span style={{fontSize:13,color:'#5f7288',marginLeft:'auto',whiteSpace:'nowrap',flex:'0 0 auto'}}>
        {rows.length} / {companies.length} 家
      </span>
      {anyFilter?<button type="button" style={{...S_BTN,color:'#8a5a12',borderColor:'#e5d5bc'}} onClick={clearAll}>清空条件</button>:null}

      {more&&<div style={{width:'100%',display:'flex',flexWrap:'wrap',gap:9,alignItems:'center',
        marginTop:10,paddingTop:11,borderTop:'1px dashed #e1e8f2'}}>
        <select style={S} value={round} onChange={e=>setRound(e.target.value)}>
          <option value="">全部融资轮次</option>
          {opts.rounds.map(r=><option key={r} value={r}>{r}</option>)}
        </select>
        <select style={S} value={agency} onChange={e=>setAgency(e.target.value)}>
          <option value="">全部投资机构</option>
          {opts.agencies.map(a=><option key={a} value={a}>{a}</option>)}
        </select>
        <select style={S} value={region} onChange={e=>setRegion(e.target.value)}>
          <option value="">全部地区</option>
          {opts.regions.map(r=><option key={r} value={r}>{r}</option>)}
        </select>
        <select style={S} value={year} onChange={e=>setYear(e.target.value)}>
          <option value="">全部成立年份</option>
          {opts.years.map(y=><option key={y} value={y}>{y} 年</option>)}
        </select>
        <label style={{fontSize:13,color:'#3d536c',display:'flex',alignItems:'center',gap:7,cursor:'pointer',
          whiteSpace:'nowrap',margin:0,flex:'0 0 auto'}}>
          <input type="checkbox" checked={onlyComplete} onChange={e=>setOnlyComplete(e.target.checked)}/>
          仅看资料齐全
        </label>
      </div>}

      {chips.length>0&&<div style={{width:'100%',display:'flex',flexWrap:'wrap',gap:6,alignItems:'center',marginTop:2}}>
        <span style={{fontSize:11,color:'#6b8199',flex:'0 0 auto'}}>已选</span>
        {chips.map(chip=><span key={chip.label} style={{display:'inline-flex',alignItems:'center',gap:6,fontSize:12,
          padding:'3px 8px',border:'1px solid #cfdbe8',borderRadius:4,background:'#fff',color:'#33507a'}}>
          {chip.label}
          <span role="button" aria-label={'取消 '+chip.label} onClick={chip.clear}
            style={{cursor:'pointer',color:'#8a9bb0',fontSize:13,lineHeight:1}}>×</span>
        </span>)}
      </div>}
    </div>

    <div style={{overflowX:'auto'}}><table style={{width:'100%',minWidth:1120,tableLayout:'fixed'}}>
      <colgroup>
        <col style={{width:'13%'}}/><col style={{width:'19%'}}/><col style={{width:'12%'}}/>
        <col style={{width:'9%'}}/><col style={{width:'8%'}}/><col style={{width:'11%'}}/>
        <col style={{width:'10%'}}/><col style={{width:'9%'}}/><col style={{width:'9%'}}/>
      </colgroup>
      <thead><tr>
      {['企业','主赛道','核心产品','最近轮次 / 金额','融资日期','城市','投资机构','主要负责人','证据来源']
        .map(label=><th key={label}>{label}</th>)}
    </tr></thead><tbody>{rows.map(company=><tr key={company.company_id}>
      <td>
        <a href={'/companies/'+encodeURIComponent(company.company_id)} style={{display:'block',overflow:'hidden',
          textOverflow:'ellipsis',whiteSpace:'nowrap'}}>{company.name}</a>
        <small style={{display:'block',fontSize:11,color:'#7b8ea6',whiteSpace:'nowrap',
          overflow:'hidden',textOverflow:'ellipsis'}}>{company.credit_code||company.industry||''}</small>
      </td>
      <td>
        {company.primary_sector
          ?<>
            <div style={{display:'flex',alignItems:'baseline',gap:6,minWidth:0}}>
              <span className="badge" style={{flex:'0 0 auto'}}>{company.parent_sector||company.primary_sector[0]}</span>
              <span style={{fontSize:13.5,color:'#24405f',fontWeight:600,whiteSpace:'nowrap',flex:'0 0 auto'}}>
                {company.primary_sector}</span>
              <span style={{fontSize:13,color:'#3d536c',overflow:'hidden',textOverflow:'ellipsis',
                whiteSpace:'nowrap',minWidth:0}}>{company.sector_name}</span>
            </div>
            <div title={company.classification_basis||''} style={{fontSize:11.5,color:'#8a9bb0',marginTop:3,
              overflow:'hidden',textOverflow:'ellipsis',whiteSpace:'nowrap'}}>
              {company.classification_basis?.slice(0,52)||'依据已记录'}
            </div>
          </>
          :<span style={{color:'#a2701c'}}>待分类
            <small style={{display:'block',fontSize:11.5,color:'#a9916a',overflow:'hidden',textOverflow:'ellipsis',
              whiteSpace:'nowrap'}}>{company.classification_basis?.slice(0,40)||'证据不足'}</small></span>}
      </td>
      <td>
        <div style={{fontSize:13.5,lineHeight:1.6,display:'-webkit-box',WebkitLineClamp:3,
          WebkitBoxOrient:'vertical',overflow:'hidden'}}>{company.product||'—'}</div>
      </td>
      <td style={{whiteSpace:'nowrap'}}>{company.financing_round||'未披露'}
        <small>{money(company)}</small>
        {company.round_count>1&&<small style={{color:'#8a9bb0'}}>累计 {company.round_count} 轮</small>}</td>
      <td style={{whiteSpace:'nowrap'}}>{company.financing_date||'日期未核实'}</td>
      <td style={{lineHeight:1.5}}>{cityOf(company)}</td>
      <td style={{overflow:'hidden',textOverflow:'ellipsis',whiteSpace:'nowrap'}}
        title={company.investors.join('、')}>{company.investors.join('、')||'未披露'}</td>
      <td style={{fontSize:13}}>{principal(company.people)||'未披露'}</td>
      <td style={{fontSize:12,color:'#5f7288',overflow:'hidden',textOverflow:'ellipsis',whiteSpace:'nowrap'}}
        title={company.sources.length?sourceLabel(company.sources[0]):''}>
        {company.sources.length?sourceLabel(company.sources[0]):'未返回来源记录'}</td>
    </tr>)}</tbody></table></div>
    {!rows.length&&<p>{companies.length?'当前筛选条件无匹配企业。':'库里暂无企业；执行一次采集后会自动填充。'}</p>}

    <details><summary>分类体系与判定口径（YX-AI-1.0）</summary>
      <p className="muted">
        3 个一级类别、9 个二级主类别，每家企业只归入一个二级类别。判定依据依次为：主要对外销售的产品或服务 →
        实际主营业务 → 客户购买的核心价值 → 主要技术应用场景。不使用公司名或所用 AI 技术直接定类；
        证据不足的企业标为「待分类」，不强行归类。
      </p>
      <table><thead><tr><th>一级</th><th>二级</th><th>覆盖范围</th><th>本库</th></tr></thead><tbody>
        {[['A','A1','AI算力与硬件基础设施','AI芯片、算力服务器、光计算等'],
          ['A','A2','AI数据与开发基础设施','数据标注、推理部署、AI Coding、开发框架'],
          ['B','B1','通用基础模型','通用大模型、模型API、预训练'],
          ['B','B2','通用Agent与自进化平台','Agent 编排平台、RSI、通用自动化'],
          ['C','C1','具身智能与机器人','人形机器人、机械臂、VLA、运动控制'],
          ['C','C2','AI for Science','AI 制药、蛋白质设计、材料、科学计算'],
          ['C','C3','垂直行业AI','金融、临床医疗、教育、法律、工业'],
          ['C','C4','通用企业级AI应用','AI客服、办公、营销、HR、流程自动化'],
          ['C','C5','消费级AI应用','个人助手、陪伴、消费级创作']]
          .map(([p,code,name,scope])=><tr key={code}>
            <td>{p}</td><td><b>{code}</b></td><td>{name}</td><td style={{fontSize:13,color:'#5f7288'}}>{scope}</td>
            <td>{companies.filter(c=>c.primary_sector===code).length}</td></tr>)}
      </tbody></table>
    </details>

    <details><summary>数据口径与限制</summary><ul>
      <li><b>不按轮次筛选</b>：页面读的是企业与融资事件全表，历次采集（含 7 天小窗口）入库的企业都会保留，
        采集轮次只作为运行记录，不再决定列表内容。</li>
      <li><b>一家企业一行</b>：展示该企业最近一次融资；累计轮次数标在企业名下方，完整融资时间线见企业详情页。</li>
      <li>「法定代表人」是天眼查工商登记的法人，<b>不等于创始人</b>；「主要负责人」取主要人员表中的董事长或经理，也不等于创始人。</li>
      <li>统一社会信用代码、注册地址、注册资本均取自天眼查企业基础画像；未取得的企业对应列留空，不做推断或补齐。</li>
      <li>主赛道分类依据为天眼查投资事件描述、企业名称与工商经营范围，属规则判定，<b>不是投委会结论</b>；分类依据逐条记录，可回溯。</li>
      <li>「AI 相关」由投资事件描述与标签的关键词规则判定，不是技术核验结论。</li>
      <li>覆盖范围为 29 家白名单机构的公开投资事件，未被这些机构投中的企业本轮发现不了，属于方法本身的覆盖缺口。</li>
      <li>天眼查接口不返回计费字段与剩余额度，页面不展示费用估算。</li>
    </ul></details>
  </section>;
}
