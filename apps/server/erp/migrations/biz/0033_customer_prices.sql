-- 多级客户商品定价：命名等级、客户等级归属、等级×商品价格表（基本单位）
CREATE TABLE customer_price_tier(
  company    bigint NOT NULL REFERENCES tenant,
  edition bigint NOT NULL DEFAULT business_edition(),
  id         bigint NOT NULL DEFAULT nextval('id_seq'),
  name       text NOT NULL CHECK (btrim(name) <> ''),
  sort       int NOT NULL DEFAULT 0,
  note       text NOT NULL DEFAULT '',
  active     boolean NOT NULL DEFAULT true,
  version    int NOT NULL DEFAULT 1,
  created_at timestamptz NOT NULL DEFAULT now(),
  updated_at timestamptz NOT NULL DEFAULT now(),
  PRIMARY KEY (company, edition, id),
  UNIQUE (company, edition, name)
);
CREATE INDEX ON customer_price_tier(company, edition, active, sort, id);

CREATE TABLE customer_price_party(
  company    bigint NOT NULL,
  edition bigint NOT NULL DEFAULT business_edition(),
  party      bigint NOT NULL,
  tier       bigint NOT NULL,
  updated_at timestamptz NOT NULL DEFAULT now(),
  PRIMARY KEY (company, edition, party),
  FOREIGN KEY (company, edition, tier) REFERENCES customer_price_tier(company, edition, id)
);
SELECT link_business_row('customer_price_party', 'party', 'party');
CREATE INDEX ON customer_price_party(company, edition, tier);

CREATE TABLE customer_price_item(
  company    bigint NOT NULL,
  edition bigint NOT NULL DEFAULT business_edition(),
  tier       bigint NOT NULL,
  product    bigint NOT NULL,
  price      numeric(40,4) NOT NULL CHECK (price > 0),
  mode       text NOT NULL DEFAULT 'price' CHECK (mode IN ('price', 'discounted')),
  version    int NOT NULL DEFAULT 1,
  updated_at timestamptz NOT NULL DEFAULT now(),
  PRIMARY KEY (company, edition, tier, product),
  FOREIGN KEY (company, edition, tier) REFERENCES customer_price_tier(company, edition, id)
);
SELECT link_business_row('customer_price_item', 'product', 'product');
CREATE INDEX ON customer_price_item(company, edition, product);

DO $$
DECLARE t text;
BEGIN
  FOREACH t IN ARRAY ARRAY['customer_price_tier', 'customer_price_party', 'customer_price_item'] LOOP
    EXECUTE format('ALTER TABLE %I ENABLE ROW LEVEL SECURITY', t);
    EXECUTE format('CREATE POLICY scope ON %I USING (company = current_setting(''app.company'')::bigint AND edition=business_edition())', t);
    EXECUTE format('GRANT SELECT, INSERT, UPDATE ON %I TO erp_app', t);
  END LOOP;
  FOREACH t IN ARRAY ARRAY['customer_price_party', 'customer_price_item'] LOOP
    EXECUTE format('GRANT DELETE ON %I TO erp_app', t);
  END LOOP;
END $$;
