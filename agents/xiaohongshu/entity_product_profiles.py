"""Source-scoped product names under explicit company/product headings."""
import re

def extract(text,names):
 if '公司介绍' not in text or not any(h in text for h in ('核心业务','核心产品','产品介绍')):return []
 subjects=[]
 for name,ids in names.items():
  if len(ids)!=1 or len(name)<3 or name not in text:continue
  m=re.search(r'公司介绍\s*[：:]\s*'+re.escape(name)+r'(?=是一家|是一|，|,)',text)
  if m:subjects.append((name,next(iter(ids)),m))
 if len(subjects)!=1:return []
 name,cid,context=subjects[0]
 header=re.search(r'(?:核心业务\s*[&＆/]\s*产品|核心产品|产品介绍)\s*[：:]',text)
 if not header or header.start()<context.end():return []
 end=re.search(r'\n\s*(?:P\.S\.|#|公司介绍|融资情况|核心团队)',text[header.end():])
 stop=header.end()+end.start() if end else len(text)
 results=[]
 for m in re.finditer(r'(?m)^\s*([A-Za-z\u4e00-\u9fff][A-Za-z0-9\u4e00-\u9fff ._-]{1,39})[：:]\s*([^\n]+)',text[header.end():stop]):
  product=m[1].strip()
  if product in ('产品名称','项目名称','公司名称','核心产品','主要产品','核心业务'):continue
  start=header.end()+m.start();finish=header.end()+m.end()
  results.append({'name':product,'company_id':cid,'text':text[start:finish],'start':start,'end':finish,'company_context':{'text':context.group(),'start':context.start(),'end':context.end()},'attribution':'explicit_company_product_section'})
 return results
