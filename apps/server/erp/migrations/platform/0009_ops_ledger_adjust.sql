-- 台账只追加，填错或退款用一条带正负号的“更正”冲抵
ALTER TABLE company_ledger DROP CONSTRAINT IF EXISTS company_ledger_kind_check;
ALTER TABLE company_ledger ADD CONSTRAINT company_ledger_kind_check
  CHECK (kind IN ('create', 'renew', 'seats', 'freeze', 'unfreeze', 'purpose', 'sub_kind', 'plan', 'adjust'));

-- 页面每打开一次表单带一个提交编号，断网重试时认得出是同一次，不会重复登记
-- request_mark 是那次内容的指纹：编号一样、内容改过，不能当成同一次
ALTER TABLE company_ledger ADD COLUMN request text, ADD COLUMN request_mark text;
CREATE UNIQUE INDEX company_ledger_request ON company_ledger(request) WHERE request IS NOT NULL;
