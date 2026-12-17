// 研序 YX-AI-1.0 互斥主赛道分类（本地规则，不调用模型）
// 依据优先级：主要对外销售的产品/服务 → 实际主营业务 → 客户购买的核心价值 → 主要技术应用场景
// 硬约束：一家公司只有一个二级主赛道；依据不足一律 PRIMARY_SECTOR_PENDING，不猜。

// 分类表查找顺序：显式环境变量 → 源码仓库布局（classify.js 上三级）→ 便携包根目录（上两级）→ 与本文件同级。
// 便携包把仓库根映射成包根，少这两级回退会直接 MODULE_NOT_FOUND，采集一启动就退出。
const TAXONOMY_PATH = (() => {
  const fs = require('fs');
  const path = require('path');
  const candidates = [
    process.env.COMPANY_TAXONOMY_JSON,
    path.resolve(__dirname, '../../../shared_company_taxonomy.json'),
    path.resolve(__dirname, '../../shared_company_taxonomy.json'),
    path.resolve(__dirname, 'shared_company_taxonomy.json'),
  ].filter(Boolean);
  const hit = candidates.find(p => { try { return fs.existsSync(p); } catch (e) { return false; } });
  if (!hit) throw new Error('TAXONOMY_MISSING: 未找到 shared_company_taxonomy.json（已查找：' + candidates.join(' | ') + '）');
  return hit;
})();
const TAXONOMY = require(TAXONOMY_PATH);
const VERSION = TAXONOMY.version;

/* ---------- 一级类别 ---------- */
const PARENTS = TAXONOMY.parents;

/* ---------- 赛道规则 ----------
   strong：能直接证明「产品形态」的词，权重高
   weak：只能说明沾边，权重低
   exclude：命中即从该类剔除（用于交叉情况）
   mandatory：必须命中其一才允许归入该类（防止靠泛词蒙对）
*/
const SECTORS = {
  A1: {
    name: TAXONOMY.sectors.A1, parent: 'A',
    strong: [
      [/AI ?芯片|智能芯片|推理芯片|训练芯片|GPU|NPU|TPU|加速卡/, 6],
      [/存内计算|光计算|光子计算|硅光|光互连|光引擎|光模块|光芯片|光子芯片|超表面|晶圆|集成电路|半导体|芯片设计/, 5],
      [/算力服务器|智算中心|算力集群|AI加速设备|液冷服务器/, 5],
      [/端侧芯片|边缘计算芯片|AIoT芯片|RISC-?V/, 4],
    ],
    weak: [[/芯片|半导体|集成电路|算力|硬件/, 2]],
    mandatory: [/芯片|半导体|集成电路|算力|服务器|GPU|NPU|加速|硅光|光计算|光互连/],
    // 「用 AI 做芯片设计」属于垂直行业应用，不是造芯片
    exclude: [/机器人整机|人形机器人|清洗机器人|服务机器人|天线|滤波器|无源器件|连接器|芯片设计领域|芯片设计服务|芯片设计建模|芯片订单/],
  },
  A2: {
    name: TAXONOMY.sectors.A2, parent: 'A',
    strong: [
      [/数据标注|训练数据|数据标注平台|高质量数据集/, 6],
      [/推理引擎|模型部署|模型压缩|模型评测|MLOps|向量数据库|特征平台/, 5],
      [/AI ?Coding|代码生成|编程助手|IDE|开发者工具|开发框架/, 5],
      [/模型训练平台|微调平台|Agent ?Harness|提示词工程|观测与评测|文生 ?3D|图转 ?3D|3D ?生成/, 5],
    ],
    weak: [[/数据服务|开发工具|开源框架|SDK|API ?平台/, 2]],
    mandatory: [/数据标注|数据集|推理|部署|评测|Coding|代码生成|开发框架|开发者工具|MLOps|向量数据库|微调平台|3D|生成式 ?AI ?大模型/],
    exclude: [/面向.*行业.*解决方案|企业办公|客服/],
  },
  B1: {
    name: TAXONOMY.sectors.B1, parent: 'B',
    strong: [
      [/基础模型|通用大模型|自研大模型|大语言模型|LLM|预训练/, 6],
      [/通用多模态|世界模型|AGI|通用模型能力|模型即服务|MaaS/, 6],
      [/万亿参数|千亿参数|基座模型/, 5],
    ],
    weak: [[/大模型|模型能力|模型API/, 3]],
    mandatory: [/基础模型|通用大模型|自研大模型|大语言模型|LLM|预训练|世界模型|AGI|基座模型|MaaS/],
    // 面向科研场景的模型能力仍属 AI for Science，不因自述「通用模型」进 B1
    exclude: [/行业大模型|垂类模型|微调|基于.*大模型.*(应用|产品|解决方案)/, /材料|药物|新药|蛋白|细胞|基因|实验室|科研|研发服务/],
  },
  B2: {
    name: TAXONOMY.sectors.B2, parent: 'B',
    strong: [
      [/通用智能体|Agent ?平台|智能体平台|Agent ?构建|Agent ?编排|多智能体框架/, 6],
      [/自进化|自我改进|RSI|递归自我提升|自动化任务执行平台/, 6],
      [/Agent ?Harness|智能体基础设施|通用自动化平台/, 5],
    ],
    weak: [[/智能体|Agent|自动化流程/, 3]],
    mandatory: [/智能体平台|Agent ?平台|Agent ?构建|Agent ?编排|多智能体|自进化|RSI|Agent ?Harness|通用自动化/],
    exclude: [/金融|投研|医疗|教育|法律|招聘|客服|营销|电商|政务|工业|农业/],
  },
  C1: {
    name: TAXONOMY.sectors.C1, parent: 'C',
    strong: [
      [/人形机器人|具身智能|机械臂|灵巧手|四足机器人|双足|机器人本体/, 6],
      [/VLA|视觉语言动作|机器人操作|运动控制|抓取|具身感知/, 6],
      [/机器人自主决策|服务机器人|协作机器人|工业机器人|移动机器人/, 5],
      [/自动驾驶|智能驾驶|无人车|无人机|eVTOL|无人配送/, 4],
      [/机器人/, 4],
    ],
    weak: [[/自动化设备|智能装备/, 3]],
    mandatory: [/机器人|具身|机械臂|灵巧手|VLA|运动控制|自动驾驶|无人车|无人机|eVTOL/],
    exclude: [/机器人芯片|机器人用芯片/],
  },
  C2: {
    name: TAXONOMY.sectors.C2, parent: 'C',
    strong: [
      [/AI ?药物|药物发现|新药研发|蛋白质设计|分子设计|靶点发现/, 6],
      [/材料科学|材料发现|计算化学|科学计算|自动化实验|实验室自动化/, 6],
      [/生命科学|基因组|合成生物|生物信息|脑机接口|脑科学/, 5],
      [/科研智能体|科学智能|AI4S|AI4\s?life\s?science|科学发现|虚拟细胞|研发超级工厂/, 6],
      [/新材料|材料研发|材料智能|材料设计/, 5],
    ],
    weak: [[/制药|新药|药物|材料|化工|生物|实验室|科研/, 2]],
    mandatory: [/药物|新药|蛋白|分子|材料|科学计算|实验|基因|合成生物|脑机|科研|AI4S|AI4|细胞|药效|生命科学|研发超级工厂|科学智能/],
    exclude: [/临床诊断|医院管理|医疗器械|诊断试剂|CRO服务/],
  },
  C3: {
    name: TAXONOMY.sectors.C3, parent: 'C',
    strong: [
      [/金融|投研|证券|银行|保险|支付|风控|量化投资|财富管理/, 4],
      [/临床|诊断|医学影像|医院|病历|医疗|问诊/, 5],
      [/教育|教学|课程|学习|考试|校园/, 4],
      [/法律|律师|合同审查|法务/, 4],
      [/工业|制造|工厂|产线|质检|能源|电力|矿山|港口/, 3],
      [/农业|种植|养殖|农机/, 3],
      [/零售|电商|物流|供应链|门店|餐饮|旅游|酒店/, 3],
      [/政务|城市治理|交通|安防|建筑|地产/, 3],
    ],
    weak: [[/行业解决方案|行业模型|垂直|业务系统/, 2]],
    mandatory: [/金融|投研|证券|银行|保险|医疗|临床|诊断|教育|教学|法律|法务|工业|制造|能源|农业|零售|电商|物流|政务|交通|安防/],
    // 已归属于更具体赛道的产品形态不再进 C3
    exclude: [/通用办公|跨行业|开发者|芯片|机器人|药物|新药|蛋白|细胞|材料研发/],
  },
  C4: {
    name: TAXONOMY.sectors.C4, parent: 'C',
    strong: [
      [/AI ?客服|智能客服|呼叫中心|坐席/, 6],
      [/企业办公|协同办公|文档处理|会议纪要|知识管理|OA|ERP|HR|人力|招聘/, 5],
      [/营销|广告投放|内容营销|CRM|销售赋能/, 5],
      [/RPA|流程自动化|业务流程|审批|费控|财税/, 5],
      [/跨行业|面向企业客户|B端|企业服务/, 3],
    ],
    weak: [[/企业服务|SaaS|办公|营销|客服/, 2]],
    mandatory: [/客服|办公|文档|会议|知识管理|人力|招聘|营销|CRM|RPA|流程自动化|财税|企业服务|SaaS/],
    exclude: [/开发者|芯片|机器人本体|个人用户|C端/],
  },
  C5: {
    name: TAXONOMY.sectors.C5, parent: 'C',
    strong: [
      [/AI ?助手(?!.*企业)|个人助手|AI ?陪伴|情感陪伴|虚拟人|数字人/, 5],
      [/消费级|C端|个人用户|面向大众|to ?C/i, 5],
      [/AI ?绘画|AI ?写作|AI ?视频|内容创作工具|AI ?音乐|AI ?游戏|创作平台|AI ?原生创作/, 5],
      [/个人生产力|学习机|智能音箱|AI ?硬件消费|AI ?音频/, 4],
    ],
    weak: [[/助手|陪伴|创作|娱乐|生活/, 2]],
    mandatory: [/个人|C端|消费级|陪伴|AI ?助手|绘画|写作工具|视频创作|游戏|音箱|创作平台|原生创作/],
    exclude: [/企业客户|B端|行业解决方案/],
  },
};

/* ---------- AI 相关性词表 ---------- */
const AI_STRONG = [
  [/人工智能/, '人工智能'], [/\bAI\b/i, 'AI'], [/大模型/, '大模型'], [/\bLLM\b/i, 'LLM'],
  [/算法/, '算法'], [/机器学习/, '机器学习'], [/深度学习/, '深度学习'], [/神经网络/, '神经网络'],
  [/智能体/, '智能体'], [/\bAgent\b/i, 'Agent'], [/AIGC/i, 'AIGC'], [/生成式/, '生成式'],
  [/多模态/, '多模态'], [/计算机视觉/, '计算机视觉'], [/自然语言处理/, '自然语言处理'], [/\bNLP\b/i, 'NLP'],
  [/语音识别/, '语音识别'], [/语音合成/, '语音合成'], [/具身智能/, '具身智能'],
  [/强化学习/, '强化学习'], [/知识图谱/, '知识图谱'], [/智能芯片/, '智能芯片'],
  [/推理引擎/, '推理引擎'], [/模型训练/, '模型训练'], [/数据智能/, '数据智能'], [/脑机接口/, '脑机接口'],
];
const AI_WEAK = [/智能/, /机器人/, /自动化/, /数字化/, /智慧/, /无人/, /视觉/, /识别/];

const LATE_ROUND = /并购|收购|IPO|上市|Pre-IPO|新三板|定向增发|战略融资|C轮|C\+轮|D轮|D\+轮|E轮|F轮|G轮|H轮/i;

function clean(v) { return String(v || '').replace(/\s+/g, ' ').trim(); }

function collect(text, rules) {
  let score = 0;
  const hits = [];
  for (const [re, w] of rules) {
    const m = text.match(re);
    if (m) { score += w; hits.push(m[0]); }
  }
  return { score, hits };
}

/* ---------- 主判定 ----------
   fields: { name, legal_name, description, tags, product, business_scope, industry }
*/
function classify(fields) {
  const f = fields || {};
  const productText = [f.product, f.name].filter(Boolean).join(' ');
  const bizText = [f.description, f.tags].filter(Boolean).join(' ');
  const scopeText = [f.business_scope, f.industry].filter(Boolean).join(' ');
  const all = [productText, bizText, scopeText].filter(Boolean).join(' ');
  const t = clean(all);
  // 核心文本：产品 + 事件描述 + 标签。工商经营范围是兜底描述（几乎都写「医疗器械销售」「工业机器人销售」），
  // 只能用于弱加分，绝不能用来做排除或强制命中判定，否则会被噪声带偏。
  const core = clean([productText, bizText].filter(Boolean).join(' '));

  // 1) AI 相关性
  const aiTerms = [];
  for (const [re, label] of AI_STRONG) if (re.test(t) && !aiTerms.includes(label)) aiTerms.push(label);
  const weakTerms = [];
  for (const re of AI_WEAK) { const m = t.match(re); if (m && !weakTerms.includes(m[0])) weakTerms.push(m[0]); }

  let relevance;
  if (aiTerms.length >= 2) relevance = 'AI_CONFIRMED';
  else if (aiTerms.length === 1) relevance = 'AI_CONFIRMED';
  else if (weakTerms.length >= 1) relevance = 'AI_CANDIDATE';
  else relevance = 'NON_AI';
  const isAI = relevance !== 'NON_AI';

  // 2) 逐类打分（产品文本加权，主营业务文本次之，经营范围兜底）
  const scored = [];
  for (const [code, rule] of Object.entries(SECTORS)) {
    const p = collect(clean(productText), rule.strong);
    const b = collect(clean(bizText), [...rule.strong, ...rule.weak]);
    const s = collect(clean(scopeText), rule.weak);
    const total = p.score * 1.6 + b.score * 1.2 + s.score * 0.5;

    let excluded = false;
    for (const re of rule.exclude) if (re.test(core)) { excluded = true; break; }
    let mandatoryOk = true;
    if (rule.mandatory && rule.mandatory.length) mandatoryOk = rule.mandatory.some(re => re.test(core));

    scored.push({
      code, name: rule.name, parent: rule.parent,
      total: excluded || !mandatoryOk ? 0 : total,
      hits: [...new Set([...p.hits, ...b.hits, ...s.hits])].slice(0, 5),
      blocked: excluded ? 'excluded' : (!mandatoryOk ? 'no_mandatory' : null),
    });
  }
  scored.sort((a, b) => b.total - a.total);

  // 3) 判定：必须有最小证据量，且与第二名拉开差距，否则挂起
  const top = scored[0], second = scored[1];
  const MIN_SCORE = 6;
  const MIN_GAP = 2;
  let sector = null, status = 'PRIMARY_SECTOR_PENDING', basis = null;

  if (isAI && top && top.total >= MIN_SCORE && (top.total - (second ? second.total : 0)) >= MIN_GAP) {
    sector = top.code;
    status = 'CLASSIFIED';
    basis = '命中「' + top.hits.join('、') + '」，指向' + top.name + '（评分 ' + top.total.toFixed(1) +
      (second && second.total > 0 ? '，次选 ' + second.name + ' ' + second.total.toFixed(1) : '') + '）';
  } else if (isAI && top && top.total >= MIN_SCORE) {
    status = 'PRIMARY_SECTOR_PENDING';
    basis = '多个赛道证据接近（' + scored.filter(x => x.total >= MIN_SCORE).map(x => x.code + ' ' + x.total.toFixed(1)).join(' / ') + '），按规则不强行归类';
  } else if (isAI) {
    status = 'PRIMARY_SECTOR_PENDING';
    basis = '仅有 AI 相关性线索（' + (aiTerms.length ? aiTerms.join('、') : weakTerms.join('、')) + '），缺少产品与主营业务证据';
  } else {
    basis = '未出现 AI / 算法 / 模型等实质表述';
  }

  const chosen = sector ? SECTORS[sector] : null;
  return {
    isAI, relevance,
    terms: aiTerms.length ? aiTerms : weakTerms.slice(0, 3),
    ai_terms: aiTerms,
    weak: weakTerms,
    sector,
    sector_name: chosen ? chosen.name : null,
    parent: chosen ? chosen.parent : null,
    parent_name: chosen ? PARENTS[chosen.parent] : null,
    status,
    basis,
    taxonomy_version: VERSION,
    scores: scored.filter(x => x.total > 0).map(x => ({ code: x.code, total: Number(x.total.toFixed(1)) })),
    hardware: /机器人|无人驾驶|无人机|无人车|脑机/.test(t),
  };
}

function amountYi(raw) {
  const s = clean(raw);
  if (!s) return null;
  const m = s.match(/([\d.]+)\s*亿/);
  if (m) return Number(m[1]);
  if (/数亿/.test(s)) return 5;
  return null;
}

// 初创口径：早期轮次 + 未出现大额成长期融资
function stageOk(round, amount) {
  const r = clean(round);
  if (r && LATE_ROUND.test(r)) return { ok: false, reason: '轮次已进入成长期（' + r + '），不计入初创清单' };
  const yi = amountYi(amount);
  if (yi !== null && yi >= 50) return { ok: false, reason: '单轮金额 ' + amount + '，属成熟期大额融资，不计入初创清单' };
  return { ok: true, reason: null };
}

// 轮次阶段标记（不推断融资次数，只标注阶段）
function stageOf(round) {
  const r = clean(round);
  if (!r) return 'UNKNOWN';
  if (/种子/.test(r)) return 'SEED';
  if (/天使/.test(r)) return 'ANGEL';
  if (/Pre-?A/i.test(r)) return 'PRE_A';
  if (/^A\+|A\+轮/.test(r)) return 'A_PLUS';
  if (/^A轮|A轮/.test(r)) return 'A';
  if (/^B|B\+轮|B轮/.test(r)) return 'B';
  if (/^C|C\+轮|C轮/.test(r)) return 'C';
  if (/^D|D\+轮|D轮/.test(r)) return 'D';
  if (/战略|并购|收购/.test(r)) return 'STRATEGIC';
  return 'OTHER';
}

function tagsOf(raw, terms) {
  const out = [];
  for (const piece of clean(raw).split(/[、,，;；\/]/)) {
    const v = piece.trim();
    if (v && !out.includes(v)) out.push(v);
  }
  for (const t of terms) {
    const mapped = t === 'AI' ? '人工智能' : t;
    if (!out.includes(mapped)) out.push(mapped);
  }
  return out.slice(0, 8);
}

function productOf(brand, legal, desc, productName) {
  if (productName && productName !== brand) return productName;
  const first = clean(desc).split(/[。；]/)[0];
  if (first && first.length >= 4 && first.length <= 60) return first;
  return brand || legal || null;
}

// 兼容旧调用名
function score(text) { return classify({ description: text }); }

module.exports = {
  classify, score, tagsOf, productOf, stageOk, stageOf, amountYi, clean,
  VERSION, PARENTS, SECTORS,
};
