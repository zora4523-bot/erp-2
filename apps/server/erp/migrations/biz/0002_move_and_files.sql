-- 席位、到期日、暂停只记在平台库，程序账号改不到
ALTER TABLE tenant DROP COLUMN seats, DROP COLUMN expires;
COMMENT ON COLUMN tenant.frozen IS '这份数据已经搬去别的业务库，不能再用。只有搬家命令会改它，厂商暂停企业记在平台库';
UPDATE tenant SET frozen = false WHERE frozen;
REVOKE INSERT, UPDATE ON tenant FROM erp_app;
GRANT INSERT (id, name), UPDATE (name, settings) ON tenant TO erp_app;

-- 附件在存储里的名字。随机、只写一次：数据库退回到以前，发号器跟着退，也不会盖掉别的图片
ALTER TABLE file ADD COLUMN name text;
UPDATE file SET name = id::text;
ALTER TABLE file ALTER COLUMN name SET NOT NULL;

DROP FUNCTION enter(bigint, bigint);
-- 每个请求先进这里：写明是哪家企业，再取这位员工的权限。先占一把共享锁，搬家和找回会等手上的请求都做完
CREATE FUNCTION enter(c bigint, a bigint) RETURNS TABLE(
  tenant_name text, moved boolean, settings jsonb, today date,
  name text, phone text, role text, perms text[], see_cost boolean, own_only boolean, warehouses bigint[], active boolean)
LANGUAGE plpgsql AS $$
BEGIN
  PERFORM set_config('app.company', c::text, true);
  PERFORM pg_advisory_xact_lock_shared(c);
  RETURN QUERY SELECT t.name, t.frozen, t.settings, current_date,
      m.name, m.phone, m.role, m.perms, m.see_cost, m.own_only, m.warehouses, m.active
    FROM member m JOIN tenant t ON t.id = m.company WHERE m.company = c AND m.account = a;
END $$;
