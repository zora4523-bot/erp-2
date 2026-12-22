-- 运行时软件配置表（仅白名单配置项）与只追加变更历史
CREATE TABLE ops_config(
  key        text PRIMARY KEY CHECK (key IN ('app_name', 'support_phone', 'support_note', 'notice', 'help_url')),
  value      text NOT NULL DEFAULT '',
  version    bigint NOT NULL DEFAULT 1,
  updated_by bigint REFERENCES account,
  updated_at timestamptz NOT NULL DEFAULT now()
);

INSERT INTO ops_config(key, value) VALUES
  ('app_name', ''),
  ('support_phone', ''),
  ('support_note', ''),
  ('notice', ''),
  ('help_url', '')
ON CONFLICT (key) DO NOTHING;

CREATE TABLE ops_config_history(
  id        bigint PRIMARY KEY DEFAULT nextval('id_seq'),
  key       text NOT NULL,
  old_value text NOT NULL,
  new_value text NOT NULL,
  version   bigint NOT NULL,
  actor     bigint REFERENCES account,
  reason    text NOT NULL DEFAULT '',
  at        timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX ON ops_config_history(key, id DESC);

GRANT SELECT, INSERT, UPDATE ON ops_config TO erp_app;
GRANT SELECT, INSERT ON ops_config_history TO erp_app;
