-- 只读待办凭据依附于会话，换店、改密时置空，注销随会话删除。
ALTER TABLE session ADD COLUMN reminder bytea;
CREATE UNIQUE INDEX session_reminder_idx ON session(reminder) WHERE reminder IS NOT NULL;
