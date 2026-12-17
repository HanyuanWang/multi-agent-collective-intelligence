-- 项目触达中心 / Outreach Center
-- 只新增表，不修改任何现有表；所有关联均为外键引用现有企业、人物、笔记与证据记录。
-- 可重复执行（CREATE IF NOT EXISTS / ADD COLUMN IF NOT EXISTS）。回滚：DROP TABLE IF EXISTS outreach_evidence,
-- outreach_replies, outreach_history, outreach_messages, outreach_targets, outreach_sender_accounts;

CREATE TABLE IF NOT EXISTS outreach_targets (
  outreach_id                 uuid PRIMARY KEY,
  target_type                 text NOT NULL CHECK (target_type IN ('company','person')),
  entity_id                   text NOT NULL,
  company_id                  uuid REFERENCES companies(id),
  person_id                   uuid REFERENCES entity_people(person_id),
  object_category             text NOT NULL DEFAULT 'UNCLASSIFIED'
    CHECK (object_category IN ('A_ESTABLISHED','B_POTENTIAL_FOUNDER','RESEARCHER','DEVELOPER','UNCLASSIFIED')),
  primary_sector              text,
  discovery_source            text,
  discovery_note_ids          jsonb NOT NULL DEFAULT '[]'::jsonb,
  xhs_account_id              text,
  xhs_account_name            text,
  xhs_profile_url             text,
  account_match_status        text NOT NULL DEFAULT '未匹配'
    CHECK (account_match_status IN ('未匹配','候选账号','待人工核实','已确认','匹配失败')),
  account_match_confidence    numeric(5,4),
  account_match_evidence      jsonb NOT NULL DEFAULT '[]'::jsonb,
  account_match_confirmed_at  timestamptz,
  account_match_confirmed_by  text,
  outreach_status             text NOT NULL DEFAULT '未触达'
    CHECK (outreach_status IN ('未触达','待审核','已通过审核','已发送','已回复','待跟进','已建立联系','停止触达')),
  followup_status             text NOT NULL DEFAULT '未触达'
    CHECK (followup_status IN ('未触达','待审核','已发送','已回复','待跟进','已交换联系方式','已安排交流','已进入投资跟进','暂无兴趣','不再联系')),
  owner                       text,
  stop_contact                boolean NOT NULL DEFAULT false,
  stop_reason                 text,
  contact_info                text,
  contact_source              text,
  last_outreach_at            timestamptz,
  first_discovered_at         timestamptz,
  created_at                  timestamptz NOT NULL DEFAULT now(),
  updated_at                  timestamptz NOT NULL DEFAULT now(),
  UNIQUE (target_type, entity_id),
  CONSTRAINT outreach_target_ref CHECK (
    (target_type = 'company' AND company_id IS NOT NULL) OR
    (target_type = 'person'  AND person_id  IS NOT NULL)
  )
);

CREATE TABLE IF NOT EXISTS outreach_messages (
  message_id                     uuid PRIMARY KEY,
  outreach_id                    uuid NOT NULL REFERENCES outreach_targets(outreach_id) ON DELETE CASCADE,
  target_entity_id               text NOT NULL,
  target_type                    text NOT NULL CHECK (target_type IN ('company','person')),
  xhs_account_name               text,
  xhs_profile_url                text,
  message_content                text NOT NULL,
  message_template_type          text NOT NULL
    CHECK (message_template_type IN ('A_INVEST','B_FOUNDER')),
  message_generation_evidence    jsonb NOT NULL,
  generation_mode                text NOT NULL CHECK (generation_mode IN ('TEMPLATE','LLM')),
  model_name                     text,
  eligibility_gaps               jsonb NOT NULL DEFAULT '[]'::jsonb,
  message_status                 text NOT NULL DEFAULT '待审核'
    CHECK (message_status IN ('待生成','已生成','待审核','已通过审核','已发送','发送失败','已回复','已拒绝再次联系','已关闭')),
  created_at                     timestamptz NOT NULL DEFAULT now(),
  edited_at                      timestamptz,
  reviewed_at                    timestamptz,
  reviewer                       text,
  review_note                    text,
  sent_at                        timestamptz,
  send_result                    text,
  send_confirmed_by              text,
  followup_status                text,
  CONSTRAINT outreach_message_link UNIQUE (outreach_id, message_id)
);

CREATE TABLE IF NOT EXISTS outreach_history (
  id            bigserial PRIMARY KEY,
  outreach_id   uuid NOT NULL REFERENCES outreach_targets(outreach_id) ON DELETE CASCADE,
  event_type    text NOT NULL,
  from_status   text,
  to_status     text,
  detail        jsonb,
  note_id       text,
  actor         text NOT NULL DEFAULT 'operator',
  created_at    timestamptz NOT NULL DEFAULT now()
);

CREATE TABLE IF NOT EXISTS outreach_replies (
  reply_id      uuid PRIMARY KEY,
  outreach_id   uuid NOT NULL REFERENCES outreach_targets(outreach_id) ON DELETE CASCADE,
  message_id    uuid REFERENCES outreach_messages(message_id),
  reply_content text NOT NULL,
  reply_source  text NOT NULL DEFAULT 'manual'
    CHECK (reply_source IN ('manual','compliant_channel')),
  reply_at      timestamptz,
  recorded_by   text,
  created_at    timestamptz NOT NULL DEFAULT now()
);

CREATE TABLE IF NOT EXISTS outreach_evidence (
  id                  bigserial PRIMARY KEY,
  outreach_id         uuid NOT NULL REFERENCES outreach_targets(outreach_id) ON DELETE CASCADE,
  message_id          uuid,
  evidence_type       text NOT NULL
    CHECK (evidence_type IN ('DISCOVERY','ACCOUNT_MATCH','MESSAGE_BASIS','PROFILE','REPLY','FOLLOWUP')),
  note_id             text REFERENCES raw_notes(note_id),
  evidence_record_id  uuid REFERENCES evidence_records(id),
  quote               text,
  source_url          text,
  detail              jsonb,
  created_at          timestamptz NOT NULL DEFAULT now()
);

-- ---------------------------------------------------------------------------
-- 2026-12-02 增补：发送账号（接入一个小红书账号）+ 来源账号确定性定位
-- 全部幂等，可重复执行；只加列/加表，不删改任何既有数据。
-- ---------------------------------------------------------------------------

-- 1) 发送账号：只保存身份标识（昵称 / 主页 id），不保存 Cookie、不保存登录态。
--    登录态仍然只存在于专用 Chrome 的 user-data-dir 里。
CREATE TABLE IF NOT EXISTS outreach_sender_accounts (
  account_id        text PRIMARY KEY,              -- 小红书 user id（主页 URL 里的那串）
  nickname          text NOT NULL,
  red_id            text,
  profile_url       text,
  is_active         boolean NOT NULL DEFAULT true,
  auto_send         boolean NOT NULL DEFAULT true, -- 是否允许全自动点发送
  daily_limit       integer NOT NULL DEFAULT 20,
  min_interval_sec  integer NOT NULL DEFAULT 300,
  status            text NOT NULL DEFAULT 'unknown'
    CHECK (status IN ('unknown','ready','login_required','disconnected','blocked')),
  status_detail     text,
  bound_at          timestamptz NOT NULL DEFAULT now(),
  last_checked_at   timestamptz,
  last_send_at      timestamptz,
  note              text
);

-- 同一时间只允许一个生效的发送账号
CREATE UNIQUE INDEX IF NOT EXISTS outreach_sender_single_idx
  ON outreach_sender_accounts(is_active) WHERE is_active;

-- 2) 触达对象：来源账号（来源笔记作者）冗余字段 + 匹配来源标记
ALTER TABLE outreach_targets ADD COLUMN IF NOT EXISTS source_account_id    text;
ALTER TABLE outreach_targets ADD COLUMN IF NOT EXISTS source_account_name  text;
ALTER TABLE outreach_targets ADD COLUMN IF NOT EXISTS source_account_notes integer;
ALTER TABLE outreach_targets ADD COLUMN IF NOT EXISTS source_account_count integer;
ALTER TABLE outreach_targets ADD COLUMN IF NOT EXISTS account_match_source text;
ALTER TABLE outreach_targets ADD COLUMN IF NOT EXISTS account_match_reason text;

-- 3) 放开账号匹配状态枚举：新增「来源为媒体号」（企业库来源账号是搬运号，不能自动触达）
ALTER TABLE outreach_targets DROP CONSTRAINT IF EXISTS outreach_targets_account_match_status_check;
ALTER TABLE outreach_targets ADD CONSTRAINT outreach_targets_account_match_status_check
  CHECK (account_match_status IN
    ('未匹配','候选账号','待人工核实','已确认','匹配失败','来源为媒体号'));

CREATE INDEX IF NOT EXISTS outreach_targets_src_account_idx ON outreach_targets(source_account_id);

CREATE INDEX IF NOT EXISTS outreach_targets_status_idx  ON outreach_targets(outreach_status, followup_status);
CREATE INDEX IF NOT EXISTS outreach_targets_match_idx   ON outreach_targets(account_match_status);
CREATE INDEX IF NOT EXISTS outreach_targets_stop_idx    ON outreach_targets(stop_contact);
CREATE INDEX IF NOT EXISTS outreach_messages_status_idx ON outreach_messages(message_status, created_at DESC);
CREATE INDEX IF NOT EXISTS outreach_messages_target_idx ON outreach_messages(outreach_id);
CREATE INDEX IF NOT EXISTS outreach_history_target_idx  ON outreach_history(outreach_id, created_at DESC);
CREATE INDEX IF NOT EXISTS outreach_replies_target_idx  ON outreach_replies(outreach_id);
CREATE INDEX IF NOT EXISTS outreach_evidence_target_idx ON outreach_evidence(outreach_id, evidence_type);
