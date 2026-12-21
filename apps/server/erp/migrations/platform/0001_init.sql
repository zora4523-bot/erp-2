-- 平台库：登录账号、买家企业、登录状态。业务数据不放这里
CREATE SEQUENCE id_seq START 1001;

CREATE TABLE account(
  id         bigint PRIMARY KEY DEFAULT nextval('id_seq'),
  phone      text NOT NULL UNIQUE,
  name       text NOT NULL,
  password   text NOT NULL,
  vendor     boolean NOT NULL DEFAULT false,        -- 我们自己的人，可以进厂商后台
  temp       boolean NOT NULL DEFAULT false,        -- 密码是别人替他设的，本人还没改过
  created_at timestamptz NOT NULL DEFAULT now()
);

CREATE TABLE company(
  id         bigint PRIMARY KEY DEFAULT nextval('id_seq'),
  name       text NOT NULL,
  db         text NOT NULL DEFAULT 'biz0',          -- 这家的数据在哪个业务库
  owner      bigint NOT NULL REFERENCES account,
  state      text NOT NULL DEFAULT 'opening' CHECK (state IN ('opening', 'active')),
  seats      int  NOT NULL CHECK (seats > 0),       -- 买了几个账号
  expires    date NOT NULL,
  frozen     boolean NOT NULL DEFAULT false,
  note       text NOT NULL DEFAULT '',
  created_at timestamptz NOT NULL DEFAULT now()
);

-- 一个手机号可以在几家企业上班，登录时从这里列出来
CREATE TABLE membership(
  account bigint NOT NULL REFERENCES account,
  company bigint NOT NULL REFERENCES company,
  code    text,                                     -- 加入码。已经有账号的人被别家添加时，要本人填对才算加入，空着就是已经加入
  PRIMARY KEY (account, company)
);
CREATE INDEX ON membership(company) WHERE code IS NOT NULL;

-- 只存登录凭证的摘要，库被看到也拿不到能用的凭证
CREATE TABLE session(
  token      bytea PRIMARY KEY,
  account    bigint NOT NULL REFERENCES account,
  company    bigint REFERENCES company,
  agent      text NOT NULL DEFAULT '',
  created_at timestamptz NOT NULL DEFAULT now(),
  expires_at timestamptz NOT NULL
);
CREATE INDEX ON session(account);
CREATE INDEX ON session(expires_at);

-- 连续输错密码就锁一会儿
CREATE TABLE login_guard(
  who   text PRIMARY KEY,
  fails int NOT NULL,
  until timestamptz NOT NULL
);

GRANT USAGE ON SEQUENCE id_seq TO erp_app;
GRANT SELECT, INSERT, UPDATE ON account, company TO erp_app;
GRANT SELECT, INSERT, UPDATE, DELETE ON membership TO erp_app;
GRANT SELECT, INSERT, UPDATE, DELETE ON session, login_guard TO erp_app;
