import type {NextConfig} from 'next';

/**
 * 两种构建方式：
 *
 * - 发布包（NEXT_EXPORT=1）：静态导出到 out/，由本机 FastAPI 同端口托管。
 *   运行时不再需要 Node，也不用起第二个进程，解压即可用。
 * - 开发（next dev）：保留 /api 反向代理，把请求转给本机 18773 的后端。
 */
const isExport = process.env.NEXT_EXPORT === '1';
const apiBase = process.env.API_INTERNAL_URL || 'http://127.0.0.1:18773';

const config: NextConfig = isExport
  ? {
      output: 'export',
      trailingSlash: true,
      poweredByHeader: false,
      images: {unoptimized: true},
    }
  : {
      poweredByHeader: false,
      async rewrites() {
        return [{source: '/api/:path*', destination: `${apiBase}/api/:path*`}];
      },
    };

export default config;
