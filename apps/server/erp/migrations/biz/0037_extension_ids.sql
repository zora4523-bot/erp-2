-- 原始业务库按本库号段取号。启用迁移编号平移后，企业回迁时也要沿用已分配的较高号段。
-- 从会话取当前企业的平移量，使先装扩展、后装多账套的旧库也能使用同一份默认值。
CREATE FUNCTION extension_id() RETURNS bigint LANGUAGE sql VOLATILE AS $$
  SELECT nextval('id_seq') + coalesce(nullif(current_setting('app.id_shift', true), ''), '0')::bigint
$$;
REVOKE ALL ON FUNCTION extension_id() FROM PUBLIC;
GRANT EXECUTE ON FUNCTION extension_id() TO erp_app;
ALTER TABLE commission_plan ALTER COLUMN id SET DEFAULT extension_id();
ALTER TABLE invoice ALTER COLUMN id SET DEFAULT extension_id();
ALTER TABLE customer_price_tier ALTER COLUMN id SET DEFAULT extension_id();
ALTER TABLE product_kit ALTER COLUMN id SET DEFAULT extension_id();
