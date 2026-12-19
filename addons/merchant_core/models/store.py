"""The initial business boundary. There are no public mutation methods."""

from odoo import fields, models


class Store(models.Model):
    _name = "merchant.store"
    _description = "Merchant store"
    _order = "code, id"
    _check_company_auto = True

    name = fields.Char(required=True)
    active = fields.Boolean(default=True)
    code = fields.Char(required=True, size=32)
    company_id = fields.Many2one(
        "res.company",
        required=True,
        index=True,
        ondelete="restrict",
        default=lambda self: self.env.company,
    )
    member_ids = fields.Many2many(
        "res.users",
        string="Directory readers",
        check_company=True,
        groups="base.group_system",
        copy=False,
    )
    _code_per_company = models.Constraint(
        "UNIQUE(company_id, code)", "The store code must be unique within the company."
    )
