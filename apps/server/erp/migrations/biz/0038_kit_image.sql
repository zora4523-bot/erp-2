-- 商品套餐图片与未使用套餐软移除（保留停用、版本、key 防御重试与历史引用保护）

ALTER TABLE product_kit ADD COLUMN image bigint;
SELECT link_business_row('product_kit', 'image', 'file');
CREATE INDEX product_kit_company_image_idx ON product_kit(company, edition, image) WHERE image IS NOT NULL;

ALTER TABLE product_kit ADD COLUMN removed boolean NOT NULL DEFAULT false;
ALTER TABLE product_kit ADD CONSTRAINT product_kit_removed_inactive_chk CHECK (NOT (removed AND active));

ALTER TABLE product_kit DROP CONSTRAINT product_kit_company_edition_code_key;
CREATE UNIQUE INDEX product_kit_company_edition_code_key ON product_kit(company, edition, code) WHERE NOT removed;

DROP INDEX product_kit_company_barcode_idx;
CREATE UNIQUE INDEX product_kit_company_barcode_idx ON product_kit(company, edition, barcode) WHERE barcode <> '' AND NOT removed;

DROP INDEX product_kit_company_active_id_idx;
CREATE INDEX product_kit_company_active_id_idx ON product_kit(company, edition, active, id DESC) WHERE NOT removed;

CREATE OR REPLACE FUNCTION check_product_kit_barcode() RETURNS trigger
LANGUAGE plpgsql AS $$
DECLARE
  book bigint := coalesce((to_jsonb(NEW)->>'edition')::bigint, 0);
BEGIN
  IF NEW.barcode <> '' THEN
    PERFORM pg_advisory_xact_lock(hashtext('kit_barcode:' || NEW.company::text), hashtext(NEW.barcode));
    IF TG_TABLE_NAME = 'product_kit' THEN
      IF NOT NEW.removed AND (
        EXISTS (SELECT 1 FROM product p WHERE company = NEW.company AND barcode = NEW.barcode AND coalesce((to_jsonb(p)->>'edition')::bigint, 0) = book)
        OR EXISTS (SELECT 1 FROM product_unit p WHERE company = NEW.company AND barcode = NEW.barcode AND coalesce((to_jsonb(p)->>'edition')::bigint, 0) = book)
      ) THEN
        RAISE EXCEPTION '条码已经用在商品上' USING ERRCODE = 'unique_violation', CONSTRAINT = 'product_company_barcode_idx';
      END IF;
    ELSE
      IF EXISTS (SELECT 1 FROM product_kit WHERE company = NEW.company AND edition = book AND barcode = NEW.barcode AND NOT removed) THEN
        RAISE EXCEPTION '条码已经用在套餐上' USING ERRCODE = 'unique_violation', CONSTRAINT = 'product_kit_company_barcode_idx';
      END IF;
    END IF;
  END IF;
  RETURN NEW;
END $$;

DROP TRIGGER product_kit_barcode_guard_trg ON product_kit;
CREATE TRIGGER product_kit_barcode_guard_trg
  BEFORE INSERT OR UPDATE OF barcode, removed ON product_kit
  FOR EACH ROW WHEN (NEW.barcode <> '' AND NOT NEW.removed)
  EXECUTE FUNCTION check_product_kit_barcode();
