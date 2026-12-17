'use client';
import {useEffect,useState} from 'react';
type Event={financing_event_id:string;financing_date:string|null;announcement_date:string|null;
financing_round:string|null;financing_amount:string|null;currency:string|null;evidence_status:string;
investors:unknown[];sources:{id:string;source_provider:string;source_record_id:string;source_url:string|null}[];
versions:{id:number;observed_at:string;snapshot:Record<string,unknown>}[]};
function safeUrl(value:string|null){try{const u=new URL(value||'');return ['https:','http:'].includes(u.protocol)&&!u.username&&!u.password?u.href:null}catch{return null}}
export default function VentureTimeline({companyId}:{companyId:string}){
 const [events,setEvents]=useState<Event[]|null>(null),[error,setError]=useState('');
 useEffect(()=>{let active=true;setEvents(null);setError('');
 fetch('/api/venture/companies/'+encodeURIComponent(companyId)+'/timeline',{cache:'no-store'})
 .then(async response=>{const data=await response.json();if(!response.ok)throw Error(data.detail||'融资时间线暂不可用');return data})
 .then(data=>{if(active)setEvents(data)}).catch(e=>{if(active)setError(e.message)});
 return()=>{active=false}},[companyId]);
 return <section className="panel"><h2>天眼查融资时间线</h2>
 {error?<p role="status">{error}</p>:events===null?<p>正在读取…</p>:!events.length?<p>暂无已采集融资事件；不代表企业从未融资。</p>:
 <ol>{events.map(event=><li key={event.financing_event_id}>
 <h3>{event.financing_date||'融资日期未披露'} · {event.financing_round||'轮次未披露'}</h3>
 <p>公告日期：{event.announcement_date||'未披露'} · 融资金额：{event.financing_amount?event.financing_amount+' '+(event.currency||''):'未披露'}</p>
 <p>投资机构：{event.investors.length?event.investors.map(v=>typeof v==='string'?v:JSON.stringify(v)).join('、'):'未披露'}</p>
 <p>{event.evidence_status==='needs_review'?'多来源待复核':'数据提供方披露，尚未独立核实'}</p>
 <ul>{event.sources.map(source=><li key={source.id}>{safeUrl(source.source_url)?<a href={safeUrl(source.source_url)!} target="_blank" rel="noreferrer">{source.source_provider} 原始来源</a>:source.source_provider+'：未返回可访问来源链接'} · 记录 {source.source_record_id}</li>)}</ul>
 <details><summary>历史版本（{event.versions.length}）</summary>{event.versions.map(version=><div key={version.id}><p>{version.observed_at}</p><pre style={{whiteSpace:'pre-wrap'}}>{JSON.stringify(version.snapshot,null,2)}</pre></div>)}</details>
 </li>)}</ol>}</section>
}
