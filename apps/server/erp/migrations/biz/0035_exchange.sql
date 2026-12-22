-- 积分兑换扩展表：保存单据/实际/实收三种积分及行明细，外键关联同账套的零售凭证与出库商品行
CREATE TABLE exchange(
  company       bigint NOT NULL,
  edition bigint NOT NULL DEFAULT business_edition(),
  doc           bigint NOT NULL,
  doc_points    numeric(40,2) NOT NULL CHECK (doc_points > 0),
  actual_points numeric(40,2) NOT NULL CHECK (actual_points > 0 AND actual_points <= doc_points),
  paid_points   numeric(40,2) NOT NULL CHECK (paid_points > 0 AND paid_points <= actual_points),
  PRIMARY KEY (company, edition, doc),
  FOREIGN KEY (company, edition, doc) REFERENCES retail_ticket(company, edition, doc)
);

CREATE TABLE exchange_line(
  company     bigint NOT NULL,
  edition bigint NOT NULL DEFAULT business_edition(),
  doc         bigint NOT NULL,
  n           int NOT NULL,
  unit_points numeric(40,4) NOT NULL CHECK (unit_points > 0),
  points      numeric(40,2) NOT NULL CHECK (points > 0),
  PRIMARY KEY (company, edition, doc, n),
  FOREIGN KEY (company, edition, doc) REFERENCES exchange(company, edition, doc)
);

-- 复合外键跟随单据行的实际主键，兼容先安装兑换或先安装多账套两种顺序。
CREATE FUNCTION link_exchange_lines() RETURNS void LANGUAGE plpgsql AS $$
DECLARE
  keys text := 'company, doc, n';
BEGIN
  IF EXISTS (SELECT 1 FROM pg_attribute WHERE attrelid='doc_line'::regclass AND attname='edition' AND NOT attisdropped) THEN
    keys := 'company, edition, doc, n';
  END IF;
  EXECUTE format('ALTER TABLE exchange_line ADD CONSTRAINT exchange_doc_line FOREIGN KEY (%s) REFERENCES doc_line (%s)', keys, keys);
END $$;
REVOKE ALL ON FUNCTION link_exchange_lines() FROM PUBLIC;
SELECT link_exchange_lines();

ALTER TABLE exchange ENABLE ROW LEVEL SECURITY;
CREATE POLICY scope ON exchange USING (company = current_setting('app.company')::bigint AND edition=business_edition());
GRANT SELECT, INSERT ON exchange TO erp_app;

ALTER TABLE exchange_line ENABLE ROW LEVEL SECURITY;
CREATE POLICY scope ON exchange_line USING (company = current_setting('app.company')::bigint AND edition=business_edition());
GRANT SELECT, INSERT ON exchange_line TO erp_app;
