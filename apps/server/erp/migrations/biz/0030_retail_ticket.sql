-- 小票是原货单的补充，状态以货单为准。积分为有符号快照，退货与兑换为负。
CREATE TABLE retail_ticket(
  company bigint NOT NULL,
  doc bigint NOT NULL,
  party bigint NOT NULL,
  kind text NOT NULL CHECK (kind IN ('sale', 'sale_return', 'exchange')),
  points numeric(40,2) NOT NULL,
  line_points numeric(40,2)[] NOT NULL DEFAULT '{}',
  native boolean NOT NULL,
  hash text NOT NULL,
  PRIMARY KEY (company, doc),
  FOREIGN KEY (company, doc) REFERENCES doc(company, id),
  FOREIGN KEY (company, party) REFERENCES party(company, id),
  CHECK (CASE WHEN kind='sale' THEN points>=0 ELSE points<=0 END)
);
CREATE INDEX ON retail_ticket(company, party, doc);
ALTER TABLE retail_ticket ENABLE ROW LEVEL SECURITY;
CREATE POLICY scope ON retail_ticket USING (company=current_setting('app.company')::bigint);
GRANT SELECT, INSERT ON retail_ticket TO erp_app;
