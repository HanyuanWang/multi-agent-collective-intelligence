"""Compare persisted before/after snapshots, without claiming planned work executed."""
import json
from pathlib import Path
root=Path(__file__).resolve().parent
baseline=sorted((root/'runtime').glob('before-manual-resume-*/report.json'))[-1]
before=json.loads(baseline.read_text(encoding='utf-8'))
after=json.loads((root/'runtime/scale-delivery/report.json').read_text(encoding='utf-8'))
metrics=['distinct_searches_executed','raw_discovery_rows','unique_discovered_note_ids','new_text_notes','model_high_value_new_text_notes']
delta={k:after[k]-before[k] for k in metrics}
text='''# 本人验证后续采结果

用户确认验证完成后，只读检查同一专用浏览器：原验证标签已消失，首页可见登录状态，随后恢复原任务。

首次新搜索“AI Agent 天使轮”在约7秒内再次进入官方 /website-login/captcha。任务已暂停，未绕过、换会话、换账号或继续请求正文，验证标签已置前。中间CDP WebSocketTimeoutException被单列为传输故障，最终根据真实验证码URL确认平台阻塞。

## 本次恢复后的实际增量

'''
text+='```json\n'+json.dumps(delta,ensure_ascii=False,indent=2)+'\n```\n'
text+='''
查询次数增加表示真实发起过一次查询，不能解释为搜索成功；本次新增正文为0。累计数据库统计和20个原文样本见 [数据库报告](../runtime/scale-delivery/report.md)。验证前快照和本次失败 job_attempts 均保留。

## 已加载的保护与验证

- 恢复时检查所有专用浏览器官方验证标签；普通首页正常不能覆盖另一个未完成的验证码标签。
- 本人再次确认完成且检查通过后，先冷却3分钟；恢复后前5个任务的启动间隔至少60秒。时间戳和进度存于PostgreSQL，跨进程生效。
- 冷却结束不能自行解除验证码；仍需本人处理。平台再次限制即停止。
- 只重载空闲API/浏览器工作进程，模型进程未重启；已保存文字的模型复核与公开资料核验保留。
- 22项隔离测试通过，涵盖未完成挑战不能被首页覆盖、冷却期间不访问浏览器、冷却过期不能解除验证码。
- Qovia仍禁用且未充值；现有产品、数据库与证据保留。

冷却是保守限流措施，不能保证平台不再要求验证。当前搜索索引仍是部分覆盖；100个不同查询的目标尚未完成。
'''
(root/'docs/MANUAL-RESUME-RESULT.md').write_text(text,encoding='utf-8')
print(json.dumps({'delta_after_manual_resume':delta,'browser':after['browser']},ensure_ascii=False))
