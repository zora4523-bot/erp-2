-- 制单归属可以委托，登录账号 maker 始终不变。空值沿用原制单人。
ALTER TABLE doc ADD COLUMN prepared_by bigint,
    ADD FOREIGN KEY (company, prepared_by) REFERENCES member(company, account);
CREATE POLICY preparer ON doc AS RESTRICTIVE USING (
    prepared_by IS NULL OR permitted('employees') IS NULL OR prepared_by=ANY(permitted('employees'))
);
