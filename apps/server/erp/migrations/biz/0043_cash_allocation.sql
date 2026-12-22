-- 余款分配、释放和冲回都推进版本。旧客户端手工分配没有版本，只保留最近一次的摘要。
ALTER TABLE cash
    ADD COLUMN allocation_version bigint NOT NULL DEFAULT 1,
    ADD COLUMN last_manual text;
