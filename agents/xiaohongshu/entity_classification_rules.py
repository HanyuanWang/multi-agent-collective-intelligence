"""Conservative classification of attributed, source-located business evidence.

Callers must establish subject attribution before passing evidence. A global note
keyword match must never be passed as a person's founder evidence.
"""
import re
VERSION='entity-sector-v4'
from pathlib import Path as _TaxPath
import importlib.util as _tax_util
_tax_file=_TaxPath(__file__).resolve().parents[1]/'shared_company_taxonomy.py'
_tax_spec=_tax_util.spec_from_file_location('yanxu_shared_company_taxonomy',_tax_file)
_taxonomy=_tax_util.module_from_spec(_tax_spec);_tax_spec.loader.exec_module(_taxonomy)
SECTORS=_taxonomy.legacy_labels()
TAXONOMY_VERSION=_taxonomy.VERSION
PATTERNS={
 'AI基础模型':r'基础模型|基座模型|通用大模型|大语言模型|多模态大模型|交互式世界模型',
 'AI Agent与自进化':r'智能体平台|Agent框架|多智能体|自进化|递归自我改进|自主智能体|生产力\s*AI Agent',
 '具身智能':r'具身智能|人形机器人|机器人本体|灵巧手|机器人操作|机器人“大脑”|VLA|全自主真机',
 'AI for Science':r'蛋白质设计|AI制药|药物发现|材料发现|科学智能|自动化实验|多肽新药设计|创新药物研发',
 'AI算力与基础设施':r'AI芯片|GPU|推理引擎|推理加速|AI编译器|训练平台|算力平台|数据与仿真基础设施|数据基础设施|模型部署优化',
 '企业级AI应用':r'企业知识库|企业级智能体|企业级AI|企业办公|客服系统|AI文档智能|AI营销',
 '垂直行业AI':r'医疗AI|金融AI|法律AI|教育AI|工业AI|智能诊断|医疗影像|金融级可信AI|人工智能放射学|老人跌倒检测|专为老年人设计',
 'AI开发工具':r'AI Coding|编程助手|代码生成|开发者工具|AI IDE|AI开发者平台|AI代理自动化游戏测试|Site Reliability Engineering',
 '其他AI技术':r'语音合成|语音识别|计算机视觉|图像生成|AI视频生成|AI文本检测|AI图像检测|陪伴型智能体',
}
BUSINESS=re.compile(r'主营|主要做|公司业务|核心产品|主要产品|产品|研发|开发|打造|提供|专注|致力于|平台|系统|引擎|芯片|发布|推出|一家做',re.I)
NEGATIVE=re.compile(r'并非|不是|尚未|没有|不做|招聘|招募|希望|计划|拟推出|拟开展|讨论|看好|关注')
TECHNOLOGIES={
 'GPU':r'\bGPU\b','VLA':r'\bVLA\b|视觉语言动作','世界模型':r'世界模型|world model',
 '多模态':r'多模态|multimodal','端侧AI':r'端侧|边缘设备|嵌入式AI',
 '模型量化':r'模型量化|量化编译','毫米波雷达':r'毫米波雷达','热成像':r'热成像',
 '仿真':r'仿真|simulation','数据生成':r'数据生成|合成数据','AI编程':r'AI Coding|编程助手|代码生成',
 '智能体':r'智能体|\bAgent\b','多智能体':r'多智能体|Multi-Agent',
 '自进化':r'自进化|递归自我改进|\bRSI\b','蛋白质设计':r'蛋白质设计',
 '推理加速':r'推理加速|推理优化','语音识别':r'语音识别','计算机视觉':r'计算机视觉',
 '大语言模型':r'大语言模型|\bLLM\b','人形机器人':r'人形机器人','灵巧手':r'灵巧手',
}

def located(e):
 return bool(e.get('note_id') and e.get('text') and (e.get('evidence_id') or (isinstance(e.get('start'),int) and isinstance(e.get('end'),int) and e['end']>e['start'])))

def primary_sector(evidence):
 """Conflicts remain pending; tags are not used as exclusive classification."""
 matches={};tags=set();focused={}
 for e in evidence:
  if not located(e) or not e.get('subject_attributed'):continue
  text=e['text']
  for tag,pattern in TECHNOLOGIES.items():
   if re.search(pattern,text,re.I):tags.add(tag)
  # Separate an explicitly stated offering from downstream customer/application
  # fields. E.g. simulation infrastructure serving robotics is infrastructure.
  core=re.split(r'[，,](?:面向|覆盖|服务于|应用于)',text,maxsplit=1)[0]
  for sector,pattern in PATTERNS.items():
   if re.search(pattern,text,re.I):
    if (BUSINESS.search(text) or e.get('attribution')=='explicit_company_product_section') and not NEGATIVE.search(text):matches.setdefault(sector,[]).append(e)
   if core!=text and BUSINESS.search(core) and not NEGATIVE.search(core) and re.search(pattern,core,re.I):focused.setdefault(sector,[]).append(e)
 if len(focused)==1:matches=focused
 chosen=next(iter(matches)) if len(matches)==1 else 'PRIMARY_SECTOR_PENDING'
 return {'primary_sector':chosen,'primary_sector_key':_taxonomy.sector_key(chosen),'primary_sector_label':_taxonomy.sector_label(chosen),'taxonomy_version':TAXONOMY_VERSION,'technology_tags':sorted(tags),'evidence':matches.get(chosen,[]),'reason':'single_business_direction' if len(matches)==1 else 'conflicting_business_directions' if matches else 'insufficient_attributed_business_evidence','review_required':len(matches)>1,'version':VERSION}

def startup_status(evidence,identity_known=False):
 attributed=[e for e in evidence if located(e) and e.get('subject_attributed')]
 founders=[];related=[]
 for e in attributed:
  text=e['text']
  if re.search(r'并非|不是|尚未|没有|计划|拟|寻找|招募|招聘|讨论|如何|想要|希望',text):continue
  if e.get('company_id') and e.get('relation')=='founder' and re.search(r'联合创始人|创始人|联创|联合创办|创办了|创立了',text):founders.append(e)
  elif e.get('company_id') and e.get('relation') in ('employee','advisor','investor','executive'):related.append(e)
 status='FOUNDER_CONFIRMED' if founders else 'STARTUP_RELATED' if related else 'NO_STARTUP_EVIDENCE' if identity_known else 'UNKNOWN'
 return {'startup_status':status,'evidence':founders or related,'scope':'public_source_evidence_only','absence_means':'not_found_in_processed_sources_not_proof_of_no_startup','version':VERSION}
