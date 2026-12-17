// 天眼查 MCP 返回的 Markdown 表格解析

function rowsOf(text) {
  const lines = text.split(/\r?\n/);
  const out = [];
  let header = null, start = -1;
  for (let i = 0; i < lines.length; i++) {
    if (/^\s*\|/.test(lines[i]) && /investDate/.test(lines[i]) && /融资轮次/.test(lines[i])) {
      header = splitRow(lines[i]);
      start = i;
      break;
    }
  }
  if (!header) return { header: null, rows: out };
  const col = (...names) => {
    for (const n of names) { const i = header.indexOf(n); if (i >= 0) return i; }
    return -1;
  };
  const iName = col('企业名称'), iAmt = col('金额'), iTag = col('标签'),
    iGraph = col('companyGraphId'), iDesc = col('描述'), iDate = col('investDate'),
    iPid = col('product_id'), iPname = col('productName'), iRound = col('融资轮次');

  for (let i = start + 2; i < lines.length; i++) {
    if (!/^\s*\|/.test(lines[i])) break;
    const cells = splitRow(lines[i]);
    if (cells.length < 5) continue;
    const g = k => (k >= 0 && k < cells.length ? cells[k] : '');
    const legal = g(iName), brand = g(iPname);
    out.push({
      company_name: legal || brand,
      legal_name: legal || null,
      brand: brand || null,
      amount_raw: g(iAmt),
      tags: g(iTag),
      graph_id: g(iGraph),
      description: g(iDesc),
      invest_date: g(iDate),
      product_id: g(iPid),
      round: g(iRound)
    });
  }
  return { header, rows: out };
}

function splitRow(line) {
  const cells = line.split('|').map(s => s.trim());
  if (cells[0] === '') cells.shift();
  if (cells[cells.length - 1] === '') cells.pop();
  return cells;
}

function totalOf(text) {
  const m = text.match(/\|\s*总数\s*\|\s*(\d+)\s*\|/);
  return m ? Number(m[1]) : null;
}

// | 字段 | 值 | 两列键值表（企业基础画像）
function kv(text) {
  const o = {};
  const re = /^\|\s*([^|]+?)\s*\|\s*([^|]*?)\s*\|\s*$/gm;
  let m;
  while ((m = re.exec(text))) {
    const k = m[1].trim(), v = m[2].trim();
    if (!k || k === '字段' || /^-+$/.test(k)) continue;
    if (!(k in o)) o[k] = v;
  }
  return o;
}

// 主要人员表
function people(text) {
  const lines = text.split(/\r?\n/);
  const start = lines.findIndex(l => /^\|\s*#\s*\|\s*姓名\s*\|/.test(l));
  if (start < 0) return [];
  const out = [];
  for (let i = start + 2; i < lines.length; i++) {
    if (!/^\s*\|/.test(lines[i])) break;
    const cells = splitRow(lines[i]);
    if (cells.length < 6) continue;
    out.push({ name: cells[1], hcgid: cells[2], pid: cells[3], role: cells[5] });
  }
  return out;
}

module.exports = { rowsOf, totalOf, kv, people };
