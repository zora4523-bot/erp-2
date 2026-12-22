-- 远程下发的页面版本：厂商后台上传的压缩包原样存一份，跟平台库一起备份。各台程序主机从这里解到本机再发出去
CREATE TABLE bundle(
  version    text PRIMARY KEY,
  min_native int NOT NULL,                    -- 至少要哪一级 App 外壳
  api        int NOT NULL,                    -- 至少要哪一级服务器接口
  manifest   bytea NOT NULL,                  -- bundle.json 原样的字节，签名签的就是它
  signature  text NOT NULL DEFAULT '',
  zip        bytea NOT NULL,
  note       text NOT NULL DEFAULT '',
  state      text NOT NULL DEFAULT 'draft' CHECK (state IN ('draft', 'pilot', 'live', 'withdrawn')),
  companies  bigint[] NOT NULL DEFAULT '{}',  -- 试点的企业
  failures   int NOT NULL DEFAULT 0,          -- App 换上以后没能打开、自己退回去的次数
  created_by bigint REFERENCES account, created_at timestamptz NOT NULL DEFAULT now(),
  changed_by bigint REFERENCES account, changed_at timestamptz NOT NULL DEFAULT now()
);
CREATE TABLE bundle_log(id bigint PRIMARY KEY DEFAULT nextval('id_seq'), version text NOT NULL, state text NOT NULL, companies bigint[] NOT NULL, account bigint, at timestamptz NOT NULL DEFAULT now());
ALTER TABLE session ADD COLUMN client text NOT NULL DEFAULT '';   -- “平台 页面版本 外壳级别”，用来数各版本有多少人在用
GRANT SELECT, INSERT, UPDATE ON bundle TO erp_app;
GRANT SELECT, INSERT ON bundle_log TO erp_app;
