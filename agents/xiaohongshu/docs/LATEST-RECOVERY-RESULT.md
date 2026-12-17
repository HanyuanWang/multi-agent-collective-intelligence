# 再次本人验证后的实际续采

恢复起点：2026-11-03T19:44:12+08:00；快照：2026-11-03T12:13:21.765137+00:00。

本人完成验证后，原验证标签已回到搜索页，首页正常。系统等待3分钟，首条优先读取正文，前5个任务启动至少间隔60秒。

| 本次恢复后实际指标 | 数量 |
|---|---:|
| 不同查询实际尝试 | 20 |
| 账号/主页实际任务目标 | 11 |
| 原始发现行 | 410 |
| 唯一发现笔记ID | 398 |
| 新增正文 | 28 |
| 新增正文中的模型高价值候选 | 17 |

物理行增量不等于核实后的独立企业/融资事件：

```json
{
  "companies": 44,
  "investment_events": 66,
  "raw_notes": 28,
  "evidence_records": 243
}
```

当前浏览器：{"status": "ready", "reason": null, "next_allowed_at": "2026-11-03T19:52:23.519339+08:00", "recovery_remaining": 0}

本批累计不同查询实际尝试：112。各状态单独统计：

```json
[
  {
    "status": "partial",
    "tasks": 110,
    "distinct_queries": 110
  },
  {
    "status": "queued",
    "tasks": 1,
    "distinct_queries": 1
  },
  {
    "status": "retry",
    "tasks": 1,
    "distinct_queries": 1
  }
]
```

旧格式错误导致失败的38条记录已保留快照、限次重试，正在运行的模型请求未中断。融资仍是来源声明；公开公告的金额、轮次、投资方字段比对不能替代企业身份核实或独立交叉核验。Qovia未充值，图片未采集。

## 本次新增正文原文样本

- [可灵融资30亿美元，全球视频大模型最大一笔](https://www.xiaohongshu.com/explore/6a46819f000000001502490d?xsec_token=ABjNShtOXzQ2MfXQqjJrChnvPTiOWNotlIOSaegeA5Tvk=&xsec_source=pc_feed) — ai_venture_event
- [厘清智能完成数亿元天使轮及天使+轮融资](https://www.xiaohongshu.com/explore/6ac732a0000000001500a2c0?xsec_token=ABrfOHo6sFQhUgQBM2XyHUx2Gz3-Wvp9CWdOQQtbFcsyY=&xsec_source=pc_feed) — ai_venture_event
- [DeepSeek完成500亿融资](https://www.xiaohongshu.com/explore/6ab4f74f000000000a0261bb?xsec_token=AB1mzhnbYv7Gntyt9uqT4aH2yCUKz3JD5E4gjIrS1jSqY=&xsec_source=pc_feed) — ai_venture_event
- [WOV 完成数百万美元种子轮融资](https://www.xiaohongshu.com/explore/6ad700810000000027035466?xsec_token=ABV4QK2klWcD5Gh_lgsoDl-9zxMznAFZuybMFQxuApXNY=&xsec_source=pc_feed) — ai_venture_event
- [LiberAI世界模型受追捧半年内完成四轮融资](https://www.xiaohongshu.com/explore/6a3239b3000000000f017442?xsec_token=ABSUdoZl4AHVwVTjQh-6YHvK44Z5GIMrwDCWzijk4XCNY=&xsec_source=pc_feed) — ai_venture_event
- [奇绩demo day结束第二天我刚通过完所有微信](https://www.xiaohongshu.com/user/profile/5d3bd3720000000010009926/6937cf87000000001e020584?xsec_token=AB6aqpSwma5ryOdxOqneeHlXdndLGdfLpxJppDIkBXW_w=&xsec_source=pc_user) — unrelated
- [💣 AI芯片初创公司初体验（客观吐槽版](https://www.xiaohongshu.com/explore/6a695d38000000000402a48a?xsec_token=ABUyK-R7-mePV3M6_zlwiLrM_1tgDChvpVSMws0xnYoaQ=&xsec_source=pc_feed) — ai_industry_background
- [前英伟达团队创业，AI芯片拿到520万融资](https://www.xiaohongshu.com/explore/6ad8b4dc000000002a0317ab?xsec_token=ABLbCA5mCJohzhegleMAOs0GsihQfVcQFm5tWujH6RxKw=&xsec_source=pc_feed) — ai_venture_event
- [炸了💥数亿种子轮！这支AI初创团队什么来头](https://www.xiaohongshu.com/explore/69bd0689000000002200d16e?xsec_token=ABZXS0e2uKeV_zh4-JYfjTGSZDXtgPipzzXpIN-6cqHeU=&xsec_source=pc_feed) — ai_venture_event
- [AI芯片设计创业：20+公司5条技术路线梳理📝](https://www.xiaohongshu.com/explore/6aa117780000000011037cb4?xsec_token=ABBe9qy_Mh3VEZDxJlnDBV_z0DahH9QOV6pCa3WE8PY6o=&xsec_source=pc_feed) — ai_investment_view
- [种子轮、天使轮、A轮：硬科技融资底层逻辑](https://www.xiaohongshu.com/explore/69b715ad000000001a023772?xsec_token=AB0TnlaEMK6Ye_GMHp-shgJw40Akp1ls8Gaak7-PwgWnU=&xsec_source=pc_feed) — generic_finance
- [寻找优秀 AI To C 创业项目](https://www.xiaohongshu.com/explore/68a2b2c8000000001d0388d7?xsec_token=ABwVE6v-dZcUwVEKo0pLiPz1Xi5kyc9LcDx97EkG8mSmA=&xsec_source=pc_feed) — ai_investment_view
- [创业半年，拿到了第一笔天使轮投资](https://www.xiaohongshu.com/explore/6a26e293000000000702c509?xsec_token=ABOPfimAeqUr4bvMz-Y0qK4cgioIzxEtQUL43XOu7zEUc=&xsec_source=pc_feed) — generic_finance
- [📊10月13日｜昨日融资事件TOP5](https://www.xiaohongshu.com/explore/6aced724000000001c00f1ea?xsec_token=ABCZzHS1ByxMf-ycKo7TycXKtd2ygBX8zEk9CTuTHUVPs=&xsec_source=pc_feed) — ai_venture_event
- [7家同日官宣!具身智能融资海啸?](https://www.xiaohongshu.com/explore/6a435cd00000000021014a4f?xsec_token=ABUYIr-GdE0vLtuz8w8ynYbRUvDIXrU3ZjozOyzIyWLAs=&xsec_source=pc_feed) — ai_venture_event
- [灵颜科技完成新一轮融资！](https://www.xiaohongshu.com/explore/6add88390000000024034a4f?xsec_token=ABSO9lovpkG8T12o01cP4j90NydHQZjT4DvIMCnCj4fAw=&xsec_source=pc_feed) — ai_venture_event
- [Eka Robotics｜获 1.5 亿美元 A 轮融资](https://www.xiaohongshu.com/explore/6ad9a767000000002c03a3f6?xsec_token=ABWMgbT25_J29sVZWKrqCBRrqULr7oyW50K_PTeV_NnPM=&xsec_source=pc_feed) — ai_industry_background
- [2026上半年具身智能融资榜！谁是"吸金王"？](https://www.xiaohongshu.com/explore/6a4f4c9d0000000011006f6e?xsec_token=ABM-XnA9GH0r9USAP151QI3B7nL0W4ASLuujUKAbjhsbs=&xsec_source=pc_feed) — uncertain
- [百度系大佬再创业，半年两轮融资](https://www.xiaohongshu.com/explore/6a435bd3000000000803ebea?xsec_token=ABUYIr-GdE0vLtuz8w8ynYbTZWnRXMo7gKZZE9kkbNJpE=&xsec_source=pc_feed) — ai_venture_event
- [许华哲的破壳机器人融资数亿](https://www.xiaohongshu.com/explore/6a6ff2dc0000000035017f5c?xsec_token=AB12xtvPT3p8nYbosVCTj7KxDtbg9UwxFlRTkI5aGD91M=&xsec_source=pc_feed) — ai_venture_event

[累计数据库报告、逐月分布和20条样本](../runtime/scale-delivery/report.md)。原始恢复快照为 recovery-final-20261103-194412.json，全部任务详见报告目录CSV。历史仍是搜索索引部分覆盖，未知年份未计入月份。
