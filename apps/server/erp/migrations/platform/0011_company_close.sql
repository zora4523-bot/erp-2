-- 注销企业：closed 表示业务数据、图片和员工登录账号都已清掉，只留企业名称、台账和审计
ALTER TABLE company DROP CONSTRAINT company_state_check;
ALTER TABLE company ADD CONSTRAINT company_state_check CHECK (state IN ('opening', 'active', 'closed'));

-- 用户协议和隐私政策的网址。填了以后，客户登录和注册时要先勾选同意
ALTER TABLE ops_config DROP CONSTRAINT ops_config_key_check;
ALTER TABLE ops_config ADD CONSTRAINT ops_config_key_check
  CHECK (key IN ('app_name', 'support_phone', 'support_note', 'notice', 'help_url', 'terms_url', 'privacy_url'));
INSERT INTO ops_config(key) VALUES ('terms_url'), ('privacy_url') ON CONFLICT (key) DO NOTHING;
