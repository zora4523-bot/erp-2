-- 商品套餐：主表与组成明细表，仅存套餐定义与定价，整套销售按子件流转，不新建库存账

CREATE TABLE product_kit(
  company      bigint NOT NULL REFERENCES tenant,
  edition bigint NOT NULL DEFAULT business_edition(),
  id           bigint NOT NULL DEFAULT nextval('id_seq'),
  code         text NOT NULL CHECK (btrim(code) <> ''),
  name         text NOT NULL CHECK (btrim(name) <> ''),
  category     bigint,
  barcode      text NOT NULL DEFAULT '',
  trade_price  numeric(40,4) NOT NULL DEFAULT 0 CHECK (trade_price >= 0),
  retail_price numeric(40,4) NOT NULL DEFAULT 0 CHECK (retail_price >= 0),
  note         text NOT NULL DEFAULT '',
  pinyin       text NOT NULL DEFAULT '',
  active       boolean NOT NULL DEFAULT true,
  version      int NOT NULL DEFAULT 1,
  key          text,
  hash         text NOT NULL DEFAULT '',
  created_at   timestamptz NOT NULL DEFAULT now(),
  updated_at   timestamptz NOT NULL DEFAULT now(),
  PRIMARY KEY (company, edition, id),
  UNIQUE (company, edition, code)
);
SELECT link_business_row('product_kit', 'category', 'category');
CREATE UNIQUE INDEX product_kit_company_barcode_idx ON product_kit(company, edition, barcode) WHERE barcode <> '';
CREATE UNIQUE INDEX product_kit_company_key_idx ON product_kit(company, edition, key) WHERE key IS NOT NULL;
CREATE INDEX product_kit_company_active_id_idx ON product_kit(company, edition, active, id DESC);
CREATE INDEX product_kit_company_category_idx ON product_kit(company, edition, category) WHERE category IS NOT NULL;

CREATE TABLE product_kit_item(
  company bigint NOT NULL,
  edition bigint NOT NULL DEFAULT business_edition(),
  kit     bigint NOT NULL,
  n       int NOT NULL CHECK (n > 0),
  product bigint NOT NULL,
  qty     numeric(40,6) NOT NULL CHECK (qty > 0),
  PRIMARY KEY (company, edition, kit, n),
  UNIQUE (company, edition, kit, product),
  FOREIGN KEY (company, edition, kit) REFERENCES product_kit(company, edition, id)
);
SELECT link_business_row('product_kit_item', 'product', 'product');
CREATE INDEX product_kit_item_company_product_idx ON product_kit_item(company, edition, product);

-- 防止套餐条码与商品/大单位条码撞号（双向防护）
CREATE FUNCTION check_product_kit_barcode() RETURNS trigger
LANGUAGE plpgsql AS $$
DECLARE
  book bigint := coalesce((to_jsonb(NEW)->>'edition')::bigint, 0);
BEGIN
  IF NEW.barcode <> '' THEN
    PERFORM pg_advisory_xact_lock(hashtext('kit_barcode:' || NEW.company::text), hashtext(NEW.barcode));
    IF TG_TABLE_NAME = 'product_kit' THEN
      IF EXISTS (SELECT 1 FROM product p WHERE company = NEW.company AND barcode = NEW.barcode AND coalesce((to_jsonb(p)->>'edition')::bigint, 0) = book)
         OR EXISTS (SELECT 1 FROM product_unit p WHERE company = NEW.company AND barcode = NEW.barcode AND coalesce((to_jsonb(p)->>'edition')::bigint, 0) = book) THEN
        RAISE EXCEPTION '条码已经用在商品上' USING ERRCODE = 'unique_violation', CONSTRAINT = 'product_company_barcode_idx';
      END IF;
    ELSE
      IF EXISTS (SELECT 1 FROM product_kit WHERE company = NEW.company AND edition = book AND barcode = NEW.barcode) THEN
        RAISE EXCEPTION '条码已经用在套餐上' USING ERRCODE = 'unique_violation', CONSTRAINT = 'product_kit_company_barcode_idx';
      END IF;
    END IF;
  END IF;
  RETURN NEW;
END $$;

CREATE TRIGGER product_kit_barcode_guard_trg
  BEFORE INSERT OR UPDATE OF barcode ON product_kit
  FOR EACH ROW WHEN (NEW.barcode <> '')
  EXECUTE FUNCTION check_product_kit_barcode();

CREATE TRIGGER product_barcode_vs_kit_guard_trg
  BEFORE INSERT OR UPDATE OF barcode ON product
  FOR EACH ROW WHEN (NEW.barcode <> '')
  EXECUTE FUNCTION check_product_kit_barcode();

CREATE TRIGGER product_unit_barcode_vs_kit_guard_trg
  BEFORE INSERT OR UPDATE OF barcode ON product_unit
  FOR EACH ROW WHEN (NEW.barcode <> '')
  EXECUTE FUNCTION check_product_kit_barcode();

-- 行级隔离与最小授权：套餐只启停不物理删除，组成明细编辑时按套餐替换
ALTER TABLE product_kit ENABLE ROW LEVEL SECURITY;
CREATE POLICY scope ON product_kit USING (company = current_setting('app.company')::bigint AND edition=business_edition());
GRANT SELECT, INSERT, UPDATE ON product_kit TO erp_app;

ALTER TABLE product_kit_item ENABLE ROW LEVEL SECURITY;
CREATE POLICY scope ON product_kit_item USING (company = current_setting('app.company')::bigint AND edition=business_edition());
GRANT SELECT, INSERT, DELETE ON product_kit_item TO erp_app;
