"""项目触达中心 / Outreach Center.

独立扩展模块：只读现有企业、人物、笔记、证据与账号表，所有写入只落在
outreach_* 五张新表。不修改采集、OCR、企业识别、入库、分类与检索逻辑。

发送能力：小红书没有面向第三方的私信发送 API，本项目也不接入任何第三方通道。
唯一的发送路径是「本机专用 Chrome」——用户在带 --remote-debugging-port 的独立
profile 里正常登录一次，系统通过 CDP 驱动同一个可见页面完成
「打开对方主页 → 点私信 → 填入文案 → 点发送 → 会话内校验」。
不读取/不保存 Cookie 与任何凭据，不绕过验证码与风控；日上限与最小间隔由
outreach_sender_accounts 控制，超限直接拒绝，不硬闯。
"""
from __future__ import annotations

import json
import re
import threading
import time
import uuid
from datetime import datetime
from decimal import Decimal
from pathlib import Path
from typing import Any

from fastapi import APIRouter, HTTPException, Query
from fastapi.responses import HTMLResponse, Response
from pydantic import BaseModel, Field

import pg_store as store

ROOT = Path(__file__).resolve().parent
SCHEMA_SQL = (ROOT / "outreach_schema.sql").read_text(encoding="utf-8")
_ensured = False

router = APIRouter(prefix="/api/outreach")
pages = APIRouter()

TEMPLATES = {
    "A_INVEST": (
        "您好，我是国方创投AI投资负责人。我们近期持续关注AI领域的创新项目，"
        "对您团队目前的方向比较感兴趣，希望有机会进一步了解项目及团队情况。"
        "不知道您近期是否方便交流一下投资合作机会？如果方便的话，也希望能留一个"
        "合适的联系方式，便于后续沟通。谢谢！"
    ),
    "B_FOUNDER": (
        "您好，关注到您近期分享的技术/研究内容，感觉您的方向很有潜力。"
        "我是国方创投AI投资负责人，平时主要关注AI领域的前沿技术及创业项目，"
        "也在寻找具有创新能力的技术团队和创业者。\n\n"
        "想冒昧问一下，您目前是否有创业计划，或者未来是否有考虑将相关技术成果"
        "转化为创业项目？如果有兴趣，也很希望能和您交流一下，看看是否有进一步"
        "合作的机会。感谢！"
    ),
}

CATEGORY_LABELS = {
    "A_ESTABLISHED": "已成立企业",
    "B_POTENTIAL_FOUNDER": "潜在创业者",
    "RESEARCHER": "科研人员",
    "DEVELOPER": "开发者",
    "UNCLASSIFIED": "已确认创办企业（不纳入B类）",
}

STATUS_FILTERS = {
    "未触达": "(t.outreach_id IS NULL OR t.outreach_status = '未触达')",
    "待审核": "t.outreach_status IN ('待审核','已通过审核')",
    "已发送": "t.outreach_status = '已发送'",
    "已回复": "t.outreach_status = '已回复'",
    "待跟进": "t.followup_status = '待跟进'",
    "已建立联系": "t.followup_status IN ('已交换联系方式','已安排交流','已进入投资跟进')",
}

SORTS = {
    "name": "p.object_name ASC",
    "name_desc": "p.object_name DESC",
    "sector": "p.primary_sector ASC NULLS LAST, p.object_name ASC",
    "evidence": "p.evidence_count DESC, p.object_name ASC",
    "recent": "t.last_outreach_at DESC NULLS LAST, p.object_name ASC",
    "status": "t.outreach_status ASC NULLS LAST, p.object_name ASC",
}

RESEARCH_RE = "论文|研究|实验室|教授|博士|学术|科研成果|arXiv|课题|算法|模型训练|数据集"
DEVELOPER_RE = "GitHub|github|开源|代码|开发者|框架|部署|SDK|产品原型|独立开发|Demo|demo|插件|工具链"

# 候选池：全部来自现有真实表，不物化、不复制企业与人物记录。
_POOL_CTE = """
WITH pool AS (
 SELECT
   'company'::text                         AS target_type,
   c.id::text                              AS entity_id,
   c.name                                  AS object_name,
   'A_ESTABLISHED'::text                   AS object_category,
   COALESCE(
     NULLIF(ecc.primary_sector,'PRIMARY_SECTOR_PENDING'),
     NULLIF(CASE WHEN cpc.primary_sector='PRIMARY_SECTOR_PENDING' THEN NULL ELSE cpc.primary_sector END,''),
     c.sector
   )                                        AS primary_sector,
   c.identity_status                        AS verification,
   c.status                                 AS source_status,
   COALESCE((SELECT jsonb_agg(DISTINCT m.note_id) FROM note_company_mentions m
             WHERE m.company_id=c.id),'[]'::jsonb) AS note_ids,
   (SELECT count(*)::int FROM note_company_mentions m WHERE m.company_id=c.id) AS evidence_count,
   cpc.profile->'fields'->'core_business'  AS core_business,
   cpc.profile->'fields'->'core_products'  AS core_products,
   cpc.profile->'fields'->'core_technology' AS core_technology,
   (SELECT min(n.collected_at) FROM note_company_mentions m
      JOIN raw_notes n ON n.note_id=m.note_id WHERE m.company_id=c.id) AS first_discovered_at,
   (SELECT n.original_url FROM note_company_mentions m
      JOIN raw_notes n ON n.note_id=m.note_id WHERE m.company_id=c.id
      ORDER BY n.collected_at DESC NULLS LAST LIMIT 1) AS source_url,
   (SELECT string_agg(DISTINCT p2.name, ', ') FROM entity_person_companies epc
      JOIN entity_people p2 ON p2.person_id=epc.person_id WHERE epc.company_id=c.id) AS related_name,
   sr.author_id     AS source_account_id,
   sr.author_name   AS source_account_name,
   sr.note_count    AS source_account_notes,
   (SELECT count(DISTINCT n3.payload->>'author_id')
      FROM note_company_mentions m3 JOIN raw_notes n3 ON n3.note_id=m3.note_id
      WHERE m3.company_id=c.id AND coalesce(n3.payload->>'author_id','')<>'') AS source_account_count
 FROM companies c
 LEFT JOIN entity_company_classifications ecc ON ecc.company_id=c.id
 LEFT JOIN company_profile_current cpc        ON cpc.company_id=c.id
 -- 来源账号：直接取来源笔记自身的作者字段（确定性出处，不是名称相似度猜测）
 LEFT JOIN LATERAL (
   SELECT n2.payload->>'author_id'       AS author_id,
          n2.payload->>'author_nickname' AS author_name,
          count(*)::int                  AS note_count
   FROM note_company_mentions m2 JOIN raw_notes n2 ON n2.note_id=m2.note_id
   WHERE m2.company_id=c.id AND coalesce(n2.payload->>'author_id','')<>''
   GROUP BY 1,2 ORDER BY count(*) DESC, 1 LIMIT 1
 ) sr ON true
 WHERE c.merged_into IS NULL
   AND c.status NOT IN ('extraction_rejected','non_company','identity_review_required','merged')

 UNION ALL

 SELECT
   'person'::text,
   p.person_id::text,
   p.name,
   CASE
     WHEN p.startup_status='FOUNDER_CONFIRMED' THEN 'UNCLASSIFIED'
     WHEN EXISTS (
       SELECT 1 FROM entity_person_sources s JOIN raw_notes n ON n.note_id=s.note_id
       WHERE s.person_id=p.person_id
         AND (coalesce(n.payload->>'title','')||' '||coalesce(n.body,'')) ~ %s
     ) THEN 'RESEARCHER'
     WHEN EXISTS (
       SELECT 1 FROM entity_person_sources s JOIN raw_notes n ON n.note_id=s.note_id
       WHERE s.person_id=p.person_id
         AND (coalesce(n.payload->>'title','')||' '||coalesce(n.body,'')) ~ %s
     ) THEN 'DEVELOPER'
     ELSE 'B_POTENTIAL_FOUNDER'
   END,
   NULL::text,
   p.startup_status,
   p.startup_status,
   COALESCE((SELECT jsonb_agg(DISTINCT s.note_id) FROM entity_person_sources s
             WHERE s.person_id=p.person_id),'[]'::jsonb),
   (SELECT count(*)::int FROM entity_person_sources s WHERE s.person_id=p.person_id),
   p.data->'fields',
   NULL::jsonb,
   NULL::jsonb,
   (SELECT min(n.collected_at) FROM entity_person_sources s
      JOIN raw_notes n ON n.note_id=s.note_id WHERE s.person_id=p.person_id),
   (SELECT n.original_url FROM entity_person_sources s
      JOIN raw_notes n ON n.note_id=s.note_id WHERE s.person_id=p.person_id
      ORDER BY n.collected_at DESC NULLS LAST LIMIT 1),
   (SELECT string_agg(DISTINCT c2.name, ', ') FROM entity_person_companies epc
      JOIN companies c2 ON c2.id=epc.company_id WHERE epc.person_id=p.person_id),
   sr.author_id     AS source_account_id,
   sr.author_name   AS source_account_name,
   sr.note_count    AS source_account_notes,
   (SELECT count(DISTINCT n3.payload->>'author_id')
      FROM entity_person_sources s3 JOIN raw_notes n3 ON n3.note_id=s3.note_id
      WHERE s3.person_id=p.person_id AND coalesce(n3.payload->>'author_id','')<>'') AS source_account_count
 FROM entity_people p
 -- 来源账号：直接取来源笔记自身的作者字段（确定性出处，不是名称相似度猜测）
 LEFT JOIN LATERAL (
   SELECT n2.payload->>'author_id'       AS author_id,
          n2.payload->>'author_nickname' AS author_name,
          count(*)::int                  AS note_count
   FROM entity_person_sources s2 JOIN raw_notes n2 ON n2.note_id=s2.note_id
   WHERE s2.person_id=p.person_id AND coalesce(n2.payload->>'author_id','')<>''
   GROUP BY 1,2 ORDER BY count(*) DESC, 1 LIMIT 1
 ) sr ON true
 WHERE p.merged_into IS NULL
)
"""


def _ensure():
    global _ensured
    if _ensured:
        return
    with store.db() as c:
        c.execute(SCHEMA_SQL)
    _ensured = True


def _clean(v: Any) -> Any:
    if isinstance(v, dict):
        return {k: _clean(x) for k, x in v.items()}
    if isinstance(v, (list, tuple)):
        return [_clean(x) for x in v]
    if isinstance(v, uuid.UUID):
        return str(v)
    if isinstance(v, datetime):
        return v.isoformat()
    if isinstance(v, Decimal):
        return float(v)
    return v


def _json_dumps(value) -> str:
    return json.dumps(_clean(value), ensure_ascii=False, default=str)


class _DbProxy:
    """psycopg3: Connection.execute() returns a Cursor, but Connection itself
    has no fetchone()/fetchall(). This proxy keeps both call styles working
    while delegating transaction commit/rollback to the real connection."""

    def __init__(self, raw):
        self._raw = raw
        self._cur = None

    def execute(self, *args, **kwargs):
        self._cur = self._raw.execute(*args, **kwargs)
        return self._cur

    def fetchone(self):
        return self._cur.fetchone()

    def fetchall(self):
        return self._cur.fetchall()

    def __enter__(self):
        self._raw.__enter__()
        return self

    def __exit__(self, *exc):
        return self._raw.__exit__(*exc)


def db():
    _ensure()
    return _DbProxy(store.db())


def _pool_row(c, target_type: str, entity_id: str):
    row = c.execute(
        _POOL_CTE + " SELECT * FROM pool WHERE target_type=%s AND entity_id=%s",
        (RESEARCH_RE, DEVELOPER_RE, target_type, entity_id),
    ).fetchone()
    if not row:
        raise HTTPException(404, "对象不存在于现有企业/人物档案中")
    return row


def _history(c, outreach_id, event_type, from_status=None, to_status=None,
             detail=None, actor="operator", note_id=None):
    c.execute(
        """INSERT INTO outreach_history(outreach_id,event_type,from_status,to_status,detail,actor,note_id)
           VALUES(%s,%s,%s,%s,%s,%s,%s)""",
        (outreach_id, event_type, from_status, to_status,
         _json_dumps(detail or {}), actor, note_id),
    )


def _existing_note_ids(c, ids):
    ids = [str(x) for x in (ids or []) if x][:12]
    if not ids:
        return []
    rows = c.execute("SELECT note_id FROM raw_notes WHERE note_id = ANY(%s)", (ids,)).fetchall()
    return [r["note_id"] for r in rows]


def _write_evidence(c, outreach_id, ev_type, note_ids=None, quotes=None,
                    detail=None, message_id=None, source_url=None):
    note_ids = _existing_note_ids(c, note_ids)
    if not note_ids:
        note_ids = [None]
    for i, nid in enumerate(note_ids):
        c.execute(
            """INSERT INTO outreach_evidence(outreach_id,message_id,evidence_type,note_id,quote,source_url,detail)
               VALUES(%s,%s,%s,%s,%s,%s,%s)""",
            (outreach_id, message_id, ev_type, nid,
             (quotes or [None])[i] if i < len(quotes or []) else None,
             source_url, _json_dumps(detail or {})),
        )


def _activate(c, target_type: str, entity_id: str, p=None):
    """幂等：把现有企业/人物登记进触达流程，不创建新的企业或人物记录。
    批量场景可传入已查好的 p，避免重复执行整个候选池查询。"""
    if p is None:
        p = _pool_row(c, target_type, entity_id)
    c.execute(
        """INSERT INTO outreach_targets(
             outreach_id,target_type,entity_id,company_id,person_id,object_category,
             primary_sector,discovery_source,discovery_note_ids,first_discovered_at,owner)
           VALUES(%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)
           ON CONFLICT (target_type,entity_id)
           DO UPDATE SET updated_at=now()
           RETURNING *""",
        (str(uuid.uuid4()), target_type, entity_id,
         entity_id if target_type == "company" else None,
         entity_id if target_type == "person" else None,
         p["object_category"], p["primary_sector"],
         "现有档案：%s / %s 条来源笔记" % (
             "企业主表" if target_type == "company" else "人物主表", p["evidence_count"]),
         _json_dumps(p["note_ids"]), p["first_discovered_at"], None),
    )
    t = c.fetchone()
    exists = c.execute(
        "SELECT count(*) AS n FROM outreach_history WHERE outreach_id=%s AND event_type='DISCOVERED'",
        (t["outreach_id"],),
    ).fetchone()["n"]
    if not exists:
        _history(c, t["outreach_id"], "DISCOVERED", None, "未触达",
                 {"object_name": p["object_name"], "category": p["object_category"],
                  "verification": p["verification"], "source_note_count": p["evidence_count"]})
        _write_evidence(c, t["outreach_id"], "DISCOVERY", p["note_ids"],
                        detail={"object_name": p["object_name"],
                                "verification": p["verification"],
                                "primary_sector": p["primary_sector"],
                                "source_status": p["source_status"]},
                        source_url=p["source_url"])
    return t, p


def _guard(c, t):
    if t["stop_contact"]:
        raise HTTPException(409, "STOP_CONTACT：该对象已标记停止触达，不能再次进入发送队列")
    if t["followup_status"] in ("不再联系", "暂无兴趣"):
        raise HTTPException(409, "STOP_CONTACT：对方已表示不再联系或暂无兴趣")


# ---------------------------------------------------------------------------
# 来源账号自动定位（确定性出处，非名称相似度）
#
# 每条来源笔记的 payload 里都带 author_id / author_nickname，这是笔记自身的
# 出处字段。据此可以确定性地回答「这个条目是从哪个账号看到的」，不需要猜。
#   · 个人库：该人全部来源笔记只出自 1 个账号 → 账号即本人，自动确认。
#   · 企业库：来源账号常是资讯/搬运号，因此只有当账号昵称就是企业名（官方号）
#     时才自动确认；否则标记「来源为媒体号」，不进入发送队列。
# ---------------------------------------------------------------------------

_MEDIA_HINTS = ("日报", "资讯", "动态", "周刊", "速递", "情报", "榜单", "合集",
                "精选", "推荐", "百科", "科普", "新闻", "观察", "社区", "学院",
                "素材", "模板", "教程", "导航", "分享")


def _looks_media(nickname: str) -> bool:
    return any(h in (nickname or "") for h in _MEDIA_HINTS)


def _norm(s):
    s = (s or "").strip().lower()
    for ch in " \t\r\n\u3000()（）[]【】《》<>·-—_|/\\,，.。:：;；'\"“”‘’!！?？":
        s = s.replace(ch, "")
    return s


def _official_verdict(company_name: str, nickname: str):
    """返回 (hit, 说明)。只认「账号昵称就是企业名」这一种官方号形态。"""
    a, b = _norm(company_name), _norm(nickname)
    if not a or not b:
        return False, "来源账号昵称缺失"
    if a == b:
        return True, "来源账号昵称与企业名完全一致"
    if len(a) < 3:
        return False, "企业名过短，无法可靠判定官方号"
    if a in b and len(b) <= len(a) + 6:
        if _looks_media(nickname) and a != b:
            return False, "来源账号昵称包含企业名但带媒体后缀，需人工判断"
        return True, "来源账号昵称包含企业名，长度符合官方号形态"
    if b in a:
        return True, "企业名包含来源账号昵称"
    if a in b:
        return False, "来源账号昵称包含企业名但像个号/复合名，需人工判断"
    return False, "来源账号昵称与企业名无关"


def _resolve_source_account(c, target_type: str, entity_id: str, p,
                            actor="system:来源笔记作者", force=False):
    """把条目的来源账号写进 outreach_targets。幂等；人工指定过的默认不覆盖。"""
    t, _ = _activate(c, target_type, entity_id, p)
    if t["account_match_source"] == "MANUAL" and not force:
        return {"status": t["account_match_status"], "skipped": "人工指定优先，未覆盖",
                "account_name": t["xhs_account_name"], "account_id": t["xhs_account_id"]}

    aid = (p["source_account_id"] or "").strip()
    nick = (p["source_account_name"] or "").strip()
    notes = int(p["source_account_notes"] or 0)
    count = int(p["source_account_count"] or 0)

    if not aid:
        c.execute(
            """UPDATE outreach_targets SET account_match_status='匹配失败',
                 account_match_reason='来源笔记缺少 author_id，无法定位来源账号',
                 source_account_id=NULL,source_account_name=NULL,source_account_notes=NULL,
                 source_account_count=%s,account_match_source='NOTE_AUTHOR_AUTO',
                 updated_at=now() WHERE outreach_id=%s""",
            (count, t["outreach_id"]))
        return {"status": "匹配失败", "reason": "来源笔记缺少 author_id"}

    profile = "https://www.xiaohongshu.com/user/profile/%s" % aid
    base_ev = [
        "来源笔记作者字段：author_id=%s，昵称 @%s" % (aid, nick or "未记录"),
        "该对象 %s 条来源笔记中有 %s 条出自该账号" % (p["evidence_count"] or 0, notes),
        "该对象来源笔记共涉及 %s 个不同作者账号" % count,
    ]

    if target_type == "person":
        if count <= 1:
            status, conf, extra = "已确认", 0.98, "该人物全部来源笔记出自同一账号，账号即本人"
        else:
            status, conf, extra = "候选账号", 0.60, "该人物来源笔记出自多个账号，取发帖最多者作候选"
        source = "NOTE_AUTHOR_AUTO"
    else:
        hit, why = _official_verdict(p["object_name"], nick)
        if hit:
            status = "已确认"
            conf = 0.90 if _norm(p["object_name"]) == _norm(nick) else 0.82
            extra = why
        elif "复合名" in why:
            status, conf, extra = "候选账号", 0.55, why
        else:
            status, conf, extra = "来源为媒体号", 0.0, why
        source = "OFFICIAL_NICKNAME_AUTO"

    ev = base_ev + [extra]
    confirmed = status == "已确认"
    c.execute(
        """UPDATE outreach_targets SET
             source_account_id=%s, source_account_name=%s, source_account_notes=%s,
             source_account_count=%s, account_match_source=%s, account_match_reason=%s,
             xhs_account_id=%s, xhs_account_name=%s, xhs_profile_url=%s,
             account_match_status=%s, account_match_confidence=%s, account_match_evidence=%s,
             account_match_confirmed_at=CASE WHEN %s THEN now() ELSE NULL END,
             account_match_confirmed_by=CASE WHEN %s THEN %s ELSE NULL END,
             updated_at=now()
           WHERE outreach_id=%s RETURNING *""",
        (aid, nick or None, notes, count, source, extra,
         aid, nick or None, profile, status, conf, _json_dumps(ev),
         confirmed, confirmed, actor, t["outreach_id"]),
    )
    row = c.fetchone()
    _write_evidence(c, t["outreach_id"], "ACCOUNT_MATCH", p["note_ids"],
                    quotes=[extra] * min(4, len(p["note_ids"] or []) or 1),
                    detail={"account_id": aid, "account_name": nick, "profile_url": profile,
                            "status": status, "confidence": conf, "source": source,
                            "basis": ev, "note_count": notes, "author_count": count},
                    source_url=profile)
    _history(c, t["outreach_id"], "ACCOUNT_AUTO_RESOLVED",
             t["account_match_status"], status,
             {"account_id": aid, "account_name": nick, "reason": extra,
              "note_count": notes, "author_count": count, "source": source},
             actor=actor)
    return {"status": status, "confidence": conf, "account_id": aid,
            "account_name": nick, "profile_url": profile, "reason": extra,
            "note_count": notes, "author_count": count}


# ---------------------------------------------------------------------------
# 统计与列表
# ---------------------------------------------------------------------------

@router.get("/stats")
def stats():
    with db() as c:
        row = c.execute(_POOL_CTE + """
        , agg AS (
          SELECT
            count(*) FILTER (WHERE p.object_category='A_ESTABLISHED'
              AND (t.outreach_id IS NULL OR t.outreach_status='未触达')
              AND coalesce(t.stop_contact,false)=false)::int AS pending_companies,
            count(*) FILTER (WHERE p.object_category IN ('B_POTENTIAL_FOUNDER','RESEARCHER','DEVELOPER')
              AND (t.outreach_id IS NULL OR t.outreach_status='未触达')
              AND coalesce(t.stop_contact,false)=false)::int AS pending_people,
            count(*) FILTER (WHERE p.object_category='A_ESTABLISHED')::int AS pool_companies,
            count(*) FILTER (WHERE p.object_category IN ('B_POTENTIAL_FOUNDER','RESEARCHER','DEVELOPER'))::int AS pool_people,
            count(*) FILTER (WHERE p.object_category='A_ESTABLISHED' AND p.verification='VERIFIED')::int AS pool_verified
          FROM pool p
          LEFT JOIN outreach_targets t ON t.target_type=p.target_type AND t.entity_id=p.entity_id
        )
        SELECT a.*,
          (SELECT count(*)::int FROM outreach_messages WHERE message_status='待审核') AS pending_review,
          (SELECT count(*)::int FROM outreach_messages WHERE message_status='已发送') AS sent_messages,
          (SELECT count(DISTINCT outreach_id)::int FROM outreach_replies) AS replied_targets,
          (SELECT count(*)::int FROM outreach_targets WHERE followup_status='待跟进' AND NOT stop_contact) AS pending_followup,
          (SELECT count(*)::int FROM outreach_targets WHERE followup_status IN
             ('已交换联系方式','已安排交流','已进入投资跟进') AND NOT stop_contact) AS connected,
          (SELECT count(*)::int FROM outreach_targets) AS registered,
          (SELECT count(*)::int FROM outreach_targets WHERE stop_contact) AS stopped,
          (SELECT count(*)::int FROM outreach_messages) AS messages,
          (SELECT count(*)::int FROM outreach_targets WHERE account_match_status='已确认') AS resolved_accounts,
          (SELECT count(*)::int FROM outreach_targets WHERE account_match_status='来源为媒体号') AS media_accounts,
          (SELECT count(*)::int FROM outreach_targets WHERE account_match_status='已确认' AND target_type='company') AS company_accounts,
          (SELECT count(*)::int FROM outreach_targets WHERE account_match_status='已确认' AND target_type='person') AS person_accounts
        FROM agg a
        """, (RESEARCH_RE, DEVELOPER_RE)).fetchone()
        pending_accounts = (row["registered"] - row["resolved_accounts"] - row["media_accounts"])
        return {
            "account_classes": {
                "company": row["company_accounts"], "person": row["person_accounts"],
                "media": row["media_accounts"], "pending": max(0, pending_accounts),
            },
            "stats": [
                {"key": "pending_companies", "label": "待触达企业", "value": row["pending_companies"]},
                {"key": "pending_people", "label": "待触达潜在创业者", "value": row["pending_people"]},
                {"key": "resolved_accounts", "label": "已定位来源账号", "value": row["resolved_accounts"]},
                {"key": "media_accounts", "label": "来源为媒体号", "value": row["media_accounts"]},
                {"key": "pending_review", "label": "待审核消息", "value": row["pending_review"]},
                {"key": "sent_messages", "label": "已发送消息", "value": row["sent_messages"]},
                {"key": "replied_targets", "label": "已回复", "value": row["replied_targets"]},
                {"key": "pending_followup", "label": "待跟进", "value": row["pending_followup"]},
                {"key": "connected", "label": "已建立联系", "value": row["connected"]},
            ],
            "pool": {
                "companies": row["pool_companies"], "people": row["pool_people"],
                "verified_companies": row["pool_verified"], "registered": row["registered"],
                "messages": row["messages"], "stopped": row["stopped"],
            },
            "basis": (
                "全部数字来自本机数据库实时查询。前两项为现有企业/人物档案中尚未进入触达流程或仍为"
                "「未触达」的真实记录；其余为 outreach_messages / outreach_replies / outreach_targets "
                "中的真实流程记录，未做任何模拟填充。"
            ),
        }


# 账号分类：只看来源账号本身的属性，不看是否已进入发送队列。
# 企业号 = 来源账号被判定为官方号；个人号 = 个人库条目确认到本人；
# 媒体号 = 来源是搬运/资讯/社区号；未判定 = 还没定位或候选。
ACCOUNT_CLASSES = {
    "company": "t.account_match_status='已确认' AND p.target_type='company'",
    "person": "t.account_match_status='已确认' AND p.target_type='person'",
    "media": "t.account_match_status='来源为媒体号'",
    "pending": "coalesce(t.account_match_status,'未匹配') NOT IN ('已确认','来源为媒体号')",
}
ACCOUNT_CLASS_LABELS = {
    "company": "企业号", "person": "个人号", "media": "媒体号", "pending": "未判定",
}


@router.get("/targets")
def targets(
    category: str = "", status: str = "", q: str = "", account_class: str = "",
    sort: str = "evidence", page: int = 1, page_size: int = 30,
):
    if category and category not in CATEGORY_LABELS:
        raise HTTPException(400, "未知对象类型")
    if status and status not in STATUS_FILTERS:
        raise HTTPException(400, "未知触达状态")
    if account_class and account_class not in ACCOUNT_CLASSES:
        raise HTTPException(400, "未知账号分类")
    if sort not in SORTS:
        raise HTTPException(400, "未知排序方式")
    page = max(1, min(page, 10000))
    page_size = max(1, min(page_size, 100))
    where, params = [], [RESEARCH_RE, DEVELOPER_RE]
    if category:
        where.append("p.object_category=%s")
        params.append(category)
    if status:
        where.append(STATUS_FILTERS[status])
    if account_class:
        where.append(ACCOUNT_CLASSES[account_class])
    if q.strip():
        where.append("(p.object_name ILIKE %s OR coalesce(p.primary_sector,'') ILIKE %s "
                     "OR coalesce(t.xhs_account_name,'') ILIKE %s)")
        like = "%" + q.strip() + "%"
        params.extend([like, like, like])
    sql = _POOL_CTE + """
    SELECT p.*, t.outreach_id, t.outreach_status, t.followup_status,
           t.account_match_status, t.account_match_confidence, t.xhs_account_id,
           t.xhs_account_name, t.xhs_profile_url, t.owner, t.stop_contact,
           t.last_outreach_at, t.contact_info, t.account_match_reason, t.account_match_source,
           lm.message_status AS latest_message_status, lm.message_id AS latest_message_id,
           count(*) OVER() AS total_count
    FROM pool p
    LEFT JOIN outreach_targets t ON t.target_type=p.target_type AND t.entity_id=p.entity_id
    LEFT JOIN LATERAL (
      SELECT message_id,message_status FROM outreach_messages
      WHERE outreach_id=t.outreach_id ORDER BY created_at DESC LIMIT 1
    ) lm ON true
    """ + (" WHERE " + " AND ".join(where) if where else "") + """
    ORDER BY """ + SORTS[sort] + """
    LIMIT %s OFFSET %s
    """
    params.extend([page_size, (page - 1) * page_size])
    with db() as c:
        rows = c.execute(sql, tuple(params)).fetchall()
    total = rows[0]["total_count"] if rows else 0
    items = []
    for r in rows:
        d = _clean(dict(r))
        d.pop("total_count", None)
        d["category_label"] = CATEGORY_LABELS.get(d["object_category"], d["object_category"])
        d["outreach_status"] = d["outreach_status"] or "未触达"
        d["followup_status"] = d["followup_status"] or "未触达"
        d["account_match_status"] = d["account_match_status"] or "未匹配"
        d["account_class"] = (
            "company" if d["account_match_status"] == "已确认" and d["target_type"] == "company"
            else "person" if d["account_match_status"] == "已确认" and d["target_type"] == "person"
            else "media" if d["account_match_status"] == "来源为媒体号" else "pending")
        d["message_status"] = d["latest_message_status"] or "待生成"
        d["account_class_label"] = ACCOUNT_CLASS_LABELS.get(d["account_class"], "未判定")
        d["discovery_source"] = "%s · %s 条来源笔记" % (
            "企业主表" if d["target_type"] == "company" else "人物主表", d["evidence_count"])
        d["registered"] = bool(d["outreach_id"])
        items.append(d)
    return {"items": items, "total": total, "page": page, "page_size": page_size,
            "category": category, "status": status, "q": q, "sort": sort,
            "account_class": account_class,
            "account_class_options": [{"key": k, "label": v} for k, v in ACCOUNT_CLASS_LABELS.items()]}


@router.get("/target/{target_type}/{entity_id}")
def target_detail(target_type: str, entity_id: str):
    if target_type not in ("company", "person"):
        raise HTTPException(400, "未知对象类型")
    with db() as c:
        p = _pool_row(c, target_type, entity_id)
        t = c.execute(
            "SELECT * FROM outreach_targets WHERE target_type=%s AND entity_id=%s",
            (target_type, entity_id),
        ).fetchone()
        if not t:
            return _clean({
                "pool": dict(p), "target": None, "eligibility": _eligibility(c, p),
                "evidence": _discovery_evidence(c, p), "messages": [], "replies": [],
                "history": [], "account_evidence": [],
            })
        oid = t["outreach_id"]
        msgs = c.execute(
            "SELECT * FROM outreach_messages WHERE outreach_id=%s ORDER BY created_at DESC", (oid,)
        ).fetchall()
        replies = c.execute(
            "SELECT * FROM outreach_replies WHERE outreach_id=%s ORDER BY created_at DESC", (oid,)
        ).fetchall()
        hist = c.execute(
            "SELECT * FROM outreach_history WHERE outreach_id=%s ORDER BY created_at DESC, id DESC LIMIT 200",
            (oid,),
        ).fetchall()
        ev = c.execute(
            """SELECT e.*, n.original_url, n.payload->>'title' AS note_title
               FROM outreach_evidence e LEFT JOIN raw_notes n ON n.note_id=e.note_id
               WHERE e.outreach_id=%s ORDER BY e.created_at DESC, e.id DESC LIMIT 200""",
            (oid,),
        ).fetchall()
        return _clean({
            "pool": dict(p), "target": dict(t), "eligibility": _eligibility(c, p, t),
            "evidence": _discovery_evidence(c, p), "messages": [dict(x) for x in msgs],
            "replies": [dict(x) for x in replies], "history": [dict(x) for x in hist],
            "account_evidence": [dict(x) for x in ev if x["evidence_type"] == "ACCOUNT_MATCH"],
        })


def _discovery_evidence(c, p):
    """返回可核查的原始证据摘录（来自 evidence_records / 来源笔记）。"""
    ids = list(p["note_ids"] or [])[:8]
    if not ids:
        return []
    rows = c.execute(
        """SELECT e.id, e.note_id, e.quote, e.verification_status, e.confidence,
                  n.original_url, n.payload->>'title' AS note_title, n.collected_at
           FROM evidence_records e LEFT JOIN raw_notes n ON n.note_id=e.note_id
           WHERE e.note_id = ANY(%s) ORDER BY e.confidence DESC NULLS LAST LIMIT 12""",
        (ids,),
    ).fetchall()
    if not rows:
        rows = c.execute(
            """SELECT NULL::uuid AS id, n.note_id, left(coalesce(n.body,''),220) AS quote,
                      n.body_status AS verification_status, NULL::numeric AS confidence,
                      n.original_url, n.payload->>'title' AS note_title, n.collected_at
               FROM raw_notes n WHERE n.note_id = ANY(%s) LIMIT 8""",
            (ids,),
        ).fetchall()
    return _clean([dict(x) for x in rows])


def _eligibility(c, p, t=None):
    """A/B 类准入条件逐项检查，结论来自现有真实字段。"""
    company = p["target_type"] == "company"
    if company:
        cb = p["core_business"]
        has_business = bool(cb) and cb not in ("null", None) and str(cb).strip() not in ("", "null")
        checks = [
            {"key": "verified", "label": "企业主体已核实",
             "ok": p["verification"] == "VERIFIED",
             "detail": "companies.identity_status = %s" % (p["verification"] or "NULL")},
            {"key": "business", "label": "主营业务已提取",
             "ok": has_business,
             "detail": "company_profile_current.fields.core_business %s" % ("有值" if has_business else "缺失")},
            {"key": "ai_sector", "label": "已确认属于 AI 相关领域",
             "ok": bool(p["primary_sector"]) and "PENDING" not in str(p["primary_sector"]),
             "detail": "主赛道 = %s" % (p["primary_sector"] or "未归类")},
            {"key": "account", "label": "公开账号或联系人账号已确认",
             "ok": bool(t) and t["account_match_status"] == "已确认",
             "detail": "账号匹配状态 = %s" % ((t or {}).get("account_match_status") or "未匹配")},
        ]
    else:
        checks = [
            {"key": "identity", "label": "个人身份或账号已合理匹配",
             "ok": bool(t) and t["account_match_status"] == "已确认",
             "detail": "账号匹配状态 = %s" % ((t or {}).get("account_match_status") or "未匹配")},
            {"key": "output", "label": "具有公开技术/研究/产品成果",
             "ok": (p["evidence_count"] or 0) > 0,
             "detail": "来源笔记 %s 条" % (p["evidence_count"] or 0)},
            {"key": "no_company", "label": "尚未确认成立对应企业",
             "ok": p["source_status"] != "FOUNDER_CONFIRMED",
             "detail": "entity_people.startup_status = %s" % (p["source_status"] or "NULL")},
        ]
    return {"checks": checks,
            "eligible": all(x["ok"] for x in checks),
            "gaps": [x["label"] for x in checks if not x["ok"]],
            "template_type": "A_INVEST" if company else "B_FOUNDER"}


# ---------------------------------------------------------------------------
# 对象登记与账号匹配
# ---------------------------------------------------------------------------

class KeyBody(BaseModel):
    target_type: str
    entity_id: str


class MatchBody(KeyBody):
    xhs_account_id: str = ""
    xhs_account_name: str = ""
    xhs_profile_url: str = ""
    confidence: float = Field(default=0.0, ge=0.0, le=1.0)
    evidence: list[str] = Field(default_factory=list)
    note_ids: list[str] = Field(default_factory=list)
    submitted_by: str = "operator"


class ReviewBody(KeyBody):
    decision: str  # confirm | reject
    reviewer: str = "operator"
    note: str = ""


@router.post("/target/{target_type}/{entity_id}/activate")
def activate(target_type: str, entity_id: str):
    with db() as c:
        t, p = _activate(c, target_type, entity_id)
        return _clean({"target": dict(t), "object_name": p["object_name"]})


def _safe_profile_url(url: str):
    """只接受小红书官方主页链接，避免开放重定向与外部任意地址。"""
    from urllib.parse import urlsplit
    u = (url or "").strip()
    if not u:
        return ""
    try:
        x = urlsplit(u)
    except ValueError:
        raise HTTPException(400, "主页链接格式不正确")
    if x.scheme != "https" or not x.hostname or not (
        x.hostname == "xiaohongshu.com" or x.hostname.endswith(".xiaohongshu.com")
        or x.hostname == "xhslink.com"
    ):
        raise HTTPException(400, "主页链接必须是 https 的小红书官方域名")
    return u


@router.post("/target/{target_type}/{entity_id}/account-match")
def account_match(target_type: str, entity_id: str, body: MatchBody):
    if body.target_type != target_type or body.entity_id != entity_id:
        raise HTTPException(400, "路径与请求体对象不一致")
    url = _safe_profile_url(body.xhs_profile_url)
    ev = [x.strip() for x in body.evidence if x and x.strip()]
    conf = float(body.confidence)
    # 证据不足或置信度偏低一律进入人工审核；禁止仅凭名称相似度自动认定。
    status = "待人工核实"
    if len(ev) < 2 or conf < 0.75 or not body.xhs_account_name.strip():
        status = "待人工核实"
    elif conf >= 0.75 and len(ev) >= 2:
        status = "待人工核实"  # 即便证据充分，归属仍须人工确认
    with db() as c:
        t, p = _activate(c, target_type, entity_id)
        _guard(c, t)
        c.execute(
            """UPDATE outreach_targets SET xhs_account_id=%s,xhs_account_name=%s,
                 xhs_profile_url=%s,account_match_status=%s,account_match_confidence=%s,
                 account_match_evidence=%s,account_match_confirmed_at=NULL,
                 account_match_confirmed_by=NULL,account_match_source='MANUAL',
                 account_match_reason='人工提交线索，待核实',updated_at=now()
               WHERE outreach_id=%s RETURNING *""",
            (body.xhs_account_id.strip() or None, body.xhs_account_name.strip() or None,
             url or None, status, conf, _json_dumps(ev), t["outreach_id"]),
        )
        n = c.fetchone()
        _write_evidence(c, t["outreach_id"], "ACCOUNT_MATCH", body.note_ids,
                        quotes=ev[:6] or None,
                        detail={"account_name": body.xhs_account_name, "profile_url": url,
                                "confidence": conf, "submitted_by": body.submitted_by,
                                "basis": ev, "auto_status": status},
                        source_url=url or None)
        _history(c, t["outreach_id"], "ACCOUNT_MATCH_SUBMITTED",
                 t["account_match_status"], status,
                 {"account_name": body.xhs_account_name, "confidence": conf,
                  "evidence_count": len(ev), "submitted_by": body.submitted_by},
                 actor=body.submitted_by)
        return _clean({"target": dict(n),
                       "notice": "账号归属需人工核实；系统不会仅凭名称相似度自动认定。"})


@router.post("/target/{target_type}/{entity_id}/account-review")
def account_review(target_type: str, entity_id: str, body: ReviewBody):
    if body.decision not in ("confirm", "reject"):
        raise HTTPException(400, "decision 需为 confirm 或 reject")
    with db() as c:
        t, p = _activate(c, target_type, entity_id)
        new = "已确认" if body.decision == "confirm" else "匹配失败"
        ev = t["account_match_evidence"] or []
        if body.decision == "confirm" and (len(ev) < 1 or float(t["account_match_confidence"] or 0) < 0.5):
            raise HTTPException(409, "证据不足，无法确认账号归属：请补充至少 1 条依据并给出不低于 0.5 的置信度")
        c.execute(
            """UPDATE outreach_targets SET account_match_status=%s,
                 account_match_confirmed_at=CASE WHEN %s='confirm' THEN now() ELSE NULL END,
                 account_match_confirmed_by=%s,updated_at=now()
               WHERE outreach_id=%s RETURNING *""",
            (new, body.decision, body.reviewer, t["outreach_id"]),
        )
        n = c.fetchone()
        _history(c, t["outreach_id"], "ACCOUNT_MATCH_REVIEW",
                 t["account_match_status"], new,
                 {"reviewer": body.reviewer, "note": body.note,
                  "evidence_count": len(ev)}, actor=body.reviewer)
        return _clean({"target": dict(n)})


# ---------------------------------------------------------------------------
# 来源账号自动定位：单条 + 批量
# ---------------------------------------------------------------------------

class ResolveBody(BaseModel):
    target_type: str = ""      # 空 = 企业与人物都跑
    category: str = ""         # 空 = 全部类型
    limit: int = 300
    force: bool = False        # 覆盖人工指定的账号
    operator: str = "operator"


@router.post("/target/{target_type}/{entity_id}/resolve-account")
def resolve_account_one(target_type: str, entity_id: str, force: bool = False):
    if target_type not in ("company", "person"):
        raise HTTPException(400, "未知对象类型")
    with db() as c:
        p = _pool_row(c, target_type, entity_id)
        r = _resolve_source_account(c, target_type, entity_id, p, force=force)
        return _clean(r)


@router.post("/resolve-accounts")
def resolve_accounts(body: ResolveBody):
    """对候选池里来源账号尚未定位的条目批量跑一次确定性定位。"""
    if body.category and body.category not in CATEGORY_LABELS:
        raise HTTPException(400, "未知对象类型")
    if body.target_type and body.target_type not in ("company", "person"):
        raise HTTPException(400, "未知对象类型")
    limit = max(1, min(int(body.limit or 300), 800))
    where, params = ["coalesce(t.stop_contact,false)=false"], [RESEARCH_RE, DEVELOPER_RE]
    if body.target_type:
        where.append("p.target_type=%s")
        params.append(body.target_type)
    if body.category:
        where.append("p.object_category=%s")
        params.append(body.category)
    if not body.force:
        where.append("coalesce(t.account_match_source,'') <> 'MANUAL'")
        where.append("coalesce(t.account_match_status,'未匹配') NOT IN ('已确认','来源为媒体号')")
    sql = _POOL_CTE + """
    SELECT p.* FROM pool p
    LEFT JOIN outreach_targets t ON t.target_type=p.target_type AND t.entity_id=p.entity_id
    WHERE """ + " AND ".join(where) + """
    ORDER BY p.evidence_count DESC, p.object_name
    LIMIT %s
    """
    params.append(limit)
    tally = {"processed": 0, "已确认": 0, "候选账号": 0, "来源为媒体号": 0,
             "匹配失败": 0, "manual_kept": 0}
    samples = []
    with db() as c:
        rows = c.execute(sql, tuple(params)).fetchall()
        for p in rows:
            r = _resolve_source_account(c, p["target_type"], p["entity_id"], p,
                                        actor=body.operator, force=body.force)
            tally["processed"] += 1
            if r.get("skipped"):
                tally["manual_kept"] += 1
            elif r["status"] in tally:
                tally[r["status"]] += 1
            if len(samples) < 40:
                samples.append({"object_name": p["object_name"],
                                "target_type": p["target_type"],
                                "account_name": r.get("account_name"),
                                "status": r["status"], "reason": r.get("reason")})
        return _clean({"tally": tally, "samples": samples,
                       "notice": "定位依据是来源笔记自带的 author_id，不是名称相似度；"
                                 "企业库只有官方号会被自动确认。"})


# ---------------------------------------------------------------------------
# 发送账号：接入一个真实登录的小红书账号
# ---------------------------------------------------------------------------

class SenderSettings(BaseModel):
    auto_send: bool | None = None
    daily_limit: int | None = None
    min_interval_sec: int | None = None
    note: str | None = None


class LaunchBody(BaseModel):
    wait_sec: int = 35


def _active_sender(c):
    return c.execute(
        "SELECT * FROM outreach_sender_accounts WHERE is_active ORDER BY bound_at DESC LIMIT 1"
    ).fetchone()


def _quota(c, acc, interval=None):
    if not acc:
        return {"ready": False, "code": "NO_SENDER", "detail": "尚未接入发送账号"}
    used = c.execute(
        """SELECT count(*)::int AS n FROM outreach_messages
           WHERE send_result LIKE 'agent_browser%' AND sent_at >= date_trunc('day', now())"""
    ).fetchone()["n"]
    limit = int(acc["daily_limit"] or 20)
    gap_sec = int(interval if interval is not None else (acc["min_interval_sec"] or 120))
    wait = 0
    if acc["last_send_at"]:
        gap = c.execute(
            "SELECT greatest(0, ceil(extract(epoch from (%s::timestamptz + make_interval(secs=>%s) - now()))))::int AS w",
            (acc["last_send_at"], gap_sec),
        ).fetchone()["w"]
        wait = int(gap or 0)
    return {"ready": True, "used_today": used, "daily_limit": limit,
            "remaining": max(0, limit - used), "wait_seconds": wait,
            "auto_send": bool(acc["auto_send"]),
            "account_id": acc["account_id"], "nickname": acc["nickname"],
            "status": acc["status"], "status_detail": acc["status_detail"],
            "min_interval_sec": int(acc["min_interval_sec"] or 120),
            "effective_interval_sec": gap_sec}


@router.get("/sender")
def get_sender():
    with db() as c:
        acc = _active_sender(c)
        q = _quota(c, acc)
        return _clean({
            "sender": dict(acc) if acc else None, "quota": q,
            "browser": {"endpoint": "http://127.0.0.1:9228",
                        "howto": "点「发送结构化信息」或「接入当前登录账号」时系统会自动拉起专用浏览器"
                                 "（沿用原 profile 的登录状态）；第一次需要在弹出的窗口里登录小红书一次。"
                                 "系统不读取任何 Cookie。"},
        })


@router.post("/sender/probe")
def probe_sender(body: LaunchBody | None = None, launch: bool = True):
    """探测专用浏览器当前登录的账号，不写库。浏览器没开时默认先自动拉起。"""
    import outreach_sender as snd
    r = snd.wait_login(wait_sec=20, auto_launch=launch)
    return _clean(r)


@router.post("/sender/launch")
def launch_sender(body: LaunchBody | None = None):
    """点击发送前调用：专用浏览器没开就自动拉起，再探测登录态。

    只拉起浏览器进程（复用原 profile 的登录状态），不读不存任何凭据。
    浏览器起来了但没登录时，把窗口提到最前让用户登录一次。
    """
    import outreach_sender as snd
    wait = 35 if body is None else max(5, min(90, int(body.wait_sec or 35)))
    b = snd.ensure_browser(wait_sec=wait)
    r = snd.wait_login(wait_sec=min(25, wait)) if b.get("ready") else snd.probe_login()
    r["browser"] = b
    if r.get("ok"):
        r["notice"] = ("专用浏览器%s，发送账号 @%s 已就绪。"
                       % ("已自动拉起" if b.get("launched") else "已在运行",
                          r.get("nickname") or r.get("account_id")))
    elif b.get("ready"):
        snd.bring_to_front()
        r["status"] = "login_required"
        r["detail"] = ("专用浏览器已打开（%s），但里面没有已登录的小红书页面。"
                       "请在弹出的浏览器窗口里登录一次，然后重新点「发送结构化信息」。"
                       % ("刚自动拉起" if b.get("launched") else "此前已在运行"))
    else:
        r["detail"] = b.get("detail") or "专用浏览器拉起失败"
    return _clean(r)


@router.post("/sender/bind")
def bind_sender(body: SenderSettings | None = None):
    """把专用浏览器当前登录的账号登记为发送账号（同时失效旧账号）。"""
    import outreach_sender as snd
    r = snd.wait_login(wait_sec=20, auto_launch=True)
    if not r.get("ok"):
        raise HTTPException(409, "%s：%s" % (r.get("status", "PROBE_FAILED").upper(),
                                            r.get("detail") or "未探测到登录态"))
    with db() as c:
        c.execute("UPDATE outreach_sender_accounts SET is_active=false WHERE is_active")
        c.execute(
            """INSERT INTO outreach_sender_accounts(
                 account_id,nickname,profile_url,is_active,auto_send,daily_limit,
                 min_interval_sec,status,status_detail,bound_at,last_checked_at,note)
               VALUES(%s,%s,%s,true,%s,%s,%s,'ready',%s,now(),now(),%s)
               ON CONFLICT (account_id) DO UPDATE SET
                 nickname=EXCLUDED.nickname, profile_url=EXCLUDED.profile_url,
                 is_active=true, status='ready', status_detail=EXCLUDED.status_detail,
                 last_checked_at=now(), bound_at=now()
               RETURNING *""",
            (r["account_id"], r["nickname"] or r["account_id"], r["profile_url"],
             True if body is None or body.auto_send is None else body.auto_send,
             20 if body is None or body.daily_limit is None else max(1, body.daily_limit),
             120 if body is None or body.min_interval_sec is None else max(30, body.min_interval_sec),
             r.get("detail"), (body.note if body else None)),
        )
        acc = c.fetchone()
        return _clean({"sender": dict(acc),
                       "notice": "已接入发送账号 @%s。发送只在这个专用浏览器里进行，"
                                 "不保存 Cookie。旧账号已失效。" % (r["nickname"] or r["account_id"])})


@router.post("/sender/settings")
def sender_settings(body: SenderSettings):
    with db() as c:
        acc = _active_sender(c)
        if not acc:
            raise HTTPException(409, "尚未接入发送账号")
        c.execute(
            """UPDATE outreach_sender_accounts SET
                 auto_send=coalesce(%s,auto_send),
                 daily_limit=coalesce(%s,daily_limit),
                 min_interval_sec=coalesce(%s,min_interval_sec),
                 note=coalesce(%s,note)
               WHERE account_id=%s RETURNING *""",
            (body.auto_send, (max(1, body.daily_limit) if body.daily_limit is not None else None),
             (max(30, body.min_interval_sec) if body.min_interval_sec is not None else None),
             body.note, acc["account_id"]),
        )
        return _clean({"sender": dict(c.fetchone())})


# ---------------------------------------------------------------------------
# 全自动发送（CDP 驱动专用浏览器）
# ---------------------------------------------------------------------------

class SendAction(BaseModel):
    operator: str = "agent_browser"


def _send_precheck(c, message_id, interval=None):
    m = c.execute("SELECT * FROM outreach_messages WHERE message_id=%s", (message_id,)).fetchone()
    if not m:
        raise HTTPException(404, "消息不存在")
    if m["message_status"] != "已通过审核":
        raise HTTPException(409, "只有「已通过审核」的消息才能自动发送（当前 %s）" % m["message_status"])
    t = c.execute("SELECT * FROM outreach_targets WHERE outreach_id=%s",
                  (m["outreach_id"],)).fetchone()
    _guard(c, t)
    if t["account_match_status"] != "已确认":
        raise HTTPException(409, "账号归属未确认（%s），不发送：%s"
                                 % (t["account_match_status"], t["account_match_reason"] or ""))
    if not t["source_account_id"]:
        raise HTTPException(409, "缺少来源账号 id，不发送")
    acc = _active_sender(c)
    if not acc:
        raise HTTPException(409, "NO_SENDER：尚未接入发送账号")
    if not acc["auto_send"]:
        raise HTTPException(409, "AUTO_SEND_DISABLED：发送账号的自动发送开关是关闭的")
    q = _quota(c, acc, interval)
    if q["remaining"] <= 0:
        raise HTTPException(429, "DAILY_LIMIT：今日已达上限 %s 条" % q["daily_limit"])
    if q["wait_seconds"] > 0:
        raise HTTPException(429, "RATE_LIMITED：距上一条不足 %s 秒，还需等待 %s 秒"
                                 % (q["effective_interval_sec"], q["wait_seconds"]))
    return m, t, acc


def _record_sent(c, m, t, acc, result):
    c.execute(
        """UPDATE outreach_messages SET message_status='已发送',sent_at=now(),
             send_result=%s,send_confirmed_by=%s,followup_status='已发送'
           WHERE message_id=%s""",
        (result, "agent_browser", m["message_id"]),
    )
    c.execute(
        """UPDATE outreach_targets SET outreach_status='已发送',followup_status='已发送',
             last_outreach_at=now(),updated_at=now() WHERE outreach_id=%s""",
        (m["outreach_id"],),
    )
    c.execute("UPDATE outreach_sender_accounts SET last_send_at=now() WHERE account_id=%s",
              (acc["account_id"],))
    _history(c, m["outreach_id"], "SEND_AUTO_BROWSER", "已通过审核", "已发送",
             {"message_id": str(m["message_id"]), "sender": acc["nickname"],
              "target_account": t["xhs_account_name"], "result": result},
             actor="agent_browser")


def _record_failed(c, m, t, acc, code, detail):
    c.execute(
        """UPDATE outreach_messages SET message_status='发送失败',send_result=%s,
             send_confirmed_by='agent_browser' WHERE message_id=%s""",
        ("agent_browser_failed：%s %s" % (code, detail or ""), m["message_id"]),
    )
    c.execute("""UPDATE outreach_targets SET outreach_status='待跟进',followup_status='待跟进',
                 updated_at=now() WHERE outreach_id=%s""", (m["outreach_id"],))
    _history(c, m["outreach_id"], "SEND_AUTO_FAILED", "已通过审核", "发送失败",
             {"message_id": str(m["message_id"]), "code": code, "detail": detail,
              "target_account": t["xhs_account_name"],
              "sender": (acc or {}).get("nickname")}, actor="agent_browser")


@router.post("/message/{message_id}/send-auto")
def send_auto(message_id: str, body: SendAction, interval_sec: int | None = None):
    """全自动发送：驱动本机专用 Chrome 打开对方私信并发送，会话内校验后回写。"""
    import outreach_sender as snd
    with db() as c:
        m, t, acc = _send_precheck(c, message_id, interval_sec)
        payload = {"account_id": t["source_account_id"], "text": m["message_content"],
                   "target": t["xhs_account_name"], "message_id": str(m["message_id"]),
                   "sender": acc["nickname"]}
    try:
        r = snd.send_dm(payload["account_id"], payload["text"])
    except snd.SendBlocked as exc:
        with db() as c:
            m2 = c.execute("SELECT * FROM outreach_messages WHERE message_id=%s",
                           (message_id,)).fetchone()
            t2 = c.execute("SELECT * FROM outreach_targets WHERE outreach_id=%s",
                           (m2["outreach_id"],)).fetchone()
            acc2 = _active_sender(c)
            _record_failed(c, m2, t2, acc2, exc.code, exc.detail)
        raise HTTPException(502, "%s：%s" % (exc.code, exc.detail or "发送失败"))
    except Exception as exc:
        # 脚本层异常（选择器报错、CDP 断链等）也必须落成失败记录，
        # 否则消息会永远卡在「已通过审核」，前端只看到「跳过」。
        with db() as c:
            m2 = c.execute("SELECT * FROM outreach_messages WHERE message_id=%s",
                           (message_id,)).fetchone()
            t2 = c.execute("SELECT * FROM outreach_targets WHERE outreach_id=%s",
                           (m2["outreach_id"],)).fetchone()
            acc2 = _active_sender(c)
            _record_failed(c, m2, t2, acc2, "SEND_ERROR",
                           ("%s: %s" % (type(exc).__name__, str(exc)))[:160])
        raise HTTPException(502, "SEND_ERROR：%s" % str(exc)[:160])
    result = "agent_browser：已由发送账号 @%s 在专用浏览器内向 @%s 发送，并在会话内校验到该消息（%s 字）" % (
        payload["sender"], r.get("target_nickname") or payload["target"], r.get("chars", 0))
    with db() as c:
        m2 = c.execute("SELECT * FROM outreach_messages WHERE message_id=%s",
                       (message_id,)).fetchone()
        t2 = c.execute("SELECT * FROM outreach_targets WHERE outreach_id=%s",
                       (m2["outreach_id"],)).fetchone()
        acc2 = _active_sender(c)
        _record_sent(c, m2, t2, acc2, result)
        return _clean({"result": result, "sender_steps": r.get("steps"),
                       "target_nickname": r.get("target_nickname"),
                       "notice": "已自动发送并回写「已发送」。"})


@router.post("/send-next")
def send_next(body: SendAction | None = None):
    """发送队列：取队首一条已通过审核的消息自动发送。供前端循环调用。"""
    import outreach_sender as snd
    with db() as c:
        acc = _active_sender(c)
        if not acc:
            raise HTTPException(409, "NO_SENDER：尚未接入发送账号")
        q = _quota(c, acc)
        if q["remaining"] <= 0:
            raise HTTPException(429, "DAILY_LIMIT：今日已达上限 %s 条" % q["daily_limit"])
        if q["wait_seconds"] > 0:
            raise HTTPException(429, "RATE_LIMITED：还需等待 %s 秒" % q["wait_seconds"])
        row = c.execute(
            """SELECT m.message_id FROM outreach_messages m
               JOIN outreach_targets t ON t.outreach_id=m.outreach_id
               WHERE m.message_status='已通过审核'
                 AND t.account_match_status='已确认'
                 AND coalesce(t.stop_contact,false)=false
                 AND coalesce(t.source_account_id,'')<>''
               ORDER BY m.created_at LIMIT 1""").fetchone()
        if not row:
            return {"sent": False, "code": "QUEUE_EMPTY",
                    "notice": "队列里没有「已通过审核 + 账号已确认」的消息。",
                    "quota": q}
        mid = str(row["message_id"])
    try:
        r = send_auto(mid, body or SendAction())
        return {"sent": True, "message_id": mid, "result": r, "notice": "已发送 1 条。"}
    except HTTPException as exc:
        return {"sent": False, "message_id": mid, "code": str(exc.detail)[:60],
                "notice": str(exc.detail)}


# ---------------------------------------------------------------------------
# 结构化信息直发：勾选对象 → 一键发送固定文案
#   跳过「逐条模板生成 + 人工审核」，入队即视为已通过（因为是固定对外文案）；
#   仍然遵守账号归属已确认 / 停止触达 / 日上限 / 条间间隔四项硬约束。
# ---------------------------------------------------------------------------

STRUCTURED_MIN_INTERVAL = 20          # 批量发送允许的最短条间隔（秒）
STRUCTURED_MAX_INTERVAL = 1800

STRUCTURED_MESSAGE = (
    "您好，我是国方创投的AI投资负责人。我们一直在关注AI领域的创新方向，"
    "对您所专注的赛道非常感兴趣，认为与我们的投资布局有较高的契合度。"
    "想进一步了解您的业务进展、团队情况以及融资规划，也希望能与您探讨潜在的投资合作机会。"
    "不知您近期是否方便安排一次交流？期待您的回复。"
)


class StructuredItem(BaseModel):
    target_type: str
    entity_id: str


class StructuredBody(BaseModel):
    items: list[StructuredItem] = []
    content: str | None = None
    interval_sec: int | None = None
    operator: str = "operator"


class StructuredNextBody(BaseModel):
    batch_id: str
    interval_sec: int | None = None


def _clamp_interval(v, fallback=120):
    try:
        n = int(v) if v is not None else int(fallback)
    except Exception:
        n = 120
    return max(STRUCTURED_MIN_INTERVAL, min(STRUCTURED_MAX_INTERVAL, n))


def _structured_text(content):
    txt = (content or "").strip() or STRUCTURED_MESSAGE
    if len(txt) < 20:
        raise HTTPException(400, "文案过短（至少 20 字）")
    if len(txt) > 900:
        raise HTTPException(400, "文案超过 900 字，小红书私信会截断")
    return txt


def _batch_stat(c, batch_id):
    row = c.execute(
        """SELECT count(*)::int AS total,
                  (count(*) FILTER (WHERE message_status='已发送'))::int AS sent,
                  (count(*) FILTER (WHERE message_status='发送失败'))::int AS failed,
                  (count(*) FILTER (WHERE message_status='已通过审核'))::int AS pending
           FROM outreach_messages
           WHERE message_generation_evidence->>'batch_id'=%s""",
        (batch_id,)).fetchone()
    return {k: int(row[k] or 0) for k in ("total", "sent", "failed", "pending")}


@router.get("/structured/template")
def structured_template():
    """固定结构化文案 + 当前可发数量 + 队列节奏。前端用于确认框与提示。"""
    with db() as c:
        acc = _active_sender(c)
        q = _quota(c, acc)
        ready = c.execute(
            """SELECT count(*)::int AS n FROM outreach_targets
               WHERE account_match_status='已确认'
                 AND coalesce(source_account_id,'')<>''
                 AND coalesce(stop_contact,false)=false
                 AND NOT EXISTS (SELECT 1 FROM outreach_messages m
                                 WHERE m.outreach_id=outreach_targets.outreach_id
                                   AND m.message_status IN ('待审核','已通过审核','已发送'))"""
        ).fetchone()["n"]
        return _clean({"content": STRUCTURED_MESSAGE, "chars": len(STRUCTURED_MESSAGE),
                       "sendable_targets": ready, "quota": q,
                       "interval_floor_sec": STRUCTURED_MIN_INTERVAL})


@router.post("/structured/enqueue")
def structured_enqueue(body: StructuredBody):
    """把勾选对象按固定文案入队（message_status 直接置「已通过审核」）。"""
    text = _structured_text(body.content)
    seen, items = set(), []
    for it in body.items:
        if it.target_type not in ("company", "person"):
            raise HTTPException(400, "未知对象类型：%s" % it.target_type)
        key = (it.target_type, it.entity_id)
        if key in seen:
            continue
        seen.add(key)
        items.append(it)
    if not items:
        raise HTTPException(400, "没有勾选任何对象")
    if len(items) > 50:
        raise HTTPException(400, "单次最多 50 个对象，请分批发送")

    batch_id = str(uuid.uuid4())
    queued, skipped = [], []
    with db() as c:
        acc = _active_sender(c)
        if not acc:
            raise HTTPException(409, "NO_SENDER：尚未接入发送账号")
        if not acc["auto_send"]:
            raise HTTPException(409, "AUTO_SEND_DISABLED：发送账号的自动发送开关是关闭的")
        iv = _clamp_interval(body.interval_sec, acc["min_interval_sec"] or 120)
        for it in items:
            try:
                t, p = _activate(c, it.target_type, it.entity_id)
            except HTTPException as exc:
                skipped.append({"object_name": it.entity_id, "target_type": it.target_type,
                                "reason": "对象不存在或未入库（%s）" % (exc.detail or "")})
                continue
            name = p["object_name"]
            base = {"object_name": name, "target_type": it.target_type,
                    "entity_id": it.entity_id}
            if t["stop_contact"]:
                skipped.append(dict(base, reason="已标记停止触达"))
                continue
            if t["account_match_status"] != "已确认":
                skipped.append(dict(base, reason="来源账号未确认（%s）" % t["account_match_status"]))
                continue
            if not t["source_account_id"]:
                skipped.append(dict(base, reason="缺少来源账号 id"))
                continue
            dup = c.execute(
                """SELECT message_id, message_status, coalesce(send_result,'') AS send_result
                   FROM outreach_messages
                   WHERE outreach_id=%s AND message_status IN ('待审核','已通过审核','已发送')
                   ORDER BY created_at DESC LIMIT 1""",
                (t["outreach_id"],)).fetchone()
            if dup:
                # 已有「已通过审核」且一次没发出去的（上次批次被中断/页面刷新后丢弃），
                # 直接并入本批继续发，别让用户看着「又跳过」以为没救。
                if dup["message_status"] == "已通过审核" and not dup["send_result"]:
                    c.execute(
                        """UPDATE outreach_messages SET message_generation_evidence =
                             coalesce(message_generation_evidence,'{}'::jsonb) || %s::jsonb
                           WHERE message_id=%s""",
                        (_json_dumps({"batch_id": batch_id, "reused_unsent": True}),
                         dup["message_id"]))
                    c.execute(
                        """UPDATE outreach_targets SET outreach_status='已通过审核',
                             followup_status='待审核',updated_at=now() WHERE outreach_id=%s""",
                        (t["outreach_id"],))
                    _history(c, t["outreach_id"], "STRUCTURED_REQUEUE",
                             "已通过审核", "已通过审核",
                             {"message_id": str(dup["message_id"]), "batch_id": batch_id,
                              "reason": "上次入队后没发出，并入本批继续发"},
                             actor=body.operator)
                    queued.append(dict(base, message_id=str(dup["message_id"]),
                                       account=t["xhs_account_name"],
                                       account_id=t["source_account_id"], reused=True))
                    continue
                skipped.append(dict(base, reason="已有「%s」的消息，不重复发" % dup["message_status"]))
                continue
            mid = str(uuid.uuid4())
            evidence = {"batch_id": batch_id, "structured": True,
                        "source": "fixed_structured_message",
                        "operator": body.operator, "chars": len(text)}
            c.execute(
                """INSERT INTO outreach_messages(
                     message_id,outreach_id,target_entity_id,target_type,
                     xhs_account_name,xhs_profile_url,message_content,
                     message_template_type,message_generation_evidence,generation_mode,
                     model_name,eligibility_gaps,message_status,followup_status,
                     reviewed_at,reviewer,review_note)
                   VALUES(%s,%s,%s,%s,%s,%s,%s,'A_INVEST',%s,'TEMPLATE',
                          NULL,'[]'::jsonb,'已通过审核','待审核',now(),%s,%s)""",
                (mid, t["outreach_id"], it.entity_id, it.target_type,
                 t["xhs_account_name"], t["xhs_profile_url"], text,
                 _json_dumps(evidence), body.operator, "结构化固定文案直发"),
            )
            c.execute(
                """UPDATE outreach_targets SET outreach_status='已通过审核',
                     followup_status='待审核',updated_at=now() WHERE outreach_id=%s""",
                (t["outreach_id"],))
            _history(c, t["outreach_id"], "STRUCTURED_ENQUEUE",
                     t["outreach_status"], "已通过审核",
                     {"message_id": mid, "batch_id": batch_id,
                      "operator": body.operator, "chars": len(text)},
                     actor=body.operator)
            queued.append(dict(base, message_id=mid,
                               account=t["xhs_account_name"],
                               account_id=t["source_account_id"]))
        return _clean({
            "batch_id": batch_id, "content": text, "interval_sec": iv,
            "queued": queued, "skipped": skipped,
            "queued_count": len(queued), "skipped_count": len(skipped),
            "notice": "已入队 %d 个，跳过 %d 个。入队后由专用浏览器逐条发送，"
                      "会话内校验到消息才记「已发送」。" % (len(queued), len(skipped)),
        })


@router.post("/structured/send-next")
def structured_send_next(body: StructuredNextBody):
    """发这一批里的下一条。前端循环调用，直到 BATCH_DONE 或触及限额。"""
    if not (body.batch_id or "").strip():
        raise HTTPException(400, "缺少 batch_id")
    with db() as c:
        acc = _active_sender(c)
        if not acc:
            raise HTTPException(409, "NO_SENDER：尚未接入发送账号")
        iv = _clamp_interval(body.interval_sec, acc["min_interval_sec"] or 120)
        q = _quota(c, acc, iv)
        if q["remaining"] <= 0:
            raise HTTPException(429, "DAILY_LIMIT：今日已达上限 %s 条" % q["daily_limit"])
        if q["wait_seconds"] > 0:
            raise HTTPException(429, "RATE_LIMITED：还需等待 %s 秒" % q["wait_seconds"])
        row = c.execute(
            """SELECT message_id FROM outreach_messages
               WHERE message_status='已通过审核'
                 AND message_generation_evidence->>'batch_id'=%s
               ORDER BY created_at LIMIT 1""", (body.batch_id,)).fetchone()
        stat = _batch_stat(c, body.batch_id)
        if not row:
            return _clean({"sent": False, "code": "BATCH_DONE", "batch": stat,
                           "interval_sec": iv,
                           "notice": "这一批已跑完：成功 %d · 失败 %d。"
                                     % (stat["sent"], stat["failed"])})
        mid = str(row["message_id"])
    try:
        r = send_auto(mid, SendAction(operator="structured"), iv)
    except HTTPException as exc:
        with db() as c:
            stat2 = _batch_stat(c, body.batch_id)
        return _clean({"sent": False, "message_id": mid, "batch": stat2,
                       "interval_sec": iv, "code": str(exc.detail)[:80],
                       "notice": str(exc.detail)})
    with db() as c:
        stat2 = _batch_stat(c, body.batch_id)
    return _clean({"sent": True, "message_id": mid, "batch": stat2,
                   "interval_sec": iv, "result": r,
                   "notice": "已发送：%s" % (r.get("target_nickname") or "")})


# ---------------------------------------------------------------------------
# Agent 一键发送
#
# 点一次按钮，剩下的都不用人管：自动拉起专用浏览器 → 没登录就把窗口提到最前
# 等登录 → 自动从库里挑「来源账号已确认、未停止触达、今天还没发过」的对象
# （个人号优先，其次企业官方号）→ 按固定结构化文案入队 → 逐条真实发送。
# 整个流程跑在后台线程里，前端只轮询进度；关掉页面也会继续，直到额度用完。
#
# 仍然守四条硬约束：账号归属必须「已确认」、停止触达不发、日上限、条间间隔。
# 媒体号（来源为搬运/资讯号）永远不进自动名单。
# ---------------------------------------------------------------------------

AGENT_TASK: dict[str, Any] = {
    "task_id": None, "running": False, "stage": "idle", "detail": "",
    "picked": 0, "sent": 0, "failed": 0, "skipped": 0, "limit": 0,
    "batch_id": None, "interval_sec": 0, "started_at": None, "finished_at": None,
    "login_required": False, "sender": None, "logs": [],
}
_AGENT_LOCK = threading.Lock()
_AGENT_STOP = threading.Event()

AGENT_STAGE_LABELS = {
    "idle": "空闲", "launching": "拉起浏览器", "waiting_login": "等待登录",
    "picking": "挑选对象", "enqueue": "入队", "sending": "发送中",
    "done": "已完成", "stopped": "已停止", "failed": "失败",
}


def _agent_log(text: str, level: str = "info") -> None:
    with _AGENT_LOCK:
        AGENT_TASK["logs"].append({"at": datetime.now().strftime("%H:%M:%S"),
                                   "text": text, "level": level})
        AGENT_TASK["logs"] = AGENT_TASK["logs"][-120:]


def _agent_set(**kw) -> None:
    with _AGENT_LOCK:
        AGENT_TASK.update(kw)


class AgentSendBody(BaseModel):
    limit: int | None = None          # 本次最多发几条；留空 = 今日剩余额度
    interval_sec: int | None = None   # 条间隔秒数；留空 = 账号设置值
    include_person: bool = True       # 个人库（创业者本人）
    include_company: bool = True      # 企业库（仅官方号）
    operator: str = "agent"


def _agent_pick_targets(c, body: AgentSendBody, limit: int):
    """挑对象：先补上次「已入队但没发出去」的积压，再补新对象。

    条件一律是：来源账号已确认 + 有来源账号 id + 未停止触达；媒体号永远不进来。
    """
    types = []
    if body.include_person:
        types.append("person")
    if body.include_company:
        types.append("company")
    if not types:
        raise HTTPException(400, "个人库和企业库至少要选一个")
    cols = ("p.target_type, p.entity_id, p.object_name, p.primary_sector, "
            "p.evidence_count, t.outreach_id, t.xhs_account_name, t.source_account_id")
    join = ("FROM pool p JOIN outreach_targets t "
            "ON t.target_type=p.target_type AND t.entity_id=p.entity_id")
    base = ("t.account_match_status='已确认' AND coalesce(t.source_account_id,'')<>'' "
            "AND coalesce(t.stop_contact,false)=false "
            "AND t.target_type = ANY(%s::text[])")

    # 1) 积压：已通过审核但一次没发出去的（上次中断/掉登录留下的）
    stuck = c.execute(_POOL_CTE + " SELECT " + cols + " " + join + " WHERE " + base + """
      AND EXISTS (SELECT 1 FROM outreach_messages m
                  WHERE m.outreach_id=t.outreach_id
                    AND m.message_status='已通过审核'
                    AND coalesce(m.send_result,'')='')
      ORDER BY p.evidence_count DESC NULLS LAST, t.outreach_id
      LIMIT %s""", (RESEARCH_RE, DEVELOPER_RE, types, limit)).fetchall()

    picked = [dict(r) for r in stuck]
    for r in picked:
        r["stuck"] = True
    if len(picked) >= limit:
        return picked[:limit]

    # 2) 新对象：个人号优先，其次企业官方号；行业证据多的排前面。
    #    已经试过且是「对方不可私信/只能发一条」这类硬限制的，不再重复撞。
    fresh = c.execute(_POOL_CTE + " SELECT " + cols + " " + join + " WHERE " + base + """
      AND NOT EXISTS (SELECT 1 FROM outreach_messages m
                      WHERE m.outreach_id=t.outreach_id
                        AND m.message_status IN ('已通过审核','已发送'))
      AND NOT EXISTS (SELECT 1 FROM outreach_messages m
                      WHERE m.outreach_id=t.outreach_id
                        AND m.message_status='发送失败'
                        AND coalesce(m.send_result,'') ~
                            '(CHAT_TIMEOUT|NO_DM_BUTTON|LIMIT_ONE_MESSAGE|NO_CHAT_INPUT)')
      ORDER BY (t.target_type='person') DESC, p.evidence_count DESC NULLS LAST,
               t.outreach_id
      LIMIT %s""", (RESEARCH_RE, DEVELOPER_RE, types, limit - len(picked))).fetchall()
    for r in fresh:
        d = dict(r)
        d["stuck"] = False
        picked.append(d)
    return picked


def _agent_worker(body: AgentSendBody) -> None:
    import outreach_sender as snd

    try:
        # 1) 浏览器 + 登录态
        _agent_set(stage="launching", detail="正在拉起专用浏览器并检查登录…")
        _agent_log("正在拉起专用浏览器…")
        r = snd.wait_login(wait_sec=25, auto_launch=True)
        if not r.get("ok"):
            if r.get("status") == "region_redirect":
                # 走境外出口被跳到国际站 rednote，登录也没用：立即失败并说明原因
                _agent_set(stage="failed", running=False, login_required=False,
                           finished_at=datetime.now().isoformat(),
                           detail="专用浏览器走了境外代理，被跳转到国际站 rednote.com，"
                                  "与国内站登录态不通用；关闭系统代理后重试")
                _agent_log("落到了国际站 rednote.com（境外出口 IP），本批取消。"
                           "请关闭系统代理/全局代理后重试", "bad")
                return
            # 浏览器开着但没登录：把窗口提到最前，最多等 3 分钟
            _agent_set(stage="waiting_login", login_required=True,
                       detail="请在专用浏览器窗口里扫码登录小红书，登录后会自动继续")
            _agent_log("浏览器已打开但没有登录态，已把窗口提到最前，等待登录（最多 7 分钟）", "warn")
            try:
                snd.bring_to_front()
            except Exception:
                pass
            deadline = time.time() + 420
            while not _AGENT_STOP.is_set() and time.time() < deadline:
                time.sleep(6)
                r = snd.probe_login()
                if r.get("ok"):
                    break
            if not r.get("ok"):
                _agent_set(stage="failed", running=False, finished_at=datetime.now().isoformat(),
                           detail="等不到登录态，本批未发送")
                _agent_log("超时未登录，本批已取消", "bad")
                return
        _agent_set(login_required=False, sender=r.get("nickname") or r.get("account_id"))
        _agent_log("发送账号 @%s 已就绪" % (r.get("nickname") or r.get("account_id")))

        # 2) 额度
        with db() as c:
            acc = _active_sender(c)
            if not acc:
                _agent_set(stage="failed", running=False, detail="尚未接入发送账号")
                _agent_log("尚未接入发送账号", "bad")
                return
            if not acc["auto_send"]:
                _agent_set(stage="failed", running=False, detail="发送账号的自动发送开关是关闭的")
                _agent_log("发送账号的自动发送开关是关闭的", "bad")
                return
            iv = _clamp_interval(body.interval_sec, acc["min_interval_sec"] or 120)
            q = _quota(c, acc, iv)
            cap = q["remaining"]
            if cap <= 0:
                _agent_set(stage="done", running=False, finished_at=datetime.now().isoformat(),
                           detail="今日额度已用完（%s/%s）" % (q["used_today"], q["daily_limit"]))
                _agent_log("今日额度已用完：%s/%s" % (q["used_today"], q["daily_limit"]), "warn")
                return
            want = cap if body.limit is None else max(1, min(int(body.limit), cap))
            _agent_set(limit=want, interval_sec=iv)
            _agent_log("今日已发 %s/%s，本批最多 %s 条，条间隔 %s 秒"
                       % (q["used_today"], q["daily_limit"], want, iv))

            # 3) 挑对象
            _agent_set(stage="picking", detail="正在挑选待触达对象…")
            rows = _agent_pick_targets(c, body, want)
            if not rows:
                _agent_set(stage="done", running=False, finished_at=datetime.now().isoformat(),
                           detail="没有可发的对象（账号未确认/已停止/今天已发过）")
                _agent_log("没有可发对象：需要来源账号已确认、未停止触达、今天还没发过", "warn")
                return
            _agent_set(picked=len(rows))
            n_stuck = sum(1 for x in rows if x.get("stuck"))
            if n_stuck:
                _agent_log("其中 %s 条是上次入队后没发出去的，本批优先补发" % n_stuck, "warn")
            names = [x["object_name"] for x in rows[:6]]
            _agent_log("挑出 %s 个对象：%s%s" % (len(rows), "、".join(names),
                                                " 等" if len(rows) > 6 else ""))

        # 4) 入队
        _agent_set(stage="enqueue", detail="正在入队…")
        items = [StructuredItem(target_type=x["target_type"], entity_id=x["entity_id"])
                 for x in rows]
        enq = structured_enqueue(StructuredBody(items=items, content=None,
                                               interval_sec=iv, operator=body.operator))
        batch_id = enq["batch_id"]
        _agent_set(batch_id=batch_id, skipped=len(enq.get("skipped") or []))
        _agent_log("已入队 %s 个，跳过 %s 个" % (enq.get("queued_count", 0),
                                                enq.get("skipped_count", 0)))
        for s in (enq.get("skipped") or [])[:5]:
            _agent_log("跳过 %s：%s" % (s.get("object_name"), s.get("reason")), "warn")

        # 5) 逐条发送
        _agent_set(stage="sending")
        sent = failed = 0
        rate_retry = 0
        while not _AGENT_STOP.is_set():
            _agent_set(sent=sent, failed=failed,
                       detail="已发送 %s 条，失败 %s 条" % (sent, failed))
            try:
                r = structured_send_next(StructuredNextBody(batch_id=batch_id,
                                                            interval_sec=iv))
            except HTTPException as exc:
                code = str(exc.detail)
                if code.startswith("RATE_LIMITED") and rate_retry < 3:
                    rate_retry += 1
                    m = re.search(r"(\d+)\s*秒", code)
                    wait = min(120, int(m.group(1)) + 2) if m else 30
                    _agent_log("距上一条太近，等 %s 秒后继续" % wait)
                    time.sleep(wait)
                    continue
                if code.startswith("DAILY_LIMIT"):
                    _agent_log("今日额度已用完，停止本批", "warn")
                    break
                _agent_log("发送中止：%s" % code[:120], "bad")
                break
            rate_retry = 0
            if r.get("sent"):
                sent += 1
                _agent_log("已发送 → %s" % (r.get("notice") or ""))
                continue
            code = str(r.get("code") or "")
            if code == "BATCH_DONE":
                break
            # 单条失败：记下原因继续下一条（对方限制、已发过等不该拖垮整批）
            failed += 1
            _agent_log("未发出：%s" % (r.get("notice") or code)[:150], "warn")
            if re.match(r"^(LOGIN_REQUIRED|BROWSER_DISCONNECTED|VERIFY_REQUIRED|LIMIT_ONE_MESSAGE)",
                        code):
                _agent_log("需要人工处理（%s），本批停止" % code, "bad")
                break
            if code.startswith("RATE_LIMITED"):
                m = re.search(r"(\d+)\s*秒", str(r.get("notice") or ""))
                time.sleep(min(120, int(m.group(1)) + 2) if m else 30)

        stat = None
        with db() as c:
            stat = _batch_stat(c, batch_id)
        stage = "stopped" if _AGENT_STOP.is_set() else "done"
        _agent_set(stage=stage, running=False, finished_at=datetime.now().isoformat(),
                   sent=stat["sent"] if stat else sent,
                   failed=stat["failed"] if stat else failed,
                   detail="本批结束：成功 %s · 失败 %s"
                          % (stat["sent"] if stat else sent, stat["failed"] if stat else failed))
        _agent_log("本批结束：成功 %s · 失败 %s"
                   % (stat["sent"] if stat else sent, stat["failed"] if stat else failed),
                   "ok" if (stat and stat["sent"]) else "warn")
    except HTTPException as exc:
        _agent_set(stage="failed", running=False, finished_at=datetime.now().isoformat(),
                   detail=str(exc.detail)[:200])
        _agent_log("中止：%s" % str(exc.detail)[:200], "bad")
    except Exception as exc:  # 任何脚本层异常都要落成可读状态，不能静默卡住
        _agent_set(stage="failed", running=False, finished_at=datetime.now().isoformat(),
                   detail=("%s: %s" % (type(exc).__name__, str(exc)))[:200])
        _agent_log("异常：%s: %s" % (type(exc).__name__, str(exc)[:180]), "bad")


@router.get("/agent/preview")
def agent_preview(limit: int = 20, include_person: bool = True,
                  include_company: bool = True):
    """只预览 agent 会发给谁，不入队、不发送。点按钮前先看名单。"""
    body = AgentSendBody(limit=limit, include_person=include_person,
                         include_company=include_company)
    with db() as c:
        acc = _active_sender(c)
        q = _quota(c, acc)
        rows = _agent_pick_targets(c, body, max(1, min(int(limit or 20), 50)))
    items = [{"target_type": r["target_type"], "entity_id": r["entity_id"],
              "object_name": r["object_name"],
              "account": r["xhs_account_name"], "account_id": r["source_account_id"],
              "sector": r["primary_sector"], "evidence_count": r["evidence_count"],
              "stuck": bool(r.get("stuck"))}
             for r in rows]
    return _clean({"items": items, "count": len(items), "quota": q,
                   "content": STRUCTURED_MESSAGE,
                   "notice": "以上是本次会发送的对象，行业证据多的排前面；实际发送量受今日剩余额度 %s 条限制。"
                             % q.get("remaining", 0)})


@router.post("/agent/send")
def agent_send(body: AgentSendBody | None = None):
    """一键发送：自动挑对象 + 自动逐条发送，后台线程执行，立即返回。"""
    body = body or AgentSendBody()
    with _AGENT_LOCK:
        if AGENT_TASK["running"]:
            return _clean({"ok": False, "code": "ALREADY_RUNNING",
                           "task": dict(AGENT_TASK),
                           "notice": "上一批还在发送中（%s），先停止或等它跑完"
                                     % AGENT_STAGE_LABELS.get(AGENT_TASK["stage"],
                                                              AGENT_TASK["stage"])})
        AGENT_TASK.update({
            "task_id": str(uuid.uuid4()), "running": True, "stage": "launching",
            "detail": "正在拉起专用浏览器并检查登录…", "picked": 0, "sent": 0,
            "failed": 0, "skipped": 0, "limit": 0, "batch_id": None,
            "interval_sec": 0, "started_at": datetime.now().isoformat(),
            "finished_at": None, "login_required": False, "sender": None, "logs": [],
        })
    _AGENT_STOP.clear()
    t = threading.Thread(target=_agent_worker, args=(body,), daemon=True,
                         name="outreach-agent-send")
    t.start()
    return _clean({"ok": True, "task": dict(AGENT_TASK),
                   "notice": "已开始：自动挑对象并按条间隔逐条发送，关掉页面也会继续。"})


@router.post("/agent/stop")
def agent_stop():
    """停止当前批次（不会撤回已经发出去的）。"""
    _AGENT_STOP.set()
    with _AGENT_LOCK:
        running = AGENT_TASK["running"]
    return _clean({"ok": True, "running": running,
                   "notice": "已请求停止，当前这条发完就停。" if running else "当前没有在跑的任务。"})


@router.get("/agent/status")
def agent_status():
    with _AGENT_LOCK:
        task = dict(AGENT_TASK)
    task["stage_label"] = AGENT_STAGE_LABELS.get(task["stage"], task["stage"])
    with db() as c:
        acc = _active_sender(c)
        q = _quota(c, acc)
    return _clean({"task": task, "quota": q, "template": STRUCTURED_MESSAGE})


# ---------------------------------------------------------------------------
# 消息生成 / 编辑 / 审核 / 手动确认发送
# ---------------------------------------------------------------------------

class GenerateBody(KeyBody):
    mode: str = "TEMPLATE"  # TEMPLATE | LLM
    operator: str = "operator"
    acknowledge_gaps: bool = False
    resend_basis: str = ""  # 再次联系的新沟通依据；为空时禁止生成第二条


class MessageAction(BaseModel):
    operator: str = "operator"
    content: str = ""
    note: str = ""
    decision: str = ""  # review 用：approve | reject


FORBIDDEN = [
    "已投资", "已完成投资", "我们已经投资", "此前沟通", "上次沟通", "我们曾",
    "已经合作", "已达成合作", "此前联系过", "上次联系", "已确认融资", "已签署",
]


def _settings():
    import sys
    parent = str(ROOT.parent)
    if parent not in sys.path:
        sys.path.append(parent)
    from yanxu_llm_kit import ProviderSettings
    return ProviderSettings(ROOT / "data" / "settings",
                            vault_name="xhs-agent-llm", env_prefix="XHS_LLM_")


def _llm_personalize(evidence: dict, template_type: str, template: str):
    cfg = _settings().load()
    if not (cfg.api_key and cfg.base_url and cfg.model):
        raise HTTPException(409, "LLM_NOT_CONFIGURED：请先在「AI 模型设置」中填写本人 API Key 后再使用个性化生成")
    from yanxu_llm_kit import create_provider
    schema = {
        "type": "object",
        "properties": {
            "message": {"type": "string", "minLength": 60, "maxLength": 600},
            "basis": {"type": "array", "items": {"type": "string"}, "maxItems": 6},
        },
        "required": ["message", "basis"],
        "additionalProperties": False,
    }
    rules = (
        "你是文案助手。请依据给定的公开资料，把默认消息模板改写得贴合对象，输出一条中文首次触达消息。\n"
        "硬性规则：\n"
        "1. 只能使用 evidence 中明确出现的企业名称、主营业务、产品、技术方向或公开成果；不得补充任何未提供的事实。\n"
        "2. 严禁虚构投资经历、合作经历、已发生的沟通、融资状态、团队规模、客户或任何时间/数字事实。\n"
        "3. 严禁推断对方的创业意愿、职业规划或任何个人隐私。\n"
        "4. 不得出现催促、群发、营销话术；不得声称已发送过消息或已联系过。\n"
        "5. 保留「我是国方创投AI投资负责人」这一身份表述，整体语气为首次、礼貌、克制的交流邀请。\n"
        "6. basis 只列出你实际用到的 evidence 字段或原文片段，不能编造。\n"
        "返回严格的 JSON 对象。"
    )
    payload = {"rules": rules, "template_type": template_type,
               "default_template": template, "evidence": evidence}
    try:
        out = create_provider(cfg).generate_structured(
            [{"role": "user", "content": _json_dumps(payload)}], schema)
    except Exception as exc:
        code = getattr(exc, "code", "") if hasattr(exc, "code") else ""
        raise HTTPException(502, "LLM_%s：个性化生成失败，未写入任何消息" % (str(exc) or "ERROR"))
    text = (out["result"] or {}).get("message", "").strip()
    for bad in FORBIDDEN:
        if bad in text:
            raise HTTPException(422, "LLM_FABRICATION_GUARD：生成内容含禁用表述「%s」，已拒绝写入" % bad)
    if "国方创投" not in text:
        raise HTTPException(422, "LLM_FABRICATION_GUARD：生成内容缺少身份表述，已拒绝写入")
    return text, out["result"].get("basis", []), cfg.model


@router.post("/target/{target_type}/{entity_id}/message")
def generate_message(target_type: str, entity_id: str, body: GenerateBody):
    if body.target_type != target_type or body.entity_id != entity_id:
        raise HTTPException(400, "路径与请求体对象不一致")
    if body.mode not in ("TEMPLATE", "LLM"):
        raise HTTPException(400, "mode 需为 TEMPLATE 或 LLM")
    with db() as c:
        t, p = _activate(c, target_type, entity_id)
        _guard(c, t)
        el = _eligibility(c, p, t)
        gaps = el["gaps"]
        if gaps and not body.acknowledge_gaps:
            raise HTTPException(
                409, "ELIGIBILITY_GAPS：尚未满足准入条件（%s）。如需继续，请显式勾选「已知缺口并承诺人工核实」。"
                     % "；".join(gaps))
        dup = c.execute(
            """SELECT message_id,message_status,created_at FROM outreach_messages
               WHERE outreach_id=%s AND message_status IN ('待审核','已通过审核','已发送')
               ORDER BY created_at DESC LIMIT 1""",
            (t["outreach_id"],),
        ).fetchone()
        resend_basis = (body.resend_basis or "").strip()
        if dup and not resend_basis:
            raise HTTPException(
                409, "DUPLICATE_OUTREACH：该对象已有「%s」消息且未填写新的沟通依据，禁止重复生成。"
                     "如确有对方明确同意继续沟通等依据，请填写「新沟通依据」后再生成。" % dup["message_status"])
        if dup and resend_basis:
            _history(c, t["outreach_id"], "RESEND_BASIS_RECORDED", dup["message_status"], "待审核",
                     {"basis": resend_basis, "previous_message_id": str(dup["message_id"]),
                      "operator": body.operator}, actor=body.operator)
        template_type = el["template_type"]
        template = TEMPLATES[template_type]
        ev = c.execute(
            """SELECT e.id,e.note_id,e.quote,e.verification_status,e.confidence,
                      n.original_url,n.payload->>'title' AS note_title
               FROM evidence_records e LEFT JOIN raw_notes n ON n.note_id=e.note_id
               WHERE e.note_id = ANY(%s) ORDER BY e.confidence DESC NULLS LAST LIMIT 6""",
            (list(p["note_ids"] or [])[:8],),
        ).fetchall() if p["note_ids"] else []
        note_rows = c.execute(
            """SELECT note_id,original_url,payload->>'title' AS title,
                      left(coalesce(body,''),500) AS body_excerpt,collected_at
               FROM raw_notes WHERE note_id = ANY(%s) LIMIT 5""",
            (list(p["note_ids"] or [])[:8],),
        ).fetchall() if p["note_ids"] else []
        evidence = {
            "object_name": p["object_name"], "target_type": target_type,
            "object_category": p["object_category"],
            "primary_sector": p["primary_sector"], "verification": p["verification"],
            "core_business": p["core_business"], "core_products": p["core_products"],
            "core_technology": p["core_technology"],
            "source_notes": _clean([dict(x) for x in note_rows]),
            "evidence_quotes": _clean([dict(x) for x in ev]),
            "source_note_ids": list(p["note_ids"] or [])[:8],
            "eligibility_gaps": gaps,
            "template_type": template_type,
            "default_template": template,
            "resend_basis": resend_basis or None,
        }
        llm_basis, model_name = [], None
        if body.mode == "LLM":
            content, llm_basis, model_name = _llm_personalize(evidence, template_type, template)
        else:
            content = template
        evidence["llm_basis_unverified"] = llm_basis
        mid = str(uuid.uuid4())
        c.execute(
            """INSERT INTO outreach_messages(
                 message_id,outreach_id,target_entity_id,target_type,xhs_account_name,xhs_profile_url,
                 message_content,message_template_type,message_generation_evidence,generation_mode,
                 model_name,eligibility_gaps,message_status,followup_status)
               VALUES(%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)
               RETURNING *""",
            (mid, t["outreach_id"], entity_id, target_type,
             t["xhs_account_name"], t["xhs_profile_url"], content, template_type,
             _json_dumps(evidence), body.mode, model_name, _json_dumps(gaps),
             "待审核", "待审核"),
        )
        m = c.fetchone()
        _write_evidence(c, t["outreach_id"], "MESSAGE_BASIS",
                        list(p["note_ids"] or [])[:8],
                        quotes=[x.get("quote") or "" for x in _clean([dict(y) for y in ev])][:6] or None,
                        detail={"message_id": mid, "mode": body.mode,
                                "template_type": template_type,
                                "eligibility_gaps": gaps, "model": model_name,
                                "llm_basis_unverified": llm_basis,
                                "resend_basis": resend_basis or None},
                        message_id=mid, source_url=p["source_url"])
        c.execute(
            """UPDATE outreach_targets SET outreach_status='待审核',followup_status='待审核',
                 updated_at=now() WHERE outreach_id=%s""",
            (t["outreach_id"],),
        )
        _history(c, t["outreach_id"], "MESSAGE_GENERATED", t["outreach_status"], "待审核",
                 {"message_id": mid, "mode": body.mode, "template_type": template_type,
                  "eligibility_gaps": gaps, "model": model_name}, actor=body.operator)
        return _clean({"message": dict(m), "eligibility": el,
                       "notice": "消息已进入待审核队列。审核通过不等于已发送。"})


@router.post("/message/{message_id}/edit")
def edit_message(message_id: str, body: MessageAction):
    text = (body.content or "").strip()
    if len(text) < 30 or len(text) > 2000:
        raise HTTPException(400, "消息长度需在 30–2000 字之间")
    for bad in FORBIDDEN:
        if bad in text:
            raise HTTPException(422, "消息含禁用表述「%s」，请修改后再保存" % bad)
    with db() as c:
        m = c.execute("SELECT * FROM outreach_messages WHERE message_id=%s", (message_id,)).fetchone()
        if not m:
            raise HTTPException(404, "消息不存在")
        if m["message_status"] in ("已发送", "已关闭", "已回复"):
            raise HTTPException(409, "该状态下的消息不可编辑")
        c.execute(
            """UPDATE outreach_messages SET message_content=%s,edited_at=now(),
                 message_status='待审核',reviewed_at=NULL,reviewer=NULL
               WHERE message_id=%s RETURNING *""",
            (text, message_id),
        )
        n = c.fetchone()
        c.execute("""UPDATE outreach_targets SET outreach_status='待审核',followup_status='待审核',
                     updated_at=now() WHERE outreach_id=%s""", (m["outreach_id"],))
        _history(c, m["outreach_id"], "MESSAGE_EDITED", m["message_status"], "待审核",
                 {"message_id": message_id, "edited_by": body.operator,
                  "previous_length": len(m["message_content"] or ""), "new_length": len(text)},
                 actor=body.operator)
        return _clean({"message": dict(n), "notice": "已编辑并重新回到待审核状态。"})


@router.post("/message/{message_id}/review")
def review_message(message_id: str, body: MessageAction):
    decision = (body.decision or "").strip()
    if decision not in ("approve", "reject"):
        raise HTTPException(400, "decision 需为 approve 或 reject")
    with db() as c:
        m = c.execute("SELECT * FROM outreach_messages WHERE message_id=%s", (message_id,)).fetchone()
        if not m:
            raise HTTPException(404, "消息不存在")
        if m["message_status"] not in ("待审核", "已生成"):
            raise HTTPException(409, "只有待审核消息可以审核")
        t = c.execute("SELECT * FROM outreach_targets WHERE outreach_id=%s",
                      (m["outreach_id"],)).fetchone()
        _guard(c, t)
        if decision == "approve" and (m["eligibility_gaps"] or []):
            raise HTTPException(409, "APPROVAL_BLOCKED：该消息存在准入缺口（%s），需先补齐账号核实/企业核实后再通过审核"
                                     % "；".join(m["eligibility_gaps"]))
        new = "已通过审核" if decision == "approve" else "已关闭"
        c.execute(
            """UPDATE outreach_messages SET message_status=%s,reviewed_at=now(),
                 reviewer=%s,review_note=%s WHERE message_id=%s RETURNING *""",
            (new, body.operator, body.note.strip(), message_id),
        )
        n = c.fetchone()
        if decision == "approve":
            c.execute("""UPDATE outreach_targets SET outreach_status='已通过审核',
                         followup_status='待审核',updated_at=now() WHERE outreach_id=%s""",
                      (m["outreach_id"],))
        _history(c, m["outreach_id"], "MESSAGE_REVIEW", m["message_status"], new,
                 {"message_id": message_id, "reviewer": body.operator,
                  "note": body.note.strip()}, actor=body.operator)
        return _clean({"message": dict(n),
                       "notice": "审核通过仅代表允许人工发送；系统不会自动发送任何消息。" if decision == "approve"
                                 else "消息已关闭。"})


@router.post("/message/{message_id}/send-confirm")
def confirm_sent(message_id: str, body: MessageAction):
    """人工辅助发送：由操作人本人在允许的界面发送后，手动确认。不调用任何发送接口。"""
    with db() as c:
        m = c.execute("SELECT * FROM outreach_messages WHERE message_id=%s", (message_id,)).fetchone()
        if not m:
            raise HTTPException(404, "消息不存在")
        if m["message_status"] != "已通过审核":
            raise HTTPException(409, "只有「已通过审核」的消息才能手动确认发送")
        t = c.execute("SELECT * FROM outreach_targets WHERE outreach_id=%s",
                      (m["outreach_id"],)).fetchone()
        _guard(c, t)
        if t["account_match_status"] != "已确认":
            raise HTTPException(409, "账号归属尚未人工确认，不能确认发送")
        result = ("operator_confirmed：由 %s 本人在小红书界面核对账号后自行发送，"
                  "并在本系统手动确认；系统未调用任何自动发送接口。" % body.operator)
        c.execute(
            """UPDATE outreach_messages SET message_status='已发送',sent_at=now(),
                 send_result=%s,send_confirmed_by=%s,followup_status='已发送'
               WHERE message_id=%s RETURNING *""",
            (result, body.operator, message_id),
        )
        n = c.fetchone()
        c.execute(
            """UPDATE outreach_targets SET outreach_status='已发送',followup_status='已发送',
                 last_outreach_at=now(),updated_at=now() WHERE outreach_id=%s""",
            (m["outreach_id"],),
        )
        _history(c, m["outreach_id"], "SEND_MANUALLY_CONFIRMED", "已通过审核", "已发送",
                 {"message_id": message_id, "confirmed_by": body.operator,
                  "account_name": t["xhs_account_name"], "profile_url": t["xhs_profile_url"],
                  "send_result": result}, actor=body.operator)
        return _clean({"message": dict(n),
                       "notice": "已记录为「人工确认发送」。该状态由操作人确认，不代表系统自动发送。"})


@router.post("/message/{message_id}/send-fail")
def mark_send_failed(message_id: str, body: MessageAction):
    with db() as c:
        m = c.execute("SELECT * FROM outreach_messages WHERE message_id=%s", (message_id,)).fetchone()
        if not m:
            raise HTTPException(404, "消息不存在")
        if m["message_status"] not in ("已通过审核", "已发送"):
            raise HTTPException(409, "该状态下的消息不能标记发送失败")
        c.execute(
            """UPDATE outreach_messages SET message_status='发送失败',send_result=%s,
                 send_confirmed_by=%s WHERE message_id=%s RETURNING *""",
            ("operator_reported_failure：" + (body.note or "未说明原因"), body.operator, message_id),
        )
        n = c.fetchone()
        c.execute("""UPDATE outreach_targets SET outreach_status='待跟进',followup_status='待跟进',
                     updated_at=now() WHERE outreach_id=%s""", (m["outreach_id"],))
        _history(c, m["outreach_id"], "SEND_FAILED", m["message_status"], "发送失败",
                 {"message_id": message_id, "reason": body.note}, actor=body.operator)
        return _clean({"message": dict(n)})


# ---------------------------------------------------------------------------
# 回复 / 跟进 / 停止触达
# ---------------------------------------------------------------------------

class ReplyBody(KeyBody):
    content: str
    reply_at: str = ""
    source: str = "manual"
    operator: str = "operator"


class FollowupBody(KeyBody):
    status: str
    note: str = ""
    contact_info: str = ""
    contact_source: str = ""
    operator: str = "operator"


class StopBody(KeyBody):
    reason: str
    operator: str = "operator"


FOLLOWUP_STATUSES = ["未触达", "待审核", "已发送", "已回复", "待跟进",
                     "已交换联系方式", "已安排交流", "已进入投资跟进", "暂无兴趣", "不再联系"]


@router.post("/target/{target_type}/{entity_id}/reply")
def add_reply(target_type: str, entity_id: str, body: ReplyBody):
    if not (body.content or "").strip():
        raise HTTPException(400, "回复内容不能为空")
    if body.source not in ("manual", "compliant_channel"):
        raise HTTPException(400, "回复来源只能是 manual 或 compliant_channel")
    with db() as c:
        t, p = _activate(c, target_type, entity_id)
        latest = c.execute(
            "SELECT message_id FROM outreach_messages WHERE outreach_id=%s "
            "AND message_status IN ('已发送','已通过审核') ORDER BY created_at DESC LIMIT 1",
            (t["outreach_id"],),
        ).fetchone()
        c.execute(
            """INSERT INTO outreach_replies(reply_id,outreach_id,message_id,reply_content,
                 reply_source,reply_at,recorded_by) VALUES(%s,%s,%s,%s,%s,now(),%s) RETURNING *""",
            (str(uuid.uuid4()), t["outreach_id"], latest["message_id"] if latest else None,
             body.content.strip(), body.source, body.operator),
        )
        r = c.fetchone()
        c.execute(
            """UPDATE outreach_targets SET outreach_status='已回复',followup_status='已回复',
                 updated_at=now() WHERE outreach_id=%s""",
            (t["outreach_id"],),
        )
        _history(c, t["outreach_id"], "REPLY_RECORDED", t["followup_status"], "已回复",
                 {"reply_id": str(r["reply_id"]), "source": body.source,
                  "recorded_by": body.operator, "preview": body.content[:120]},
                 actor=body.operator)
        _write_evidence(c, t["outreach_id"], "REPLY", detail={
            "reply_id": str(r["reply_id"]), "source": body.source,
            "recorded_by": body.operator, "content_preview": body.content[:200]})
        return _clean({"reply": dict(r),
                       "notice": "回复仅由人工录入或合规渠道获取，系统不读取小红书私信。"})


@router.post("/target/{target_type}/{entity_id}/followup")
def add_followup(target_type: str, entity_id: str, body: FollowupBody):
    if body.status not in FOLLOWUP_STATUSES:
        raise HTTPException(400, "未知跟进状态")
    with db() as c:
        t, p = _activate(c, target_type, entity_id)
        if t["stop_contact"] and body.status not in ("暂无兴趣", "不再联系"):
            raise HTTPException(409, "STOP_CONTACT：该对象已停止触达，只能记录拒绝类状态")
        mapping = {"已交换联系方式": "已建立联系", "已安排交流": "已建立联系",
                   "已进入投资跟进": "已建立联系", "暂无兴趣": "待跟进",
                   "不再联系": "停止触达"}
        ostatus = mapping.get(body.status, body.status)
        c.execute(
            """UPDATE outreach_targets SET followup_status=%s,outreach_status=%s,
                 contact_info=coalesce(%s,contact_info),contact_source=coalesce(%s,contact_source),
                 stop_contact=CASE WHEN %s='不再联系' THEN true ELSE stop_contact END,
                 stop_reason=CASE WHEN %s='不再联系' THEN %s ELSE stop_reason END,
                 updated_at=now() WHERE outreach_id=%s RETURNING *""",
            (body.status, ostatus, body.contact_info.strip() or None,
             body.contact_source.strip() or None, body.status, body.status,
             body.note.strip() or "对方要求不再联系", t["outreach_id"]),
        )
        n = c.fetchone()
        _history(c, t["outreach_id"], "FOLLOWUP_ADDED", t["followup_status"], body.status,
                 {"note": body.note, "contact_provided": bool(body.contact_info.strip()),
                  "contact_source": body.contact_source.strip(), "operator": body.operator},
                 actor=body.operator)
        if body.status == "不再联系":
            _history(c, t["outreach_id"], "STOP_CONTACT_SET", body.status, "停止触达",
                     {"reason": body.note}, actor=body.operator)
        _write_evidence(c, t["outreach_id"], "FOLLOWUP", detail={
            "status": body.status, "note": body.note,
            "contact_source": body.contact_source.strip(), "operator": body.operator})
        return _clean({"target": dict(n)})


@router.post("/target/{target_type}/{entity_id}/stop")
def stop_contact(target_type: str, entity_id: str, body: StopBody):
    if not body.reason.strip():
        raise HTTPException(400, "请填写停止触达原因")
    with db() as c:
        t, p = _activate(c, target_type, entity_id)
        c.execute(
            """UPDATE outreach_targets SET stop_contact=true,stop_reason=%s,
                 followup_status='不再联系',outreach_status='停止触达',updated_at=now()
               WHERE outreach_id=%s RETURNING *""",
            (body.reason.strip(), t["outreach_id"]),
        )
        n = c.fetchone()
        c.execute(
            """UPDATE outreach_messages SET message_status='已关闭'
               WHERE outreach_id=%s AND message_status IN ('待审核','已通过审核')""",
            (t["outreach_id"],),
        )
        _history(c, t["outreach_id"], "STOP_CONTACT_SET", t["followup_status"], "停止触达",
                 {"reason": body.reason.strip()}, actor=body.operator)
        return _clean({"target": dict(n), "notice": "已永久标记停止触达，后续生成与发送均会被拦截。"})


@router.get("/templates")
def templates():
    return {"templates": [
        {"type": "A_INVEST", "label": "A 类 · 已成立企业", "content": TEMPLATES["A_INVEST"]},
        {"type": "B_FOUNDER", "label": "B 类 · 潜在创业者", "content": TEMPLATES["B_FOUNDER"]},
    ]}


@router.get("/capabilities")
def capabilities():
    """声明当前真实的发送通道、账号与配额，前端据此展示。"""
    cfg = _settings().load()
    with db() as c:
        acc = _active_sender(c)
        q = _quota(c, acc)
    auto = bool(acc and acc["auto_send"])
    return {
        "official_message_api": False,
        "third_party_sender": False,
        "automatic_sending": auto,
        "send_mode": "browser_auto" if auto else "manual_assisted",
        "browser_endpoint": "http://127.0.0.1:9228",
        "sender": ({"account_id": acc["account_id"], "nickname": acc["nickname"],
                    "status": acc["status"]} if acc else None),
        "quota": q,
        "llm_configured": bool(cfg.api_key and cfg.base_url and cfg.model),
        "llm_model": cfg.model if cfg.api_key else "",
        "structured_send": {
            "enabled": True,
            "template": STRUCTURED_MESSAGE,
            "interval_floor_sec": STRUCTURED_MIN_INTERVAL,
            "note": "勾选对象后一键发送固定结构化文案，跳过逐条模板生成与人工审核；"
                    "点发送时会自动拉起专用浏览器，账号归属、停止触达、日上限、条间间隔四项约束不变。",
        },
        "limits": [
            "小红书没有面向第三方的私信 API；本系统的发送靠驱动本机专用 Chrome 完成，属浏览器自动化，"
            "存在被平台限流或封号的风险，使用前请自行确认可接受。",
            "默认日上限 %s 条、条间最小间隔 %s 秒；超限直接拒绝，不排队硬闯。" % (
                (acc["daily_limit"] if acc else 20), (acc["min_interval_sec"] if acc else 120)),
            "不读取、不保存 Cookie / localStorage / 任何登录凭据；身份只取主页 id 与页面可见昵称。",
            "遇到验证码、登录失效、访问受限立刻中止并记为失败，不重试、不绕过。",
            "只有「来源账号已确认」的对象才会进入发送队列；媒体号来源不会发送。",
            "结构化文案直发是固定对外文本，入队即视为已通过，不再逐条人工审核；"
            "如要针对单个对象改措辞，请走「生成个性化消息 → 审核」路径。",
            "发送成功以「会话内出现该条消息」为校验条件，校验不到就记失败，不伪造成功。",
        ],
        "flow": ["在专用浏览器登录一次", "接入发送账号", "选中企业库/个人库条目",
                 "自动定位来源账号（来源笔记 author_id）",
                 "勾选对象 → 一键发送结构化信息", "专用浏览器逐条发送并在会话内校验",
                 "记录回复与跟进"],
    }


# ---------------------------------------------------------------------------
# 页面与静态脚本
# ---------------------------------------------------------------------------

@pages.get("/outreach", response_class=HTMLResponse)
def outreach_page():
    return (ROOT / "outreach.html").read_text(encoding="utf-8")


@pages.get("/outreach.js")
def outreach_script():
    return Response((ROOT / "outreach.js").read_text(encoding="utf-8"),
                    media_type="application/javascript")


def install(app):
    """在 api.py 末尾调用一次；不改动现有任何路由或采集模块。"""
    _ensure()
    app.include_router(router)
    app.include_router(pages)
    return router
