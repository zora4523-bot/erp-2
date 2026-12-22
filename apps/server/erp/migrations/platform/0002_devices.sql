-- 手机 App 打开了面容 ID 登录：服务器给这台设备发一把钥匙，App 把它存进钥匙串，设成刷脸才能取出来。
-- 这里只存钥匙的摘要。本人关掉、改了密码、别人替他重设密码时作废；一个人最多留 5 台
CREATE TABLE device(
  id         bigint PRIMARY KEY DEFAULT nextval('id_seq'),
  account    bigint NOT NULL REFERENCES account,
  name       text NOT NULL DEFAULT '',
  secret     bytea NOT NULL,
  created_at timestamptz NOT NULL DEFAULT now(),
  used_at    timestamptz,
  revoked_at timestamptz
);
CREATE INDEX ON device(account) WHERE revoked_at IS NULL;
GRANT SELECT, INSERT, UPDATE ON device TO erp_app;
