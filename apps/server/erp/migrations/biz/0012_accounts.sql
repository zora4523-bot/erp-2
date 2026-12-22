ALTER TABLE fund ADD COLUMN code text NOT NULL DEFAULT '';
ALTER TABLE warehouse ADD COLUMN code text NOT NULL DEFAULT '', ADD COLUMN contact text NOT NULL DEFAULT '';
CREATE UNIQUE INDEX fund_code ON fund(company,edition,code) WHERE code<>'';
CREATE UNIQUE INDEX warehouse_code ON warehouse(company,edition,code) WHERE code<>'';
CREATE UNIQUE INDEX default_fund ON fund(company,edition) WHERE is_default;
CREATE UNIQUE INDEX default_warehouse ON warehouse(company,edition) WHERE is_default;

-- 删除只用于误建的空账户，已记账和仍被占用的账户由外键和业务检查保护。
GRANT DELETE ON fund TO erp_app;
CREATE POLICY unused ON fund AS RESTRICTIVE FOR DELETE USING (balance=0 AND NOT is_default);
ALTER TABLE fund_move ADD COLUMN maker bigint;
ALTER TABLE voucher DROP CONSTRAINT voucher_type_check;
ALTER TABLE voucher ADD CHECK(type IN ('income','expense','match','receive','pay','recharge'));
CREATE POLICY voucher_scope ON cash AS RESTRICTIVE FOR SELECT USING (
 permitted('active') IS NULL OR voucher IS NULL OR EXISTS(SELECT 1 FROM voucher v WHERE v.id=cash.voucher)
);
CREATE INDEX fund_history ON fund_move(company,edition,fund,date);

-- 账目类型跨账套共用，移除后原始凭证仍按原编号展示名称。
ALTER TABLE cash_item ADD COLUMN note text NOT NULL DEFAULT '', ADD COLUMN removed boolean NOT NULL DEFAULT false;
ALTER TABLE cash_item DROP CONSTRAINT cash_item_company_kind_name_key;
CREATE UNIQUE INDEX cash_item_active_name ON cash_item(company,kind,name) WHERE NOT removed;
