# 每周学者采集：自有搜索接口

科研服务可选用使用者自有的 HTTPS 搜索接口。接口在服务端调用，密钥不发送给网页。现有本机 Codex 搜索仍是默认路径；只有运行设置启用 `external_search_enabled` 且配置接口地址时才走自有搜索。

在科研服务进程的环境变量中设置：

```text
RT_SEARCH_API_URL=https://your-search-service.example/search
RT_SEARCH_API_KEY=your-private-key
```

该接口接受 `POST` JSON：

```json
{"query":"\"Researcher Name\" founder AI startup","limit":5}
```

服务端请求头使用 `Authorization: Bearer <RT_SEARCH_API_KEY>`。接口应返回：

```json
{"results":[{"url":"https://example.org/original-source","title":"Source title","snippet":"Short source excerpt"}]}
```

每位学者最多两次查询，每次最多五条结果，响应上限128 KiB，超时10秒。无结果仅表示本次查询没有候选，不能认定学者没有创业。搜索结果会作为未核实候选交给原有证据判断流程；正式创业公司库只接受通过身份、公司和创始关系核验的记录。

运行设置文件 `RT_WEEKLY_RUNTIME/settings.json` 中需要同时配置 `external_search_enabled: true` 和可用的模型执行配置。本机曾以禁用新模型调用的方式运行有缺口试行批次；这不能替代五位正式端到端验收。GitHub 部署前应排除 `.env`、运行目录、数据库备份和密钥文件；此文档只是接口契约，不表示已公开部署。

示例设置（路径由部署者替换；不要提交含真实密钥的文件）：

```json
{
  "model_calls_enabled": true,
  "external_search_enabled": true,
  "executable": "PATH_TO_CODEX_CLI",
  "workdir": "PATH_TO_RESEARCH_PROJECT",
  "runs_dir": "PATH_TO_PRIVATE_RUNTIME/runs",
  "quota_path": "PATH_TO_PRIVATE_RUNTIME/quota-status.json",
  "reservation_tokens": 8000,
  "timeout_seconds": 240
}
```

上面的示例适用于本机 Codex 执行器。第三方如使用兼容 Chat Completions 且支持严格 JSON Schema 和用量回传的模型接口，可采用 [现有模型 API 适配器](WEEKLY-MODEL-API.md)，无需重写执行器；不兼容接口仍需要适配。环境变量须由服务器管理员设置，网页端不提供密钥输入框。
