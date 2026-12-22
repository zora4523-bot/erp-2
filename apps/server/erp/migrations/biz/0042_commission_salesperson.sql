-- 沿用单据上的人员编号。正数引用登录职员，负数引用独立业务员，空值为企业默认。
-- 保持 account 上现有的版本唯一约束、日期索引和历史数据。
ALTER TABLE commission_plan
    DROP CONSTRAINT commission_plan_company_account_fkey,
    ADD CONSTRAINT commission_plan_nonzero CHECK (account <> 0),
    ADD COLUMN employee_ref bigint GENERATED ALWAYS AS (CASE WHEN account > 0 THEN account END) STORED,
    ADD COLUMN salesperson_ref bigint GENERATED ALWAYS AS (CASE WHEN account < 0 THEN account END) STORED,
    ADD FOREIGN KEY (company, employee_ref) REFERENCES member(company, account),
    ADD FOREIGN KEY (company, salesperson_ref) REFERENCES salesperson(company, id);
