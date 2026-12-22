-- 登录归哪种客户端、第几次选企业。Windows 每次切换企业都加一，切换前发出的请求不会在切换后生效。
-- 单户恢复和账套切换沿用业务库 tenant.generation，这里不另设一套恢复代次。
ALTER TABLE session
  ADD COLUMN channel text NOT NULL DEFAULT 'legacy' CHECK (channel IN ('legacy', 'windows')),
  ADD COLUMN epoch   bigint NOT NULL DEFAULT 1 CHECK (epoch > 0);
