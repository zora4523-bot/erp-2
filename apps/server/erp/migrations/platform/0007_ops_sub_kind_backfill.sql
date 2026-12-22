-- 将历史试用企业的 sub_kind 回填为 trial（幂等）
UPDATE company SET sub_kind = 'trial' WHERE trial AND sub_kind = 'paid';

-- 扩展 company_ledger.kind 允许记录套餐变更 (plan)
ALTER TABLE company_ledger DROP CONSTRAINT IF EXISTS company_ledger_kind_check;
ALTER TABLE company_ledger ADD CONSTRAINT company_ledger_kind_check
  CHECK (kind IN ('create', 'renew', 'seats', 'freeze', 'unfreeze', 'purpose', 'sub_kind', 'plan'));
