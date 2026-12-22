
-- 老商品保持原有的到期日要求。只按批号管理的新品允许没有到期日。
ALTER TABLE product ADD COLUMN require_expiry boolean NOT NULL DEFAULT true;
ALTER TABLE lot ALTER COLUMN expires DROP NOT NULL;

-- 主、副单位条码的跨表校验由同一把企业写锁保护。重码时仍保留查询索引。
DROP INDEX product_company_barcode_idx;
DROP INDEX product_unit_company_barcode_idx;
CREATE INDEX product_barcode ON product(company,edition,barcode) WHERE barcode<>'';
CREATE INDEX unit_barcode ON product_unit(company,edition,barcode) WHERE barcode<>'';
CREATE INDEX goods_name ON product(company,edition,name,spec);
ALTER TABLE party DROP CONSTRAINT party_company_kind_name_key;
CREATE UNIQUE INDEX party_company_kind_name_key ON party(company,edition,name) WHERE kind='supplier';
CREATE INDEX customer_name ON party(company,edition,name) WHERE kind='customer';
