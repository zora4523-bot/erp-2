-- 在当前调用者的企业、账套和单据授权下逐笔按主键判断可见性。
-- 混合款只投影可见单据获分的金额。保留按单个往来单位查账时的过滤下推。
CREATE OR REPLACE VIEW ledger_lines WITH (security_invoker=true) AS
    WITH mixed AS NOT MATERIALIZED (
        SELECT a.cash FROM alloc a
         WHERE permitted('active') IS NOT NULL
           AND (SELECT d.id FROM doc d WHERE d.company=a.company AND d.edition=a.edition AND d.id=a.doc) IS NULL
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
