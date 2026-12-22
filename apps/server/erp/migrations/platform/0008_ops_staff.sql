-- 运营后台独立员工表与独立会话表
CREATE TABLE staff(
  account    bigint      PRIMARY KEY REFERENCES account(id),
  role       text        NOT NULL CHECK (role IN ('admin', 'support', 'finance', 'release')),
  active     boolean     NOT NULL DEFAULT true,
  totp_nonce text        NOT NULL,
  totp_step  bigint      NOT NULL DEFAULT 0,
  created_at timestamptz NOT NULL DEFAULT now()
);

CREATE TABLE staff_session(
  token_hash bytea       PRIMARY KEY,
  account    bigint      NOT NULL REFERENCES staff(account),
  created_at timestamptz NOT NULL DEFAULT now(),
  expires_at timestamptz NOT NULL
);

CREATE INDEX ON staff_session(account);
CREATE INDEX ON staff_session(expires_at);

-- erp_app 只能读取 staff 和推进 totp_step 防重放，严禁增删或修改 role/active/totp_nonce
GRANT SELECT, UPDATE (totp_step) ON staff TO erp_app;
GRANT SELECT, INSERT, DELETE ON staff_session TO erp_app;
