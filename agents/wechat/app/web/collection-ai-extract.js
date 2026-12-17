/* AI 结构化提取 · 内嵌在白名单采集页。采集提交后自动用已配置的 API Key 跑一轮提取。 */
(() => {
'use strict';
const $ = s => document.querySelector(s);
const esc = s => String(s ?? '').replace(/[&<>"']/g, c => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
const notice = $('#ai-notice'), statsBox = $('#ai-stats'), recentBox = $('#ai-recent'),
      badge = $('#ai-model-badge'), limitInput = $('#ai-limit'),
      previewBtn = $('#ai-preview'), runBtn = $('#ai-run'), refreshBtn = $('#ai-refresh');
let polling = null, lastRunning = false;

async function jsonRequest(url, options) {
  const config = Object.assign({}, options);
  config.headers = Object.assign({'X-Local-Request': '1'}, (options && options.headers) || {});
  const response = await fetch(url, config);
  let payload = null;
  try { payload = await response.json(); } catch (e) { payload = null; }
  if (!response.ok) {
    const detail = payload && typeof payload.detail === 'string' ? payload.detail : `请求失败（${response.status}）`;
    throw new Error(detail);
  }
  return payload;
}

function say(text, kind) {
  notice.textContent = text || '';
  notice.style.color = kind === 'bad' ? '#b23b2e' : kind === 'ok' ? '#1d7a4f' : '#637084';
}

function stat(label, value, suffix) {
  return `<div class="stat"><span>${label}</span><strong>${value}${suffix ? `<small>${esc(suffix)}</small>` : ''}</strong></div>`;
}

function renderStatus(status) {
  const today = status.today || {}, job = status.job || {};
  badge.textContent = status.ready ? `可用 · ${status.model || ''}` : '未就绪';
  statsBox.innerHTML = [
    stat('模型状态', status.ready ? '可用' : '未就绪'),
    stat('今日已调用', today.calls || 0, `/ ${status.daily_call_limit || 0} 次`),
    stat('待提取文章', status.pending_articles || 0, '篇'),
    stat('AI 覆盖企业', status.ai_covered_companies || 0, '家'),
  ].join('');
  if (!status.ready) {
    say('还没有可用的模型 API Key。先到「模型设置」填写并保存，采集后会自动跳过提取。', 'bad');
    runBtn.disabled = true; previewBtn.disabled = true;
  } else {
    runBtn.disabled = Boolean(job.running);
    previewBtn.disabled = Boolean(job.running);
  }
  renderRecent(status.recent || []);
  if (job.running) {
    if (!lastRunning) say('提取任务运行中，完成后这里会显示结果…');
    lastRunning = true;
    if (!polling) polling = setInterval(refresh, 4000);
  } else {
    lastRunning = false;
    if (polling) { clearInterval(polling); polling = null; }
    if (job.last && job.last.finished_recently) renderReport(job.last);
    else if (job.error) say('任务失败：' + job.error, 'bad');
  }
}

function renderRecent(rows) {
  if (!rows.length) {
    recentBox.innerHTML = '<p class="caption empty">还没有提取记录。可先「预览」看效果，或点「开始提取」。</p>';
    return;
  }
  const body = rows.map(row => {
    const kind = row.status === 'OK' ? 'good' : row.status === 'REJECTED' ? '' : 'error';
    return `<tr>
      <td class="mono">${esc((row.article_id || '').slice(0, 10))}</td>
      <td><span class="badge ${kind}">${esc(row.status)}</span></td>
      <td class="num">${row.companies_written || 0}</td>
      <td>${esc(row.model_name || '')}</td>
      <td class="mono">${esc(row.error_code || '')}</td>
      <td class="mono">${esc((row.created_at || '').replace('T', ' ').slice(0, 19))}</td>
    </tr>`;
  }).join('');
  recentBox.innerHTML = `<div class="table-scroll"><table><thead><tr><th>文章</th><th>状态</th><th class="num">写入企业</th><th>模型</th><th>错误</th><th>时间</th></tr></thead><tbody>${body}</tbody></table></div>`;
}

function renderReport(report) {
  const items = report.processed || [];
  if (!items.length) {
    say('本次没有可处理的文章：可能都已提取过，或今日额度已用完。' + (report.remaining_today !== undefined ? `今日剩余 ${report.remaining_today} 次。` : ''), 'bad');
    return;
  }
  const ok = items.filter(i => i.status === 'OK').length;
  const names = items.flatMap(i => i.names || []);
  say(`完成：${items.length} 篇，其中 ${ok} 篇抽出企业，共 ${names.length} 家${names.length ? '（' + esc(names.slice(0, 8).join('、')) + '）' : ''}。今日剩余额度 ${report.remaining_today ?? '—'} 次。`, ok ? 'ok' : 'bad');
  const rows = items.map(item => {
    const kind = item.status === 'OK' ? 'good' : item.status === 'PREVIEW' ? '' : 'error';
    const chips = (item.names || []).map(n => `<span class="badge good">${esc(n)}</span>`).join(' ');
    const rejected = (item.rejected || []).map(r => `<span class="badge error">${esc(r.name)} · ${esc(r.reason)}</span>`).join(' ');
    return `<tr>
      <td>${esc(item.title || item.article_id)}</td>
      <td><span class="badge ${kind}">${esc(item.status)}</span></td>
      <td>${chips || '—'}${rejected}</td>
      <td class="mono">${esc(item.seconds ? item.seconds + 's' : '')}${esc(item.error ? ' ' + item.error : '')}</td>
    </tr>`;
  }).join('');
  const preview = items.filter(i => i.status === 'PREVIEW' && (i.companies || []).length).slice(0, 1);
  const detail = preview.length ? `<details><summary>预览样例（第一条识别结果）</summary><pre>${esc(JSON.stringify(preview[0].companies[0], null, 2)).slice(0, 3000)}</pre></details>` : '';
  recentBox.innerHTML = `<div class="table-scroll"><table><thead><tr><th>文章</th><th>状态</th><th>识别结果</th><th>耗时 / 错误</th></tr></thead><tbody>${rows}</tbody></table></div>${detail}`;
}

async function refresh() {
  try { renderStatus(await jsonRequest('/api/investment/ai-extract/status')); }
  catch (error) { say('AI 状态读取失败：' + error.message, 'bad'); }
}

async function startRun(limit, quiet) {
  runBtn.disabled = true;
  say(`已开始处理 ${limit} 篇提取，任务在服务端继续，可关掉页面。`, 'ok');
  try {
    await jsonRequest('/api/investment/ai-extract/run', {
      method: 'POST',
      headers: {'Content-Type': 'application/json'},
      body: JSON.stringify({limit})
    });
    await refresh();
  } catch (error) {
    if (!quiet) say('启动提取失败：' + error.message, 'bad');
    runBtn.disabled = false;
  }
}

previewBtn.addEventListener('click', async () => {
  const limit = Math.min(Math.max(Number(limitInput.value) || 3, 1), 5);
  previewBtn.disabled = true;
  previewBtn.textContent = '调用中…';
  say(`正在用模型试跑 ${limit} 篇（真实调用，不写库），可能需要 30—90 秒…`);
  try { renderReport(await jsonRequest(`/api/investment/ai-extract/preview?limit=${limit}`)); }
  catch (error) { say(error.message, 'bad'); }
  finally { previewBtn.disabled = false; previewBtn.textContent = '预览（不写库）'; refresh(); }
});

runBtn.addEventListener('click', () => startRun(Math.min(Math.max(Number(limitInput.value) || 10, 1), 50)));
refreshBtn.addEventListener('click', refresh);

/* 采集提交后与采集完成后都触发一次：提交时先吃掉积压，完成时提取本轮新入库文章 */
window.addEventListener('yanxu-collect-submitted', triggerAfterCollect);
window.addEventListener('yanxu-collect-completed', triggerAfterCollect);

let lastTrigger = 0;
async function triggerAfterCollect() {
  if (Date.now() - lastTrigger < 30000) return;
  lastTrigger = Date.now();
  try {
    const status = await jsonRequest('/api/investment/ai-extract/status');
    if (!status.ready) { say('本轮采集已提交；模型 API Key 未配置，跳过自动提取。', 'bad'); return; }
    if (status.job && status.job.running) { say('上一轮提取仍在运行，结束后再继续。', 'ok'); return; }
    say('采集入库，自动开始 AI 提取…', 'ok');
    await startRun(10, true);
  } catch (error) {
    say('自动提取未启动：' + error.message, 'bad');
  }
}

refresh();
setInterval(() => { if (!document.hidden) refresh(); }, 15000);
})();
