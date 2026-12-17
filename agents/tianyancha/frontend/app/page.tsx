'use client';
import { useEffect, useState } from 'react';
import Link from 'next/link';
import Shell from './Shell';

type Row = Record<string, any>;

const PHASE: Record<string, string> = {
  queued: '排队中', fetch: '抓取投资事件', classify: '相关性判定',
  enrich: '补全工商档案', ingest: '写入数据库', done: '完成', quota: '配额不足', error: '失败',
};

function money(c: Row) {
  const v = c.financing_amount;
  return v ? v + (c.currency === 'CNY' || !c.currency ? ' 元' : ' ' + c.currency) : '未披露';
}

export default function Overview() {
  const [health, setHealth] = useState<Row | null>(null);
  const [data, setData] = useState<Row | null>(null);
  const [status, setStatus] = useState<Row | null>(null);
  const [error, setError] = useState('');

  async function load() {
    setError('');
    try {
      const [h, d, s] = await Promise.all([
        fetch('/api/health', { cache: 'no-store' }).then(r => r.json()),
        fetch('/api/venture/portfolio', { cache: 'no-store' }).then(r => r.json()),
        fetch('/api/venture/collection/status', { cache: 'no-store' }).then(r => r.json()),
      ]);
      setHealth(h); setData(d); setStatus(s);
    } catch (e) {
      setError(e instanceof Error ? e.message : '后端不可用');
    }
  }
  useEffect(() => { void load(); }, []);

  const m = data?.metrics || {};
  const companies: Row[] = (data?.companies || []).slice(0, 8);
  const job = status?.job || null;

  return (
    <Shell>
      <header>
        <span>工作空间 / 总览</span>
        <div className="header-right">
          <span className="badge">{health?.database ? 'PostgreSQL 已连接' : '数据库未连接'}</span>
          <button onClick={() => void load()}>↻ 刷新</button>
        </div>
      </header>
      <section className="page">
        <div className="page-heading">
          <div>
            <small>VC INVESTMENT MONITOR</small>
            <h1>创投机构投资监控</h1>
            <p>盯住白名单机构的公开投资事件，把被投的 AI 初创企业结构化入库，每个字段都能追回天眼查原始记录。</p>
          </div>
          <Link href="/research" className="button">＋ 新建采集</Link>
        </div>

        {error && <div className="error" role="alert">{error}</div>}
        {health && !health.database && (
          <div className="error" role="alert">
            数据库未就绪：{health.error || '未知错误'}
            {health.hint ? ' · ' + health.hint : ''}
          </div>
        )}

        <div className="metrics">
          <div><span>入库企业</span><strong>{m.companies ?? '—'}</strong>
            <small>{m.without_events ? m.without_events + ' 家暂无融资事件' : '全部含融资事件'}</small></div>
          <div><span>融资事件</span><strong>{m.events ?? '—'}</strong>
            <small>按企业 + 轮次 + 日期去重累积</small></div>
          <div><span>已定主赛道</span><strong>{m.classified ?? '—'}</strong>
            <small>YX-AI-1.0 规则判定，证据不足不强行归类</small></div>
          <div><span>覆盖投资机构</span><strong>{m.agencies ?? '—'}</strong>
            <small>{m.date_min && m.date_max ? m.date_min + ' → ' + m.date_max : '融资日期跨度'}</small></div>
        </div>

        <div className="overview-columns" style={{ marginTop: 20 }}>
          <section className="panel">
            <div className="section-title">
              <div>
                <h2>最近融资企业</h2>
                <p>按最近一次融资日期倒序，展示库里最新的 8 家</p>
              </div>
              <Link href="/companies">查看全部 →</Link>
            </div>
            {!data && <p className="muted">正在读取…</p>}
            {data && !companies.length && (
              <div className="compact-empty"><b>库里还没有企业</b><p>先到「采集任务」按日期区间跑一次采集，企业会自动入库。</p></div>
            )}
            {companies.map(c => (
              <div className="preview-company" key={c.company_id} style={{ cursor: 'default' }}>
                <div>
                  <b>{c.name}</b>
                  <small>{c.sector_name || c.industry || '赛道待分类'}</small>
                </div>
                <div>
                  <span>{c.financing_round || '轮次未披露'}</span>
                  <small>{money(c)}</small>
                </div>
                <div>
                  <span>{c.financing_date || '日期未披露'}</span>
                  <small>{(c.investors || []).slice(0, 2).join('、') || '机构未披露'}</small>
                </div>
              </div>
            ))}
          </section>

          <div style={{ display: 'grid', gap: 20, alignContent: 'start' }}>
            <section className="panel">
              <h2>采集链路状态</h2>
              <div style={{ display: 'grid', gap: 12, marginTop: 14, fontSize: 13 }}>
                <div>
                  <b style={{ color: status?.tyc?.authorized ? '#2f7d5f' : '#a8493a' }}>
                    {status?.tyc?.authorized ? '● 天眼查授权可用' : '● 天眼查未授权'}
                  </b>
                  <p className="muted" style={{ margin: '5px 0 0', fontSize: 12, lineHeight: 1.7 }}>
                    {status?.tyc?.message || '正在读取授权状态…'}
                  </p>
                </div>
                <div>
                  <b style={{ color: status?.node?.available ? '#2f7d5f' : '#a8493a' }}>
                    {status?.node?.available ? '● Node 运行时可用' : '● 未找到 Node'}
                  </b>
                  <p className="muted" style={{ margin: '5px 0 0', fontSize: 12, wordBreak: 'break-all' }}>
                    {status?.node?.path || '采集脚本需要 Node 22+'}
                  </p>
                </div>
                <div>
                  <b>白名单机构</b>
                  <p className="muted" style={{ margin: '5px 0 0', fontSize: 12 }}>
                    共 {status?.agencies_total ?? '—'} 家，定向采集只覆盖这份名单
                  </p>
                </div>
              </div>
            </section>

            <section className="panel">
              <h2>最近一次采集</h2>
              {!job && <p className="muted" style={{ marginTop: 12 }}>还没有执行过采集。</p>}
              {job && (
                <div style={{ marginTop: 12, fontSize: 13, lineHeight: 1.9 }}>
                  <p style={{ margin: 0 }}><b>{PHASE[job.phase] || job.status}</b></p>
                  <p className="muted" style={{ margin: '4px 0 0' }}>
                    {job.window_start} → {job.window_end}
                  </p>
                  <p className="muted" style={{ margin: '4px 0 0' }}>
                    入库 {job.stats?.companies ?? 0} 家 · 事件 {job.stats?.events ?? 0} 条
                  </p>
                </div>
              )}
              <Link href="/research" style={{ fontSize: 13, display: 'inline-block', marginTop: 12 }}>
                查看采集任务 →
              </Link>
            </section>
          </div>
        </div>
      </section>
    </Shell>
  );
}
