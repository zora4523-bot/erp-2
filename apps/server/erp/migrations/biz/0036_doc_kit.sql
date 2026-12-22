-- 套餐开单保留原版号和连续的子件范围。库存、成本和退货只用货单行。
CREATE TABLE doc_kit (
  company bigint NOT NULL,
  edition bigint NOT NULL DEFAULT business_edition(),
  doc bigint NOT NULL,
  first_line int NOT NULL CHECK (first_line BETWEEN 1 AND 500),
  last_line int NOT NULL CHECK (last_line BETWEEN first_line AND 500),
  kit bigint NOT NULL,
  version int NOT NULL CHECK (version > 0),
  sets numeric(40,6) NOT NULL CHECK (sets > 0),
  price_type text NOT NULL CHECK (price_type IN ('trade', 'retail')),
  PRIMARY KEY (company, edition, doc, first_line),
  FOREIGN KEY (company, edition, kit) REFERENCES product_kit(company, edition, id)
);
SELECT link_business_row('doc_kit', 'doc', 'doc');
CREATE INDEX doc_kit_by_kit ON doc_kit(company, edition, kit);
ALTER TABLE doc_kit ENABLE ROW LEVEL SECURITY;
CREATE POLICY scope ON doc_kit USING (company=current_setting('app.company')::bigint AND edition=business_edition());
GRANT SELECT, INSERT, DELETE ON doc_kit TO erp_app;
