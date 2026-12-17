(()=>{'use strict';
const markup="<a href=\"/static/financing-projects.html\" title=\"初创公司融资库\"><svg viewBox=\"0 0 24 24\" aria-hidden=\"true\"><path d=\"M4 20V8l8-5 8 5v12H4 M9 20v-7h6v7\"/></svg><span>初创公司融资库</span></a><a href=\"/static/model-settings.html\" title=\"AI 模型设置\"><svg viewBox=\"0 0 24 24\" aria-hidden=\"true\"><path d=\"M12 15a3 3 0 1 0 0-6 3 3 0 0 0 0 6z M19.4 15a1.7 1.7 0 0 0 .3 1.9l.1.1-2 2-.1-.1a1.7 1.7 0 0 0-1.9-.3 1.7 1.7 0 0 0-1 1.6V21h-3v-.1a1.7 1.7 0 0 0-1-1.6 1.7 1.7 0 0 0-1.9.3l-.1.1-2-2 .1-.1a1.7 1.7 0 0 0 .3-1.9 1.7 1.7 0 0 0-1.6-1H3v-3h.1a1.7 1.7 0 0 0 1.6-1 1.7 1.7 0 0 0-.3-1.9l-.1-.1 2-2 .1.1a1.7 1.7 0 0 0 1.9.3 1.7 1.7 0 0 0 1-1.6V3h3v.1a1.7 1.7 0 0 0 1 1.6 1.7 1.7 0 0 0 1.9-.3l.1-.1 2 2-.1.1a1.7 1.7 0 0 0-.3 1.9 1.7 1.7 0 0 0 1.6 1H21v3h-.1a1.7 1.7 0 0 0-1.5 1z\"/></svg><span>AI 模型设置</span></a><a href=\"/#sources\" title=\"公众号与来源库\"><svg viewBox=\"0 0 24 24\" aria-hidden=\"true\"><path d=\"M4 4a16 16 0 0 1 16 16 M4 11a9 9 0 0 1 9 9 M4 18h2v2H4z\"/></svg><span>公众号与来源库</span></a><a href=\"/#articles\" title=\"全文文章库\"><svg viewBox=\"0 0 24 24\" aria-hidden=\"true\"><path d=\"M6 3h9l4 4v14H6z M14 3v5h5 M9 12h7 M9 16h7\"/></svg><span>全文文章库</span></a><a href=\"/static/collection.html?mode=today\" title=\"白名单定向采集\"><svg viewBox=\"0 0 24 24\" aria-hidden=\"true\"><path d=\"M12 3v12 M7 10l5 5 5-5 M4 16v5h16v-5\"/></svg><span>白名单定向采集</span></a>";
function render(){
 const nav=document.getElementById('navigation');if(!nav)return;
 if(nav.dataset.unified!=='1'){nav.innerHTML=markup;nav.dataset.unified='1';}
 const path=location.pathname;
 const selected=(path.endsWith('/financing-projects.html')||path.endsWith('/business.html'))?'/static/financing-projects.html':path.endsWith('/model-settings.html')?'/static/model-settings.html':path.endsWith('/collection.html')?'/static/collection.html?mode=today':'/#'+(location.hash.slice(1).split('/')[0]||'sources');
 for(const a of nav.querySelectorAll('a')){const active=a.getAttribute('href')===selected;a.classList.toggle('active',active);if(active)a.setAttribute('aria-current','page');else a.removeAttribute('aria-current');}
 const label=document.querySelector('.sidebar .nav-label');if(label)label.textContent='创投融资情报';
}
window.YanxuNavigation={render};window.addEventListener('hashchange',render);render();
})();
