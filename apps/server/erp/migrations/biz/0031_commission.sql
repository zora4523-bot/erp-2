-- 员工与业务员提成方案（版本化按生效日期计提，不修改历史期间）
CREATE TABLE commission_plan(
  company        bigint NOT NULL REFERENCES tenant,
  edition bigint NOT NULL DEFAULT business_edition(),
  id             bigint NOT NULL DEFAULT nextval('id_seq'),
  version        int NOT NULL CHECK (version >= 1),
  rev            int NOT NULL DEFAULT 1 CHECK (rev >= 1),
  account        bigint,                                       -- 空表示全公司默认方案，非空表示指定员工方案
  basis          text NOT NULL CHECK (basis IN ('sales', 'profit')),
  rate           numeric(7,4) NOT NULL CHECK (rate >= 0 AND rate <= 100),
  effective_from date NOT NULL,
  effective_to   date CHECK (effective_to IS NULL OR effective_to >= effective_from),
  active         boolean NOT NULL DEFAULT true,
  key            text NOT NULL,                                -- 提交去重编号
  hash           text NOT NULL DEFAULT '',
  note           text NOT NULL DEFAULT '',
  maker          bigint NOT NULL,
  created_at     timestamptz NOT NULL DEFAULT now(),
  disabled_at    timestamptz,
  disabled_by    bigint,
  PRIMARY KEY (company, edition, id),
  UNIQUE (company, edition, key),
  FOREIGN KEY (company, account) REFERENCES member(company, account),
  FOREIGN KEY (company, maker) REFERENCES member(company, account),
  FOREIGN KEY (company, disabled_by) REFERENCES member(company, account)
);

-- 同一企业同一范围的版本号不重复；同一生效日期最多一条生效方案
CREATE UNIQUE INDEX commission_plan_default_ver_idx ON commission_plan(company, edition, version) WHERE account IS NULL;
CREATE UNIQUE INDEX commission_plan_member_ver_idx ON commission_plan(company, edition, account, version) WHERE account IS NOT NULL;
CREATE UNIQUE INDEX commission_plan_active_default_day_idx ON commission_plan(company, edition, effective_from) WHERE active AND account IS NULL;
CREATE UNIQUE INDEX commission_plan_active_member_day_idx ON commission_plan(company, edition, account, effective_from) WHERE active AND account IS NOT NULL;
CREATE INDEX commission_plan_lookup_idx ON commission_plan(company, edition, account, effective_from DESC, id DESC) WHERE active;

ALTER TABLE commission_plan ENABLE ROW LEVEL SECURITY;
CREATE POLICY scope ON commission_plan USING (company = current_setting('app.company')::bigint AND edition=business_edition());

-- 最小授权：不允许删改历史方案的口径、比例、生效日或归属人，只允许停用和设置止期
GRANT SELECT, INSERT ON commission_plan TO erp_app;
GRANT UPDATE (active, effective_to, disabled_at, disabled_by, rev) ON commission_plan TO erp_app;
