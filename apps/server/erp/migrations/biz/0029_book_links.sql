-- 单账套库没有 app.edition，原始资料属于账套 0。多账套库在 enter 时指定活动账套。
CREATE FUNCTION business_edition() RETURNS bigint LANGUAGE sql STABLE AS
  $$ SELECT coalesce(nullif(current_setting('app.edition', true), ''), '0')::bigint $$;
REVOKE ALL ON FUNCTION business_edition() FROM PUBLIC;
GRANT EXECUTE ON FUNCTION business_edition() TO erp_app;

-- 新表始终有账套列。货单、客户、商品等被引用的表，按其实际主键建立复合外键。
-- 只供业务库升级使用，不授予运行账号修改约束的能力。
CREATE FUNCTION link_business_row(child regclass, field name, parent regclass)
RETURNS void LANGUAGE plpgsql AS $$
DECLARE
  prefix text := 'company, ';
BEGIN
  IF EXISTS (SELECT 1 FROM pg_attribute WHERE attrelid=parent AND attname='edition' AND NOT attisdropped) THEN
    prefix := 'company, edition, ';
  END IF;
  EXECUTE format('ALTER TABLE %s ADD CONSTRAINT %I FOREIGN KEY (%s%I) REFERENCES %s (%sid)',
                 child, 'business_link_' || field, prefix, field, parent, prefix);
END $$;
REVOKE ALL ON FUNCTION link_business_row(regclass, name, regclass) FROM PUBLIC;
