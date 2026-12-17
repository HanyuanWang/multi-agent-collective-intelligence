/* 项目触达中心 · 前端交互
   所有数据来自 /api/outreach/* 真实接口；本页面不产生任何模拟业务数据。 */
(() => {
  'use strict';
  const $ = id => document.getElementById(id);
  const ESC = { '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' };
  const esc = s => String(s == null ? '' : s).replace(/[&<>"']/g, c => ESC[c]);
  const now = s => { if (!s) return '—'; const d = new Date(s); return isNaN(d) ? String(s) : d.toLocaleString('zh-CN', { hour12: false }); };
  const cut = (s, n) => { const x = String(s == null ? '' : s); return x.length > n ? x.slice(0, n) + '…' : x; };

  async function api(url, opt) {
    const r = await fetch(url, opt);
    const text = await r.text();
    let body; try { body = JSON.parse(text); } catch { body = text; }
    if (!r.ok) {
      const msg = body && body.detail ? body.detail : (typeof body === 'string' ? body : JSON.stringify(body));
      throw new Error(msg || ('请求失败 ' + r.status));
    }
    return body;
  }
  const post = (url, data) => api(url, {
    method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(data || {})
  });

  function safeUrl(u) {
    try {
      const x = new URL(u);
      if (x.protocol !== 'https:') return '';
      const h = x.hostname;
      if (h === 'xiaohongshu.com' || h.endsWith('.xiaohongshu.com') || h === 'xhslink.com') return x.href;
    } catch (e) { /* ignore */ }
    return '';
  }
  const badge = (text, kind) => '<span class="badge ' + (kind || 'muted') + '">' + esc(text) + '</span>';
  function statusKind(s) {
    if (!s || s === '未触达' || s === '待生成' || s === '未匹配') return 'muted';
    if (/停止|不再联系|失败|拒绝|已关闭/.test(s)) return 'danger';
    if (s === '来源为媒体号') return 'muted';
    if (/待审核|已通过审核|待跟进|待人工核实|候选账号|待发送/.test(s)) return 'warn';
    if (/已发送|已回复|已建立联系|已确认|已交换|已安排|已进入/.test(s)) return 'ok';
    return 'muted';
  }

  const state = { page: 1, pagesize: 30, category: '', status: '', account_class: '', q: '', sort: 'evidence', total: 0,
    sel: new Map(), sending: false };
  let caps = null, current = null, structuredText = '';

  async function loadStats() {
    try {
      const [s, c] = await Promise.all([api('/api/outreach/stats'), api('/api/outreach/capabilities')]);
      caps = c;
      $('metrics').innerHTML = s.stats.map(x =>
        '<div class="metric"><span>' + esc(x.label) + '</span><strong>' + esc(x.value) + '</strong></div>'
      ).join('');
      const p = s.pool;
      $('stat-basis').innerHTML = esc(s.basis) + '<br>候选池：企业 <b>' + p.companies +
        '</b> 家（其中已核实主体 <b>' + p.verified_companies + '</b> 家）· 潜在创业者/科研人员/开发者 <b>' +
        p.people + '</b> 人 · 已登记进入流程 <b>' + p.registered + '</b> 个 · 消息记录 <b>' +
        p.messages + '</b> 条 · 停止触达 <b>' + p.stopped + '</b> 个。';
      if (s.account_classes) {
        const ac = s.account_classes;
        $('stat-basis').innerHTML += '<br>来源账号分类：企业号 <b>' + ac.company + '</b> · 个人号 <b>' +
          ac.person + '</b> · 媒体号 <b>' + ac.media + '</b> · 未判定 <b>' + ac.pending + '</b>。';
      }
      $('capability').innerHTML = '<b>发送能力说明</b>　' +
        '<span class="badge danger">无官方私信接口</span> ' +
        (c.automatic_sending ? '<span class="badge ok">专用浏览器自动发送</span>'
          : '<span class="badge warn">自动发送未开启</span>') + ' ' +
        '<span class="badge ' + (c.llm_configured ? 'ok' : 'muted') + '">AI 个性化：' +
        (c.llm_configured ? '已配置 ' + esc(c.llm_model) : '未配置 Key') + '</span>' +
        '<ul>' + c.limits.map(x => '<li>' + esc(x) + '</li>').join('') + '</ul>' +
        '<div class="tiny">流程：' + esc(c.flow.join(' → ')) + '</div>';
    } catch (e) { $('stat-basis').textContent = '统计读取失败：' + e.message; }
  }

  /* ---------------- 发送账号 ---------------- */
  const SENDER_TEXT = { ready: '已登录', login_required: '未登录', disconnected: '浏览器未开', blocked: '被风控拦截', unknown: '未探测' };
  const senderBadge = s => badge(SENDER_TEXT[s] || s || '未探测',
    s === 'ready' ? 'ok' : (s === 'blocked' ? 'danger' : 'warn'));

  async function loadSender() {
    try {
      renderSender(await api('/api/outreach/sender'));
    } catch (e) {
      $('sender-card').innerHTML = '<div class="tiny">发送账号读取失败：' + esc(e.message) + '</div>';
    }
  }

  function renderSender(s) {
    const acc = s.sender, q = s.quota || {};
    let h;
    if (!acc) {
      h = '<div class="s-block"><h4>当前发送账号</h4><div class="who">未接入</div>' +
        '<div class="tiny" style="margin-top:8px">' + esc(s.browser.howto) + '</div></div>' +
        '<div class="s-block"><h4>专用浏览器</h4><div>' + badge(s.browser.endpoint, 'muted') + '</div>' +
        '<div class="tiny" style="margin-top:8px">本机专用 Chrome，和采集共用同一个 profile；系统不读取、不保存任何 Cookie，只取主页 id 与页面可见昵称。</div></div>' +
        '<div class="s-block"><h4>接入</h4><div class="btn-row" style="margin-top:0">' +
        '<button class="btn" data-sact="launch">拉起浏览器</button>' +
        '<button class="btn" data-sact="probe">先探测</button>' +
        '<button class="btn primary" data-sact="bind">接入当前登录账号</button></div>' +
        '<div class="tiny" id="probe-out">浏览器没开也没关系：点「拉起浏览器」或直接点发送，系统会自动打开它。</div></div>';
    } else {
      const purl = safeUrl(acc.profile_url);
      h = '<div class="s-block"><h4>当前发送账号</h4><div class="who">@' + esc(acc.nickname) + '</div>' +
        '<div class="tiny" style="margin-top:6px">id ' + esc(acc.account_id) + ' · ' + senderBadge(acc.status) + ' · ' +
        (q.auto_send ? badge('自动发送已开', 'ok') : badge('自动发送已关', 'warn')) + '</div>' +
        (purl ? '<div class="tiny"><a href="' + esc(purl) + '" target="_blank" rel="noopener noreferrer">打开我的主页</a></div>' : '') +
        '</div>' +
        '<div class="s-block"><h4>今日配额</h4><div class="nums">' +
        '<div><strong>' + esc(q.used_today) + '</strong><span>今日已发</span></div>' +
        '<div><strong>' + esc(q.remaining) + '</strong><span>剩余 / ' + esc(q.daily_limit) + '</span></div>' +
        '<div><strong>' + esc(q.wait_seconds) + '</strong><span>下次可发(秒)</span></div></div>' +
        '<div class="tiny" style="margin-top:6px">条间最小间隔 ' + esc(q.min_interval_sec) + ' 秒；超限后端直接拒绝，不排队硬闯。</div></div>' +
        '<div class="s-block"><h4>设置</h4><div>' +
        '<label>日上限 <input type="number" id="s-limit" min="1" max="200" value="' + esc(q.daily_limit) + '"></label>' +
        '<label>间隔秒 <input type="number" id="s-gap" min="30" max="7200" value="' + esc(q.min_interval_sec) + '"></label></div>' +
        '<div class="btn-row"><button class="btn primary" data-sact="save">保存</button>' +
        '<button class="btn" data-sact="toggle">' + (q.auto_send ? '关闭自动发送' : '开启自动发送') + '</button>' +
        '<button class="btn" data-sact="launch">拉起浏览器</button>' +
        '<button class="btn" data-sact="probe">探测登录</button></div>' +
        '<div class="tiny" id="probe-out">发送时会自动拉起专用浏览器；这里手动拉起可用于提前登录。</div></div>';
    }
    $('sender-card').innerHTML = h;
  }

  async function senderAct(action) {
    try {
      if (action === 'launch') {
        const out0 = $('probe-out');
        if (out0) out0.textContent = '正在拉起专用浏览器…（首次约 10 秒）';
        const r = await post('/api/outreach/sender/launch', { wait_sec: 40 });
        if (out0) out0.innerHTML = r.ok
          ? esc(r.notice || ('已就绪：@' + (r.nickname || r.account_id)))
          : '专用浏览器没就绪：' + esc(r.detail || r.status);
        if (!r.ok) toast(r.detail || ('专用浏览器未就绪：' + r.status), true);
        else { await loadSender(); await loadStats(); }
        return;
      }
      if (action === 'probe') {
        const r = await post('/api/outreach/sender/probe', {});
        const out = $('probe-out');
        if (out) out.innerHTML = r.ok
          ? '探测到已登录：<b>@' + esc(r.nickname) + '</b>（id ' + esc(r.account_id) + '）'
          : '未探测到可用登录态：' + esc(r.detail || r.status);
        return;
      }
      if (action === 'bind') {
        if (!confirm('把专用浏览器当前登录的账号设为发送账号？旧账号会失效。')) return;
        const r = await post('/api/outreach/sender/bind', {});
        toast(r.notice);
      } else if (action === 'save') {
        await post('/api/outreach/sender/settings', {
          daily_limit: Number($('s-limit').value) || 20,
          min_interval_sec: Number($('s-gap').value) || 120
        });
        toast('配额设置已保存。');
      } else if (action === 'toggle') {
        const on = !(caps && caps.automatic_sending);
        await post('/api/outreach/sender/settings', { auto_send: on });
        toast(on ? '已开启自动发送。' : '已关闭自动发送。');
      }
      await loadSender(); await loadStats();
    } catch (e) { toast('操作失败：' + e.message, true); }
  }

  const HEAD = ['勾选', '对象名称', '对象类型', '来源账号', '账号状态', '主页', 'AI 主赛道', '发现来源',
    '关联企业或人物', '触达状态', '消息审核状态', '最近触达', '操作'];

  async function loadList() {
    $('head').innerHTML = '<th class="pickcell"><input type="checkbox" id="pick-all" title="全选本页"></th>' +
      HEAD.slice(1).map(h => '<th>' + esc(h) + '</th>').join('');
    const p = new URLSearchParams({
      category: state.category, status: state.status, account_class: state.account_class,
      q: state.q, sort: state.sort,
      page: state.page, page_size: state.pagesize
    });
    try {
      const r = await api('/api/outreach/targets?' + p);
      state.total = r.total;
      $('rows').innerHTML = r.items.map(x => {
        const url = safeUrl(x.xhs_profile_url);
        const accName = x.xhs_account_name || x.source_account_name || '';
        const key = x.target_type + '|' + x.entity_id;
        const on = state.sel.has(key);
        return '<tr data-key="' + esc(key) + '"' + (on ? ' class="picked"' : '') + '>' +
          '<td class="pickcell"><input type="checkbox" class="pick" data-type="' + esc(x.target_type) +
          '" data-id="' + esc(x.entity_id) + '" data-name="' + esc(x.object_name || '') +
          '" data-account="' + esc(accName) + '"' + (on ? ' checked' : '') + '></td>' +
          '<td><button data-act="detail" data-type="' + esc(x.target_type) + '" data-id="' + esc(x.entity_id) + '">' +
          esc(x.object_name || '未命名') + '</button></td>' +
          '<td>' + esc(x.category_label) + '</td>' +
          '<td>' + (accName ? esc(accName) : '<span class="tiny">未定位</span>') +
          '<div>' + badge(x.account_class_label || '未判定',
            x.account_class === 'company' ? 'ok' : x.account_class === 'person' ? 'ok' : 'muted') + '</div>' +
          (x.source_account_id ? '<div class="tiny">id ' + esc(x.source_account_id) + '</div>' : '') + '</td>' +
          '<td>' + badge(x.account_match_status, statusKind(x.account_match_status)) +
          (x.account_match_reason ? '<div class="tiny">' + esc(cut(x.account_match_reason, 22)) + '</div>' : '') + '</td>' +
          '<td>' + (url ? '<a href="' + esc(url) + '" target="_blank" rel="noopener noreferrer">打开主页</a>'
            : '<span class="tiny">—</span>') + '</td>' +
          '<td>' + esc(x.primary_sector || '未归类') + '</td>' +
          '<td>' + esc(x.discovery_source) + '</td>' +
          '<td>' + esc(x.related_name || '—') + '</td>' +
          '<td>' + badge(x.outreach_status, statusKind(x.outreach_status)) +
          (x.stop_contact ? '<div>' + badge('停止触达', 'danger') + '</div>' : '') + '</td>' +
          '<td>' + badge(x.message_status, statusKind(x.message_status)) + '</td>' +
          '<td>' + esc(now(x.last_outreach_at)) + '</td>' +
          '<td><button data-act="detail" data-type="' + esc(x.target_type) + '" data-id="' +
          esc(x.entity_id) + '">查看 / 处理</button></td></tr>';
      }).join('') || '<tr><td colspan="12">没有符合条件的对象。</td></tr>';
      const maxPage = Math.max(1, Math.ceil(r.total / state.pagesize));
      $('page').textContent = '第 ' + r.page + ' / ' + maxPage + ' 页 · 共 ' + r.total + ' 个对象';
      $('prev').disabled = r.page <= 1;
      $('next').disabled = r.page >= maxPage;
    } catch (e) {
      $('rows').innerHTML = '<tr><td colspan="13">查询失败：' + esc(e.message) + '</td></tr>';
      toast('查询失败：' + e.message, true);
    }
  }

  /* ---------------- 勾选与结构化直发 ---------------- */
  const sleep = ms => new Promise(r => setTimeout(r, ms));

  function syncPickAll() {
    const all = $('pick-all');
    if (!all) return;
    const boxes = [...$('rows').querySelectorAll('input.pick')];
    const n = boxes.filter(b => b.checked).length;
    all.checked = boxes.length > 0 && n === boxes.length;
    all.indeterminate = n > 0 && n < boxes.length;
  }

  function updateSel() {
    const n = state.sel.size;
    $('sel-count').textContent = n ? ('已勾选 ' + n + ' 个对象') : '未勾选对象';
    $('structured-send').disabled = n === 0 || state.sending;
    $('structured-send').textContent = n ? ('发送结构化信息（' + n + '）') : '发送结构化信息';
  }

  async function loadStructured() {
    try {
      const r = await api('/api/outreach/structured/template');
      structuredText = r.content || '';
      $('tpl-text').textContent = structuredText + '\n\n共 ' + (r.chars || structuredText.length) +
        ' 字 · 当前符合条件、可直接发送的对象 ' + (r.sendable_targets == null ? '—' : r.sendable_targets) + ' 个';
      const iv = (r.quota && r.quota.min_interval_sec) || 120;
      const box = $('batch-interval');
      if (box && !box.dataset.touched) box.value = iv;
    } catch (e) {
      $('tpl-text').textContent = '文案读取失败：' + e.message;
    }
  }

  function progShow(title, meta) {
    $('send-progress').hidden = false;
    $('sp-title').textContent = title;
    $('sp-meta').textContent = meta || '';
  }
  function progBar(done, total) {
    $('sp-bar').style.width = (total ? Math.min(100, done / total * 100) : 0).toFixed(1) + '%';
  }
  function progLog(html) {
    const el = $('sp-log');
    el.insertAdjacentHTML('beforeend', html);
    el.scrollTop = el.scrollHeight;
  }

  async function drainBatch(batchId, iv) {
    state.sending = true;
    $('sp-stop').hidden = false;
    $('sp-stop').disabled = false;
    $('sp-resume').hidden = true;
    updateSel();
    let total = 0, settled = 0, okN = 0, failN = 0;
    while (state.sending) {
      let res;
      try {
        res = await post('/api/outreach/structured/send-next', { batch_id: batchId, interval_sec: iv });
      } catch (e) {
        const m = /还需等待 (\d+) 秒/.exec(e.message);
        if (m) {
          const w = Math.min(900, Number(m[1]) + 2);
          progShow('等待条间间隔', w + ' 秒后发下一条');
          await sleep(w * 1000);
          continue;
        }
        progLog('<div class="bad">中止：' + esc(e.message) + '</div>');
        progShow('已中止', e.message);
        break;
      }
      const b = res.batch || {};
      total = b.total || total;
      settled = (b.sent || 0) + (b.failed || 0);
      okN = b.sent || 0; failN = b.failed || 0;
      if (res.code === 'BATCH_DONE') {
        progBar(total, total);
        progShow('这一批跑完了', '共 ' + total + ' 条 · 成功 ' + okN + ' · 失败 ' + failN);
        break;
      }
      if (res.sent) progLog('<div>✓ ' + esc(res.notice || '已发送') + '</div>');
      else progLog('<div class="bad">✗ ' + esc(res.notice || res.code) + '</div>');
      progBar(settled, total);
      progShow('发送中…', settled + ' / ' + total + ' · 成功 ' + okN + ' · 失败 ' + failN);
      if (b.pending === 0) {
        progShow('这一批跑完了', '共 ' + total + ' 条 · 成功 ' + okN + ' · 失败 ' + failN);
        break;
      }
      if (/DAILY_LIMIT|NO_SENDER|AUTO_SEND_DISABLED/.test(res.code || '')) {
        progShow('已停止', res.notice || res.code);
        break;
      }
      if (/BROWSER_DISCONNECTED|LOGIN_REQUIRED|CAPTCHA_OR_SECURITY|ACCESS_RESTRICTED/.test(res.code || '')) {
        progLog('<div class="bad">浏览器/登录状态中断，已停下，避免整批继续失败。' +
          '处理好浏览器（或点发送账号卡里的「拉起浏览器」）后可点下方继续。</div>');
        break;
      }
      // 真发出去了才需要等满条间隔；失败（没发出去）不用干等两分钟
      await sleep((res.sent ? iv : Math.min(10, iv)) * 1000);
    }
    state.sending = false;
    state.batchId = batchId; state.batchIv = iv;
    $('sp-stop').hidden = true;
    const remain = Math.max(0, total - settled);
    if (remain > 0) {
      $('sp-resume').hidden = false;
      $('sp-resume').textContent = '继续发送剩余 ' + remain + ' 条';
      progShow('已暂停', '还剩 ' + remain + ' 条在队列里');
    }
    updateSel();
    await loadStats(); await loadList(); await loadSender(); await loadStructured();
  }

  async function ensureBrowserPanel() {
    progShow('正在拉起专用浏览器…', '没开会自动打开，约 5–15 秒');
    progLog('<div>检查专用浏览器（127.0.0.1:9228）…</div>');
    try {
      const p = await post('/api/outreach/sender/launch', { wait_sec: 40 });
      const b = p.browser || {};
      if (p.ok) {
        progLog('<div>✓ ' + esc(p.notice || ('发送账号 @' + (p.nickname || p.account_id) + ' 已就绪')) +
          (b.launched ? '<span class="tiny">（本次自动启动）</span>' : '') + '</div>');
        return true;
      }
      progShow(p.status === 'login_required' ? '需要在浏览器里登录一次' : '专用浏览器不可用', '');
      progLog('<div class="bad">' + esc(p.detail || p.status) + '</div>');
      toast(p.detail || ('专用浏览器未就绪：' + p.status), true);
      return false;
    } catch (e) {
      // 拉起接口本身出错时仍继续：真正发送时后端还会再兜底拉起一次
      progLog('<div class="bad">浏览器拉起接口失败：' + esc(e.message) + '（继续尝试发送）</div>');
      return true;
    }
  }

  async function runStructured() {
    if (state.sending) return toast('正在发送中，先停止或等这一批跑完。', true);
    const items = [...state.sel.values()].map(x => ({ target_type: x.target_type, entity_id: x.entity_id }));
    if (!items.length) return toast('先勾选对象。', true);
    const iv = Math.max(20, Math.min(1800, Number($('batch-interval').value) || 120));
    const mins = Math.max(1, Math.ceil(items.length * iv / 60));
    if (!confirm('向勾选的 ' + items.length + ' 个对象发送固定结构化文案？\n\n条间隔 ' + iv +
      ' 秒（最长约 ' + mins + ' 分钟）。\n\n系统会自动拉起专用浏览器并发私信；如果浏览器里还没登录小红书，' +
      '会停下来让你登录一次再重试。\n\n' +
      '账号未确认、已停止触达、已经发过消息的对象会自动跳过。')) return;

    $('sp-log').innerHTML = '';
    progBar(0, 1);
    const browserReady = await ensureBrowserPanel();
    if (!browserReady) {
      updateSel();
      return;
    }
    progShow('正在入队…', items.length + ' 个对象');
    let r;
    try {
      r = await post('/api/outreach/structured/enqueue',
        { items, interval_sec: iv, operator: 'operator' });
    } catch (e) {
      progShow('入队失败', '');
      progLog('<div class="bad">入队失败：' + esc(e.message) + '</div>');
      return toast('入队失败：' + e.message, true);
    }
    (r.skipped || []).forEach(s =>
      progLog('<div class="bad">跳过 ' + esc(s.object_name) + '：' + esc(s.reason) + '</div>'));
    if (!r.queued_count) {
      progShow('没有可发送的对象', '跳过 ' + r.skipped_count + ' 个');
      await loadList(); await loadStructured();
      return toast('没有可发送的对象，全部被跳过。', true);
    }
    progLog('<div>入队 <b>' + r.queued_count + '</b> 个，跳过 ' + r.skipped_count + ' 个，间隔 ' + iv + ' 秒。</div>');
    state.sel.clear();
    updateSel();
    await drainBatch(r.batch_id, iv);
  }

  function kv(rows) {
    return '<dl class="kv">' + rows.map(x => '<dt>' + esc(x[0]) + '</dt><dd>' + x[1] + '</dd>').join('') + '</dl>';
  }

  async function openDetail(type, id) {
    const dlg = $('detail');
    $('dlg-title').textContent = '对象详情 · 读取中…';
    $('dlg-body').innerHTML = '<p>正在读取真实记录…</p>';
    if (!dlg.open) dlg.showModal();
    try {
      current = await api('/api/outreach/target/' + encodeURIComponent(type) + '/' + encodeURIComponent(id));
      renderDetail(current);
    } catch (e) {
      $('dlg-body').innerHTML = '<p>读取失败：' + esc(e.message) + '</p>';
    }
  }

  function renderDetail(d) {
    const p = d.pool || {}, t = d.target, el = d.eligibility || { checks: [], gaps: [] };
    $('dlg-title').textContent = (p.object_name || '对象') + ' · 触达详情';
    const categoryLabel = { A_ESTABLISHED: 'A 类 · 已成立企业', B_POTENTIAL_FOUNDER: 'B 类 · 潜在创业者',
      RESEARCHER: '科研人员', DEVELOPER: '开发者', UNCLASSIFIED: '已确认创办企业（不纳入 B 类）' }[p.object_category] || p.object_category;
    const url = safeUrl(t && t.xhs_profile_url);
    const key = { target_type: d.pool.target_type, entity_id: d.pool.entity_id };

    let h = '<div class="hintline">操作人（用于审计记录）：<input type="text" id="operator" value="operator" style="width:180px;display:inline-block;margin-left:8px;padding:5px 9px"></div>';

    /* 1. 基本信息 + 准入检查 */
    h += '<h3>对象信息与准入条件</h3><div class="grid2"><div class="card">' + kv([
      ['对象名称', esc(p.object_name)], ['对象类型', esc(categoryLabel)],
      ['AI 主赛道', esc(p.primary_sector || '未归类')],
      ['核实状态', badge(p.verification || '未核实', p.verification === 'VERIFIED' ? 'ok' : 'warn')],
      ['档案状态', esc(p.source_status || '—')],
      ['发现来源', esc((p.evidence_count || 0) + ' 条来源笔记 · ' + (p.target_type === 'company' ? '企业主表' : '人物主表'))],
      ['首次发现', esc(now(p.first_discovered_at))],
      ['关联企业或人物', esc(p.related_name || '—')],
      ['已登记', t ? badge('已进入触达流程', 'ok') : badge('未进入流程', 'muted')],
      ['触达状态', badge(t ? t.outreach_status : '未触达', statusKind(t && t.outreach_status))],
      ['跟进状态', badge(t ? t.followup_status : '未触达', statusKind(t && t.followup_status))],
      ['触达负责人', esc((t && t.owner) || '未指派')]
    ]) + '</div><div class="card"><b style="font-size:13px">' +
      (el.eligible ? badge('满足全部准入条件', 'ok') : badge('尚有 ' + el.gaps.length + ' 项缺口', 'warn')) +
      ' · 消息模板 ' + esc(el.template_type === 'A_INVEST' ? 'A 类投资交流' : 'B 类创业意愿询问') +
      '</b><div class="checks" style="margin-top:12px">' + el.checks.map(x =>
        '<div class="check ' + (x.ok ? 'ok' : 'no') + '"><i>' + (x.ok ? '✓' : '!') + '</i><div>' +
        esc(x.label) + '<small>' + esc(x.detail) + '</small></div></div>').join('') +
      '</div><div class="tiny" style="margin-top:10px">缺口未补齐时，消息可以生成并查看，但<strong>不能通过审核</strong>；这是刻意设置的闸门，不自动放宽。</div></div></div>';

    /* 2. 证据 */
    h += '<h3>原始证据（来源笔记与原文摘录）</h3>';
    if (!(d.evidence || []).length) h += '<p class="tiny">该对象暂无可定位的证据记录，账号匹配与消息生成需要补充依据。</p>';
    else h += d.evidence.map(x => {
      const u = safeUrl(x.original_url);
      return '<div class="evidence"><b>' + esc(x.note_title || x.note_id || '来源笔记') + '</b> ' +
        (x.verification_status ? badge(x.verification_status, statusKind(x.verification_status)) : '') +
        '<div>' + esc(cut(x.quote, 260) || '（无摘录）') + '</div>' +
        (u ? '<a href="' + esc(u) + '" target="_blank" rel="noopener noreferrer">查看原始笔记</a>' : '') +
        '<div class="tiny">' + esc(now(x.collected_at)) + '</div></div>';
    }).join('');

    /* 3. 来源账号（自动定位） */
    const srcNotes = p.source_account_notes, srcCount = p.source_account_count;
    const conf = t && t.account_match_confidence != null ? Number(t.account_match_confidence) : null;
    h += '<h3>来源账号（自动定位）</h3><div class="card">' +
      '<div style="margin-bottom:10px">' + badge(t ? t.account_match_status : '未匹配',
        statusKind(t && t.account_match_status)) +
      ' · 账号 <b>' + esc((t && t.xhs_account_name) || p.source_account_name || '未定位') + '</b>' +
      (conf != null ? ' · 置信度 ' + esc(conf) : '') +
      (t && t.account_match_source === 'MANUAL' ? ' · ' + badge('人工指定', 'ok')
        : (t && t.account_match_source ? ' · ' + badge('来源笔记 author_id', 'ok') : '')) +
      (url ? ' · <a href="' + esc(url) + '" target="_blank" rel="noopener noreferrer">打开主页</a>' : '') + '</div>' +
      kv([
        ['账号 id', esc((t && t.xhs_account_id) || p.source_account_id || '—')],
        ['该账号发帖数', esc(srcNotes != null ? srcNotes + ' / ' + (p.evidence_count || 0) + ' 条来源笔记' : '—')],
        ['涉及作者账号数', esc(srcCount != null ? srcCount : '—')],
        ['判定说明', esc((t && t.account_match_reason) || '—')],
        ['定位来源', esc(t && t.account_match_source === 'MANUAL' ? '人工指定'
          : (t && t.account_match_source ? '来源笔记自带的 author_id（确定性出处）' : '尚未定位'))]
      ]) +
      '<div class="btn-row"><button class="btn primary" data-act="resolve-one">重新自动定位</button>' +
      (url ? '<a class="btn" href="' + esc(url) + '" target="_blank" rel="noopener noreferrer">打开该账号主页</a>' : '') +
      '</div>' +
      '<div class="hintline">个人库条目：全部来源笔记只出自一个账号时，该账号即本人，自动确认。企业库条目：只有「账号昵称就是企业名」的官方号才自动确认；来源是资讯/搬运号的会标成「来源为媒体号」，不进入发送队列。</div></div>';

    /* 3b. 人工指定（覆盖自动定位） */
    h += '<h3>人工指定账号（可选，覆盖自动定位）</h3><div class="card">' +
      '<div class="grid3">' +
      '<div><label>小红书账号名称</label><input type="text" id="m-name" value="' + esc((t && t.xhs_account_name) || '') + '" placeholder="主页显示的昵称"></div>' +
      '<div><label>账号 ID</label><input type="text" id="m-id" value="' + esc((t && t.xhs_account_id) || '') + '" placeholder="可留空"></div>' +
      '<div><label>主页链接（https 小红书官方域名）</label><input type="text" id="m-url" value="' + esc((t && t.xhs_profile_url) || '') + '" placeholder="https://www.xiaohongshu.com/user/profile/..."></div>' +
      '</div><label>匹配置信度（0–1）</label><input type="number" id="m-conf" min="0" max="1" step="0.05" value="' + esc(conf || 0.8) + '" style="width:140px">' +
      '<label>指定依据（每行一条；需结合企业名称/公开身份/主页简介/公开笔记/产品信息）</label>' +
      '<textarea id="m-evidence" style="min-height:90px" placeholder="例：主页简介写明「XX 科技创始人」&#10;例：账号昵称与企业名完全一致">' +
      esc(((t && Array.isArray(t.account_match_evidence) ? t.account_match_evidence : []) || []).join('\n')) + '</textarea>' +
      '<label>关联来源笔记 ID（逗号分隔，可留空；用于把证据挂到原始笔记）</label>' +
      '<input type="text" id="m-notes" value="' + esc((p.note_ids || []).slice(0, 3).join(',')) + '">' +
      '<div class="btn-row"><button class="btn primary" data-act="match-submit">提交指定</button>' +
      '<button class="btn" data-act="match-confirm">确认归属</button>' +
      '<button class="btn danger" data-act="match-reject">判定匹配失败</button></div>' +
      '<div class="tiny">自动定位失败或来源是媒体号时，在这里填官方账号。提交后进入「待人工核实」，再由「确认归属」放行；确认需至少 1 条依据且置信度 ≥ 0.5。</div></div>';

    /* 4. 消息 */
    h += '<h3>消息生成、编辑与审核</h3><div class="card">' +
      '<div class="btn-row" style="align-items:center"><select id="gen-mode" style="width:210px">' +
      '<option value="TEMPLATE">按默认模板生成（不调用模型）</option>' +
      '<option value="LLM">AI 个性化生成（需已配置 Key）</option></select>' +
      '<label style="display:flex;align-items:center;gap:6px;margin:0;font-size:12.5px">' +
      '<input type="checkbox" id="ack-gaps" style="width:auto"> 已知准入缺口并承诺人工核实，仍允许生成草稿</label>' +
      '<button class="btn primary" data-act="generate">生成待审核消息</button></div>' +
      '<label>再次联系的新沟通依据（仅当该对象已有消息时填写；留空则拒绝重复生成）</label>' +
      '<input type="text" id="resend-basis" placeholder="例：对方 2026-xx-xx 回复明确同意继续沟通">' +
      '<div class="tiny">模板原文为需求给定的 A/B 两类默认消息；AI 个性化只使用本页列出的公开证据，' +
      '禁止虚构投资经历、合作经历、已发生的沟通或推断对方创业意愿。生成后一律进入「待审核」。' +
      '已有在途或已发送消息的对象，必须填写新的沟通依据才能生成下一条，依据会写入时间线。</div></div>';
    const msgs = d.messages || [];
    if (!msgs.length) h += '<p class="tiny">尚无消息记录。</p>';
    for (const m of msgs.slice(0, 5)) {
      const murl = safeUrl(m.xhs_profile_url);
      const editable = !['已发送', '已关闭', '已回复'].includes(m.message_status);
      h += '<div class="msgbox"><div class="msg-meta"><span>' + badge(m.message_status, statusKind(m.message_status)) +
        '</span><span>模板 ' + esc(m.message_template_type) + '</span><span>生成方式 ' + esc(m.generation_mode) +
        (m.model_name ? ' · ' + esc(m.model_name) : '') + '</span><span>创建 ' + esc(now(m.created_at)) +
        '</span><span>审核 ' + esc(now(m.reviewed_at)) + '</span><span>发送 ' + esc(now(m.sent_at)) + '</span></div>' +
        '<textarea id="msg-' + esc(m.message_id) + '" ' + (editable ? '' : 'readonly') + '>' + esc(m.message_content) + '</textarea>' +
        (m.eligibility_gaps && m.eligibility_gaps.length ? '<div class="tiny">准入缺口：' + esc(m.eligibility_gaps.join('；')) + '</div>' : '') +
        (m.send_result ? '<div class="tiny">发送结果：' + esc(m.send_result) + '</div>' : '') +
        '<div class="btn-row">' +
        (editable ? '<button class="btn" data-act="save-msg" data-id="' + esc(m.message_id) + '">保存编辑（回到待审核）</button>' : '') +
        '<button class="btn" data-act="copy" data-id="' + esc(m.message_id) + '">复制消息</button>' +
        (murl ? '<a class="btn" href="' + esc(murl) + '" target="_blank" rel="noopener noreferrer">打开小红书主页</a>' : '<span class="badge muted">主页未确认，无法打开</span>') +
        (['待审核', '已生成'].includes(m.message_status) ?
          '<button class="btn primary" data-act="review-approve" data-id="' + esc(m.message_id) + '">审核通过</button>' +
          '<button class="btn danger" data-act="review-reject" data-id="' + esc(m.message_id) + '">拒绝并关闭</button>' : '') +
        (m.message_status === '已通过审核' ?
          '<button class="btn primary" data-act="send-auto" data-id="' + esc(m.message_id) + '">全自动发送</button>' +
          '<button class="btn" data-act="send-confirm" data-id="' + esc(m.message_id) + '">我已在手机端发过 · 手动确认</button>' +
          '<button class="btn" data-act="send-fail" data-id="' + esc(m.message_id) + '">标记发送失败</button>' : '') +
        '</div><div class="tiny">「全自动发送」会用已接入的发送账号在专用浏览器里打开对方私信、填入文案并点发送，' +
        '会话内看到这条消息才算成功；受日上限与最小间隔限制。</div></div>';
    }

    /* 5. 回复与跟进 */
    h += '<h3>回复、跟进与关系状态</h3><div class="grid2"><div class="card"><label>对方回复内容（人工录入或合规渠道获取）</label>' +
      '<textarea id="reply-content" style="min-height:90px" placeholder="粘贴或摘录对方回复；系统不读取小红书私信"></textarea>' +
      '<div class="btn-row"><button class="btn primary" data-act="add-reply">记录回复</button></div>' +
      '<div class="tiny">已记录回复 ' + (d.replies || []).length + ' 条。</div>' +
      ((d.replies || []).slice(0, 3).map(x => '<div class="evidence">' + esc(cut(x.reply_content, 200)) +
        '<div class="tiny">' + esc(now(x.created_at)) + ' · ' + esc(x.reply_source) + '</div></div>').join('') || '') +
      '</div><div class="card"><label>跟进状态</label><select id="fu-status">' +
      ['未触达', '待审核', '已发送', '已回复', '待跟进', '已交换联系方式', '已安排交流', '已进入投资跟进', '暂无兴趣', '不再联系']
        .map(x => '<option value="' + esc(x) + '"' + (t && t.followup_status === x ? ' selected' : '') + '>' + esc(x) + '</option>').join('') +
      '</select><label>跟进备注</label><input type="text" id="fu-note" placeholder="本次沟通要点 / 下一步">' +
      '<label>联系方式（如已获取）</label><input type="text" id="fu-contact" value="' + esc((t && t.contact_info) || '') + '">' +
      '<label>联系方式来源</label><input type="text" id="fu-source" value="' + esc((t && t.contact_source) || '') + '" placeholder="对方回复中提供 / 公开主页简介">' +
      '<div class="btn-row"><button class="btn primary" data-act="add-followup">添加跟进</button></div>' +
      '<label>停止触达原因</label><input type="text" id="stop-reason" placeholder="对方明确拒绝 / 要求不再联系">' +
      '<div class="btn-row"><button class="btn danger" data-act="stop">永久标记停止触达</button></div>' +
      (t && t.stop_contact ? '<div class="tiny" style="color:#9a4236">已停止触达：' + esc(t.stop_reason) + '</div>' : '') +
      '<div class="tiny">选择「不再联系」或点击停止触达后，后续消息生成与发送均会被后端拦截。</div></div></div>';

    /* 6. 时间线 */
    h += '<h3>触达历史时间线</h3>';
    const hist = d.history || [];
    if (!hist.length) h += '<p class="tiny">暂无流程记录。首次发现信息见上方「对象信息」。</p>';
    else h += '<ul class="timeline">' + hist.map(x => '<li><time>' + esc(now(x.created_at)) + ' · ' + esc(x.actor) +
      '</time><b>' + esc(x.event_type) + '</b> ' +
      (x.from_status ? esc(x.from_status) + ' → ' : '') + esc(x.to_status || '') +
      (x.detail && Object.keys(x.detail).length ? '<div class="tiny">' + esc(cut(JSON.stringify(x.detail), 240)) + '</div>' : '') +
      '</li>').join('') + '</ul>';

    h += '<div class="tiny" style="margin-top:22px;border-top:1px solid var(--line);padding-top:14px">对象主键 ' +
      esc(p.entity_id) + ' · 类型 ' + esc(p.target_type) + ' · 所有状态变更写入 outreach_history，可追溯。</div>';
    $('dlg-body').innerHTML = h;
  }

  const operator = () => ($('operator') ? $('operator').value.trim() || 'operator' : 'operator');
  const keyBody = () => ({ target_type: current.pool.target_type, entity_id: current.pool.entity_id });
  const refresh = async () => { await openDetail(current.pool.target_type, current.pool.entity_id); await loadStats(); await loadList(); };
  const toast = (msg, bad) => {
    const n = $('notice');
    n.textContent = msg;
    n.style.color = bad ? '#9a4236' : '#5f7060';
  };

  async function act(action, el) {
    const id = el.getAttribute('data-id');
    try {
      switch (action) {
        case 'match-submit': {
          const ev = $('m-evidence').value.split('\n').map(x => x.trim()).filter(Boolean);
          const notes = $('m-notes').value.split(/[,，\s]+/).map(x => x.trim()).filter(Boolean);
          const r = await post('/api/outreach/target/' + encodeURIComponent(current.pool.target_type) + '/' +
            encodeURIComponent(current.pool.entity_id) + '/account-match', Object.assign(keyBody(), {
            xhs_account_id: $('m-id').value.trim(), xhs_account_name: $('m-name').value.trim(),
            xhs_profile_url: $('m-url').value.trim(), confidence: Number($('m-conf').value) || 0,
            evidence: ev, note_ids: notes, submitted_by: operator()
          }));
          toast('已提交：' + r.notice); break;
        }
        case 'match-confirm': case 'match-reject': {
          await post('/api/outreach/target/' + encodeURIComponent(current.pool.target_type) + '/' +
            encodeURIComponent(current.pool.entity_id) + '/account-review', Object.assign(keyBody(), {
            decision: action === 'match-confirm' ? 'confirm' : 'reject',
            reviewer: operator(), note: '人工核实'
          }));
          toast(action === 'match-confirm' ? '账号归属已人工确认。' : '已判定匹配失败。'); break;
        }
        case 'generate': {
          const r = await post('/api/outreach/target/' + encodeURIComponent(current.pool.target_type) + '/' +
            encodeURIComponent(current.pool.entity_id) + '/message', Object.assign(keyBody(), {
            mode: $('gen-mode').value, operator: operator(), acknowledge_gaps: $('ack-gaps').checked,
            resend_basis: $('resend-basis').value.trim()
          }));
          toast('已生成：' + r.notice); break;
        }
        case 'save-msg': {
          await post('/api/outreach/message/' + encodeURIComponent(id) + '/edit',
            { operator: operator(), content: $('msg-' + id).value });
          toast('已保存编辑，消息重新回到待审核。'); break;
        }
        case 'copy': {
          const text = $('msg-' + id).value;
          try { await navigator.clipboard.writeText(text); }
          catch (e) {
            const ta = document.createElement('textarea'); ta.value = text; document.body.append(ta);
            ta.select(); document.execCommand('copy'); ta.remove();
          }
          toast('消息已复制到剪贴板。请本人在小红书界面核对账号后自行发送。'); break;
        }
        case 'review-approve': case 'review-reject': {
          const r = await post('/api/outreach/message/' + encodeURIComponent(id) + '/review', {
            operator: operator(), decision: action === 'review-approve' ? 'approve' : 'reject',
            note: action === 'review-approve' ? '人工审核通过' : '人工审核拒绝'
          });
          toast('审核结果：' + r.notice); break;
        }
        case 'send-confirm': {
          if (!confirm('请确认：你已在小红书允许的界面中核对该账号，并由本人自行发送了这条已审核消息。\n\n系统不会自动发送，也不会替你验证是否真的发出。确认后才会记录为「已发送」。')) return;
          const r = await post('/api/outreach/message/' + encodeURIComponent(id) + '/send-confirm',
            { operator: operator() });
          toast('已记录：' + r.notice); break;
        }
        case 'send-fail': {
          const reason = prompt('请说明发送失败原因（由本人如实填写）：', '对方账号无法接收 / 未发送成功');
          if (reason === null) return;
          await post('/api/outreach/message/' + encodeURIComponent(id) + '/send-fail',
            { operator: operator(), note: reason });
          toast('已标记发送失败。'); break;
        }
        case 'add-reply': {
          const content = $('reply-content').value.trim();
          if (!content) { toast('请填写回复内容。', true); return; }
          await post('/api/outreach/target/' + encodeURIComponent(current.pool.target_type) + '/' +
            encodeURIComponent(current.pool.entity_id) + '/reply', Object.assign(keyBody(), {
            content: content, source: 'manual', operator: operator()
          }));
          toast('回复已记录（人工录入）。'); break;
        }
        case 'add-followup': {
          await post('/api/outreach/target/' + encodeURIComponent(current.pool.target_type) + '/' +
            encodeURIComponent(current.pool.entity_id) + '/followup', Object.assign(keyBody(), {
            status: $('fu-status').value, note: $('fu-note').value.trim(),
            contact_info: $('fu-contact').value.trim(), contact_source: $('fu-source').value.trim(),
            operator: operator()
          }));
          toast('跟进已记录。'); break;
        }
        case 'stop': {
          const reason = $('stop-reason').value.trim();
          if (!reason) { toast('请填写停止触达原因。', true); return; }
          if (!confirm('确认永久标记停止触达？后续生成与发送都将被拦截。')) return;
          await post('/api/outreach/target/' + encodeURIComponent(current.pool.target_type) + '/' +
            encodeURIComponent(current.pool.entity_id) + '/stop', Object.assign(keyBody(), {
            reason: reason, operator: operator()
          }));
          toast('已永久标记停止触达。'); break;
        }
        case 'resolve-one': {
          const r = await post('/api/outreach/target/' + encodeURIComponent(current.pool.target_type) + '/' +
            encodeURIComponent(current.pool.entity_id) + '/resolve-account', {});
          toast('定位结果：' + r.status + (r.account_name ? ' · @' + r.account_name : '') +
            (r.reason ? ' · ' + r.reason : '') + (r.skipped ? '（' + r.skipped + '）' : ''));
          break;
        }
        case 'send-auto': {
          if (!confirm('全自动发送：用已接入的账号在专用浏览器里打开对方私信、填入文案并点发送。\n\n' +
            '这属于浏览器自动化，平台可能限流或封号。确认继续？')) return;
          toast('正在发送，请勿关闭专用浏览器（约 20–60 秒）…');
          const r = await post('/api/outreach/message/' + encodeURIComponent(id) + '/send-auto',
            { operator: operator() });
          toast(r.notice + (r.target_nickname ? ' 对方：@' + r.target_nickname : ''));
          break;
        }
        default: return;
      }
      await refresh();
    } catch (e) { toast('操作失败：' + e.message, true); }
  }

  /* 事件绑定 */
  $('rows').addEventListener('click', e => {
    const b = e.target.closest('button[data-act="detail"]');
    if (!b) return;
    openDetail(b.getAttribute('data-type'), b.getAttribute('data-id'));
  });
  $('rows').addEventListener('change', e => {
    const box = e.target.closest('input.pick');
    if (!box) return;
    const type = box.getAttribute('data-type'), id = box.getAttribute('data-id');
    const key = type + '|' + id;
    if (box.checked) {
      state.sel.set(key, { target_type: type, entity_id: id,
        name: box.getAttribute('data-name'), account: box.getAttribute('data-account') });
    } else {
      state.sel.delete(key);
    }
    const tr = box.closest('tr');
    if (tr) tr.classList.toggle('picked', box.checked);
    syncPickAll(); updateSel();
  });
  $('head').addEventListener('change', e => {
    const all = e.target.closest('#pick-all');
    if (!all) return;
    const boxes = [...$('rows').querySelectorAll('input.pick')];
    boxes.forEach(b => {
      b.checked = all.checked;
      const key = b.getAttribute('data-type') + '|' + b.getAttribute('data-id');
      if (all.checked) {
        state.sel.set(key, { target_type: b.getAttribute('data-type'), entity_id: b.getAttribute('data-id'),
          name: b.getAttribute('data-name'), account: b.getAttribute('data-account') });
      } else state.sel.delete(key);
      const tr = b.closest('tr'); if (tr) tr.classList.toggle('picked', all.checked);
    });
    updateSel();
  });
  $('structured-send').onclick = runStructured;
  $('sp-stop').onclick = () => { state.sending = false; toast('正在停止，当前这一条发完就停。'); };
  $('sp-resume').onclick = () => {
    if (!state.batchId) return toast('没有可续发的批次。', true);
    drainBatch(state.batchId, state.batchIv || 120);
  };
  $('batch-interval').addEventListener('input', e => { e.target.dataset.touched = '1'; });
  $('dlg-body').addEventListener('click', e => {
    const b = e.target.closest('[data-act]');
    if (b && !b.disabled) act(b.getAttribute('data-act'), b);
  });
  $('dlg-close').onclick = () => $('detail').close();
  $('search').onsubmit = e => {
    e.preventDefault();
    state.page = 1; state.category = $('category').value; state.status = $('status').value;
    state.account_class = $('account-class').value;
    state.q = $('query').value.trim(); state.sort = $('sort').value;
    state.pagesize = Number($('pagesize').value) || 30;
    loadList();
  };
  $('reset').onclick = () => {
    $('category').value = ''; $('status').value = ''; $('account-class').value = ''; $('query').value = '';
    $('sort').value = 'evidence'; $('pagesize').value = '30';
    $('search').dispatchEvent(new Event('submit', { cancelable: true }));
  };
  $('account-class').onchange = () => $('search').dispatchEvent(new Event('submit', { cancelable: true }));
  $('prev').onclick = () => { if (state.page > 1) { state.page--; loadList(); } };
  $('next').onclick = () => { if (state.page * state.pagesize < state.total) { state.page++; loadList(); } };

  $('sender-card').addEventListener('click', e => {
    const b = e.target.closest('[data-sact]');
    if (b && !b.disabled) senderAct(b.getAttribute('data-sact'));
  });

  $('resolve-all').onclick = async () => {
    const tt = state.category === 'A_ESTABLISHED' ? 'company' : (state.category ? 'person' : '');
    if (!confirm('对' + (tt === 'company' ? '企业库' : tt === 'person' ? '个人库' : '企业库与个人库') +
      '里尚未定位来源账号的条目批量跑一次自动定位？')) return;
    toast('正在定位来源账号…');
    try {
      const r = await post('/api/outreach/resolve-accounts',
        { target_type: tt, category: state.category, limit: 800 });
      const t = r.tally;
      toast('定位完成：处理 ' + t.processed + ' 个 · 已确认 ' + t['已确认'] + ' · 候选 ' +
        t['候选账号'] + ' · 媒体号 ' + t['来源为媒体号'] + ' · 失败 ' + t['匹配失败']);
      await loadStats(); await loadList();
    } catch (e) { toast('定位失败：' + e.message, true); }
  };

  $('send-queue').onclick = async () => {
    if (!confirm('跑自动发送队列：逐条发送「已通过审核 + 来源账号已确认」的消息，' +
      '受日上限与最小间隔限制。\n\n浏览器没开会自动拉起。这属于浏览器自动化，平台可能限流或封号。继续？')) return;
    $('sp-log').innerHTML = '';
    progBar(0, 1);
    if (!(await ensureBrowserPanel())) return;
    let n = 0;
    for (;;) {
      let r;
      try { r = await post('/api/outreach/send-next', {}); }
      catch (e) { toast('队列中止：' + e.message, true); break; }
      if (!r.sent) { toast(n ? ('已发送 ' + n + ' 条。' + r.notice) : ('未发送：' + r.notice)); break; }
      n++;
      toast('已发送 ' + n + ' 条，继续…');
      await loadStats(); await loadList();
      if (n >= 30) { toast('本次已发送 ' + n + ' 条，停止。'); break; }
      await new Promise(s => setTimeout(s, 1500));
    }
    await loadStats(); await loadList();
  };

  loadStats(); loadSender(); loadList(); loadStructured();
})();
