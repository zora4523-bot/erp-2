CREATE TABLE content(
 company bigint NOT NULL REFERENCES tenant,
 id bigint NOT NULL DEFAULT nextval('id_seq'),
 kind text NOT NULL,
 title text NOT NULL,
 body text NOT NULL,
 url text NOT NULL,
 maker bigint NOT NULL,
 at timestamptz NOT NULL DEFAULT now(),
 active boolean NOT NULL DEFAULT true,
 PRIMARY KEY(company,id)
);
CREATE INDEX content_kind ON content(company,kind,id);
ALTER TABLE content ENABLE ROW LEVEL SECURITY;
CREATE POLICY scope ON content USING (company=current_setting('app.company')::bigint);
GRANT SELECT,INSERT ON content TO erp_app;
GRANT UPDATE(active) ON content TO erp_app;
ALTER TABLE member ADD COLUMN read_through bigint NOT NULL DEFAULT 0;
