-- 默认客户可以改，散客仍独立标识，禁止不同散客共用余额。
ALTER TABLE party ADD COLUMN walkin boolean NOT NULL DEFAULT false;
UPDATE party SET walkin=true WHERE is_default AND kind='customer';

ALTER TABLE doc ADD COLUMN tax numeric(40,2) NOT NULL DEFAULT 0,
 ADD COLUMN expense numeric(40,2) NOT NULL DEFAULT 0,
 ADD COLUMN expenses jsonb NOT NULL DEFAULT '[]',
 ADD COLUMN accounts bigint[] NOT NULL DEFAULT '{}',
 ADD COLUMN redeem numeric(40,2) NOT NULL DEFAULT 0 CHECK(redeem>=0),
 ADD COLUMN deposit numeric(40,2) CHECK(deposit>=0),
 ADD COLUMN points numeric(40,2) NOT NULL DEFAULT 0,
 ADD COLUMN invoice text NOT NULL DEFAULT '',
 ADD COLUMN attachments bigint[] NOT NULL DEFAULT '{}',
 ADD COLUMN price_level text NOT NULL DEFAULT '',
 ADD COLUMN delivery text NOT NULL DEFAULT '';
ALTER TABLE doc_line ADD COLUMN tax_rate numeric(10,4) NOT NULL DEFAULT 0,
 ADD COLUMN tax_included boolean NOT NULL DEFAULT false,
 ADD COLUMN tax numeric(40,2) NOT NULL DEFAULT 0,
 ADD COLUMN expense numeric(40,2) NOT NULL DEFAULT 0,
 ADD COLUMN points numeric(40,2) NOT NULL DEFAULT 0;
CREATE POLICY spend ON doc AS RESTRICTIVE USING (permitted('funds') IS NULL OR accounts<@permitted('funds'));

-- 充值实收只走资金，赠送只走余额，消费和积分冲正都保留原始流水。
CREATE TABLE wallet_move(
 company bigint NOT NULL REFERENCES tenant,
 id bigint NOT NULL DEFAULT nextval('id_seq'),
 party bigint NOT NULL,
 date date NOT NULL,
 at timestamptz NOT NULL DEFAULT now(),
 delta numeric(40,2) NOT NULL,
 bonus numeric(40,2) NOT NULL DEFAULT 0,
 points numeric(40,2) NOT NULL,
 balance numeric(40,2) NOT NULL CHECK(balance>=0),
 score numeric(40,2) NOT NULL,
 doc bigint, cash bigint,
 maker bigint NOT NULL,
 undo boolean NOT NULL DEFAULT false,
 note text NOT NULL DEFAULT '',
 PRIMARY KEY(company,id),
 FOREIGN KEY(company,party) REFERENCES party(company,id),
 FOREIGN KEY(company,doc) REFERENCES doc(company,id),
 FOREIGN KEY(company,cash) REFERENCES cash(company,id)
);
CREATE INDEX wallet_history ON wallet_move(company,party,id);
CREATE INDEX wallet_receipt ON wallet_move(company,cash) WHERE cash IS NOT NULL;
ALTER TABLE wallet_move ENABLE ROW LEVEL SECURITY;
CREATE POLICY scope ON wallet_move USING (company=current_setting('app.company')::bigint AND EXISTS(SELECT 1 FROM party p WHERE p.id=wallet_move.party));
GRANT SELECT,INSERT ON wallet_move TO erp_app;
