"""One real official catalog read; persist bytes, parse facts, no source-state edit."""
import hashlib,json,re,sys
from datetime import datetime,timezone
from pathlib import Path
ROOT=Path(__file__).resolve().parents[1]
sys.path[:0]=[str(ROOT/'.vendor'),str(ROOT.parent/'.local-deps'),str(ROOT)]
from dotenv import load_dotenv
load_dotenv(ROOT/'.env')
from bs4 import BeautifulSoup
from rt_agent import acquisition,source_history_inventory as inv


def main():
    source={'source_id':'9dc03ebbefe9bcb2db01c7fa','name':'Apple Machine Learning Research',
      'original_url':'https://machinelearning.apple.com/','category':'07','priority':'P1'}
    response=acquisition.fetch('https://machinelearning.apple.com/research/',20_000_000)
    soup=BeautifulSoup(response['body'],'html.parser');found=inv.page_inventory(source,response)
    scripts=[{'id':s.get('id'),'type':s.get('type'),'bytes':len(s.get_text().encode()),
      'prefix':s.get_text()[:120]} for s in soup.find_all('script') if s.get('type') in ('application/json','application/ld+json')]
    links=acquisition._links(soup,response['url'])
    research=[link for link in links if re.fullmatch(r'https://machinelearning.apple.com/research/[a-z0-9-]+/?',link['url'])]
    sample=soup.find('a',href=re.compile('/research/[a-z0-9-]+'))
    report={'checked_at':acquisition.utcnow(),'source':{k:response[k] for k in ('url','raw_path','raw_sha256','fetched_at')},
      'raw_bytes':len(response['body']),'unique_research_article_links':len(research),
      'pagination_claims':re.findall(r'.{0,25}Showing page.{0,90}',soup.get_text(' ',strip=True)),
      'structured_scripts':scripts,'sample_article_parent_html':str(sample.parent.parent)[:12000] if sample else None,
      'first_research_links':research[:3],'parsed_metadata_candidates':len(found['candidates']),
      'parsed_frontier':len(found['frontier']),'official_source_complete_claimed':False,'production_database_writes':0}
    raw=json.dumps(report,ensure_ascii=False,indent=2).encode('utf-8')
    p=ROOT/'data/acceptance'/('official-publication-catalog-probe-'+datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%S%fZ')+'.json')
    with p.open('xb') as stream:stream.write(raw)
    print(json.dumps({'proof':str(p),'sha256':hashlib.sha256(raw).hexdigest(),'raw_source':report['source'],
      'unique_research_links':len(research),'script_shapes':scripts,'pagination_claims':report['pagination_claims']},ensure_ascii=False),flush=True)


if __name__=='__main__':main()
