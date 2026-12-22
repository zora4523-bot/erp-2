
-- 备注只供有权管理员工的人查看。操作单据的登录账号保持独立，不能代签操作日志。
ALTER TABLE member ADD COLUMN note text NOT NULL DEFAULT '';
