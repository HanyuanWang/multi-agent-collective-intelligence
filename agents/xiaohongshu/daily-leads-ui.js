/* 每日采集：一键拉起专用浏览器 → 按内置关键词库全量轮转采集（不只 AMA）。
   真实数据来自 /api/daily-leads/*，浏览器动作来自 /api/workbench/browser/*。 */
(() => {
  const main = document.querySelector('main') || document.body;
  const panel = document.createElement('section');
  panel.id = 'daily-startup-leads';
  panel.style.cssText = 'margin:22px 0 26px;padding:24px 26px;border:1px solid #e3e6dd;border-radius:14px;'
    + 'background:#fff;box-shadow:0 1px 2px rgba(32,44,37,.05);color:#26382b';
  panel.innerHTML = `
  <div style="display:flex;align-items:center;gap:12px;flex-wrap:wrap">
    <h2 style="font-size:17px;margin:0;letter-spacing:-.2px">每日采集</h2>
    <span id="dl-badge" style="font-size:11.5px;color:#7b8676">读取浏览器状态…</span>
  </div>
  <p style="margin:9px 0 15px;color:#6f7b6c;line-height:1.75;font-size:13px">
    内置关键词库 <b id="dl-kw-total" style="color:#3f6b45">—</b> 组，覆盖创业、团队与招募、融资、高校与科研、
    技术方向、技术事件、AMA 七类。每轮按优先级轮转（优先没跑过的关键词），跑完点「继续下一批」接着下一批，
    同一天不重复搜索同一个词。
  </p>
  <div style="display:flex;gap:10px;flex-wrap:wrap;margin:0 0 14px">
    <button id="dl-start" style="padding:10px 18px;border:0;border-radius:8px;background:#3e5a40;color:#fff;font-size:13.5px;cursor:pointer">拉起浏览器并开始采集</button>
    <button id="dl-next" style="padding:10px 16px;border:1px solid #c9d4bf;border-radius:8px;background:#f3f6ee;color:#3e5a40;cursor:pointer">继续下一批</button>
    <button id="dl-refresh" style="padding:10px 16px;border:1px solid #dfe5d8;border-radius:8px;background:#fff;color:#4a5a4c;cursor:pointer">刷新进度</button>
    <button id="dl-resume" style="padding:10px 16px;border:1px solid #dfe5d8;border-radius:8px;background:#fff;color:#4a5a4c;cursor:pointer">本人验证后续采</button>
  </div>
  <p id="dl-status" style="margin:0 0 14px;font-size:12.5px;color:#5c6b5e;line-height:1.8">正在读取…</p>
  <div style="display:flex;justify-content:space-between;font-size:12px;color:#6f7b6c;margin-bottom:6px">
    <span>今日关键词覆盖</span><span id="dl-kw-label">—</span>
  </div>
  <div style="height:8px;background:#eef1e8;border-radius:999px;overflow:hidden">
    <div id="dl-kw-bar" style="height:100%;width:0;background:#4d6b50;border-radius:999px;transition:width .45s ease"></div>
  </div>
  <div id="dl-groups" style="display:grid;grid-template-columns:repeat(auto-fit,minmax(176px,1fr));gap:8px;margin:14px 0 2px"></div>
  <details style="margin-top:14px;border-top:1px solid #eef1e8;padding-top:12px">
    <summary style="cursor:pointer;font-size:13px;color:#4d6b50">预算、重点博主与关键词管理</summary>
    <div id="dl-settings" style="margin:12px 0;font-size:12.5px"></div>
    <button id="dl-save" style="padding:7px 13px;border:1px solid #c9d4bf;border-radius:7px;background:#f3f6ee;color:#3e5a40;cursor:pointer;margin-bottom:10px">保存下次预算</button>
    <p style="margin:12px 0 6px;font-size:12px;color:#6f7b6c">重点博主（勾选后每轮一起采集）：</p>
    <div id="dl-sources" style="font-size:12.5px;line-height:1.9"></div>
    <p style="margin:12px 0 6px;font-size:12px;color:#6f7b6c">关键词（共 <span id="dl-kw-count">—</span> 组，勾选即启用）：</p>
    <input id="dl-kwq" placeholder="搜索关键词" style="padding:7px 10px;border:1px solid #dfe5d8;border-radius:7px;font-size:12.5px;width:220px">
    <div id="dl-keywords" style="max-height:240px;overflow:auto;font-size:12.5px;line-height:1.95;margin-top:8px"></div>
  </details>
  <p style="margin:14px 0 0;font-size:12px;color:#7b8676;line-height:1.7">
    主赛道判定需要已授权的模型。没有授权时采集照常入库，主赛道标为「待补判」，不影响正文、评分与结构化字段。
  </p>
  <div id="dl-rows" style="margin-top:16px"></div>
  <details style="margin-top:12px">
    <summary style="cursor:pointer;font-size:12px;color:#6f7b6c">真实执行日志与限制</summary>
    <pre id="dl-log" style="white-space:pre-wrap;max-height:320px;overflow:auto;font-size:11.5px;color:#5c6b5e"></pre>
  </details>`;
  const h1 = main.querySelector('h1');
  if (h1) h1.after(panel); else main.prepend(panel);

  const q = id => panel.querySelector('#dl-' + id);
  const txt = (tag, t) => { const e = document.createElement(tag); e.textContent = t ?? ''; return e; };
  const esc = s => String(s ?? '').replace(/[&<>"']/g, c => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));
  const sleep = ms => new Promise(r => setTimeout(r, ms));
  const api = async (path, opts) => {
    const r = await fetch('/api/daily-leads/' + path, opts || {});
    const j = await r.json().catch(() => ({}));
    if (!r.ok) throw Error(typeof j.detail === 'string' ? j.detail : ('HTTP ' + r.status));
    return j;
  };
  const post = (path, body) => api(path, {
    method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body || {})
  });
  const chip = (text, kind) => {
    const c = { ok: '#3f6b45', warn: '#8a6d2f', bad: '#8c3b32', muted: '#7b8676' }[kind] || '#7b8676';
    return '<span style="display:inline-block;padding:2px 9px;border-radius:999px;border:1px solid ' + c +
      '33;background:' + c + '14;color:' + c + ';font-size:11.5px">' + esc(text) + '</span>';
  };
  const STATUS = {
    queued: '排队中', running: '逐条采集并入库', budget_reached: '本轮额度已用完',
    completed: '本轮完成', completed_with_gaps: '本轮完成（部分失败）', blocked: '需要本人验证',
    processing_failed: '入库中断，可续跑'
  };

  let state = null, browser = null;

  function paintBrowser(c) {
    browser = c;
    let label, kind;
    if (!c || !c.connected) { label = '浏览器未连接 · 点击主按钮自动拉起'; kind = 'bad'; }
    else if (c.status === 'ready') { label = '浏览器已连接 · 已登录'; kind = 'ok'; }
    else if (c.status === 'login_required') { label = '浏览器已连接 · 待登录'; kind = 'warn'; }
    else if (c.status === 'blocked') { label = '浏览器已连接 · 需安全验证'; kind = 'warn'; }
    else { label = '浏览器已连接 · 登录状态待检查'; kind = 'muted'; }
    q('badge').innerHTML = chip(label, kind);
  }

  function paintProgress(kp, day) {
    if (!kp) return;
    q('kw-total').textContent = kp.total;
    q('kw-count').textContent = kp.total;
    const pct = kp.total ? Math.min(100, kp.covered / kp.total * 100) : 0;
    q('kw-bar').style.width = pct.toFixed(1) + '%';
    q('kw-label').textContent = kp.covered + ' / ' + kp.total + ' 组已搜过（'
      + (day ? day + ' 这一轮计划 ' : '今日计划 ') + kp.planned + ' 组）';
    q('groups').innerHTML = (kp.groups || []).map(g => {
      const p = g.n ? Math.min(100, g.done / g.n * 100) : 0;
      return '<div style="border:1px solid #eef1e8;border-radius:9px;padding:8px 10px;background:#fbfcf9">'
        + '<div style="display:flex;justify-content:space-between;font-size:12px;color:#3f5040"><span>' + esc(g.label)
        + '</span><span style="color:#7b8676">' + g.done + '/' + g.n + '</span></div>'
        + '<div style="height:4px;background:#eef1e8;border-radius:999px;margin-top:6px"><div style="height:100%;width:'
        + p.toFixed(0) + '%;background:#7d9a72;border-radius:999px"></div></div></div>';
    }).join('');
  }

  function paintStatus(r) {
    const s = q('status');
    if (!r.run) { s.textContent = '今天还没有采集任务。点「拉起浏览器并开始采集」开始。'; return; }
    const today = new Intl.DateTimeFormat('en-CA', { timeZone: 'Asia/Shanghai' }).format(new Date());
    const day = String(r.run.day).slice(0, 10);
    const c = r.counts || {}, u = r.usage || {};
    let line = day + ' · ' + (STATUS[r.run.status] || r.run.status)
      + ' · 发现 ' + (c.unique_discovered ?? 0) + ' 条（新笔记 ' + (c.new_notes ?? 0) + '）'
      + ' · 已有正文 ' + (c.available_body ?? 0) + ' 篇 · 本地 OCR ' + (u.ocr_processed ?? 0) + ' 张';
    if (r.failures && r.failures.length) line += ' · 失败/受阻 ' + r.failures.length + ' 项';
    if (r.run.error && day === today) line += ' · 原因：' + r.run.error.slice(0, 70);
    if (day !== today) {
      s.textContent = '今天还没有采集任务。最近一轮（' + line + '）。点「拉起浏览器并开始采集」开始今天的一轮。';
    } else {
      s.textContent = line;
    }
    q('log').textContent = JSON.stringify({
      任务: r.tasks, 失败: r.failures, 质量: r.quality, 资源: r.usage,
      关键词: r.keyword_progress, 覆盖限制: r.coverage, 预算: r.run.budgets
    }, null, 2);
  }

  function render() {
    const root = q('rows'); root.replaceChildren();
    if (!state || !state.run) return;
    const kw = (q('kwq').value || '').toLowerCase();
    const rows = state.leads.filter(l => !kw || JSON.stringify(l).toLowerCase().includes(kw));
    let table = document.createElement('table');
    table.style.cssText = 'width:100%;border-collapse:collapse;font-size:12.5px';
    const tr = document.createElement('tr');
    for (const h of ['项目／公开账号', '技术与创业信号', '发布日期', '评分／来源', '资料与缺口']) {
      const th = txt('th', h);
      th.style.cssText = 'text-align:left;padding:9px 10px;border-bottom:1px solid #e3e6dd;background:#f7f8f4;font-weight:600;color:#3f5040';
      tr.append(th);
    }
    table.append(tr);
    for (const l of rows) {
      const r = document.createElement('tr');
      const signals = Object.entries(l.signals || {}).filter(([, v]) => v.length).map(([k]) => k).join('、');
      for (const v of [l.display_name, (l.fields['技术方向原文'] || '') + ' ' + signals,
        l.published_at || '未取得可核验日期', l.score + ' / ' + l.source_label + ' / ' + (l.author || '作者未取得')]) {
        const d = txt('td', v);
        d.style.cssText = 'padding:10px;border-bottom:1px solid #eef1e8;vertical-align:top';
        r.append(d);
      }
      const cell = document.createElement('td');
      cell.style.cssText = 'padding:10px;border-bottom:1px solid #eef1e8;vertical-align:top';
      const details = document.createElement('details');
      details.append(txt('summary', '查看原文、图文证据及评分'));
      for (const source of (l.sources || [])) {
        const a = txt('a', source.title || source.note_id);
        try { const u = new URL(source.url); if (u.protocol === 'https:') { a.href = u.href; a.target = '_blank'; a.rel = 'noopener noreferrer'; } } catch (e) { }
        details.append(a, document.createElement('br'));
      }
      for (const imageId of new Set((l.evidence || []).filter(e => e.image_id).map(e => e.image_id))) {
        const img = document.createElement('img');
        img.loading = 'lazy'; img.alt = '原始图片；OCR 不代表事实已核实';
        img.src = '/api/research/xhs/gallery/images/' + encodeURIComponent(imageId) + '/original';
        img.style.maxWidth = '260px';
        details.append(img);
      }
      const pre = txt('pre', JSON.stringify({
        字段: l.fields, 评分理由: l.score_reasons, 证据: l.evidence,
        核验: 'UNVERIFIED：仅候选，不独立验证',
        缺口: ['主体及个人背景未独立核实', '金额等字段仅保存明确原文', '图片完整性未证明']
      }, null, 2));
      pre.style.cssText = 'white-space:pre-wrap;max-width:640px;max-height:380px;overflow:auto;font-size:11.5px';
      details.append(pre);
      cell.append(details);
      r.append(cell);
      table.append(r);
    }
    root.append(table);
    if (!rows.length) root.append(txt('p', '本轮暂无符合筛选条件的项目。原始发现记录仍保留，可展开日志查看任务。'));
  }

  async function refresh() {
    try {
      const [rep, conn] = await Promise.all([
        api('report'),
        fetch('/api/workbench/browser/connection').then(x => x.json()).catch(() => null)
      ]);
      state = rep;
      paintBrowser(conn);
      paintProgress(rep.keyword_progress, rep.run ? String(rep.run.day).slice(0, 10) : '');
      paintStatus(rep);
      render();
    } catch (e) { q('status').textContent = '读取进度失败：' + e.message; }
  }

  async function startCollect() {
    const btn = q('start'); btn.disabled = true;
    try {
      q('status').textContent = '正在通知后台拉起专用浏览器（9228）…';
      await fetch('/api/workbench/browser/connect', { method: 'POST' }).catch(() => null);
      let st = null;
      for (let i = 0; i < 20; i++) {
        await sleep(1500);
        st = await fetch('/api/workbench/browser/connection').then(x => x.json()).catch(() => null);
        if (st && st.connected) break;
        q('status').textContent = '正在拉起专用浏览器…（' + (i + 1) * 1.5 + ' 秒）';
      }
      paintBrowser(st);
      if (!st || !st.connected) {
        q('status').textContent = '浏览器没有连上。请确认 Chrome 已安装；也可以手动运行 Open-Agent-Browser.ps1 后点「刷新进度」。';
        return;
      }
      if (st.status !== 'ready') {
        q('status').textContent = '浏览器已拉起，但需要你本人登录/验证：'
          + (st.reason || '请在打开的窗口里扫码登录小红书') + '。完成后点「本人验证后续采」。';
        return;
      }
      q('status').textContent = '浏览器已连接，正在按关键词库创建今日任务…';
      await post('collect');
      q('status').textContent = '任务已创建，后台开始逐条采集；进度每 15 秒刷新。';
      await refresh();
    } catch (e) {
      q('status').textContent = '启动失败：' + e.message;
    } finally { btn.disabled = false; }
  }

  async function nextBatch() {
    const btn = q('next'); btn.disabled = true;
    try {
      const r = await post('collect-next');
      if (r.added) q('status').textContent = '已追加 ' + r.added + ' 组今天没搜过的关键词，继续采集；剩余 ' + r.remaining + ' 组。';
      else if (r.reason === 'RUNNING') q('status').textContent = '本轮还在跑（' + r.running + ' 个任务未结束），等跑完再点「继续下一批」。';
      else if (r.reason === 'NO_RUN_TODAY') q('status').textContent = '今天还没有任务，请先点「拉起浏览器并开始采集」。';
      else q('status').textContent = '没有可追加的关键词了，今天的关键词库已跑过一轮。';
      await refresh();
    } catch (e) { q('status').textContent = '追加失败：' + e.message; }
    finally { btn.disabled = false; }
  }

  /* 预算 / 博主 / 关键词 */
  async function loadConfig() {
    try {
      const cfg = await api('settings');
      q('settings').replaceChildren();
      for (const [k, label] of Object.entries({ keyword: '关键词', account: '博主', fetch: '正文', ocr: '图片OCR' })) {
        const lab = txt('label', label + ' ');
        lab.style.marginRight = '14px';
        const input = document.createElement('input');
        input.type = 'number'; input.min = 0; input.value = cfg[k] ?? 0;
        input.dataset.quota = k; input.style.width = '62px';
        input.style.cssText += 'padding:5px 7px;border:1px solid #dfe5d8;border-radius:6px';
        lab.append(input);
        q('settings').append(lab);
      }
    } catch (e) { q('settings').textContent = '预算读取失败：' + e.message; }
    try {
      const rows = await api('sources');
      const root = q('sources'); root.replaceChildren();
      for (const s of rows.slice(0, 40)) {
        const lab = document.createElement('label');
        lab.style.marginRight = '14px';
        const input = document.createElement('input');
        input.type = 'checkbox'; input.checked = !!s.daily_watch;
        input.onchange = async () => {
          try { await post('sources/' + encodeURIComponent(s.id) + '/watch?enabled=' + input.checked); }
          catch (e) { input.checked = !input.checked; q('status').textContent = e.message; }
        };
        const a = txt('a', s.nickname + ' · 最近新增 ' + (s.daily_new_notes ?? 0));
        try { const u = new URL(s.profile_url); if (u.protocol === 'https:') { a.href = u.href; a.target = '_blank'; a.rel = 'noopener noreferrer'; } } catch (e) { }
        lab.append(input, a);
        root.append(lab);
      }
      const keys = await api('keywords');
      window.__dlKeys = keys;
      renderKeywords('');
    } catch (e) { q('sources').textContent = '读取失败：' + e.message; }
  }

  function renderKeywords(filter) {
    const keys = window.__dlKeys || [];
    const f = (filter || '').toLowerCase();
    const root = q('keywords'); root.replaceChildren();
    const hit = keys.filter(k => !f || k.keyword.toLowerCase().includes(f)).slice(0, 80);
    for (const k of hit) {
      const lab = document.createElement('label');
      lab.style.cssText = 'display:inline-block;width:33%;min-width:150px;vertical-align:top';
      const input = document.createElement('input');
      input.type = 'checkbox'; input.checked = k.enabled;
      input.onchange = () => post('keyword', {
        keyword: k.keyword, enabled: input.checked, priority: k.daily_priority
      }).catch(e => q('status').textContent = e.message);
      lab.append(input, document.createTextNode(' ' + k.keyword + ' '));
      root.append(lab);
    }
    if (!hit.length) root.append(txt('p', '没有匹配的关键词。'));
    if (keys.length > hit.length) root.append(txt('p', '（显示前 ' + hit.length + ' 组，用搜索框缩小范围）'));
  }

  q('start').onclick = startCollect;
  q('next').onclick = nextBatch;
  q('refresh').onclick = refresh;
  q('kwq').oninput = () => renderKeywords(q('kwq').value);
  q('resume').onclick = async () => {
    try {
      await post('resume');
      const conn = await fetch('/api/workbench/browser/connection').then(x => x.json()).catch(() => null);
      if (conn && conn.connected && conn.status === 'ready') await post('collect');
      q('status').textContent = conn && conn.status === 'ready'
        ? '登录状态正常，已续接今日采集。' : '已重新检查登录；若仍待登录，请在打开的浏览器里完成登录。';
      await refresh();
    }
    catch (e) { q('status').textContent = '恢复失败：' + e.message; }
  };
  q('save').onclick = async () => {
    const cfg = {};
    q('settings').querySelectorAll('input').forEach(i => cfg[i.dataset.quota] = Number(i.value));
    try { await post('settings', cfg); q('status').textContent = '预算已保存；当天已创建任务的额度保持不变。'; }
    catch (e) { q('status').textContent = e.message; }
  };

  loadConfig();
  refresh();
  setInterval(() => { if (!document.hidden) refresh(); }, 15000);
})();
