"""Compact, evidence-only review prompt for primary business classification."""
from wechat_llm_profile import SCHEMA

REVIEW_VERSION = "YX-COMPANY-CLASSIFICATION-REVIEW-1.1"


def enqueue_classification_reviews(connection, config, company_ids=None):
    import uuid
    from psycopg.types.json import Jsonb
    from wechat_profile_queue import config_fingerprint
    from wechat_profile_sources import input_fingerprint
    from wechat_ai_taxonomy import VERSION
    predicate = "p.primary_sector IS NOT NULL AND j.prompt_version<>%s"
    params = [REVIEW_VERSION]
    if company_ids:
        predicate += " AND p.company_id=ANY(%s)"
        params.append(list(company_ids))
    rows = connection.execute(
        f"""SELECT p.company_id,p.version_id,v.source_snapshot,j.received_response
           FROM wechat_agent_business.company_llm_profiles p
           JOIN wechat_agent_business.company_llm_profile_versions v USING(version_id)
           JOIN wechat_agent_business.companies c ON c.company_id=p.company_id
           JOIN wechat_agent_business.llm_profile_jobs j ON j.job_id=v.job_id
           WHERE {predicate} AND j.received_response IS NOT NULL ORDER BY p.company_id""", params
    ).fetchall()
    count = 0
    for row in rows:
        snapshot = {**row["source_snapshot"], "review_of": row["version_id"],
                    "review_result": row["received_response"]["result"]}
        job = connection.execute(
            """INSERT INTO wechat_agent_business.llm_profile_jobs
               (job_id,company_id,input_hash,prompt_version,classification_version,
                model_config_hash,source_snapshot,status,max_attempts)
               VALUES(%s,%s,%s,%s,%s,%s,%s,'QUEUED',1)
               ON CONFLICT(company_id,input_hash,prompt_version,classification_version,model_config_hash)
               DO NOTHING RETURNING job_id""",
            (uuid.uuid4().hex,row["company_id"],input_fingerprint(snapshot["company"],snapshot),
             REVIEW_VERSION,VERSION,config_fingerprint(config),Jsonb(snapshot)),
        ).fetchone()
        count += bool(job)
    return count


def review_messages(company, raw_result):
    import json
    return [
        {"role": "system", "content":
         "你是企业业务证据复核员。只依据提供的原文引用复核现有抽取，不补充常识或网络资料。"
         "返回同一JSON结构，保留有依据的字段；删除缺乏依据的推断。"
         "primary_sector必须由证据证明该企业的主要对外产品或主营业务属于该分类。"
         "一条新产品/功能发布、单个产品、一项业务部门、并购或投资关系、融资新闻、公司被顺带提及，"
         "都不能单独证明整家公司以此为主营。不得用模型记忆、公司知名度或外部常识补足文章证据。"
         "如果所给文章只能证明公司拥有某个产品或功能，无法证明该产品代表公司主要业务，primary_sector必须为null，"
         "classification_basis说明证据限制，classification_evidence保留原文片段。"
         "严格遵守赛道定义：C1仅限物理机器人及机器人智能能力，脑机接口本身不等于机器人；"
         "C3医疗AI需要证据表明AI是医疗产品/服务的核心能力；"
         "C5须证明公司主要对外产品面向个人消费者，单一消费端功能不足以分类。"
         "core_business不能把局部产品动态包装成整个公司的主营业务，无法确认则为null；"
         "core_products及其他明确披露信息可保留。不要改写引用，不得产生新证据或新分类。"
         "未知保持未知。禁止使用工具或浏览。"},
        {"role": "user", "content": json.dumps({"company": company, "extraction": raw_result}, ensure_ascii=False)},
    ]
