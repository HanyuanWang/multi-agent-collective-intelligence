'use client';
import Link from 'next/link';
import Shell from '../Shell';
import CollectionTasks from '../CollectionTasks';

export default function ResearchPage() {
  return (
    <Shell>
      <header>
        <span>工作空间 / 采集任务</span>
        <div className="header-right">
          <span className="badge">按日期区间采集，幂等去重</span>
          <Link href="/companies" className="button">查看企业库 →</Link>
        </div>
      </header>
      <section className="page">
        <div className="page-heading">
          <div>
            <small>COLLECTION WINDOW</small>
            <h1>定向采集</h1>
            <p>按投资事件的发生日期选定区间。同一区间重复采集不会产生重复企业或事件；被配额打断的区间再点一次会接着补抓没跑完的机构。</p>
          </div>
        </div>
        <CollectionTasks />
      </section>
    </Shell>
  );
}
