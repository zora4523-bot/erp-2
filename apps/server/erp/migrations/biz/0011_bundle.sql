-- 套餐按单据中的名称分组，每项商品仍单独计量、记成本、追溯及退货。
ALTER TABLE doc_line ADD COLUMN bundle text NOT NULL DEFAULT '' CHECK (length(bundle) <= 60);
