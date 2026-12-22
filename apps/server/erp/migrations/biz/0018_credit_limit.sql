-- 受限岗位可能看得到收款而看不到另一账户的退款。只提供同一往来单位全账套的
-- 净可用上限。视图按所有者权限计算，必须显式限定企业、账套、往来单位授权。
-- 应用仍要先从 RLS 下的可见收付款计算可用额，取两者较小值。
CREATE VIEW prepaid_cap WITH (security_barrier=true) AS
SELECT p.id AS party, greatest(sum(
    (c.amount+c.discount-c.used) *
    CASE WHEN c.type IN ('receive','pay','pre_in','pre_out','redeem','offset_in','offset_out') THEN 1 ELSE -1 END
), 0) AS available
FROM party p JOIN cash c ON (c.company,c.edition,c.party)=(p.company,p.edition,p.id)
WHERE p.company=current_setting('app.company')::bigint AND p.edition=current_edition()
  AND (permitted(p.kind||'s') IS NULL OR p.id=ANY(permitted(p.kind||'s')))
  AND c.status='done'
GROUP BY p.id;
GRANT SELECT ON prepaid_cap TO erp_app;
