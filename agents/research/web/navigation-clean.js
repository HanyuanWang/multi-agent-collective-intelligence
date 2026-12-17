'use strict';
function syncResearchNavigation(){
 const nav=document.querySelector('.sidebar .navigation');if(!nav)return;
 const items=[['研究工作台','/#workbench'],['科研技术库','/#library'],['科研作者与团队','/authors?ui=20261119c'],['科研创业公司库','/research-startups?ui=20261119c'],['AI 模型设置','/static/model-settings.html']];
 // Preserve workbench click handlers; restore only absent cross-page entries.
 for(const [label,url] of items){const path=url.split('?')[0];
  let link=Array.from(nav.querySelectorAll('a')).find(a=>new URL(a.href).pathname===path);
  if(path.startsWith('/#'))continue;
  if(!link){link=document.createElement('a');link.className='nav-item';nav.append(link);}
  link.textContent=label;link.href=url;
  const active=location.pathname===path;link.classList.toggle('active',active);
  if(active)link.setAttribute('aria-current','page');else link.removeAttribute('aria-current');
 }
}
syncResearchNavigation();
window.addEventListener('pageshow',event=>{if(event.persisted){location.reload();return;}syncResearchNavigation();});
