-- 商品图片为企业共享资料。业务附件只能绑定到上传时的账套和相应用途。
ALTER TABLE file
    ADD COLUMN purpose text NOT NULL DEFAULT '' CHECK (purpose IN ('','sale','buy','cash','stock')),
    ADD COLUMN book bigint,
    ADD COLUMN parent bigint;
GRANT UPDATE(parent) ON file TO erp_app;
