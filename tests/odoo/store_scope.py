"""Verify the new store directory with normal employees, not superuser lookups."""

from odoo import fields
from odoo.exceptions import AccessError


def seed(env):
    users = env["res.users"].with_context(no_reset_password=True, tracking_disable=True)
    for code in ("east", "west"):
        employee = users.create(
            {
                "login": "lab_" + code,
                "name": "Demo " + code,
                "company_id": env.company.id,
                "company_ids": [fields.Command.set([env.company.id])],
                "group_ids": [fields.Command.set([env.ref("base.group_user").id])],
            }
        )
        env["merchant.store"].create(
            {
                "name": code.title(),
                "code": code,
                "company_id": env.company.id,
                "member_ids": [fields.Command.set([employee.id])],
            }
        )


def denied(fn):
    try:
        fn()
    except AccessError:
        return True
    raise AssertionError("Expected Odoo AccessError")


def check_employees(env):
    result = {}
    for code, other in (("east", "west"), ("west", "east")):
        employee = env["res.users"].search([("login", "=", "lab_" + code)]).ensure_one()
        hidden_id = env["merchant.store"].search([("code", "=", other)]).ensure_one().id
        store = env["merchant.store"].with_user(employee)
        visible = store.search([])
        if store.env.su or visible.mapped("code") != [code]:
            raise AssertionError("unexpected store scope")
        result[code] = {
            "visible": visible.mapped("code"),
            "other_forbidden": denied(lambda: store.browse(hidden_id).read(["name"])),
            "member_list_forbidden": denied(lambda: visible.read(["member_ids"])),
            "create_forbidden": denied(lambda: store.create({"code": "test", "name": "not allowed"})),
            "write_forbidden": denied(lambda: visible.write({"name": "changed"})),
            "delete_forbidden": denied(lambda: visible.unlink()),
        }
    return result
