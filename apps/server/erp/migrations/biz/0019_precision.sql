-- 扩展单价和数量保留原来的整数范围。金额仍按分记账，折扣、税率和换算倍数不变。
-- 每张表在同一个 ALTER 中改完，升级前留足重写流水表的空间和维护时间。
ALTER TABLE product
    ALTER COLUMN buy_price TYPE numeric(44,8),
    ALTER COLUMN trade_price TYPE numeric(44,8),
    ALTER COLUMN retail_price TYPE numeric(44,8),
    ALTER COLUMN min_price TYPE numeric(44,8),
    ALTER COLUMN low_stock TYPE numeric(42,8);
ALTER TABLE product_unit
    ALTER COLUMN buy_price TYPE numeric(44,8),
    ALTER COLUMN trade_price TYPE numeric(44,8),
    ALTER COLUMN retail_price TYPE numeric(44,8);
ALTER TABLE doc_line
    ALTER COLUMN price TYPE numeric(44,8),
    ALTER COLUMN qty TYPE numeric(42,8),
    ALTER COLUMN base TYPE numeric(42,8),
    ALTER COLUMN book TYPE numeric(42,8),
    ALTER COLUMN done TYPE numeric(42,8),
    ALTER COLUMN secondary TYPE numeric(42,8),
    ALTER COLUMN weight TYPE numeric(42,8);
ALTER TABLE product_cost
    ALTER COLUMN qty TYPE numeric(42,8),
    ALTER COLUMN last TYPE numeric(42,8);
ALTER TABLE stock ALTER COLUMN qty TYPE numeric(42,8);
ALTER TABLE stock_move
    ALTER COLUMN qty TYPE numeric(42,8),
    ALTER COLUMN after TYPE numeric(42,8);
ALTER TABLE trace_stock
    ALTER COLUMN qty TYPE numeric(42,8),
    ALTER COLUMN secondary TYPE numeric(42,8);
ALTER TABLE trace_move
    ALTER COLUMN qty TYPE numeric(42,8),
    ALTER COLUMN secondary TYPE numeric(42,8);
