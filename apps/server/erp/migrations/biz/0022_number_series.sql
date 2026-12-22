-- 按业务表和历史单号的实际前段归并计数。保留旧计数供核对，不更改已开单据。
-- 0014 已把旧 YYMMDD 日计数转换为 code:业务名:前段，只需扫描计数表。
WITH old AS (
    SELECT company, split_part(name, ':', 2) AS kind, split_part(name, ':', 3) AS stem, n
      FROM counter WHERE name LIKE 'code:%' AND day=DATE '1900-01-01'
), issued AS (
    SELECT company, stem, n, CASE
        WHEN kind IN ('sale','sale_order','sale_return','purchase','purchase_order','purchase_return',
                      'stock_in','stock_out','transfer','assemble','disassemble','count','debt') THEN 'doc'
        WHEN starts_with(kind, 'voucher_') THEN 'voucher'
        ELSE 'cash'
    END AS family FROM old
)
INSERT INTO counter(company,name,day,n)
    SELECT company, 'code:' || family || ':' || stem, DATE '1900-01-01', max(n)
      FROM issued GROUP BY company, family, stem;
