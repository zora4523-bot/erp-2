-- 随单收付款沿用原单的制单人归属。linked_document 另外核对原单本身的可见范围。
-- 独立收付款仍按实际制单人；两种都必须有账户和往来单位权限。
ALTER POLICY staff ON cash USING (
 (permitted('employees') IS NULL OR maker=ANY(permitted('employees'))
    OR (doc IS NOT NULL AND EXISTS (SELECT 1 FROM doc d WHERE d.id=cash.doc))) AND
 (permitted('funds') IS NULL OR accounts<@permitted('funds')) AND
 (party IS NULL OR (permitted('customers') IS NULL AND permitted('suppliers') IS NULL)
    OR EXISTS (SELECT 1 FROM party p WHERE p.id=cash.party))
);

-- 可查某笔资金不代表能查到它核销的全部业务单。仅修正往来对账口径，
-- 不改资金流水或账户余额。跨范围合并款只按可见业务单的已核销份额计入。
CREATE OR REPLACE VIEW ledger_lines WITH (security_invoker=true) AS
    WITH mixed AS NOT MATERIALIZED (
        SELECT a.cash FROM alloc a LEFT JOIN doc d ON d.id=a.doc
         WHERE d.id IS NULL AND permitted('active') IS NOT NULL
    )
    SELECT m.id,m.party,m.date,m.kind,m.doc,m.cash,m.amount,m.undo
      FROM party_move m
     WHERE m.cash IS NULL OR permitted('active') IS NULL
        OR NOT EXISTS (SELECT 1 FROM mixed r WHERE r.cash=m.cash)
    UNION ALL
    SELECT a.cash,d.party,a.payment_date,'allocated',NULL::bigint,NULL::bigint,
           CASE WHEN d.type IN ('sale_return','purchase_return') THEN a.amount ELSE -a.amount END,false
      FROM alloc a JOIN doc d ON d.id=a.doc
     WHERE permitted('active') IS NOT NULL
       AND (NOT EXISTS (SELECT 1 FROM cash c WHERE c.id=a.cash)
            OR EXISTS (SELECT 1 FROM mixed r WHERE r.cash=a.cash));
