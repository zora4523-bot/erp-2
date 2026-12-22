-- 追溯按基本单位记。空批号专用于独立副数量，不参与批次分配。
ALTER TABLE product
  ADD COLUMN batched boolean NOT NULL DEFAULT false,
  ADD COLUMN shelf_days int CHECK (shelf_days BETWEEN 1 AND 36500),
  ADD COLUMN serialized boolean NOT NULL DEFAULT false,
  ADD COLUMN secondary_unit text NOT NULL DEFAULT '',
  ADD COLUMN location text NOT NULL DEFAULT '',
  ADD COLUMN attributes jsonb NOT NULL DEFAULT '{}',
  ADD COLUMN family text NOT NULL DEFAULT '',
  ADD COLUMN sale_unit text NOT NULL DEFAULT '',
  ADD COLUMN buy_unit text NOT NULL DEFAULT '';

ALTER TABLE doc_line
  ADD COLUMN warehouse bigint,
  ADD COLUMN secondary numeric(40,6) NOT NULL DEFAULT 0,
  ADD COLUMN output boolean NOT NULL DEFAULT false,
  ADD COLUMN weight numeric(40,6) NOT NULL DEFAULT 1,
  ADD COLUMN tracking jsonb NOT NULL DEFAULT '{}',
  ADD COLUMN batches jsonb NOT NULL DEFAULT '[]',
  ADD FOREIGN KEY (company, warehouse) REFERENCES warehouse(company, id);
CREATE INDEX doc_line_warehouse ON doc_line(company, warehouse, doc) WHERE warehouse IS NOT NULL;

CREATE TABLE lot (
  company bigint NOT NULL, product bigint NOT NULL, batch text NOT NULL,
  made date, expires date NOT NULL,
  PRIMARY KEY(company, product, batch),
  FOREIGN KEY(company, product) REFERENCES product(company, id),
  CHECK (batch <> '' AND (made IS NULL OR expires >= made))
);
CREATE INDEX lot_expiry ON lot(company, expires, product);
CREATE TABLE trace_stock (
  company bigint NOT NULL, product bigint NOT NULL, warehouse bigint NOT NULL,
  batch text NOT NULL, qty numeric(40,6) NOT NULL CHECK(qty >= 0),
  secondary numeric(40,6) NOT NULL DEFAULT 0 CHECK(secondary>=0),
  PRIMARY KEY(company, product, warehouse, batch),
  FOREIGN KEY(company, product) REFERENCES product(company, id),
  FOREIGN KEY(company, warehouse) REFERENCES warehouse(company, id)
);
CREATE INDEX trace_wh ON trace_stock(company, warehouse, product) WHERE qty > 0;
CREATE TABLE trace_move (
  company bigint NOT NULL, id bigint NOT NULL DEFAULT nextval('id_seq'),
  doc bigint NOT NULL, n int NOT NULL, product bigint NOT NULL, warehouse bigint NOT NULL,
  batch text NOT NULL, qty numeric(40,6) NOT NULL, secondary numeric(40,6) NOT NULL DEFAULT 0,
  undo boolean NOT NULL,
  kind text NOT NULL, at timestamptz NOT NULL DEFAULT clock_timestamp(),
  PRIMARY KEY(company, id),
  FOREIGN KEY(company, doc) REFERENCES doc(company, id),
  FOREIGN KEY(company, product) REFERENCES product(company, id),
  FOREIGN KEY(company, warehouse) REFERENCES warehouse(company, id)
);
CREATE INDEX trace_doc ON trace_move(company, doc, n);
CREATE INDEX trace_time ON trace_move(company, product, warehouse, batch, at);

-- 当前串码记录只指向一个有效步骤。冲销回到上一步，同时保留冲销事件。
CREATE TABLE serial_step (
  company bigint NOT NULL, id bigint NOT NULL DEFAULT nextval('id_seq'),
  code text NOT NULL, product bigint NOT NULL, batch text NOT NULL, warehouse bigint NOT NULL,
  state text NOT NULL CHECK(state IN ('in','sold','out','void')),
  doc bigint NOT NULL, n int NOT NULL, prior bigint, undo boolean NOT NULL,
  at timestamptz NOT NULL DEFAULT clock_timestamp(),
  PRIMARY KEY(company, id),
  FOREIGN KEY(company, doc) REFERENCES doc(company, id),
  FOREIGN KEY(company, product) REFERENCES product(company, id),
  FOREIGN KEY(company, warehouse) REFERENCES warehouse(company, id)
);
CREATE INDEX serial_count ON serial_step(company, product, batch, at);
CREATE INDEX serial_path ON serial_step(company, code, id);
CREATE INDEX serial_doc ON serial_step(company, doc, undo, id);
CREATE TABLE serial_card (
  company bigint NOT NULL, code text NOT NULL, step bigint,
  PRIMARY KEY(company, code),
  FOREIGN KEY(company, step) REFERENCES serial_step(company, id)
);
CREATE INDEX serial_current ON serial_card(company,step);

DO $$
DECLARE t text;
BEGIN
  FOREACH t IN ARRAY ARRAY['lot','trace_stock','trace_move','serial_step','serial_card'] LOOP
    EXECUTE format('ALTER TABLE %I ENABLE ROW LEVEL SECURITY', t);
    EXECUTE format('CREATE POLICY scope ON %I USING (company = current_setting(''app.company'')::bigint)', t);
    EXECUTE format('GRANT SELECT, INSERT ON %I TO erp_app', t);
  END LOOP;
END $$;
GRANT UPDATE ON trace_stock, serial_card TO erp_app;
