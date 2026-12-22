-- 自动取价仍须记录当时选择的价格档，用于单号和统计。再次编辑时恢复“跟随客户”。
ALTER TABLE doc ADD COLUMN price_auto boolean NOT NULL DEFAULT true;

-- 历史订单可能没有分配明细。按随单款的实际账户补全范围，含归档账套，保留支出账户。
UPDATE doc d
   SET paid_fund = c.accounts[1]
  FROM cash c
 WHERE (d.company,d.edition,d.id) = (c.company,c.edition,c.doc)
   AND d.status='done' AND d.paid>0 AND d.paid_fund IS NULL
   AND c.status='done' AND c.type IN ('receive','pay','refund','pay_back')
   AND cardinality(c.accounts)=1;
UPDATE doc
   SET accounts = array_append(accounts, paid_fund)
 WHERE paid>0 AND paid_fund IS NOT NULL AND NOT paid_fund=ANY(accounts);
