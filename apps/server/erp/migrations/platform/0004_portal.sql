-- 集成版平台 0003 已用于远程下发。独立安卓版先安装过门户时保留原记录和现有配对。
DO $$
BEGIN
  IF EXISTS (SELECT 1 FROM schema_version WHERE name='0003_portal.sql') THEN
    -- 版本与实际结构不符时阻止继续，避免把残缺的历史当作已安装。
    PERFORM trial,plan FROM company LIMIT 0;
    PERFORM ticket,proof,code,agent,origin,created_at,expires_at,state,company,source FROM qr_login LIMIT 0;
    RETURN;
  END IF;
  ALTER TABLE company ADD COLUMN trial boolean NOT NULL DEFAULT false, ADD COLUMN plan text NOT NULL DEFAULT '标准版';
  CREATE TABLE qr_login(
   ticket bytea PRIMARY KEY,
   proof bytea NOT NULL,
   code text NOT NULL,
   agent text NOT NULL,
   origin bytea NOT NULL,
   created_at timestamptz NOT NULL DEFAULT now(),
   expires_at timestamptz NOT NULL DEFAULT now()+interval '90 seconds',
   state text NOT NULL DEFAULT 'waiting' CHECK(state IN ('waiting','approved','denied')),
   company bigint REFERENCES company,
   source bytea REFERENCES session(token) ON DELETE CASCADE
  );
  CREATE INDEX qr_expires ON qr_login(expires_at);
  CREATE INDEX qr_origin ON qr_login(origin,created_at);
  GRANT SELECT,INSERT,DELETE ON qr_login TO erp_app;
  GRANT UPDATE(state,company,source) ON qr_login TO erp_app;
END $$;
