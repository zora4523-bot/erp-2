-- 制单归属用于职员范围，maker 仍记录实际操作人。按单保存不同于头仓的仓库，
-- 首页、统计和核对往来时无需逐行扫描明细。调拨沿用任一端可见和单独的调拨授权。
ALTER TABLE doc ADD COLUMN line_warehouses bigint[] NOT NULL DEFAULT '{}';
UPDATE doc AS d SET line_warehouses = x.locations
FROM (
    SELECT l.company,l.edition,l.doc,array_agg(DISTINCT l.warehouse ORDER BY l.warehouse) AS locations
    FROM doc_line l JOIN doc b ON (b.company,b.edition,b.id)=(l.company,l.edition,l.doc)
    WHERE l.warehouse IS NOT NULL AND l.warehouse<>b.warehouse AND b.type<>'transfer'
    GROUP BY l.company,l.edition,l.doc
) x WHERE (d.company,d.edition,d.id)=(x.company,x.edition,x.doc);
DROP POLICY preparer ON doc;
ALTER POLICY staff ON doc USING (
 (permitted('employees') IS NULL OR coalesce(prepared_by,maker)=ANY(permitted('employees'))) AND
 (permitted('stores') IS NULL OR store=ANY(permitted('stores')) OR type='debt') AND
 (permitted('funds') IS NULL OR paid_fund IS NULL OR paid_fund=ANY(permitted('funds'))) AND
 (party IS NULL OR (permitted('customers') IS NULL AND permitted('suppliers') IS NULL) OR EXISTS (SELECT 1 FROM party p WHERE p.id=doc.party)) AND
 (type<>'transfer' OR permitted('transfer') IS NULL OR ARRAY[warehouse,to_warehouse]<@permitted('transfer')) AND
 (permitted('warehouses') IS NULL OR type='debt' OR
    CASE WHEN type='transfer' THEN permitted('warehouses') && ARRAY[warehouse,to_warehouse]
         ELSE warehouse=ANY(permitted('warehouses')) AND line_warehouses<@permitted('warehouses') END)
);

-- 已核销到不可见单据的跨店收付款不能整张公开。随单收付还有 linked_document 限制。
-- 核销日期沿用原款日期，跨店混合核销只把授权单据分得的部分投影到对账单，不公开整笔金额或资金明细。
ALTER TABLE alloc ADD COLUMN payment_date date;
UPDATE alloc a SET payment_date=c.date FROM cash c
 WHERE (c.company,c.edition,c.id)=(a.company,a.edition,a.cash);
ALTER TABLE alloc ALTER COLUMN payment_date SET NOT NULL;
CREATE POLICY allocated_document ON cash AS RESTRICTIVE USING (
    permitted('warehouses') IS NULL OR NOT EXISTS (
        SELECT 1 FROM alloc a LEFT JOIN doc d ON d.id=a.doc
        WHERE a.cash=cash.id AND d.id IS NULL
    )
);
CREATE VIEW ledger_lines WITH (security_invoker=true) AS
    SELECT id,party,date,kind,doc,cash,amount,undo FROM party_move
    UNION ALL
    SELECT a.cash,d.party,a.payment_date,'allocated',NULL::bigint,NULL::bigint,
           CASE WHEN d.type IN ('sale_return','purchase_return') THEN a.amount ELSE -a.amount END,false
      FROM alloc a JOIN doc d ON d.id=a.doc
     WHERE permitted('warehouses') IS NOT NULL AND NOT EXISTS (SELECT 1 FROM cash c WHERE c.id=a.cash);
GRANT SELECT ON ledger_lines TO erp_app;

-- 多维度或仅本人时，日志文本无法像单据一样分行裁剪，只允许查看自己的操作。
ALTER POLICY staff ON log USING (
    permitted('active') IS NULL OR account=nullif(current_setting('app.employee',true),'')::bigint
    OR account=ANY(permitted('log_staff'))
);
