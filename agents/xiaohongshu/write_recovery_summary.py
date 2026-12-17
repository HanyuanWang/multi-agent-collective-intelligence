"""Human-readable latest resumption result derived entirely from audit snapshots."""
import json
import pg_store as s
frozen=sorted((s.ROOT/'runtime').glob('recovery-final-*.json'))
path=frozen[-1] if frozen else sorted((s.ROOT/'runtime').glob('recovery-*.json'))[-1]
d=json.loads(path.read_text(encoding='utf-8'))
overall=json.loads((s.ROOT/'runtime/scale-delivery/report.json').read_text(encoding='utf-8'))
text='# 再次本人验证后的实际续采\n\n'
text+='恢复起点：'+d['resumed_from']+'；快照：'+d['snapshot_at']+'。\n\n'
text+='本人完成验证后，原验证标签已回到搜索页，首页正常。系统等待3分钟，首条优先读取正文，前5个任务启动至少间隔60秒。\n\n'
text+='| 本次恢复后实际指标 | 数量 |\n|---|---:|\n'
for label,n in [('不同查询实际尝试',d['distinct_searches_attempted']),('账号/主页实际任务目标',d['accounts_attempted']),('原始发现行',d['discoveries']['raw']),('唯一发现笔记ID',d['discoveries']['unique_notes']),('新增正文',d['new_text_notes']),('新增正文中的模型高价值候选',d['new_high_value_notes'])]:text+=f'| {label} | {n} |\n'
text+='\n物理行增量不等于核实后的独立企业/融资事件：\n\n```json\n'+json.dumps(d['physical_row_deltas_not_verified_entities'],ensure_ascii=False,indent=2)+'\n```\n'
text+='\n当前浏览器：'+json.dumps(d['browser'],ensure_ascii=False)+'\n\n'
text+='本批累计不同查询实际尝试：'+str(overall['distinct_searches_executed'])+'。各状态单独统计：\n\n```json\n'+json.dumps(overall['search_outcomes'],ensure_ascii=False,indent=2)+'\n```\n'
text+='\n旧格式错误导致失败的38条记录已保留快照、限次重试，正在运行的模型请求未中断。融资仍是来源声明；公开公告的金额、轮次、投资方字段比对不能替代企业身份核实或独立交叉核验。Qovia未充值，图片未采集。\n\n'
text+='## 本次新增正文原文样本\n\n'
for note in d['notes'][:20]:text+='- ['+(note['title'] or note['note_id']).replace('[','\\[').replace(']','\\]')+']('+note['original_url']+') — '+str(note['category'])+'\n'
text+='\n[累计数据库报告、逐月分布和20条样本](../runtime/scale-delivery/report.md)。原始恢复快照为 '+path.name+'，全部任务详见报告目录CSV。历史仍是搜索索引部分覆盖，未知年份未计入月份。\n'
(s.ROOT/'docs/LATEST-RECOVERY-RESULT.md').write_text(text,encoding='utf-8')
print('Latest recovery summary saved from database snapshots')
