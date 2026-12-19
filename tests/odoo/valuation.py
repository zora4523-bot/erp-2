"""Synthetic no-tax AVCO example. Each actual book is created in a temporary test database."""

from odoo import fields


def must(condition, why):
    if not condition:
        raise RuntimeError(why)


def provision(env):
    company = env.company
    cn = env.ref("base.cn")
    if company.chart_template != "cn":
        company.country_id = cn
        company.currency_id = env.ref("base.CNY")
        env["account.chart.template"].try_loading("cn", company, install_demo=False)
    company.write(
        dict(
            inventory_valuation="periodic",
            inventory_period="manual",
            cost_method="average",
            anglo_saxon_accounting=False,
            tax_calculation_rounding_method="round_per_line",
        )
    )
    env["stock.warehouse"].create(dict(name="Lab B", code="LBB", company_id=company.id))


def exercise(env):
    company = env.company
    cn = env.ref("base.cn")
    warehouse = env["stock.warehouse"].search(
        [("company_id", "=", company.id), ("code", "!=", "LBB")], limit=1
    )
    second = env["stock.warehouse"].search(
        [("company_id", "=", company.id), ("code", "=", "LBB")], limit=1
    )
    must(warehouse and second and warehouse != second, "provisioning not complete")
    partner = env["res.partner"].create(dict(name="Example", country_id=cn.id))
    category = env["product.category"].create(
        dict(name="Lab AVCO", property_cost_method="average", property_valuation="periodic")
    )
    item = env["product.product"].create(
        dict(
            name="Test pencils",
            type="consu",
            is_storable=True,
            categ_id=category.id,
            invoice_policy="delivery",
            list_price=12,
        )
    )
    entries = []

    def snapshot(step):
        entries.append(
            dict(
                step=step,
                on_hand=item.qty_available,
                average=round(item.standard_price, 6),
                inventory_value=round(item.total_value, 2),
            )
        )

    def transfer(pick):
        pick.ensure_one()
        pick.action_assign()
        for move in pick.move_ids:
            move.quantity = move.product_uom_qty
            move.picked = True
        pick.button_validate()
        must(pick.state == "done", "transfer not completed")
        pick.move_ids.ensure_one()
        return round(pick.move_ids.value, 2)

    def receive(store, n, price):
        order = env["purchase.order"].create(
            dict(
                partner_id=partner.id,
                picking_type_id=store.in_type_id.id,
                order_line=[
                    fields.Command.create(
                        dict(
                            product_id=item.id,
                            product_qty=n,
                            price_unit=price,
                            tax_ids=[fields.Command.clear()],
                        )
                    )
                ],
            )
        )
        order.button_confirm()
        transfer(order.picking_ids)
        order.action_create_invoice()
        invoice = order.invoice_ids
        invoice.ensure_one()
        invoice.invoice_date = fields.Date.context_today(invoice)
        invoice.action_post()
        must(invoice.state == "posted" and invoice.amount_total == price * n, "bill amount mismatch")
        snapshot(f"receive_{n}_at_{price}")

    receive(warehouse, 10, 5)
    receive(second, 10, 9)
    must(item.standard_price == 7, "expected mean 7")
    sale = env["sale.order"].create(
        dict(
            partner_id=partner.id,
            warehouse_id=warehouse.id,
            order_line=[
                fields.Command.create(
                    dict(
                        product_id=item.id,
                        product_uom_qty=3,
                        price_unit=12,
                        tax_ids=[fields.Command.clear()],
                    )
                )
            ],
        )
    )
    sale.action_confirm()
    pick = sale.picking_ids
    cost = transfer(pick)
    invoice = sale._create_invoices()
    invoice.action_post()
    snapshot("deliver_3")
    receive(warehouse, 3, 27)
    must(item.standard_price == 10, "expected mean 10 before return")
    ret = (
        env["stock.return.picking"]
        .with_context(active_id=pick.id, active_ids=pick.ids, active_model=pick._name)
        .create({})
    )
    ret.product_return_moves.quantity = 1
    return_pick = env["stock.picking"].browse(ret.action_create_returns()["res_id"])
    reverse = transfer(return_pick)
    snapshot("return_1")
    must(invoice.amount_residual == 36, "physical return modified the posted invoice")
    credit = sale._create_invoices(final=True)
    credit.action_post()
    (invoice.line_ids | credit.line_ids).filtered(
        lambda l: l.account_id.account_type == "asset_receivable"
    ).reconcile()
    must(credit.amount_total == 12 and invoice.amount_residual == 24, "credit does not balance")
    must(
        item.qty_available == 21 and cost == 21 and reverse == 7, "valuation change: " + str(entries)
    )
    result = dict(
        chart=company.chart_template,
        currency=company.currency_id.name,
        mode=company.inventory_valuation,
        period=company.inventory_period,
        anglo_saxon=company.anglo_saxon_accounting,
        receipts=221,
        delivery_value=cost,
        return_value=reverse,
        net_sales=invoice.amount_residual,
        realized_margin=24 - cost + reverse,
        inventory_steps=entries,
    )
    closing = company.action_close_stock_valuation(auto_post=True)
    journal = env["account.move"].browse(closing["res_id"])
    result["closing"] = dict(
        state=journal.state,
        balanced=abs(sum(journal.line_ids.mapped("balance"))) < 0.001,
        debit=round(sum(journal.line_ids.mapped("debit")), 2),
        credit=round(sum(journal.line_ids.mapped("credit")), 2),
    )
    must(journal.state == "posted" and result["closing"]["balanced"], "close not posted")
    balances = {}
    posted = env["account.move.line"].search(
        [("company_id", "=", company.id), ("parent_state", "=", "posted")]
    )
    for line in posted:
        k = line.account_id.account_type
        if k:
            balances[k] = round(balances.get(k, 0) + line.balance, 2)
    result["posted_balances_by_type"] = {k: v for k, v in balances.items() if v}
    must(sum(result["posted_balances_by_type"].values()) == 0, "ledger not balanced")
    must(
        item.total_value == 207 and journal.state == "posted" and result["closing"]["debit"] == 207,
        "stock closing mismatch",
    )
    # Separate, unposted examples. The first two use 12.00 net after a
    # per-piece 0.30 reduction on the quoted 12.30 price.
    result["tax_preview"] = tax_preview(env, partner, item)
    return result


def tax_preview(env, partner, item):
    out = {}
    for code, included, unit_price, quantity in (
        ("included", True, 12.00, 3),
        ("excluded", False, 12.00, 3),
        ("tail", False, 0.014, 1),
    ):
        tax = env["account.tax"].create(
            dict(
                name="Lab 13 " + code,
                amount_type="percent",
                amount=13.0,
                type_tax_use="sale",
                price_include_override="tax_included" if included else "tax_excluded",
            )
        )
        order = env["sale.order"].create(
            dict(
                partner_id=partner.id,
                order_line=[
                    fields.Command.create(
                        dict(
                            product_id=item.id,
                            product_uom_qty=quantity,
                            price_unit=unit_price,
                            tax_ids=[fields.Command.set(tax.ids)],
                        )
                    )
                ],
            )
        )
        must(
            order.state == "draft" and not order.picking_ids and not order.invoice_ids,
            "preview side effect",
        )
        out[code] = {
            "quantity": quantity,
            "input_unit_price": unit_price,
            "stored_unit_price": order.order_line.price_unit,
            "untaxed": round(order.amount_untaxed, 2),
            "tax": round(order.amount_tax, 2),
            "total": round(order.amount_total, 2),
        }
    must(env.company.tax_calculation_rounding_method == "round_per_line", "wrong tax rounding")
    must(
        [(row["untaxed"], row["tax"], row["total"]) for row in out.values()]
        == [(31.86, 4.14, 36.00), (36.00, 4.68, 40.68), (0.01, 0.00, 0.01)],
        "Odoo rounding changed",
    )
    return out
