import re
VERSION='expert-ama-v2'
AMA=re.compile(r'(?<![a-z0-9])AMA(?![a-z0-9])|ask me anything|有问必答|问我任何|随便问|你问我答|期待.{0,8}提问|带着.{0,8}问题来问|欢迎.{0,12}提问',re.I)
AI=re.compile(r'(?<![a-z])AI(?![a-z])|人工智能|大模型|智能体|机器人|具身|机器学习|深度学习|计算机视觉|强化学习|自动驾驶|多模态|神经网络|\bLLM\b|\bAgent\b',re.I)
ROLE=re.compile(r'创始人|联创|联合创始|CEO|CTO|founder|合伙人|负责人|教授|副教授|研究员|科学家|工程师|研发团队|推理团队|Infra\s*团队|研究小组|基建部|产品开发者|产品经理|投资人|博士后',re.I)
def assess(n):
 if n.get('note_id') in OVERRIDES:return OVERRIDES[n['note_id']]
 p=n.get('payload') or {};title=p.get('title') or '';body=n.get('body') or '';text=title+'\n'+body
 # Hashtags alone do not establish either expertise or an AMA invitation.
 prose='\n'.join(x.split('#')[0] for x in body.splitlines()); lead=prose[:1600]
 if re.search(r"don.t ask me anything|虚构角色|虚拟人物|虚拟主播|《塔卡》",text,re.I):return 'EXCLUDE','明确拒绝AMA或虚构角色'
 if re.search(r'带[两二几123]个学生|hands.on指导|趁我头发还在|精神状态良好',text,re.I) and re.search(r'空闲|paper|指导|Area Chair',text,re.I):return 'EXCLUDE','模板化指导招揽，未建立可识别专家主体'
 if re.search(r'AMA.{0,8}(风潮|营销|流量|趋势)|品牌.{0,8}(启示|营销)',text,re.I):return 'EXCLUDE','AMA营销趋势讨论，不是目标专家问答'
 if re.search(r'某美元VC|某.{0,8}基金',lead,re.I) and re.search(r'大龄intern|VC实习',lead,re.I) and not re.search(r'创始人|联创|CEO|CTO',title+'\n'+lead,re.I):return 'EXCLUDE','匿名基金实习问答，缺具体机构与项目背景'
 if not AMA.search(title+'\n'+prose):return 'EXCLUDE','非明确AMA问答或邀请'
 if not AI.search(title+'\n'+prose) and not re.search(r'(大学|学院|高校|研究所).{0,35}(教授|研究员|课题组)|(?:教授|研究员).{0,35}(大学|学院|研究所)',lead):return 'EXCLUDE','未体现AI专业或高校研究主体'
 if re.search(r'实习|小白|求职|求助|求推荐|求大佬|求带|求问|求建议',title) and not re.search(r'创始人|CEO|CTO|教授|负责人',lead,re.I):return 'EXCLUDE','普通求助或实习经验，非目标专家AMA'
 if not re.search(r'我是|我叫|我们是|我们团队|我们.{0,16}团队|I am|I.m|大家好|对话|专访',lead,re.I):return 'REVIEW','未明确问答主体，需补充主持人或受访者背景'
 role=ROLE.search(title+'\n'+lead)
 if not role:return 'REVIEW','缺少目标专家或核心团队职位背景'
 if re.search(r'使用者|高级账号付款人',lead):return 'EXCLUDE','普通产品使用者问答'
 return 'KEEP','正文披露AI专业或高校研究身份；仅为来源陈述，未经独立身份核验'

# Reviewed against saved note text, not external identity verification.
OVERRIDES={}
OVERRIDES['6a6871e20000000011007c35']=('KEEP','小红书RAI Studio基建部，正文列明团队及框架')
OVERRIDES['6adad2800000000033031097']=('KEEP','港科大佘东冬研究小组，正文列明导师及研究方向')
OVERRIDES['6ad6ec310000000029009642']=('KEEP','谋先飞崔汉青，创始人AMA及机器人训练技术')
OVERRIDES['6956570b000000001e0298d2']=('KEEP','奇绩活动明确列出Blinkko CEO沈彤欣，作为受访者活动资料')
OVERRIDES['68d9299c0000000013028259']=('KEEP','锴杰，MidReal及马卡龙AI产品创业自述')
OVERRIDES['6a784c400000000022031ac4']=('KEEP','胡英东，千寻智能前沿探索负责人及具体论文工作')
OVERRIDES['6a460bbe000000000f0287f4']=('KEEP','Melissa，Atom Capital创办和AI孵化投资履历')
OVERRIDES['6af2928f000000002b01ee56']=('KEEP','熊友军，北京人形CEO及天工机器人')
OVERRIDES['68fa38c300000000040073b3']=('KEEP','唐苑容，ValidFlow联合创始人及Agent项目')
OVERRIDES['6acf43260000000015007180']=('KEEP','王泽远，生数科技Motus研究及清华博士经历')
OVERRIDES['6ad355180000000018038370']=('KEEP','Eric，MiniMax Design产品及模型应用工作')
OVERRIDES['6ab4f49b000000001303c492']=('KEEP','EIR四川具身公司团队，技术研发及AMA')
OVERRIDES['68fa0835000000000300cf78']=('KEEP','Arm，小鹿光年创始人及AI回忆录产品')
OVERRIDES['6aed5ccd00000000090217d1']=('KEEP','Diligram CEO AMA，明确企业产品与AI用途')
OVERRIDES['6a0ec7bf0000000008001f9f']=('KEEP','微软高级AI产品经理，列明Copilot/Bing产品经历')
OVERRIDES['6ad0d573000000000b005f28']=('REVIEW','招聘工程师不能作为作者职位，缺具体单位及主体背景')
OVERRIDES['6ad6167c000000002702247f']=('REVIEW','昵称与夸张业绩陈述不足以判断真实专家主体，待补背景')
OVERRIDES['68d9fd78000000000e030e0d']=('REVIEW','仅匿名大厂负责人，未披露具体单位或项目')
OVERRIDES['6acf5da1000000000a02566e']=('REVIEW','仅称顶尖头部公司负责人，缺具体单位')
OVERRIDES['69fc774c000000001f006b7e']=('REVIEW','未披露具体MCN单位和产品，主体背景待补')
OVERRIDES['68d8c744000000001302be8e']=('EXCLUDE','平台估值评论，不是目标人物问答')
OVERRIDES['68d93696000000001203e046']=('EXCLUDE','活动曝光激励公告，不是专家本人AMA')
OVERRIDES['6ace5a0f0000000012034309']=('EXCLUDE','普通在读实习生经验分享')
OVERRIDES['6acf1b7b000000000a01f68b']=('EXCLUDE','普通学习者答疑，未披露专家背景')
OVERRIDES['6af5341a000000001f015542']=('EXCLUDE','新入职运营收集产品意见，不是专家AMA')

OVERRIDES['6aec76f30000000007002702']=('REVIEW','泛AI业务自述，未披露具体单位产品和技术背景')
OVERRIDES['69e34cf8000000001d01a436']=('REVIEW','匿名初创产品岗位，缺少单位和可识别项目')
OVERRIDES['6953885a000000001f00dbf2']=('EXCLUDE','AMA平台趋势分析，不是专家问答')
OVERRIDES['6ad636a80000000029012917']=('REVIEW','问答合集需从图片补齐原始人物和问答归属')
DDL="""CREATE TABLE IF NOT EXISTS ama_quality_review(
note_id text PRIMARY KEY REFERENCES raw_notes,decision text NOT NULL CHECK(decision in ('KEEP','EXCLUDE','REVIEW')),
reason text NOT NULL,input_hash text NOT NULL,rule_version text NOT NULL,evidence jsonb NOT NULL,reviewed_at timestamptz DEFAULT now());"""
def admit(c,n):
 import hashlib,json
 import pg_store as store
 manual=c.execute('select decision,reason from ama_manual_quality_reviews where note_id=%s and body_hash=%s',(n['note_id'],hashlib.sha256((n.get('body') or '').encode()).hexdigest())).fetchone()
 decision,reason=(manual['decision'],manual['reason']) if manual else assess(n)
 if not manual and decision=='KEEP' and c.execute("select 1 from ama_notes a join ama_runs r on r.id=a.run_id where a.note_id=%s and a.was_new and r.scope->>'require_source_review'='true' limit 1",(n['note_id'],)).fetchone():decision,reason='REVIEW','本批专家背景与图片待来源整理，尚未正式入库'
 evidence={'title':(n.get('payload') or {}).get('title'),'source_excerpt':(n.get('body') or '')[:1800],'source_url':n.get('original_url'),'identity_verification':'NOT_REQUESTED'}
 digest=hashlib.sha256(json.dumps([VERSION,decision,reason,n.get('payload'),n.get('body')],sort_keys=True,ensure_ascii=False,default=str).encode()).hexdigest()
 c.execute("insert into ama_quality_review(note_id,decision,reason,input_hash,rule_version,evidence) values(%s,%s,%s,%s,%s,%s) on conflict(note_id) do update set decision=excluded.decision,reason=excluded.reason,input_hash=excluded.input_hash,rule_version=excluded.rule_version,evidence=excluded.evidence,reviewed_at=now() where ama_quality_review.input_hash<>excluded.input_hash",(n['note_id'],decision,reason,digest,VERSION,store.Jsonb(evidence)))
 return decision=='KEEP'

# Source-backed review of the original 59 ambiguous notes.
OVERRIDES['6ad4c5f3000000000d00ac88']=('KEEP','图文复查：具体AI项目/研究团队/受访专家有来源证据；不是独立身份核实')
OVERRIDES['69436879000000000d03c04c']=('KEEP','图文复查：具体AI项目/研究团队/受访专家有来源证据；不是独立身份核实')
OVERRIDES['6ad27c8f000000001802ecb1']=('REVIEW','已复查正文及现有OCR，仍缺单位、项目或人物归属，保留待补证')
OVERRIDES['69340e26000000000d037e0e']=('KEEP','图文复查：具体AI项目/研究团队/受访专家有来源证据；不是独立身份核实')
OVERRIDES['6ad0d573000000000b005f28']=('REVIEW','已复查正文及现有OCR，仍缺单位、项目或人物归属，保留待补证')
OVERRIDES['6ad6167c000000002702247f']=('REVIEW','已复查正文及现有OCR，仍缺单位、项目或人物归属，保留待补证')
OVERRIDES['6a0131be00000000360300ce']=('EXCLUDE','普通经验/泛内容或无目标专家与具体项目')
OVERRIDES['696879e3000000002202d94d']=('REVIEW','已复查正文及现有OCR，仍缺单位、项目或人物归属，保留待补证')
OVERRIDES['69244854000000000d03dbed']=('REVIEW','已复查正文及现有OCR，仍缺单位、项目或人物归属，保留待补证')
OVERRIDES['69390aed0000000019027c0c']=('EXCLUDE','普通经验/泛内容或无目标专家与具体项目')
OVERRIDES['6a563e0b000000001603dd80']=('KEEP','图文复查：具体AI项目/研究团队/受访专家有来源证据；不是独立身份核实')
OVERRIDES['6aec76f30000000007002702']=('EXCLUDE','普通经验/泛内容或无目标专家与具体项目')
OVERRIDES['6ade0953000000003101ed6c']=('KEEP','图文复查：具体AI项目/研究团队/受访专家有来源证据；不是独立身份核实')
OVERRIDES['69e34cf8000000001d01a436']=('REVIEW','已复查正文及现有OCR，仍缺单位、项目或人物归属，保留待补证')
OVERRIDES['6a03f176000000003601cd96']=('EXCLUDE','普通经验/泛内容或无目标专家与具体项目')
OVERRIDES['6ad75280000000000c009f80']=('KEEP','图文复查：具体AI项目/研究团队/受访专家有来源证据；不是独立身份核实')
OVERRIDES['6acef4b2000000001203ca76']=('KEEP','图文复查：具体AI项目/研究团队/受访专家有来源证据；不是独立身份核实')
OVERRIDES['6916de97000000000401117b']=('REVIEW','已复查正文及现有OCR，仍缺单位、项目或人物归属，保留待补证')
OVERRIDES['6ab662ef000000001203f0f3']=('EXCLUDE','普通经验/泛内容或无目标专家与具体项目')
OVERRIDES['69fc774c000000001f006b7e']=('REVIEW','已复查正文及现有OCR，仍缺单位、项目或人物归属，保留待补证')
OVERRIDES['6ad43115000000002503435c']=('KEEP','图文复查：具体AI项目/研究团队/受访专家有来源证据；不是独立身份核实')
OVERRIDES['68c57c18000000001b03cf05']=('REVIEW','已复查正文及现有OCR，仍缺单位、项目或人物归属，保留待补证')
OVERRIDES['6ae967510000000010010cf0']=('KEEP','图文复查：具体AI项目/研究团队/受访专家有来源证据；不是独立身份核实')
OVERRIDES['6aaa42aa0000000028034d38']=('KEEP','图文复查：具体AI项目/研究团队/受访专家有来源证据；不是独立身份核实')
OVERRIDES['6ad9c1d40000000031026324']=('REVIEW','已复查正文及现有OCR，仍缺单位、项目或人物归属，保留待补证')
OVERRIDES['6af6cebd0000000019038e07']=('EXCLUDE','普通经验/泛内容或无目标专家与具体项目')
OVERRIDES['6ae3683e0000000025038036']=('REVIEW','已复查正文及现有OCR，仍缺单位、项目或人物归属，保留待补证')
OVERRIDES['691c2061000000001e01466a']=('KEEP','图文复查：具体AI项目/研究团队/受访专家有来源证据；不是独立身份核实')
OVERRIDES['69310b0b000000001e02c662']=('KEEP','图文复查：具体AI项目/研究团队/受访专家有来源证据；不是独立身份核实')
OVERRIDES['6af59d3c000000002903ea6c']=('EXCLUDE','普通经验/泛内容或无目标专家与具体项目')
OVERRIDES['68e23d07000000000300f2c0']=('REVIEW','已复查正文及现有OCR，仍缺单位、项目或人物归属，保留待补证')
OVERRIDES['6ad9d2c7000000002403dc0c']=('REVIEW','已复查正文及现有OCR，仍缺单位、项目或人物归属，保留待补证')
OVERRIDES['6ae72c7f000000000e03489b']=('EXCLUDE','普通经验/泛内容或无目标专家与具体项目')
OVERRIDES['6ade34c2000000002a01d7bf']=('EXCLUDE','普通经验/泛内容或无目标专家与具体项目')
OVERRIDES['6af5a6d5000000002203aacb']=('EXCLUDE','普通经验/泛内容或无目标专家与具体项目')
OVERRIDES['6af40d89000000002b036c9c']=('KEEP','图文复查：具体AI项目/研究团队/受访专家有来源证据；不是独立身份核实')
OVERRIDES['6aec76250000000003008352']=('EXCLUDE','普通经验/泛内容或无目标专家与具体项目')
OVERRIDES['6acee51b000000000a02501c']=('KEEP','图文复查：具体AI项目/研究团队/受访专家有来源证据；不是独立身份核实')
OVERRIDES['690f03a5000000000703632e']=('KEEP','图文复查：具体AI项目/研究团队/受访专家有来源证据；不是独立身份核实')
OVERRIDES['6acf5da1000000000a02566e']=('REVIEW','已复查正文及现有OCR，仍缺单位、项目或人物归属，保留待补证')
OVERRIDES['6a5f71ec0000000004029e98']=('REVIEW','已复查正文及现有OCR，仍缺单位、项目或人物归属，保留待补证')
OVERRIDES['6ad636a80000000029012917']=('KEEP','图文复查：具体AI项目/研究团队/受访专家有来源证据；不是独立身份核实')
OVERRIDES['68d9fd78000000000e030e0d']=('REVIEW','已复查正文及现有OCR，仍缺单位、项目或人物归属，保留待补证')
OVERRIDES['68dd0c28000000000400481d']=('REVIEW','已复查正文及现有OCR，仍缺单位、项目或人物归属，保留待补证')
OVERRIDES['6a1281710000000036018df2']=('KEEP','图文复查：具体AI项目/研究团队/受访专家有来源证据；不是独立身份核实')
OVERRIDES['690b1ebb00000000070086f7']=('KEEP','图文复查：具体AI项目/研究团队/受访专家有来源证据；不是独立身份核实')
OVERRIDES['6a2c9e8e0000000022024949']=('REVIEW','已复查正文及现有OCR，仍缺单位、项目或人物归属，保留待补证')
OVERRIDES['6ae1f8360000000035024d3a']=('EXCLUDE','普通经验/泛内容或无目标专家与具体项目')
OVERRIDES['68ef6b25000000000703190c']=('KEEP','图文复查：具体AI项目/研究团队/受访专家有来源证据；不是独立身份核实')
OVERRIDES['6acef702000000001c01f7d4']=('EXCLUDE','普通经验/泛内容或无目标专家与具体项目')
OVERRIDES['6acee67c000000000100b9fa']=('REVIEW','已复查正文及现有OCR，仍缺单位、项目或人物归属，保留待补证')
OVERRIDES['6acee3270000000002011def']=('KEEP','图文复查：具体AI项目/研究团队/受访专家有来源证据；不是独立身份核实')
OVERRIDES['68dfa58f00000000030137ec']=('KEEP','图文复查：具体AI项目/研究团队/受访专家有来源证据；不是独立身份核实')
OVERRIDES['692fc322000000001b025e01']=('REVIEW','已复查正文及现有OCR，仍缺单位、项目或人物归属，保留待补证')
OVERRIDES['6ae1e23100000000190261c0']=('EXCLUDE','普通经验/泛内容或无目标专家与具体项目')
OVERRIDES['6979c07a000000000e00c487']=('EXCLUDE','普通经验/泛内容或无目标专家与具体项目')
OVERRIDES['6a100c510000000035022844']=('EXCLUDE','普通经验/泛内容或无目标专家与具体项目')
OVERRIDES['69661091000000002103f7ec']=('EXCLUDE','普通经验/泛内容或无目标专家与具体项目')
OVERRIDES['6abd3f01000000000202be83']=('EXCLUDE','普通经验/泛内容或无目标专家与具体项目')

# Source-backed review of the original 59 ambiguous notes.
OVERRIDES['6ad4c5f3000000000d00ac88']=('KEEP','图文复查：具体AI项目/研究团队/受访专家有来源证据；不是独立身份核实')
OVERRIDES['69436879000000000d03c04c']=('KEEP','图文复查：具体AI项目/研究团队/受访专家有来源证据；不是独立身份核实')
OVERRIDES['6ad27c8f000000001802ecb1']=('REVIEW','已复查正文及现有OCR，仍缺单位、项目或人物归属，保留待补证')
OVERRIDES['69340e26000000000d037e0e']=('KEEP','图文复查：具体AI项目/研究团队/受访专家有来源证据；不是独立身份核实')
OVERRIDES['6ad0d573000000000b005f28']=('REVIEW','已复查正文及现有OCR，仍缺单位、项目或人物归属，保留待补证')
OVERRIDES['6ad6167c000000002702247f']=('REVIEW','已复查正文及现有OCR，仍缺单位、项目或人物归属，保留待补证')
OVERRIDES['6a0131be00000000360300ce']=('EXCLUDE','普通经验/泛内容或无目标专家与具体项目')
OVERRIDES['696879e3000000002202d94d']=('REVIEW','已复查正文及现有OCR，仍缺单位、项目或人物归属，保留待补证')
OVERRIDES['69244854000000000d03dbed']=('REVIEW','已复查正文及现有OCR，仍缺单位、项目或人物归属，保留待补证')
OVERRIDES['69390aed0000000019027c0c']=('EXCLUDE','普通经验/泛内容或无目标专家与具体项目')
OVERRIDES['6a563e0b000000001603dd80']=('KEEP','图文复查：具体AI项目/研究团队/受访专家有来源证据；不是独立身份核实')
OVERRIDES['6aec76f30000000007002702']=('EXCLUDE','普通经验/泛内容或无目标专家与具体项目')
OVERRIDES['6ade0953000000003101ed6c']=('KEEP','图文复查：具体AI项目/研究团队/受访专家有来源证据；不是独立身份核实')
OVERRIDES['69e34cf8000000001d01a436']=('REVIEW','已复查正文及现有OCR，仍缺单位、项目或人物归属，保留待补证')
OVERRIDES['6a03f176000000003601cd96']=('EXCLUDE','普通经验/泛内容或无目标专家与具体项目')
OVERRIDES['6ad75280000000000c009f80']=('KEEP','图文复查：具体AI项目/研究团队/受访专家有来源证据；不是独立身份核实')
OVERRIDES['6acef4b2000000001203ca76']=('KEEP','图文复查：具体AI项目/研究团队/受访专家有来源证据；不是独立身份核实')
OVERRIDES['6916de97000000000401117b']=('REVIEW','已复查正文及现有OCR，仍缺单位、项目或人物归属，保留待补证')
OVERRIDES['6ab662ef000000001203f0f3']=('EXCLUDE','普通经验/泛内容或无目标专家与具体项目')
OVERRIDES['69fc774c000000001f006b7e']=('REVIEW','已复查正文及现有OCR，仍缺单位、项目或人物归属，保留待补证')
OVERRIDES['6ad43115000000002503435c']=('KEEP','图文复查：具体AI项目/研究团队/受访专家有来源证据；不是独立身份核实')
OVERRIDES['68c57c18000000001b03cf05']=('REVIEW','已复查正文及现有OCR，仍缺单位、项目或人物归属，保留待补证')
OVERRIDES['6ae967510000000010010cf0']=('KEEP','图文复查：具体AI项目/研究团队/受访专家有来源证据；不是独立身份核实')
OVERRIDES['6aaa42aa0000000028034d38']=('KEEP','图文复查：具体AI项目/研究团队/受访专家有来源证据；不是独立身份核实')
OVERRIDES['6ad9c1d40000000031026324']=('REVIEW','已复查正文及现有OCR，仍缺单位、项目或人物归属，保留待补证')
OVERRIDES['6af6cebd0000000019038e07']=('EXCLUDE','普通经验/泛内容或无目标专家与具体项目')
OVERRIDES['6ae3683e0000000025038036']=('REVIEW','已复查正文及现有OCR，仍缺单位、项目或人物归属，保留待补证')
OVERRIDES['691c2061000000001e01466a']=('KEEP','图文复查：具体AI项目/研究团队/受访专家有来源证据；不是独立身份核实')
OVERRIDES['69310b0b000000001e02c662']=('KEEP','图文复查：具体AI项目/研究团队/受访专家有来源证据；不是独立身份核实')
OVERRIDES['6af59d3c000000002903ea6c']=('EXCLUDE','普通经验/泛内容或无目标专家与具体项目')
OVERRIDES['68e23d07000000000300f2c0']=('REVIEW','已复查正文及现有OCR，仍缺单位、项目或人物归属，保留待补证')
OVERRIDES['6ad9d2c7000000002403dc0c']=('REVIEW','已复查正文及现有OCR，仍缺单位、项目或人物归属，保留待补证')
OVERRIDES['6ae72c7f000000000e03489b']=('EXCLUDE','普通经验/泛内容或无目标专家与具体项目')
OVERRIDES['6ade34c2000000002a01d7bf']=('EXCLUDE','普通经验/泛内容或无目标专家与具体项目')
OVERRIDES['6af5a6d5000000002203aacb']=('EXCLUDE','普通经验/泛内容或无目标专家与具体项目')
OVERRIDES['6af40d89000000002b036c9c']=('KEEP','图文复查：具体AI项目/研究团队/受访专家有来源证据；不是独立身份核实')
OVERRIDES['6aec76250000000003008352']=('EXCLUDE','普通经验/泛内容或无目标专家与具体项目')
OVERRIDES['6acee51b000000000a02501c']=('KEEP','图文复查：具体AI项目/研究团队/受访专家有来源证据；不是独立身份核实')
OVERRIDES['690f03a5000000000703632e']=('KEEP','图文复查：具体AI项目/研究团队/受访专家有来源证据；不是独立身份核实')
OVERRIDES['6acf5da1000000000a02566e']=('REVIEW','已复查正文及现有OCR，仍缺单位、项目或人物归属，保留待补证')
OVERRIDES['6a5f71ec0000000004029e98']=('REVIEW','已复查正文及现有OCR，仍缺单位、项目或人物归属，保留待补证')
OVERRIDES['6ad636a80000000029012917']=('KEEP','图文复查：具体AI项目/研究团队/受访专家有来源证据；不是独立身份核实')
OVERRIDES['68d9fd78000000000e030e0d']=('REVIEW','已复查正文及现有OCR，仍缺单位、项目或人物归属，保留待补证')
OVERRIDES['68dd0c28000000000400481d']=('REVIEW','已复查正文及现有OCR，仍缺单位、项目或人物归属，保留待补证')
OVERRIDES['6a1281710000000036018df2']=('KEEP','图文复查：具体AI项目/研究团队/受访专家有来源证据；不是独立身份核实')
OVERRIDES['690b1ebb00000000070086f7']=('KEEP','图文复查：具体AI项目/研究团队/受访专家有来源证据；不是独立身份核实')
OVERRIDES['6a2c9e8e0000000022024949']=('REVIEW','已复查正文及现有OCR，仍缺单位、项目或人物归属，保留待补证')
OVERRIDES['6ae1f8360000000035024d3a']=('EXCLUDE','普通经验/泛内容或无目标专家与具体项目')
OVERRIDES['68ef6b25000000000703190c']=('KEEP','图文复查：具体AI项目/研究团队/受访专家有来源证据；不是独立身份核实')
OVERRIDES['6acef702000000001c01f7d4']=('EXCLUDE','普通经验/泛内容或无目标专家与具体项目')
OVERRIDES['6acee67c000000000100b9fa']=('REVIEW','已复查正文及现有OCR，仍缺单位、项目或人物归属，保留待补证')
OVERRIDES['6acee3270000000002011def']=('KEEP','图文复查：具体AI项目/研究团队/受访专家有来源证据；不是独立身份核实')
OVERRIDES['68dfa58f00000000030137ec']=('KEEP','图文复查：具体AI项目/研究团队/受访专家有来源证据；不是独立身份核实')
OVERRIDES['692fc322000000001b025e01']=('REVIEW','已复查正文及现有OCR，仍缺单位、项目或人物归属，保留待补证')
OVERRIDES['6ae1e23100000000190261c0']=('EXCLUDE','普通经验/泛内容或无目标专家与具体项目')
OVERRIDES['6979c07a000000000e00c487']=('EXCLUDE','普通经验/泛内容或无目标专家与具体项目')
OVERRIDES['6a100c510000000035022844']=('EXCLUDE','普通经验/泛内容或无目标专家与具体项目')
OVERRIDES['69661091000000002103f7ec']=('EXCLUDE','普通经验/泛内容或无目标专家与具体项目')
OVERRIDES['6abd3f01000000000202be83']=('EXCLUDE','普通经验/泛内容或无目标专家与具体项目')

# Source-backed review of the original 59 ambiguous notes.
OVERRIDES['6ad27c8f000000001802ecb1']=('REVIEW','已复查正文及现有OCR，仍缺单位、项目或人物归属，保留待补证')
OVERRIDES['6ad0d573000000000b005f28']=('KEEP','正文、图片及已保存作者回复复查：具体AI项目/研究团队/受访专家有来源证据；不是独立身份核实')
OVERRIDES['6ad6167c000000002702247f']=('REVIEW','已复查正文及现有OCR，仍缺单位、项目或人物归属，保留待补证')
OVERRIDES['696879e3000000002202d94d']=('KEEP','正文、图片及已保存作者回复复查：具体AI项目/研究团队/受访专家有来源证据；不是独立身份核实')
OVERRIDES['69244854000000000d03dbed']=('EXCLUDE','普通经验/泛内容或无目标专家与具体项目')
OVERRIDES['69e34cf8000000001d01a436']=('REVIEW','已复查正文及现有OCR，仍缺单位、项目或人物归属，保留待补证')
OVERRIDES['6916de97000000000401117b']=('EXCLUDE','普通经验/泛内容或无目标专家与具体项目')
OVERRIDES['69fc774c000000001f006b7e']=('REVIEW','已复查正文及现有OCR，仍缺单位、项目或人物归属，保留待补证')
OVERRIDES['68c57c18000000001b03cf05']=('KEEP','正文、图片及已保存作者回复复查：具体AI项目/研究团队/受访专家有来源证据；不是独立身份核实')
OVERRIDES['6ad9c1d40000000031026324']=('KEEP','正文、图片及已保存作者回复复查：具体AI项目/研究团队/受访专家有来源证据；不是独立身份核实')
OVERRIDES['6ae3683e0000000025038036']=('EXCLUDE','普通经验/泛内容或无目标专家与具体项目')
OVERRIDES['68e23d07000000000300f2c0']=('KEEP','正文、图片及已保存作者回复复查：具体AI项目/研究团队/受访专家有来源证据；不是独立身份核实')
OVERRIDES['6ad9d2c7000000002403dc0c']=('EXCLUDE','普通经验/泛内容或无目标专家与具体项目')
OVERRIDES['6acf5da1000000000a02566e']=('KEEP','正文、图片及已保存作者回复复查：具体AI项目/研究团队/受访专家有来源证据；不是独立身份核实')
OVERRIDES['6a5f71ec0000000004029e98']=('REVIEW','已复查正文及现有OCR，仍缺单位、项目或人物归属，保留待补证')
OVERRIDES['68d9fd78000000000e030e0d']=('REVIEW','已复查正文及现有OCR，仍缺单位、项目或人物归属，保留待补证')
OVERRIDES['68dd0c28000000000400481d']=('KEEP','正文、图片及已保存作者回复复查：具体AI项目/研究团队/受访专家有来源证据；不是独立身份核实')
OVERRIDES['6a2c9e8e0000000022024949']=('KEEP','正文、图片及已保存作者回复复查：具体AI项目/研究团队/受访专家有来源证据；不是独立身份核实')
OVERRIDES['6acee67c000000000100b9fa']=('EXCLUDE','普通经验/泛内容或无目标专家与具体项目')
OVERRIDES['692fc322000000001b025e01']=('REVIEW','已复查正文及现有OCR，仍缺单位、项目或人物归属，保留待补证')

# Review using seven public author profiles, 2026-11-15.
OVERRIDES['692fc322000000001b025e01']=('KEEP', '作者主页披露清华本硕、CERN访学、AI从业经历；正文有具体智能采血机器人项目，作为自述线索保留')
OVERRIDES['6a5f71ec0000000004029e98']=('KEEP', '主页披露THU CS及港中文MMLAB博士和个人研究网站，已有回复含具体具身技术观点')
OVERRIDES['68d9fd78000000000e030e0d']=('EXCLUDE', '主页为两人联合知识博主，未明确具体单位项目；当前是泛转行经验，不进入目标人物AMA库')
OVERRIDES['69fc774c000000001f006b7e']=('EXCLUDE', '主页及回复仍以AI流量实操和播客为主，未提供可识别MCN主体或技术项目')
OVERRIDES['6ad27c8f000000001802ecb1']=('EXCLUDE', '主页确认品牌公关及职场分享，未披露当前公司；不属于本次创始人投资人技术团队目标')
OVERRIDES['69e34cf8000000001d01a436']=('REVIEW', '主页写头部大厂AI PM、正文写某初创，时间与单位未明确；回复提及产品不足以认定雇佣关系')
OVERRIDES['6ad6167c000000002702247f']=('REVIEW', '主页重复PointL4自述，但真名、单位公开链接及夸张业绩仍缺支持，不能提升为明确人物档案')

OVERRIDES['694e4a5c000000001e015973']=('EXCLUDE', 'AMA营销趋势文章，非专家本人问答')

OVERRIDES['6ad1905000000000120345dd']=('KEEP', '马彦彪自述人大高瓴人工智能学院讲师，列明模型研究方向及AMA邀请')

OVERRIDES['6ab0f0ae00000000330090b0']=('KEEP', '标题明确于开丞AMA，正文披露西湖大学、西湖数智及具体科研创业履历；来源自述')

OVERRIDES['68c7b2ee000000001b01f7ba']=('KEEP', '公开作者名李永露，正文自述上交/创智学院AI与具身智能副教授并邀请AMA；非独立身份核验')

OVERRIDES['68d7c84e0000000013012344']=('KEEP', '正文陈思衡与上海交大单位，第二张图OCR明确副教授、博导、CMU博士及UBER ATG经历；来源陈述')

OVERRIDES['6acf0bf1000000001c00de4b']=('KEEP', '正文自述Xiaomi Robotics高级算法工程师、UCAS博士及具身RSI研发，公开AMA；不作独立身份核验')

OVERRIDES['6ae33f68000000003501e8f5']=('REVIEW', '同作者ID的既有AMA明确SoMark邱彬洋背景，待本篇模型图片提取后整理')

OVERRIDES['6ae33f68000000003501e8f5']=('KEEP', '图中自述OXR模型作者及SoMark创业背景、RSI训练过程；全名复用同一真实作者ID的历史自述，非外部身份核验')

OVERRIDES['6acefe1c0000000015000201']=('KEEP', '自述MirroS联创、北大博士及具身/RSI技术项目，明确AMA；全部为来源陈述')

OVERRIDES['6acf06a6000000000200db05']=('KEEP', '自述北京智源具身模型研究中心负责人及RoboBrain、Orca研发，明确AMA；不作外部核验')

OVERRIDES['68d143eb000000001101409d']=('KEEP', '自述CUHK计算机系助理教授及PI，明确邀请科研技术提问，涉及模型架构、推理和AI for Science')

OVERRIDES['68f095bf0000000004014d4f']=('KEEP', '自述港科广助理教授及CIS Lab、耶鲁博士和北大本科，明确图形学与创意智能AMA')

OVERRIDES['68dfcbc2000000000401203c']=('KEEP', '自述深大助理教授、AI图形学研究及完整公开学术履历，明确AMA')

OVERRIDES['68e7bbbf000000000700031b']=('KEEP', '自述港中文深圳助理教授及AI软件工程研究、学术履历，明确AMA')

OVERRIDES['6a71758e000000002402c7f6']=('KEEP', '酷哇科技账号明确发布杨学AMA并在本帖征集问题，披露具身模型研发职责及学术背景；企业账号陈述未经独立核验')

OVERRIDES['68f8b4020000000004011aad']=('KEEP', '自述中科院工业人工智能研究所副研究员及工业智能芯片团队、机器人研究，明确AMA')

OVERRIDES['68f8c72900000000040063fb']=('KEEP', '自述西湖大学研究员、脑科学博士及博后背景，属于高校科研专家AMA；不标成AI创业融资事实')

OVERRIDES['6a4e1acb000000001102dd03']=('EXCLUDE', '匿名普通学生升学经验问答，非AI创业者、投资人、技术团队或高校专家')

OVERRIDES['68cb926f000000001302b95e']=('KEEP', '自述浙大长聘副教授、微分智飞创始人，围绕飞行机器人、具身智能及创业明确AMA')

OVERRIDES['6adc80a90000000033031863']=('KEEP', '自述费曼智核联合创始人及核心算法负责人、港中文Robotics博士，列明具身研究成果与AMA')

OVERRIDES['68efafc40000000005039e7e']=('KEEP', '自述动易科技联创CMO/CFO，公开清华及七年投行履历，明确人形机器人创业AMA')

OVERRIDES['6af844e900000000180286c0']=('EXCLUDE', '匿名美元VC实习生的入行与职业焦虑问答，未披露具体机构、投资职责或项目，不属于本批高价值专家资料')

DDL += """CREATE TABLE IF NOT EXISTS ama_manual_quality_reviews(note_id text PRIMARY KEY REFERENCES raw_notes,decision text NOT NULL CHECK(decision in ('KEEP','REVIEW','EXCLUDE')),reason text NOT NULL,body_hash text NOT NULL,reviewed_at timestamptz DEFAULT now());"""

OVERRIDES['691f2644000000001b030d7e']=('KEEP', '图片明确自述字节AI制药团队数据负责人、AI4Science研究方向并邀请AMA；使用公开账号名，不推断真实姓名')

OVERRIDES['68f7504a000000000700bf70']=('KEEP', '科技薯发布具名Hugging Face联创与小红书技术负责人联合AMA，正文和海报均有单位、项目及提问入口；标为活动资料，未声称已获取完整访谈')

OVERRIDES['68d76819000000000b011d76']=('KEEP', '自述北大AI研究院及集成电路学院助理教授、前Meta研究员，明确高效算法芯片及隐私计算AMA')

OVERRIDES['68f094df0000000005033491']=('KEEP', '自述本末科技合伙人兼机器人事业部CTO，正文与图片均为机器人技术AMA；保留公开署名')

OVERRIDES['68d825f8000000000702bfb9']=('KEEP', 'AdventureX创办者公开自述AI Agent与开发工具创业、融资及招聘，正文含本人问答；不将自述投资关系标为已核实')

OVERRIDES['68e3456000000000040228d3']=('KEEP', '公开署名华东师范大学的林绍辉，以本人招收硕博及AI研究指导经历回答问题，图片亦保存作者关于论文和科研实践的回复；与普通学生提问区分，不推定未披露职称')

OVERRIDES['68c684b3000000001b03e4f1']=('KEEP', '本人明确披露华东师大计算机学院研究员博导、多模态模型和模型压缩研究，邀请科研技术AMA；按正文保留研究员而非标题推定教授')

OVERRIDES['68ee9d28000000000302cd49']=('KEEP', '图片自述加拿大UBC副教授、金融监管与AI企业应用研究，明确AMA；保留公开账号署名，不推断真实姓名')

OVERRIDES['69141483000000000500182b']=('KEEP', '自述合肥工业大学计算机与信息学院教授博导，AI与心理学、NLP和情感计算研究，明确专家AMA')

OVERRIDES['6a0d1cbc0000000035027a11']=('EXCLUDE', 'AMA为应用数学课程代码，学生选课评价，不是专家Ask Me Anything')

OVERRIDES['69364ef4000000001e03954c']=('EXCLUDE', '平台泛AMA宣传引流，无具体专家或技术项目问答')

OVERRIDES['68db26f10000000012015d0e']=('KEEP', '正文明确上海交通大学计算机学院副教授、大模型智能体与信息检索研究，公开邀请专业AMA')

OVERRIDES['6acf436d000000001a02aa54']=('KEEP', '自述香港大学MMLab助理教授，多模态、智能体、世界模型和具身研究，披露清华本科、港中文博士及伯克利博后，明确AMA')

OVERRIDES['6a80554e0000000022031a7e']=('EXCLUDE', '学生选课求助，AMA为课程编号，不是目标专家AMA')

OVERRIDES['69392cb6000000001b02423f']=('REVIEW', '高校数字传媒教授自述，当前正文缺AI专业关联，暂不计入本批优先AI专家交付')

OVERRIDES['6920315a000000000d00e4fc']=('KEEP', '标题明确创始人姓名，正文披露杜克休学创业、MidReal和Macaron AI产品经历并开放AMA；用户量等仅保存自述不作核实事实')

OVERRIDES['690c3448000000000302e4a9']=('REVIEW', '图文为三维重建技术AMA，同作者已保存主页自述THU及港中文MMLab背景；未明确当前核心团队职位或具体项目，保留待补，不计入60篇')

OVERRIDES['6a04443e0000000008000f13']=('REVIEW', '自述北航硕士及某AI研究院工程师，正文和图片均未披露具体单位、姓名或项目，暂不计高质量交付')

OVERRIDES['6aed8312000000002b033aa7']=('REVIEW', 'DDC机器人活动许愿与意见征集，图片无可辨识专家履历，未明确作者团队职位，保留候选')

OVERRIDES['691d357b000000000d00efea']=('REVIEW', '正文确有CSUN高校副教授及教育背景，原规则遗漏英文院校；待图片补充人物及研究资料，不按普通问答删除')

OVERRIDES['6916e2c000000000040159a2']=('EXCLUDE', '钢琴培训教师AMA，与AI或高校专家范围不符')

OVERRIDES['692d5d00000000001902511c']=('EXCLUDE', '手串加工展示，不是目标专家研究或创业AMA')

OVERRIDES['6a15122800000000080314e7']=('EXCLUDE', 'AMA指全美音乐奖，非Ask Me Anything专家问答')

OVERRIDES['6a55e6a7000000000702cdf1']=('KEEP', '正文明确Xiaomi Robotics具身算法工程师及小米未来星经历，主题含机器人大脑、具身Agent、自进化和真实机器人项目，明确技术团队AMA；同作者不同笔记，保留独立来源')

OVERRIDES['66b37abc0000000009014298']=('EXCLUDE', '普通粉丝竞赛及礼物内容，与AI创业者、投资人、技术团队或高校专家无关')

OVERRIDES['6964c3b0000000002202f788']=('KEEP', '自述OI创办者、HarvardXR联创及Agentic AI驱动3D创作平台，明确创业AMA并披露教育与项目经历；均为来源自述')

OVERRIDES['6ad8c1ac0000000025020c24']=('KEEP', '明确自述前MIT科技评论COO和小翊AI联创，当前关注AI原生组织，开放AMA；保留已明确历史单位，不猜测现任公司')

OVERRIDES['6acf29270000000002012a4a']=('KEEP', '正文自述擎朗智能创始人、华科背景及16年机器人创业经历，明确机器人商业化AMA；国家覆盖量仅保存自述不作核实事实')

OVERRIDES['68dd2aad000000000303a7f1']=('KEEP', '作者公开整理本人心理AI创业问答，标题自述CEO；图片作者回复明确Glowe阁楼App及AI功能，内容含产品、模型选择、获客和融资经验，不把提问或观点当作融资事实')

OVERRIDES['6acef3f1000000000d0211af']=('KEEP', '正文明确汉堡大学计算机博士毕业后开始创业，披露SIM2REAL灵巧操作、多模态、VLA与强化学习经历，属于早期具身创业者AMA')

OVERRIDES['6a0e61530000000036018611']=('REVIEW', '具名投资人AMA，正文仅标签，需补读图片背景，不按缺少正文AI词直接排除')

OVERRIDES['68d5f829000000001301e067']=('REVIEW', 'AskMeAnything连写被规则误排除，正文有天使投资人和麦星投资履历，待图片补充研究方向')

OVERRIDES['69315a2a000000001e02f9b6']=('REVIEW', '具名科技设计及众筹平台团队AMA，待图片补充项目和技术创业关联')

OVERRIDES['6945e718000000001b021620']=('EXCLUDE', '格斗战队活动，非AI或高校专家AMA')

OVERRIDES['6936e700000000001e03183a']=('EXCLUDE', '泛融资教程，未披露明确受访投资人身份或具体AI项目')

OVERRIDES['6a7595ce000000002202efd1']=('REVIEW', '图片为摄影机器人拟人化宣传，未明确提供回答的技术团队及人物背景，暂不计高质量专家AMA')

OVERRIDES['6a0e61530000000036018611']=('KEEP', '图片明确自述创世伙伴创投创始主管合伙人、支付创业和近20年VC经历，当前关注AI和机器人，公开投资创业AMA；投资关系按图片自述保存，不独立核实')

OVERRIDES['68d5f829000000001301e067']=('REVIEW', '图文确认天使投资人及麦星投资公开履历，当前仅大健康方向，尚未明确AI关联；保留候选，不当普通问答删除')

OVERRIDES['69315a2a000000001e02f9b6']=('REVIEW', '图文确认Kickstarter具名科技设计和中国战略负责人，但未明确AI研究或创业项目，保留技术商业化相关候选')

OVERRIDES['69494df4000000000d00d3c0']=('EXCLUDE', '影视创作社群宣传与泛职业内容，无AI或高校专家背景')

OVERRIDES['693c25ec000000001d03cbd1']=('KEEP', '自述英睿红外创始人、光谷实验室副研究员及华中科大光学工程直博，研究量子点短波红外成像芯片和智能机器视觉应用，明确硬科技科研创业AMA')

OVERRIDES['69be5444000000001b022ae7']=('KEEP', '自述AI founder及Agent产品方向，披露清华经管、人人百度Uber和滴滴AI实验室经历，明确创业者AMA；履历和增长数据仅为来源陈述')

OVERRIDES['69d4f893000000001a02ae83']=('KEEP', '公开自述ETH robotics硕士、共创SheNicest女性技术社群与AI运动社交原型，披露早期用户及黑客松项目经历，面向技术创业AMA；不把普通求职或学校标签作为唯一依据')

OVERRIDES['68dd331e000000000301dec9']=('REVIEW', '个人财富及资源宣传较多，未披露具体机构、投资职责或可识别AI项目；暂不计入专家或投资人交付')

OVERRIDES['6aa103c30000000028029153']=('KEEP', '具名受访者史迁，正文披露南大、宾大及百度战略、阿里数据分析履历，主题为企业AI落地和数据团队，明确专业AMA；主持账号介绍不当作本人独立核实')

OVERRIDES['6aa8e854000000001001d056']=('REVIEW', '具名基金经理但未披露具体机构和可追溯职业背景；图片未提供补充，不计本批高质量专家交付')

OVERRIDES['6874c56800000000120168b8']=('KEEP', '自述AI农业项目入选NUS/National GRIP并邀请创业融资AMA，图片为2025项目计划资料；属于已有项目的早期创业者，非普通学生问答')

OVERRIDES['69243266000000000d03d5c2']=('REVIEW', '具名AI技术嘉宾的AMA视频介绍，当前仅取得简短文字、未取得具体问答内容；保留候选，不把视频简介算完整高价值问答资料')

OVERRIDES['68f088930000000004000368']=('KEEP', '明确自述复旦社会学系副教授及20余年家庭教育和社会性别研究，属于用户要求的高校专家AMA；标明非AI学科，不混称AI创业信息')

OVERRIDES['6a2cff0a000000002100a66e']=('EXCLUDE', '在读学生志愿者招生与校园体验答疑，不是具名高校专家或创业技术团队，不能仅凭北大与AI标签计为高价值')

OVERRIDES['6a926118000000002501b834']=('EXCLUDE', '医学生转教培个人经历，未披露AI创业或高校专家角色')

OVERRIDES['69420469000000001e0212a9']=('KEEP', '自述复旦上海医学院教授，列明遗传、罕见病和精准医疗研究及人工智能遗传咨询系统AIGene，明确医学AI专家AMA；研究成果与系统能力只作来源陈述')

OVERRIDES['6a3ffb340000000017029552']=('REVIEW', '公开学历及匿名大厂算法工程师职业介绍，当前主要为报考答疑，未披露具体团队或技术项目，暂不计目标专家资料')

OVERRIDES['6acf0d0f000000001303f202']=('KEEP', '自述南科大助理教授、微分智飞联创和移动机器人研究，明确具身智能AMA；奖项和身份均为来源陈述')

OVERRIDES['68fc6f42000000000402029c']=('KEEP', '明确港大经管学院实务教授及企业战略、组织变革研究背景，属于高校专家AMA；明确非AI技术研究，不冒充融资线索')

OVERRIDES['68e16fa900000000070237d2']=('REVIEW', '具名AI学者AMA账号索引，作为真实检索线索使用；不是单个专家的完整问答，不直接计入交付')

OVERRIDES['68d967dc00000000070281ad']=('KEEP', '自述港理工助理教授，图片明确生成模型、多模态学习和3D视觉研究，属于具名AI高校教师AMA；英文署名来自公开账号')

OVERRIDES['694baf3c000000001b03007b']=('EXCLUDE', '医疗救援组织职业参与问答，未体现AI或高校专家研究背景，不计目标')

OVERRIDES['68e05af0000000000400263f']=('KEEP', '自述芝加哥大学Chicago Human+AI Lab负责人、人本AI与alignment研究，曾在Abridge工作，图片补充教育经历，明确高校及AI技术AMA')

OVERRIDES['68da953d0000000013037573']=('KEEP', '港中文商学院教授公开AI与数据科学赋能商业决策AMA；图片披露张任宇姓名及AI x Business方向，保留姓名来源，不把合作招生同事履历归于本人')

OVERRIDES['6903291a000000000301b6b9']=('KEEP', '7张图片保存6位具名AI/科研专家和算力创业者的具体问答，按图片分开发言人，作为一篇第三方资料计数，不把6人拆成6篇')

OVERRIDES['6acf23d1000000000b007742']=('KEEP', '自述华中科大助理教授、元一智能联创，研究具身智能、世界模型、自动驾驶与RSI，明确科研创业AMA')

OVERRIDES['699308ef000000000a03d6e8']=('KEEP', '同作者不同的新年AMA，新增材料到芯片、模组及工业产线的创业进展和FPGA/软件/PM招聘，复用同作者已有背景；不是同文复制')

OVERRIDES['68d9eda8000000000e00fa47']=('REVIEW', '公开账号署名张亚敏和AP，正文仅标签，需先读取图片再判断高校研究背景')

OVERRIDES['68d9eda8000000000e00fa47']=('KEEP', '图片明确自述新加坡国立大学校长青年教授、助理教授及生物电子/电化学研究和学术履历，属于具体高校专家AMA；不是普通匿名问答')

OVERRIDES['692c2e2e000000000d00f476']=('KEEP', 'MiniMax开放平台发布模型及研发负责人AMA，含研发方法、Agent生态和多模态路线图及13张问答截图')

OVERRIDES['694bbe58000000001e003e7f']=('KEEP', '正文和4张实际团队问答截图涉及GLM研发计划、编码与Agent、保留思考和开源政策，有具体技术团队及产品，不是普通提问')

OVERRIDES['6926c732000000001f00450a']=('REVIEW', '有文心团队工程师背景和AMA会议预告，但尚无实际问答内容；保留候选，不计入高质量AMA正文交付')

OVERRIDES['6ad4ebb7000000002f029d70']=('REVIEW', '猎头招募广告，未披露具体公司和团队，金额和孵化关系无正文细节；不计入交付')

OVERRIDES['694be3f5000000001b020376']=('KEEP', '同场AMA的不同整理，新增前端训练团队、VLM数据管道及Zcode问答截图和Demo，不是重复正文；与同场资料归为共同团队，保留各来源')

OVERRIDES['6948f7a7000000001f00e212']=('KEEP', '公开署名孙洋Looki，围绕Looki L1产品及创业本人开展AMA，具体AI产品和主体明确')

OVERRIDES['68ef859d0000000004023517']=('KEEP', '复旦法学教师本人AMA，自述具体研究、企业谈判与冲突管理咨询经历，属于高校专家，不是学生择校问答')

OVERRIDES['6aa26ce70000000012027ab6']=('KEEP', '具名阿里高级PM专家围绕企业AI产品落地的受邀AMA，具体人物和单位清楚，需保留图片介绍')

OVERRIDES['695234b5000000002200bcc2']=('REVIEW', '具名奇绩投资人及真实履历的AMA预告，尚缺已发生问答；保留来源候选但不计入完成')

OVERRIDES['68d705c5000000000e032ea8']=('REVIEW', '有AI companion及社会技术创业兴趣，具体单位、项目名称和团队背景不足；先补读图片')

OVERRIDES['693bdf91000000000d00f9cb']=('KEEP', '另一场linux.do智谱AMA，含多模态RL、VisionReward和GUI Agent技术回答截图，具明确团队与技术成果；不是仅新版本猜测')

OVERRIDES['6a6ee81400000000060061e3']=('KEEP', '两张具身智能AMA实际问答截图，明确前字节Seed具身研究负责人孔涛，讨论数据闭环、灵巧手与触觉及跨本体')

OVERRIDES['68ef5ee0000000000300cdf8']=('KEEP', '具名公开署名的Fraunhofer数据科学家，自述生物AI和医疗数据研究、双硕士及具体疫情监控模型和创业方向；3张图片与正文已取得')

OVERRIDES['6ad9f27b000000002a02894d']=('EXCLUDE', 'AMA指美国医学会，属于行业数据转载而非Ask Me Anything，不计入AMA交付')

OVERRIDES['694feb81000000002202c1bb']=('EXCLUDE', '音乐厂牌创业，未体现AI创业、技术团队或高校专家背景')

OVERRIDES['691beaa5000000001b02243a']=('REVIEW', '抗衰创业故事，自述科研合作但未披露公司和AI方向；保留候选，不把高校在读背景等同高校专家')

OVERRIDES['6aed9a4100000000280203c7']=('KEEP', '16张南科大周博宇实际AMA问答整理，新增机器人路线、强化学习、Agent与传统控制讨论；与本人自介笔记有实质不同内容')

OVERRIDES['6920b10b000000001e03aa6a']=('KEEP', '14张团队AMA整理，新增小模型计划、语音TTFT目标、模型规格及内部Agent应用细节，非全文重复；与官方整理合并为同一团队来源组')

OVERRIDES['68e2b51a000000000301981a']=('KEEP', '同一已收录创业者的新增AMA后续回答，正文明确讨论AI心理需求、心理服务产品和市场，5张问答图片待补齐后交付')

OVERRIDES['6ad2399b000000001403a496']=('KEEP', '中山大学副教授及晴岚世界首席科学家本人具身智能AMA，明确RealinX Lab、研究目标和人类行为数据产品方向')

OVERRIDES['69831bac000000002202f01b']=('EXCLUDE', 'AMA为Adaptive Memory论文框架缩写，不是人物或团队Ask Me Anything问答')

OVERRIDES['6aaf8957000000002b01e958']=('KEEP', '北航网络空间安全学院副教授博导本人AMA，明确应用密码学、AI数据安全及密码软硬件协同研究')

OVERRIDES['6a6e1671000000003303555e']=('KEEP', '华东师范大学计算机学院VPX实验室具名负责人李洋副教授博导，明确视觉、图形学和具身研究及公开主页，实验室AMA')

OVERRIDES['690713570000000005038774']=('KEEP', 'Memories.ai创始人本人AMA，自述前Meta Reality Lab研究员、剑桥AI本硕博，明确多模态AI创业项目与经历')

OVERRIDES['68f77ff40000000003035963']=('REVIEW', 'Hugging Face与小红书技术嘉宾直播预告，虽具背景但无实际问答；不计作完整AMA交付')

OVERRIDES['6ae69a5c000000000e00ca8e']=('KEEP', '具体Apple Watch录音智能体产品开发者本人问答，明确转写、总结、待办功能和产品反馈渠道，具早期AI产品价值')

OVERRIDES['68f20dd9000000000301defd']=('KEEP', '图片自述创智×浙大AI药学博士生、GAP一年做AI宠物创业，有明确研究背景与创业方向，不是普通择校问答')

OVERRIDES['6a192df00000000007027f1d']=('REVIEW', '优必选周剑实际问答为视频，已取正文只有导语，无问答文字或图片；不能按完整图文AMA交付')

OVERRIDES['691d357b000000000d00efea']=('KEEP', '自述CSUN新闻传播学副教授及终身教职，明确人大、Iowa State和South Carolina完整教育经历；按高校专家范围保留，不作为AI创业线索')

OVERRIDES['69ba0f2e0000000028009a50']=('REVIEW', '正文与图片仅自称法律AI创业者，具体公司、产品及律所均未披露，回复主题偏一般职业建议；背景不足暂不计入高质量交付')

OVERRIDES['68e88214000000000301f9db']=('KEEP', '自述小红书RedStar，具体信息检索、LLM与Agent及推荐多模态研发方向，正文和图片一致，属于明确技术团队人员AMA')

OVERRIDES['68f23c9a0000000004010ef1']=('KEEP', '正文公开署名迟泽闻及MSRA研究员，图片再次披露MSRA和大语言模型方向，属于技术研究人员AMA')

OVERRIDES['6acf29730000000018010f6e']=('REVIEW', '智源介绍两位已有AMA参与者的导流索引，尚无新增实际问答，不以名单重复计篇数')

OVERRIDES['6a42294d000000001101a975']=('REVIEW', '本科毕业学生与实习研究经历，未披露具体AI项目、创业产品或核心研发角色，暂不等同高校专家')

OVERRIDES['6aaa3a37000000002b0109c5']=('EXCLUDE', '普通研究生校园生活和晚会问答，不属于目标高校专家或AI创业技术团队')

OVERRIDES['6a087c51000000003502f79b']=('EXCLUDE', '本科生高考备考和校园问答，不是目标专家或AI创业项目')

OVERRIDES['6a3e111c0000000021018ade']=('EXCLUDE', '北大通班志愿者招生和学习体验答疑，非具名核心技术团队或专家AMA')

OVERRIDES['6a0bb7f20000000035027353']=('EXCLUDE', '在读本科生高考经验问答，没有具体AI创业项目或技术团队职责')

OVERRIDES['68df3229000000000701597f']=('KEEP', '香港中文大学MMLab老师本人AMA，明确计算摄影、生成模型、三维重构研究及上海AI Lab相关交流，属于具体AI学术团队')

OVERRIDES['69312805000000001f008c18']=('EXCLUDE', '留学申请与成绩背景普通问答，不是AI创业者或高校专家')

OVERRIDES['69648f32000000001a031c5a']=('KEEP', '具名港中大数学博士、高校教师及品牌创始人AMA，明确数据科学、AI和图像算法研究，属于科研及创业人物')

OVERRIDES['68ed1f6f0000000005030b0f']=('KEEP', '中山大学社会学副教授博导本人AMA，明确环境社会学、医学人文与科学技术社会学研究，属高校专家范围')

OVERRIDES['69a5a2e80000000022033d95']=('KEEP', '剑桥国王学院经济学家及Fellow本人双语AMA，明确气候经济、AI宏观研究与创业实验室话题，具体高校专家')

OVERRIDES['6a27eb4f000000002101859a']=('KEEP', 'superun.ai对话编程平台创始人自述AMA，明确面向非技术人员的产品功能、AI和软件经历及网站域名')

OVERRIDES['68db8f8e0000000004022f0c']=('REVIEW', '科技商业访谈媒体创始人背景具体，但非AI项目、投资团队或高校专家本人，保留研究来源候选，不用媒体职业问答填充本批目标')

OVERRIDES['68d917e60000000013017752']=('KEEP', '公开署名投资人自述在真格6年投资及AI创业者关系，当前线下创业并讨论AI与文化娱乐融合，具体机构履历和投资创业AMA')

OVERRIDES['68dbeafa00000000040002e5']=('KEEP', '它石智航联合创始人兼首席科学家、复旦青年研究员博导本人AMA，明确具身智能和AI for robotics')

OVERRIDES['68f8aedb00000000050309c7']=('KEEP', 'UCL数字人类学中心主任本人AMA后续回答，正文有完整中英学科定义和研究方法，属高校专家知识内容，不是普通生活问答')

OVERRIDES['68f79541000000000700e9a3']=('KEEP', 'AI公司天气宝创始人本人AMA，自述港中文AI研究生背景、企业级产品及出海业务，围绕团队融资与AI应用交流')

OVERRIDES['68f365e0000000000301123f']=('EXCLUDE', '咨询与辩论职业问答，无AI创业项目、技术团队或高校研究职位，不纳入本批')

OVERRIDES['68d50e04000000001301359f']=('KEEP', '英伟达Gear Lab人形机器人科学家本人AMA，自述CMU博士背景及人形机器人运控操作研究，正文图片一致')

OVERRIDES['6ab6ddba000000000b004b86']=('KEEP', '具名AI研究者AMA，公开具体学术奖项、NeurIPS会议职责、研发管理经历及AI Agent、RSI和Physical AI研究，背景信息充分')
