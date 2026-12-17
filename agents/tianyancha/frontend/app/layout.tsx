import './globals.css';
import './workbench.css';
import './readability.css';

export const metadata = {
  title: 'YanXu VC Studio · 创投机构投资监控',
  description: '本地优先的创投机构投资事件监控与 AI 初创企业库',
};

export default function Layout({ children }: { children: React.ReactNode }) {
  return (
    <html lang="zh-CN">
      <body>{children}</body>
    </html>
  );
}
