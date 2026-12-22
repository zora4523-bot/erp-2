-- 批量商品维护的重试记录与业务变更一起提交，独立于单据流水号。
CREATE TABLE product_batch_receipt (
    company bigint NOT NULL REFERENCES tenant,
    edition bigint NOT NULL DEFAULT business_edition(),
    key text NOT NULL CHECK (length(key) BETWEEN 8 AND 64),
    maker bigint NOT NULL,
    request text NOT NULL,
    updated int NOT NULL CHECK (updated >= 0),
    skipped int NOT NULL CHECK (skipped >= 0),
    created_at timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (company, edition, key),
    FOREIGN KEY (company, maker) REFERENCES member(company, account)
);
ALTER TABLE product_batch_receipt ENABLE ROW LEVEL SECURITY;
CREATE POLICY scope ON product_batch_receipt
    USING (company = current_setting('app.company')::bigint AND edition = business_edition());
GRANT SELECT, INSERT ON product_batch_receipt TO erp_app;
