ALTER TABLE fund ADD COLUMN opening_date date;
CREATE TABLE voucher(
 company bigint NOT NULL REFERENCES tenant,
 id bigint NOT NULL DEFAULT nextval('id_seq'),
 type text NOT NULL CHECK(type IN ('income','expense','match','receive','pay')),
 date date NOT NULL,
 no text NOT NULL,
 key text NOT NULL,
 hash text NOT NULL,
 party bigint, fund bigint, item bigint, accounts bigint[] NOT NULL DEFAULT '{}',
 object text NOT NULL DEFAULT '',
 amount numeric(40,2) NOT NULL CHECK(amount>0),
 entries jsonb NOT NULL DEFAULT '{}',
 attachments bigint[] NOT NULL DEFAULT '{}',
 note text NOT NULL DEFAULT '',
 status text NOT NULL DEFAULT 'draft' CHECK(status IN ('draft','done','void')),
 maker bigint NOT NULL, approver bigint, version int NOT NULL DEFAULT 1,
 PRIMARY KEY(company,id), UNIQUE(company,key), UNIQUE(company,type,no),
 FOREIGN KEY(company,party) REFERENCES party(company,id),
 FOREIGN KEY(company,fund) REFERENCES fund(company,id),
 FOREIGN KEY(company,item) REFERENCES cash_item(company,id)
);
CREATE INDEX voucher_by_date ON voucher(company,type,date,id);
ALTER TABLE cash ADD COLUMN voucher bigint, ADD FOREIGN KEY(company,voucher) REFERENCES voucher(company,id);
CREATE INDEX cash_voucher ON cash(company,voucher) WHERE voucher IS NOT NULL;
CREATE TABLE voucher_split(
 company bigint NOT NULL,
 voucher bigint NOT NULL,
 cash bigint NOT NULL,
 doc bigint NOT NULL,
 amount numeric(40,2) NOT NULL CHECK(amount>0),
 PRIMARY KEY(company,voucher,cash,doc),
 FOREIGN KEY(company,voucher) REFERENCES voucher(company,id),
 FOREIGN KEY(company,cash) REFERENCES cash(company,id),
 FOREIGN KEY(company,doc) REFERENCES doc(company,id)
);
CREATE INDEX split_cash ON voucher_split(company,cash);
CREATE INDEX split_doc ON voucher_split(company,doc);
ALTER TABLE voucher ENABLE ROW LEVEL SECURITY;
ALTER TABLE voucher_split ENABLE ROW LEVEL SECURITY;
CREATE POLICY scope ON voucher USING (company=current_setting('app.company')::bigint);
CREATE POLICY staff ON voucher AS RESTRICTIVE USING (
 (permitted('employees') IS NULL OR maker=ANY(permitted('employees'))) AND
 (permitted('funds') IS NULL OR accounts<@permitted('funds') AND (fund IS NULL OR fund=ANY(permitted('funds')))) AND
 (party IS NULL OR EXISTS (SELECT 1 FROM party p WHERE p.id=voucher.party))
);
CREATE POLICY scope ON voucher_split USING (company=current_setting('app.company')::bigint);
GRANT SELECT, INSERT, UPDATE ON voucher TO erp_app;
GRANT SELECT, INSERT, DELETE ON voucher_split TO erp_app;
