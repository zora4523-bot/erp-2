-- 新账套以原企业为边界。原始流水保持不动，跨账套也不能引用其他版本的单据或商品。
ALTER TABLE tenant ADD COLUMN edition bigint NOT NULL DEFAULT 0,
 ADD COLUMN generation bigint NOT NULL DEFAULT 0,
 ADD COLUMN pending jsonb;
GRANT UPDATE(edition,generation,pending) ON tenant TO erp_app;

CREATE TABLE ledger_book(
 company bigint NOT NULL REFERENCES tenant,
 id bigint NOT NULL,
 mode text NOT NULL,
 created_at timestamptz NOT NULL DEFAULT now(),
 archived_at timestamptz,
 maker bigint NOT NULL,
 totals jsonb NOT NULL DEFAULT '{}',
 PRIMARY KEY(company,id)
);
ALTER TABLE ledger_book ENABLE ROW LEVEL SECURITY;
CREATE POLICY scope ON ledger_book USING (company=current_setting('app.company')::bigint);
GRANT SELECT,INSERT,UPDATE ON ledger_book TO erp_app;

CREATE FUNCTION current_edition() RETURNS bigint LANGUAGE sql STABLE AS
 $$ SELECT coalesce(nullif(current_setting('app.edition',true),''),'0')::bigint $$;

-- 原主键、唯一约束和复合外键均以 company 起始。保留约束名称与原有部分索引的筛选条件。
DO $$
DECLARE
 tables regclass[] := ARRAY['category','product','product_unit','product_cost','warehouse','stock','fund','party',
   'doc','doc_line','stock_move','party_move','fund_move','cash','cash_fund','alloc','lot','trace_stock','trace_move',
   'serial_card','serial_step','wallet_move','voucher','voucher_split']::regclass[];
 t regclass;
 r record;
 fks text[] := '{}';
 statement text;
BEGIN
 FOREACH t IN ARRAY tables LOOP
   EXECUTE format('ALTER TABLE %s ADD COLUMN edition bigint NOT NULL DEFAULT 0',t);
   EXECUTE format('ALTER TABLE %s ALTER COLUMN edition SET DEFAULT current_edition()',t);
   EXECUTE format($policy$CREATE POLICY book ON %s AS RESTRICTIVE
     USING (edition=current_edition())
     WITH CHECK (edition=coalesce(nullif(current_setting('app.destination',true),'')::bigint,current_edition()))$policy$,t);
 END LOOP;

 FOR r IN SELECT conrelid::regclass AS tbl, conname, pg_get_constraintdef(oid) AS def
     FROM pg_constraint WHERE contype='f' AND confrelid=ANY(tables) LOOP
   IF NOT r.tbl=ANY(tables) THEN
     RAISE EXCEPTION '请明确跨账套外键 %',r.conname;
   END IF;
   fks:=array_append(fks,format('ALTER TABLE %s ADD CONSTRAINT %I %s',r.tbl,r.conname,replace(r.def,'(company,','(company, edition,')));
   EXECUTE format('ALTER TABLE %s DROP CONSTRAINT %I',r.tbl,r.conname);
 END LOOP;
 FOR r IN SELECT conrelid::regclass AS tbl, conname, pg_get_constraintdef(oid) AS def
     FROM pg_constraint WHERE contype IN ('p','u') AND conrelid=ANY(tables) LOOP
   EXECUTE format('ALTER TABLE %s DROP CONSTRAINT %I',r.tbl,r.conname);
   EXECUTE format('ALTER TABLE %s ADD CONSTRAINT %I %s',r.tbl,r.conname,replace(r.def,'(company,','(company, edition,'));
 END LOOP;
 FOR r IN SELECT indexrelid::regclass AS idx, pg_get_indexdef(indexrelid) AS def
     FROM pg_index WHERE indrelid=ANY(tables) AND indisunique AND indpred IS NOT NULL LOOP
   EXECUTE format('DROP INDEX %s',r.idx);
   EXECUTE replace(r.def,'(company,','(company, edition,');
 END LOOP;
 FOREACH statement IN ARRAY fks LOOP
   EXECUTE statement;
 END LOOP;
END $$;

DROP FUNCTION enter(bigint,bigint);
CREATE FUNCTION enter(c bigint,a bigint) RETURNS TABLE(
  tenant_name text, moved boolean, settings jsonb, today date,
  name text, phone text, role text, perms text[], see_cost boolean, own_only boolean, warehouses bigint[], active boolean,
  store bigint, scopes jsonb, edition bigint, generation bigint)
LANGUAGE plpgsql AS $$
BEGIN
  PERFORM set_config('app.company',c::text,true);
  PERFORM set_config('app.employee',a::text,true);
  PERFORM pg_advisory_xact_lock_shared(c);
  PERFORM set_config('app.edition',t.edition::text,true) FROM tenant t WHERE t.id=c;
  RETURN QUERY SELECT t.name,t.frozen,t.settings,current_date,
      m.name,m.phone,m.role,m.perms,m.see_cost,m.own_only,m.warehouses,m.active,m.store,m.scopes,t.edition,t.generation
    FROM member m JOIN tenant t ON t.id=m.company WHERE m.company=c AND m.account=a;
END $$;
