-- 业务库各自有一段原始序号。搬回低编号库时，只为搬迁企业平移编号，
-- 保留历史主外键、已读位置、最近一笔流水的先后关系，不改其他企业的发号器。
ALTER TABLE tenant ADD COLUMN id_shift bigint NOT NULL DEFAULT 0;

CREATE FUNCTION business_id() RETURNS bigint LANGUAGE sql VOLATILE AS $$
 SELECT nextval('id_seq') + coalesce(nullif(current_setting('app.id_shift',true),''),'0')::bigint
$$;

-- 同时处理旧版已经搬回的企业。每张表只在升级时查一次超出本库号段的旧记录。
DO $$
DECLARE
 t regclass;
 span constant bigint := 1000000000000;
 base bigint := (SELECT last_value FROM id_seq) / span * span;
BEGIN
 FOREACH t IN ARRAY ARRAY['warehouse','category','product','party','fund','doc','stock_move','cash_item',
     'cash','party_move','fund_move','log','file','trace_move','serial_step','store','salesperson',
     'directory','wallet_move','voucher','content','printer_box','print_job','ledger_book']::regclass[]
 LOOP
   EXECUTE format($q$UPDATE tenant AS t SET id_shift=greatest(t.id_shift,(x.top/$1+1)*$1-$2)
     FROM (SELECT company,max(abs(id)) AS top FROM %s WHERE abs(id)>=$2+$1 GROUP BY company) x
     WHERE t.id=x.company$q$,t) USING span,base;
   IF t <> 'ledger_book'::regclass THEN
     EXECUTE format('ALTER TABLE %s ALTER COLUMN id SET DEFAULT %sbusiness_id()',t,
                    CASE WHEN t='salesperson'::regclass THEN '-' ELSE '' END);
   END IF;
 END LOOP;
 UPDATE tenant SET id_shift=greatest(id_shift,(generation/span+1)*span-base)
 WHERE generation>=base+span;
END $$;

CREATE OR REPLACE FUNCTION enter(c bigint,a bigint) RETURNS TABLE(
  tenant_name text, moved boolean, settings jsonb, today date,
  name text, phone text, role text, perms text[], see_cost boolean, own_only boolean, warehouses bigint[], active boolean,
  store bigint, scopes jsonb, edition bigint, generation bigint)
LANGUAGE plpgsql AS $$
BEGIN
  PERFORM set_config('app.company',c::text,true);
  PERFORM set_config('app.employee',a::text,true);
  PERFORM pg_advisory_xact_lock_shared(c);
  PERFORM set_config('app.edition',t.edition::text,true), set_config('app.id_shift',t.id_shift::text,true)
    FROM tenant t WHERE t.id=c;
  RETURN QUERY SELECT t.name,t.frozen,t.settings,current_date,
      m.name,m.phone,m.role,m.perms,m.see_cost,m.own_only,m.warehouses,m.active,m.store,m.scopes,t.edition,t.generation
    FROM member m JOIN tenant t ON t.id=m.company WHERE m.company=c AND m.account=a;
END $$;
