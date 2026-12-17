'use client';
import Link from 'next/link';
import { usePathname } from 'next/navigation';

const ITEMS = [
  ['/', '▦', '总览'],
  ['/companies', '◇', '融资企业库'],
  ['/agencies', '◈', '白名单机构'],
  ['/research', '✧', '采集任务'],
] as const;

/**
 * 工作台外壳：左侧固定导航 + 右侧内容区。
 * 导航项只保留天眼查创投线的四条主路径，不放置任何未实现的入口。
 */
export default function Shell({ children }: { children: React.ReactNode }) {
  const path = usePathname();
  const active = (url: string) => (url === '/' ? path === '/' : path.startsWith(url));

  return (
    <div className="shell">
      <aside className="workbench-nav">
        <Link href="/" className="brand">
          <span>研</span>
          <div>
            研序
            <small>VC STUDIO</small>
          </div>
        </Link>
        <div className="nav-section-label">创投投资监控</div>
        <nav aria-label="主导航">
          {ITEMS.map(([url, icon, label]) => (
            <Link key={url} href={url} className={active(url) ? 'active' : ''} aria-current={active(url) ? 'page' : undefined}>
              <span aria-hidden="true">{icon}</span>
              {label}
            </Link>
          ))}
        </nav>
        <Link href="/research" className="new-task">
          ＋ 新建采集
        </Link>
        <div className="aside-bottom">
          <b>● 本地工作空间</b>
          <p>
            数据只写本机数据库
            <br />
            可追溯到天眼查原始记录
          </p>
        </div>
      </aside>
      <main>{children}</main>
    </div>
  );
}
