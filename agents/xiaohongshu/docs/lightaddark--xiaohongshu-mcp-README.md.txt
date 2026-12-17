# 小红书 MCP 服务器

基于 Model Context Protocol 的小红书服务，支持笔记搜索、详情获取、发布等功能。

## 功能

| 工具 | 描述 |
|------|------|
| `xhs_search` | 搜索小红书笔记 |
| `xhs_note_detail` | 获取笔记详情 |
| `xhs_user_info` | 获取用户信息 |
| `xhs_hot_topics` | 获取热门推荐 |
| `xhs_set_cookie` | 设置登录 Cookie |
| `xhs_set_proxy` | 设置代理服务器 |
| `xhs_get_config` | 查看当前配置 |
| `xhs_publish_note` | ⭐ 发布笔记 |
| `xhs_save_draft` | 保存到草稿箱 |

## 安装

```bash
# 安装依赖
npm install

# 安装 Playwright 浏览器
npx playwright install chromium

# 构建
npm run build
```

## 配置到 OpenClaw

```bash
# 使用 mcporter 添加
mcporter config add xiaohongshu --command "node /data/soft/xiaohongshu-mcp/build/index.js"
```

## ⚠️ 解决 IP 风控问题

小红书有严格的风控机制，如果遇到 "IP存在风险" 错误，有两种解决方案：

### 方案一：设置代理（推荐）

```bash
mcporter call xiaohongshu.xhs_set_proxy proxy="http://127.0.0.1:7890"
```

### 方案二：设置 Cookie

1. 在浏览器中登录小红书
2. 打开开发者工具 (F12)
3. 切换到 Network 标签
4. 刷新页面
5. 找到任意请求，复制 Cookie 请求头的值

```bash
mcporter call xiaohongshu.xhs_set_cookie cookies="你的Cookie字符串"
```

## 📝 发布笔记

### 基本用法

```bash
mcporter call xiaohongshu.xhs_publish_note \
  title="笔记标题" \
  content="笔记正文内容..." \
  images='["/path/to/image1.jpg", "/path/to/image2.jpg"]'
```

### 完整参数

```bash
mcporter call xiaohongshu.xhs_publish_note \
  title="我的美食探店" \
  content="今天发现了一家超好吃的店..." \
  images='["/path/to/img1.jpg"]' \
  topics='["美食", "探店"]' \
  location="长沙市" \
  is_private=false
```

### 参数说明

| 参数 | 必填 | 说明 |
|------|------|------|
| `title` | 是 | 笔记标题（最多20字） |
| `content` | 是 | 笔记正文 |
| `images` | 是 | 图片路径数组（1-9张） |
| `topics` | 否 | 话题标签数组 |
| `location` | 否 | 地理位置 |
| `is_private` | 否 | 是否仅自己可见（默认 false） |

### 图片格式支持

- **本地路径**: `/path/to/image.jpg`
- **网络图片**: `https://example.com/image.jpg`（会自动下载）

### 注意事项

1. 发布笔记需要有效的登录 Cookie
2. 图片格式支持 JPG、PNG、WEBP
3. 图片数量 1-9 张
4. 内容需符合小红书社区规范

## 开发

```bash
# 开发模式运行
npm run dev

# 构建
npm run build
```

## 项目结构

```
/data/soft/xiaohongshu-mcp/
├── src/
│   ├── index.ts          # 主入口
│   ├── tools/
│   │   ├── search.ts     # 搜索笔记
│   │   ├── detail.ts     # 笔记详情
│   │   ├── user.ts       # 用户信息
│   │   ├── hot.ts        # 热门推荐
│   │   ├── config.ts     # 配置管理
│   │   └── publish.ts    # 发布笔记
│   └── lib/
│       ├── browser.ts    # Playwright 封装
│       ├── config.ts     # 配置管理
│       └── types.ts      # 类型定义
├── build/                # 编译输出
├── package.json
└── README.md
```

## License

MIT
