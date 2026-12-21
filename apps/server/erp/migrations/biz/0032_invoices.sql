-- 销售与采购发票登记台账（仅内部业务登记，不接税务服务，不动库存/资金/往来流水）
CREATE TABLE invoice(
  company     bigint NOT NULL REFERENCES tenant,
  edition bigint NOT NULL DEFAULT business_edition(),
  id          bigint NOT NULL DEFAULT nextval('id_seq'),
  side        text NOT NULL CHECK (side IN ('sales', 'purchases')),
  no          text NOT NULL CHECK (btrim(no) <> ''),
  key         text NOT NULL,
  date        date NOT NULL,
  party       bigint NOT NULL,
  amount      numeric(40,2) NOT NULL CHECK (amount > 0),
  status      text NOT NULL DEFAULT 'done' CHECK (status IN ('done', 'void')),
  note        text NOT NULL DEFAULT '',
  hash        text NOT NULL DEFAULT '',
  maker       bigint NOT NULL,
  created_at  timestamptz NOT NULL DEFAULT now(),
  void_by     bigint,
  void_at     timestamptz,
  void_reason text NOT NULL DEFAULT '',
  PRIMARY KEY (company, edition, id),
  UNIQUE (company, edition, key),
  FOREIGN KEY (company, maker) REFERENCES member(company, account),
  FOREIGN KEY (company, void_by) REFERENCES member(company, account),
  CHECK ((status = 'done' AND void_by IS NULL AND void_at IS NULL) OR (status = 'void' AND void_by IS NOT NULL AND void_at IS NOT NULL))
);
SELECT link_business_row('invoice', 'party', 'party');
CREATE INDEX ON invoice(company, edition, side, date, id);
CREATE INDEX ON invoice(company, edition, party, status, id);
CREATE INDEX ON invoice(company, edition, side, no);

CREATE TABLE invoice_doc(
  company bigint NOT NULL,
  edition bigint NOT NULL DEFAULT business_edition(),
  invoice bigint NOT NULL,
  doc     bigint NOT NULL,
  amount  numeric(40,2) NOT NULL CHECK (amount > 0),
  PRIMARY KEY (company, edition, invoice, doc),
  FOREIGN KEY (company, edition, invoice) REFERENCES invoice(company, edition, id)
);
SELECT link_business_row('invoice_doc', 'doc', 'doc');
CREATE INDEX ON invoice_doc(company, edition, doc);

ALTER TABLE invoice ENABLE ROW LEVEL SECURITY;
CREATE POLICY scope ON invoice USING (company = current_setting('app.company')::bigint AND edition=business_edition());
GRANT SELECT, INSERT ON invoice TO erp_app;
GRANT UPDATE (status, void_by, void_at, void_reason) ON invoice TO erp_app;

ALTER TABLE invoice_doc ENABLE ROW LEVEL SECURITY;
CREATE POLICY scope ON invoice_doc USING (company = current_setting('app.company')::bigint AND edition=business_edition());
GRANT SELECT, INSERT ON invoice_doc TO erp_app;
