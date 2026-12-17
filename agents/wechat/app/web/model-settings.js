'use strict';

const form = document.querySelector('#model-settings');
const message = document.querySelector('#message');
const readyBadge = document.querySelector('#ready');
const endpoint = '/api/investment/model-settings';

const PRESETS = [
  {id: 'deepseek', label: 'DeepSeek', provider: 'deepseek', base_url: 'https://api.deepseek.com/v1', model: 'deepseek-chat'},
  {id: 'qwen', label: '通义千问 DashScope', provider: 'qwen', base_url: 'https://dashscope.aliyuncs.com/compatible-mode/v1', model: 'qwen-plus'},
  {id: 'moonshot', label: '月之暗面 Kimi', provider: 'moonshot', base_url: 'https://api.moonshot.cn/v1', model: 'moonshot-v1-32k'},
  {id: 'zhipu', label: '智谱 GLM', provider: 'zhipu', base_url: 'https://open.bigmodel.cn/api/paas/v4', model: 'glm-4-plus'},
  {id: 'openai', label: 'OpenAI', provider: 'openai', base_url: 'https://api.openai.com/v1', model: 'gpt-4o-mini'},
  {id: 'siliconflow', label: '硅基流动', provider: 'siliconflow', base_url: 'https://api.siliconflow.cn/v1', model: 'Qwen/Qwen2.5-72B-Instruct'},
  {id: 'custom', label: '自定义 / 其他兼容服务', provider: '', base_url: '', model: ''}
];

function say(text, kind) {
  message.textContent = text;
  message.className = 'status show' + (kind ? ' ' + kind : '');
}

function clearSay() {
  message.textContent = '';
  message.className = 'status';
}

function renderPresets() {
  const box = document.querySelector('#presets');
  box.innerHTML = '';
  for (const preset of PRESETS) {
    const button = document.createElement('button');
    button.type = 'button';
    button.className = 'preset';
    button.setAttribute('aria-pressed', 'false');
    button.dataset.preset = preset.id;
    button.innerHTML = `<b>${preset.label}</b><span>${preset.model || '手动填写地址与模型'}</span>`;
    button.addEventListener('click', () => applyPreset(preset));
    box.append(button);
  }
}

function applyPreset(preset) {
  for (const button of document.querySelectorAll('.preset')) {
    button.setAttribute('aria-pressed', String(button.dataset.preset === preset.id));
  }
  if (preset.id === 'custom') {
    form.elements.provider.focus();
    return;
  }
  form.elements.provider.value = preset.provider;
  form.elements.base_url.value = preset.base_url;
  form.elements.model.value = preset.model;
  form.elements.protocol.value = 'openai-chat-json';
  form.elements.api_key.focus();
  clearSay();
}

function displayConfiguration(config) {
  for (const name of ['provider', 'base_url', 'model', 'protocol', 'timeout', 'max_retries', 'max_output_tokens']) {
    if (config[name] !== undefined && config[name] !== null) form.elements[name].value = config[name];
  }
  form.elements.api_key.value = '';
  const codex = config.protocol === 'codex-exec';
  document.querySelector('#key-status').textContent = codex
    ? '当前使用本机 Codex 的 ChatGPT 登录，无需 API Key；对外分发请改为 API Key 模式'
    : config.api_key_configured
      ? '已配置密钥，留空将保留现有值'
      : '请填写 API Key，密钥将加密保存';
  const matched = PRESETS.find(p => p.base_url && p.base_url === config.base_url);
  for (const button of document.querySelectorAll('.preset')) {
    button.setAttribute('aria-pressed', String(Boolean(matched) && button.dataset.preset === matched.id));
  }
}

async function jsonRequest(url, options) {
  const config = Object.assign({}, options);
  config.headers = Object.assign({'X-Local-Request': '1'}, (options && options.headers) || {});
  const response = await fetch(url, config);
  let payload = null;
  try { payload = await response.json(); } catch (error) { payload = null; }
  if (!response.ok) {
    const detail = payload && typeof payload.detail === 'string' ? payload.detail : `请求失败（${response.status}）`;
    throw new Error(detail);
  }
  return payload;
}

async function refreshReady() {
  try {
    const status = await jsonRequest('/api/investment/ai-extract/status');
    if (status.ready) {
      readyBadge.className = 'badge ok';
      readyBadge.textContent = `可用 · ${status.model || ''}`;
    } else {
      readyBadge.className = 'badge warn';
      readyBadge.textContent = status.protocol === 'codex-exec' ? 'Codex 模式，未配 API Key' : '未配置 API Key';
    }
  } catch (error) {
    readyBadge.className = 'badge warn';
    readyBadge.textContent = '状态未知';
  }
}

document.querySelector('#toggle-key').addEventListener('click', event => {
  const input = form.elements.api_key;
  const show = input.type === 'password';
  input.type = show ? 'text' : 'password';
  event.currentTarget.textContent = show ? '隐藏' : '显示';
});

form.addEventListener('submit', async event => {
  event.preventDefault();
  const save = document.querySelector('#save');
  save.disabled = true;
  save.textContent = '保存中…';
  try {
    const data = Object.fromEntries(new FormData(form));
    for (const name of ['timeout', 'max_retries', 'max_output_tokens']) data[name] = Number(data[name]);
    if (!data.api_key) delete data.api_key;
    const config = await jsonRequest(endpoint, {
      method: 'PUT', headers: {'Content-Type': 'application/json'}, body: JSON.stringify(data)
    });
    displayConfiguration(config);
    say('配置已保存，后续提取任务使用这套模型。', 'ok');
    refreshReady();
    loadAuto();
  } catch (error) {
    say(error.message, 'bad');
  } finally {
    save.disabled = false;
    save.textContent = '保存配置';
  }
});

document.querySelector('#test').addEventListener('click', async event => {
  const button = event.currentTarget;
  button.disabled = true;
  button.textContent = '调用中…';
  say('正在用最新一篇投资类文章试跑一次，约需 10—40 秒…');
  try {
    const result = await jsonRequest('/api/investment/ai-extract/test', {method: 'POST'});
    const names = (result.companies || []).map(c => `${c.name}${c.primary_sector ? '（' + c.primary_sector + '）' : ''}`);
    const rejects = (result.rejected || []).map(r => `${r.name} → ${r.reason}`);
    say(`连接正常 · ${result.model_info.model}\n样例文章：${result.sample_article}\n识别企业：${names.length ? names.join('、') : '无'}\n被规则拒绝：${rejects.length ? rejects.join('；') : '无'}\nToken：${result.usage ? JSON.stringify(result.usage) : '未返回'}`, 'ok');
    if ((result.companies || []).length) {
      const pre = document.createElement('pre');
      pre.textContent = JSON.stringify(result.companies[0], null, 2).slice(0, 2200);
      message.append(pre);
    }
  } catch (error) {
    say(error.message, 'bad');
  } finally {
    button.disabled = false;
    button.textContent = '测试连接';
  }
});

/* ---- 自动提取：配置好 API Key 后由后台循环持续消费新文章 ---- */
const autoEnabled = document.querySelector('#auto-enabled');
const autoBatch = document.querySelector('#auto-batch');
const autoState = document.querySelector('#auto-state');
const autoSave = document.querySelector('#auto-save');
const escHtml = v => String(v ?? '').replace(/[&<>"']/g, ch => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[ch]));

function renderAuto(a) {
  autoEnabled.checked = Boolean(a.enabled);
  autoEnabled.disabled = !a.provider_ready;
  autoBatch.value = a.batch || 5;
  autoSave.disabled = !a.provider_ready;
  const lines = [
    a.provider_ready ? '<b>模型已就绪</b> · 可以使用自动提取'
                     : '<b>模型未就绪</b> · 请先保存 API Key，并把协议切到 OpenAI 兼容模式',
    '自动提取 <b>' + (a.enabled ? '已开启' : '已关闭') + '</b>' +
      (a.alive ? '（后台循环运行中）' : '（后台循环未运行）'),
  ];
  if (a.interval_seconds) lines.push('每 ' + escHtml(a.interval_seconds) + ' 秒检查一次新文章，每轮最多 ' + escHtml(a.batch) + ' 篇');
  if (a.cycles) lines.push('累计自动执行 <b>' + escHtml(a.cycles) + '</b> 轮');
  if (a.last_at) lines.push('上轮 ' + new Date(a.last_at * 1000).toLocaleString('zh-CN') +
                            ' 处理 <b>' + escHtml(a.last_processed || 0) + '</b> 篇');
  if (a.last_error) lines.push('上轮错误：' + escHtml(a.last_error));
  autoState.className = 'auto-state ' + (a.last_error ? 'bad' : a.enabled ? 'ok' : '');
  autoState.innerHTML = lines.join('<br>');
}

async function loadAuto() {
  try {
    const [a, s] = await Promise.all([
      jsonRequest('/api/investment/ai-extract/auto'),
      jsonRequest('/api/investment/ai-extract/status')
    ]);
    renderAuto(a);
    autoState.innerHTML += '<br>待提取 <b>' + escHtml(s.pending_articles || 0) + '</b> 篇 · 今日已调用 <b>' +
      escHtml((s.today && s.today.calls) || 0) + '</b> / ' + escHtml(s.daily_call_limit || 0) + ' 次';
  } catch (error) {
    autoState.className = 'auto-state bad';
    autoState.textContent = '自动提取状态读取失败：' + error.message;
  }
}

autoSave.addEventListener('click', async () => {
  autoSave.disabled = true;
  autoSave.textContent = '保存中…';
  try {
    const a = await jsonRequest('/api/investment/ai-extract/auto', {
      method: 'POST', headers: {'Content-Type': 'application/json'},
      body: JSON.stringify({enabled: autoEnabled.checked, batch: Number(autoBatch.value) || 5})
    });
    renderAuto(a);
    say(a.enabled
      ? '自动提取已开启：之后新文章入库会自动用你的 Key 做结构化提取。'
      : '自动提取已关闭，后续不再自动调用模型。', a.enabled ? 'ok' : '');
    refreshReady();
  } catch (error) {
    say(error.message, 'bad');
  } finally {
    autoSave.disabled = false;
    autoSave.textContent = '保存自动设置';
  }
});

renderPresets();
jsonRequest(endpoint).then(config => {
  displayConfiguration(config);
  refreshReady();
}).catch(error => say(error.message, 'bad'));
loadAuto();
setInterval(() => { if (!document.hidden) loadAuto(); }, 30000);
