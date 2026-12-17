/* Existing workbench extension. All progress comes from persisted API records. */
(() => {
  'use strict';
  const host = document.querySelector('#view-workbench');
  if (!host || document.querySelector('#weekly-scholars')) return;
  const panel = document.createElement('section');
  panel.id = 'weekly-scholars'; panel.className = 'panel jobs-panel';
  const heading = document.createElement('div'); heading.className = 'panel-heading';
  const title = document.createElement('h2'); title.textContent = '每周学者采集';
  const start = document.createElement('button'); start.type = 'button'; start.className = 'button primary';
  start.textContent = '每周学者采集'; start.disabled = true;
  const countLabel = document.createElement('label'); countLabel.textContent = '采集人数 ';
  const count = document.createElement('input'); count.type = 'number'; count.min = '1'; count.max = '20'; count.step = '1'; count.value = '20';
  count.id = 'weekly-scholar-count'; count.style.width = '5rem'; count.setAttribute('aria-label', '本批采集学者人数，1到20位');
  countLabel.append(count); heading.append(title, countLabel, start);
  const note = document.createElement('p'); note.className = 'small muted';
  note.textContent = '默认20位不同学者，逐人保存六维档案并调查创业关系。正在读取任务状态…';
  const summary = document.createElement('p'); summary.setAttribute('aria-live', 'polite');
  const controls = document.createElement('div'); controls.className = 'submit-row';
  const pause = document.createElement('button'), resume = document.createElement('button');
  for (const button of [pause, resume]) { button.type = 'button'; button.className = 'button secondary'; }
  pause.textContent = '暂停'; resume.textContent = '继续'; controls.append(pause, resume); controls.hidden = true;
  const details = document.createElement('details'), caption = document.createElement('summary'), log = document.createElement('pre');
  caption.textContent = '任务日志'; log.style.whiteSpace = 'pre-wrap'; details.append(caption, log);
  const peopleTable = document.createElement('table'); peopleTable.className='weekly-people'; peopleTable.style.width='100%';
  const tableWrap=document.createElement('div');tableWrap.style.overflowX='auto';tableWrap.append(peopleTable);
  panel.append(heading, note, summary, controls, tableWrap, details);
  (host.querySelector('.page-heading') || host.firstElementChild).after(panel);
  let snapshot = null, busy = false, timer = null, failures = 0;
  const labels = {queued:'等待执行',running:'执行中',paused:'已暂停',retry_wait:'等待恢复',completed:'已完成',completed_with_gaps:'流程完成，仍有证据缺口',failed:'失败'};
  async function request(path, body) {
    const response = await fetch('/api/weekly-scholars' + path, {
      method: body === undefined ? 'GET' : 'POST', credentials: 'same-origin',
      headers: body === undefined ? {} : {'Content-Type':'application/json'},
      body: body === undefined ? undefined : JSON.stringify(body), signal: AbortSignal.timeout(10000)
    });
    const data = await response.json();
    if (!response.ok) throw new Error(typeof data.detail === 'string' ? data.detail : '任务接口暂不可用');
    return data;
  }
  function render(data) {
    snapshot = data.batch; const batch = snapshot, job = batch?.job;
    const active = job && ['queued','running','paused','retry_wait'].includes(job.status);
    start.disabled = busy || !data.enabled || Boolean(active);
    count.disabled = busy || Boolean(active);
    note.textContent = data.pilot_gap_run_enabled ? '本机试行批次：五位试点仍有发表日期覆盖和模型用量缺口；本批禁止新模型调用，缺少来源时暂停。' : data.enabled ? '每批可选1—20位不同学者，默认20位；同一周、同一人数重复点击不会创建新任务。' : '五位真实学者端到端验收尚未通过，正式采集暂未启用。';
    if(data.readiness_reason) note.textContent += ' '+data.readiness_reason;
    controls.hidden = !active; pause.disabled = busy || job?.status === 'paused'; resume.disabled = busy || job?.status !== 'paused' || !data.execution_ready;
    if (!job) { summary.textContent = '尚无采集批次'; log.textContent = ''; return; }
    peopleTable.replaceChildren();
    const hr=document.createElement('tr');
    for(const label of ['学者','正式论文日期','评分维度','创业调查','执行方式']){const th=document.createElement('th');th.textContent=label;th.style.textAlign='left';th.style.padding='8px';hr.append(th);}
    const thead=document.createElement('thead');thead.append(hr);peopleTable.append(thead);
    const tbody=document.createElement('tbody');
    const startupLabels={FOUNDER_CONFIRMED:'已确认创办企业',STARTUP_RELATED:'企业关系，未确认创业',NO_STARTUP_EVIDENCE:'本轮未发现创业证据',STARTUP_CANDIDATE:'创业关系待核实',IDENTITY_UNCERTAIN:'身份待核实'};
    for(const person of batch.people){
      const row=document.createElement('tr'),cell=document.createElement('td'),a=document.createElement('a');
      a.href='/authors?id='+encodeURIComponent(person.author_id);a.textContent=person.name;cell.append(a);row.append(cell);
      const scores=Object.values(person.score_status||{}).filter(x=>x.score_status==='SCORED').length;
      const mode=person.checkpoint?.startup?.mode==='chat_assisted_source_review'?'对话辅助调查':'执行器 / 已存证据复核';
      for(const text of [person.formal_publication_date||'待核实',scores+'/6维',startupLabels[person.startup_status]||'待调查',mode]){const td=document.createElement('td');td.textContent=text;row.append(td);}
      for(const td of row.children){td.style.padding='8px';td.style.borderBottom='1px solid #e3e9eb';}
      tbody.append(row);
    }peopleTable.append(tbody);
    const c = batch.counts, u = batch.usage;
    const current = batch.people.find(p => p.author_id === job.current_author_id);
    summary.textContent = `${labels[job.status] || job.status} · 已完成 ${c.completed}/${c.target} 位 · 待处理 ${c.pending} 位 · 六维已评分 ${c.six_dimensions_scored} 位 · 创业调查 ${c.startup_investigated} 位 · 已确认创业 ${c.confirmed_founders} 位 · 新增公司 ${c.created_companies} 家 · 待核实关系 ${c.pending_startup_relations} 项\n当前：${current?.name || '—'} / ${job.current_step || '—'}\n模型调用 ${u.actual_calls} 次；已报告输入 ${u.reported_input_tokens ?? '未知'}、输出 ${u.reported_output_tokens ?? '未知'} Token${u.usage_missing ? '（有调用用量待核对）' : ''}；费用：${u.cost_missing ? '部分或全部未报告' : batch.reported_fees.map(f => `${f.reported_cost} ${f.currency}`).join('，') || '尚无费用记录'}`;
    summary.style.whiteSpace = 'pre-line';
    log.textContent = batch.events.map(e => `${e.created_at} ${e.step} ${e.event_type}`).join('\n') || '尚无执行日志';
  }
  async function refresh() {
    clearTimeout(timer);
    if (document.hidden) return;
    try { render(await request('/current')); failures = 0; }
    catch (error) { failures++; start.disabled = true; summary.textContent = error.message; }
    timer = setTimeout(refresh, Math.min(60000, 5000 * 2 ** Math.min(failures, 4)));
  }
  async function mutate(path, body) {
    if (busy) return; busy = true; start.disabled = pause.disabled = resume.disabled = true;
    try { await request(path, body); } catch (error) { summary.textContent = error.message; }
    finally { busy = false; await refresh(); }
  }
  start.addEventListener('click', () => {
    const target = Number(count.value);
    if (!Number.isInteger(target) || target < 1 || target > 20) {
      summary.textContent = '采集人数须为1到20之间的整数'; count.focus(); return;
    }
    mutate('/jobs', {target_count:target});
  });
  pause.addEventListener('click', () => snapshot && mutate(`/jobs/${snapshot.job.job_id}/pause`, {}));
  resume.addEventListener('click', () => snapshot && mutate(`/jobs/${snapshot.job.job_id}/resume`, {}));
  document.addEventListener('visibilitychange', () => document.hidden ? clearTimeout(timer) : refresh());
  window.addEventListener('pagehide', () => clearTimeout(timer));
  refresh();
})();
