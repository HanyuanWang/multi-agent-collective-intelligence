'use client';
import Link from 'next/link';
import Shell from '../Shell';
import VcWeeklyPanel from '../VcWeeklyPanel';

export default function CompaniesPage() {
  return (
    <Shell>
      <header>
        <span>工作空间 / 融资企业库</span>
        <div className="header-right">
          <span className="badge">全库视图 · 不按采集轮次筛选</span>
          <Link href="/research" className="button">＋ 新建采集</Link>
        </div>
      </header>
      <section className="page">
        <div className="page-heading">
          <div>
            <small>AI STARTUP DATABASE</small>
            <h1>融资企业库</h1>
            <p>历次采集到的企业全部留在库里，按最近一次融资日期倒序陈列；单次采集只是往库里追加，不会覆盖已有数据。</p>
          </div>
        </div>
        <VcWeeklyPanel />
      </section>
    </Shell>
  );
}
