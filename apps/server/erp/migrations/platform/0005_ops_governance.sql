-- 运营后台平台治理：企业用途/订阅类型/乐观锁版本、账号封禁、审计日志与企业变动台账（只追加）
ALTER TABLE company
  ADD COLUMN purpose  text   NOT NULL DEFAULT 'customer' CHECK (purpose IN ('customer', 'test', 'demo')),
  ADD COLUMN sub_kind text   NOT NULL DEFAULT 'paid'     CHECK (sub_kind IN ('trial', 'paid', 'gift')),
  ADD COLUMN version  bigint NOT NULL DEFAULT 1;

ALTER TABLE account
  ADD COLUMN disabled        boolean     NOT NULL DEFAULT false,
  ADD COLUMN disabled_reason text        NOT NULL DEFAULT '',
  ADD COLUMN disabled_at     timestamptz;

-- 厂商操作审计：只追加，禁止应用角色修改或删除
CREATE TABLE vendor_audit(
  id             bigint      PRIMARY KEY DEFAULT nextval('id_seq'),
  actor          bigint      REFERENCES account,
  action         text        NOT NULL,
  target_company bigint,
  target_account bigint,
  before_data    jsonb,
  after_data     jsonb,
  reason         text        NOT NULL DEFAULT '',
  ref_no         text        NOT NULL DEFAULT '',
  at             timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX ON vendor_audit(at DESC, id DESC);
CREATE INDEX ON vendor_audit(action, at DESC);
CREATE INDEX ON vendor_audit(target_company, at DESC) WHERE target_company IS NOT NULL;
CREATE INDEX ON vendor_audit(target_account, at DESC) WHERE target_account IS NOT NULL;
CREATE INDEX ON vendor_audit(actor, at DESC) WHERE actor IS NOT NULL;

-- 企业席位/续费/冻结/属性变动台账：只追加，禁止应用角色修改或删除
CREATE TABLE company_ledger(
  id          bigint         PRIMARY KEY DEFAULT nextval('id_seq'),
  company     bigint         NOT NULL REFERENCES company,
  actor       bigint         REFERENCES account,
  kind        text           NOT NULL CHECK (kind IN ('create', 'renew', 'seats', 'freeze', 'unfreeze', 'purpose', 'sub_kind')),
  delta_seats int            NOT NULL DEFAULT 0,
  old_expires date,
  new_expires date,
  amount      numeric(14,2),
  ref_no      text           NOT NULL DEFAULT '',
  note        text           NOT NULL DEFAULT '',
  at          timestamptz    NOT NULL DEFAULT now()
);
CREATE INDEX ON company_ledger(company, at DESC, id DESC);

GRANT SELECT, INSERT ON vendor_audit, company_ledger TO erp_app;
