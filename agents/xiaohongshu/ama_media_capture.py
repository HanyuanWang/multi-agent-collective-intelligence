"""Bounded observation of the current note's visible carousel, never feed images."""
import time

SCRIPT=r"""(()=>{const root=document.querySelector('.note-container');if(!root)return {urls:[],video:false,root:false};const slides=[...root.querySelectorAll('.swiper-slide')].map((e,i)=>({e,order:e.hasAttribute('data-swiper-slide-index')?Number(e.getAttribute('data-swiper-slide-index')):i})).sort((a,b)=>a.order-b.order);const urls=[];for(const s of slides)for(const image of s.e.querySelectorAll('img')){const url=image.currentSrc||image.src;if(url&&/^https?:\/\//.test(url)&&!urls.includes(url))urls.push(url)}return {urls,video:!!root.querySelector('video'),root:true,ordering:'swiper_index_else_dom'}})()"""

def capture(page, timeout=8):
 page.call('Page.bringToFront')
 end=time.monotonic()+timeout;previous=None;stable=0;result={'urls':[]}
 while time.monotonic()<end:
  result=page.evaluate(SCRIPT) or {'urls':[]}
  urls=result.get('urls') or []
  stable=stable+1 if urls==previous else 0
  if urls and stable>=2:return dict(result,status='OBSERVED_STABLE_NOT_GLOBAL_COMPLETENESS')
  if result.get('video') and not urls and stable>=2:return dict(result,status='VIDEO_WITHOUT_OBSERVED_IMAGE_CAROUSEL')
  previous=urls;time.sleep(1)
 return dict(result,status='NO_IMAGES_OBSERVED_AFTER_WAIT' if not result.get('urls') else 'OBSERVED_NOT_SETTLED')
