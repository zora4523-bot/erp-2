-- 库存占用按授权仓统计，整张单的查看权限不能让同仓的预留量消失。
-- 仅返回商品、仓库与数量。函数所有者可读原单，所以独立限制企业、账套、门店和两层仓库授权。
CREATE FUNCTION stock_pending(products bigint[], location_id bigint, selection bigint[])
RETURNS TABLE(product bigint, wh bigint, incoming numeric, outgoing numeric)
LANGUAGE sql STABLE SECURITY DEFINER
SET search_path = pg_catalog, public, pg_temp
BEGIN ATOMIC
    WITH locations AS MATERIALIZED (
        SELECT h.id FROM warehouse h
        WHERE h.company=current_setting('app.company')::bigint AND h.edition=current_edition()
          AND (permitted('stores') IS NULL OR h.store=ANY(permitted('stores')))
          AND (permitted('warehouses') IS NULL OR h.id=ANY(permitted('warehouses')))
          AND (permitted('stock') IS NULL OR h.id=ANY(permitted('stock')))
          AND (location_id IS NULL OR h.id=location_id)
          AND (selection IS NULL OR h.id=ANY(selection))
    )
    SELECT l.product,h.id,
           coalesce(sum(l.base-l.done) FILTER (WHERE x.incoming),0),
           coalesce(sum(l.base-l.done) FILTER (WHERE NOT x.incoming),0)
      FROM doc_line l JOIN doc d ON (d.company,d.edition,d.id)=(l.company,l.edition,l.doc)
      CROSS JOIN LATERAL (VALUES
          (coalesce(l.warehouse,d.warehouse),d.type IN ('purchase','purchase_order','sale_return','stock_in') OR l.output),
          (d.to_warehouse,true)
      ) x(wh,incoming) JOIN locations h ON h.id=x.wh
     WHERE l.company=current_setting('app.company')::bigint AND l.edition=current_edition()
       AND l.product=ANY(products) AND l.base>l.done
       AND ((d.type IN ('sale_order','purchase_order') AND d.status='done' AND NOT d.closed)
        OR (d.type IN ('sale','purchase','sale_return','purchase_return','stock_in','stock_out','assemble','disassemble','transfer')
            AND d.status='draft' AND (l.src_line IS NULL OR d.type NOT IN ('sale','purchase'))))
     GROUP BY l.product,h.id;
END;
REVOKE ALL ON FUNCTION stock_pending(bigint[],bigint,bigint[]) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION stock_pending(bigint[],bigint,bigint[]) TO erp_app;
