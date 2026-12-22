CREATE TABLE printer_box(
 company bigint NOT NULL REFERENCES tenant,
 id bigint NOT NULL DEFAULT nextval('id_seq'),
 name text NOT NULL,
 proof text NOT NULL,
 active boolean NOT NULL DEFAULT true,
 seen timestamptz,
 PRIMARY KEY(company,id), UNIQUE(company,proof)
);
CREATE TABLE print_job(
 company bigint NOT NULL REFERENCES tenant,
 edition bigint NOT NULL DEFAULT current_edition(),
 id bigint NOT NULL DEFAULT nextval('id_seq'),
 maker bigint NOT NULL,
 box bigint NOT NULL,
 doc bigint,
 key text NOT NULL,
 request jsonb NOT NULL,
 payload bytea,
 fingerprint bytea NOT NULL,
 copies int NOT NULL,
 created_at timestamptz NOT NULL DEFAULT now(),
 expires_at timestamptz NOT NULL DEFAULT now()+interval '2 minutes',
 state text NOT NULL DEFAULT 'queued' CHECK(state IN ('queued','claimed','sent','failed','expired','unknown')),
 note text NOT NULL DEFAULT '',
 PRIMARY KEY(company,edition,id),
 UNIQUE(company,edition,maker,key),
 FOREIGN KEY(company,box) REFERENCES printer_box(company,id),
 FOREIGN KEY(company,edition,doc) REFERENCES doc(company,edition,id)
);
CREATE INDEX print_queue ON print_job(company,edition,box,id) WHERE state='queued';
CREATE INDEX print_deadline ON print_job(company,edition,expires_at) WHERE state IN ('queued','claimed');
CREATE INDEX print_history ON print_job(company,edition,doc,id);
ALTER TABLE printer_box ENABLE ROW LEVEL SECURITY;
ALTER TABLE print_job ENABLE ROW LEVEL SECURITY;
CREATE POLICY scope ON printer_box USING(company=current_setting('app.company')::bigint);
CREATE POLICY scope ON print_job USING(company=current_setting('app.company')::bigint AND edition=current_edition());
GRANT SELECT,INSERT ON printer_box, print_job TO erp_app;
GRANT UPDATE(seen,active,name) ON printer_box TO erp_app;
GRANT UPDATE(state,note,payload,expires_at) ON print_job TO erp_app;
