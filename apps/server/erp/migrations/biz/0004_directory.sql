-- 门店与职员跨账套保留。独立业务员编号取负数，老单据仍按账号显示。
CREATE TABLE store(
  company bigint NOT NULL REFERENCES tenant,
  id bigint NOT NULL DEFAULT nextval('id_seq'),
  name text NOT NULL,
  info jsonb NOT NULL DEFAULT '{}',
  active boolean NOT NULL DEFAULT true,
  PRIMARY KEY(company,id), UNIQUE(company,name)
);
CREATE TABLE salesperson(
  company bigint NOT NULL REFERENCES tenant,
  id bigint NOT NULL DEFAULT -nextval('id_seq') CHECK(id < 0),
  name text NOT NULL,
  store bigint,
  phone text NOT NULL DEFAULT '',
  active boolean NOT NULL DEFAULT true,
  PRIMARY KEY(company,id), UNIQUE(company,name),
  FOREIGN KEY(company,store) REFERENCES store(company,id)
);
CREATE TABLE directory(
  company bigint NOT NULL REFERENCES tenant,
  id bigint NOT NULL DEFAULT nextval('id_seq'),
  kind text NOT NULL,
  name text NOT NULL,
  options text[] NOT NULL DEFAULT '{}',
  active boolean NOT NULL DEFAULT true,
  PRIMARY KEY(company,id), UNIQUE(company,kind,name)
);
DO $$
DECLARE t text;
BEGIN
  FOREACH t IN ARRAY ARRAY['store','salesperson','directory'] LOOP
    EXECUTE format('ALTER TABLE %I ENABLE ROW LEVEL SECURITY', t);
    EXECUTE format('CREATE POLICY scope ON %I USING (company = current_setting(''app.company'')::bigint)', t);
    EXECUTE format('GRANT SELECT, INSERT, UPDATE ON %I TO erp_app', t);
  END LOOP;
END $$;
ALTER TABLE warehouse ADD COLUMN store bigint, ADD FOREIGN KEY(company,store) REFERENCES store(company,id);
ALTER TABLE member ADD COLUMN store bigint, ADD COLUMN scopes jsonb NOT NULL DEFAULT '{}';
ALTER TABLE party ADD COLUMN profile jsonb NOT NULL DEFAULT '{}';
CREATE UNIQUE INDEX party_default ON party(company,kind) WHERE is_default;
ALTER TABLE doc ADD COLUMN store bigint, ADD FOREIGN KEY(company,store) REFERENCES store(company,id);
ALTER TABLE cash ADD COLUMN accounts bigint[] NOT NULL DEFAULT '{}';
UPDATE cash c SET accounts=ARRAY(SELECT fund FROM cash_fund f WHERE f.company=c.company AND f.cash=c.id);

-- 查账的辅助条件与企业隔离并存。参数未给为全部，空数组为一项也不允许。
CREATE FUNCTION permitted(k text) RETURNS bigint[] LANGUAGE sql STABLE AS
  $$ SELECT nullif(current_setting('app.limits.'||k,true),'')::bigint[] $$;
CREATE POLICY staff ON store AS RESTRICTIVE USING (permitted('stores') IS NULL OR id=ANY(permitted('stores')));
CREATE POLICY staff ON salesperson AS RESTRICTIVE USING (permitted('stores') IS NULL OR store=ANY(permitted('stores')));
CREATE POLICY staff ON warehouse AS RESTRICTIVE USING (permitted('stores') IS NULL OR store=ANY(permitted('stores')));
CREATE POLICY staff ON party AS RESTRICTIVE USING (permitted(kind||'s') IS NULL OR id=ANY(permitted(kind||'s')));
CREATE POLICY staff ON fund AS RESTRICTIVE USING (permitted('funds') IS NULL OR id=ANY(permitted('funds')));
CREATE POLICY staff ON doc AS RESTRICTIVE USING (
 (permitted('employees') IS NULL OR maker=ANY(permitted('employees'))) AND
 (permitted('stores') IS NULL OR store=ANY(permitted('stores')) OR type='debt') AND
 (permitted('funds') IS NULL OR paid_fund IS NULL OR paid_fund=ANY(permitted('funds'))) AND
 (party IS NULL OR (permitted('customers') IS NULL AND permitted('suppliers') IS NULL) OR EXISTS (SELECT 1 FROM party p WHERE p.id=doc.party)) AND
 (type<>'transfer' OR permitted('transfer') IS NULL OR ARRAY[warehouse,to_warehouse]<@permitted('transfer'))
);
CREATE POLICY staff ON cash AS RESTRICTIVE USING (
 (permitted('employees') IS NULL OR maker=ANY(permitted('employees'))) AND
 (permitted('funds') IS NULL OR accounts<@permitted('funds')) AND
 (party IS NULL OR (permitted('customers') IS NULL AND permitted('suppliers') IS NULL) OR EXISTS (SELECT 1 FROM party p WHERE p.id=cash.party))
);
CREATE POLICY staff ON fund_move AS RESTRICTIVE FOR SELECT USING (
 (permitted('funds') IS NULL OR fund=ANY(permitted('funds'))) AND
 (cash IS NULL OR permitted('active') IS NULL OR EXISTS(SELECT 1 FROM cash c WHERE c.id=fund_move.cash))
);
CREATE POLICY staff ON party_move AS RESTRICTIVE FOR SELECT USING (
 permitted('active') IS NULL OR (EXISTS(SELECT 1 FROM party p WHERE p.id=party_move.party)
 AND (cash IS NULL OR EXISTS(SELECT 1 FROM cash c WHERE c.id=party_move.cash))
 AND (doc IS NULL OR EXISTS(SELECT 1 FROM doc d WHERE d.id=party_move.doc)))
);
CREATE POLICY staff ON log AS RESTRICTIVE FOR SELECT USING (
 permitted('active') IS NULL OR account=nullif(current_setting('app.employee',true),'')::bigint
);
DROP FUNCTION enter(bigint, bigint);
CREATE FUNCTION enter(c bigint, a bigint) RETURNS TABLE(
  tenant_name text, moved boolean, settings jsonb, today date,
  name text, phone text, role text, perms text[], see_cost boolean, own_only boolean, warehouses bigint[], active boolean,
  store bigint, scopes jsonb)
LANGUAGE plpgsql AS $$
BEGIN
  PERFORM set_config('app.company', c::text, true);
  PERFORM set_config('app.employee', a::text, true);
  PERFORM pg_advisory_xact_lock_shared(c);
  RETURN QUERY SELECT t.name, t.frozen, t.settings, current_date,
      m.name, m.phone, m.role, m.perms, m.see_cost, m.own_only, m.warehouses, m.active, m.store, m.scopes
    FROM member m JOIN tenant t ON t.id = m.company WHERE m.company = c AND m.account = a;
END $$;
