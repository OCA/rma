# Copyright 2024 APSL-Nagarro Antoni Marroig
# License AGPL-3.0 or later (https://www.gnu.org/licenses/agpl).

from odoo import api, fields, models


class RepairOrder(models.Model):
    _inherit = "repair.order"

    rma_ids = fields.One2many(
        comodel_name="rma",
        inverse_name="repair_id",
        string="RMAs",
    )

    # Context keys used to prefill a repair order created from an RMA. They are
    # namespaced by ``rma._get_repair_order_default_vals`` because generic
    # ``default_<field>`` keys leak into every other model created while the
    # context is active (``stock.move`` has ``product_qty``/``rma_ids`` too).
    _RMA_REPAIR_CONTEXT_FIELDS = {
        "rma_repair_rma_ids": "rma_ids",
        "rma_repair_product_id": "product_id",
        "rma_repair_product_qty": "product_qty",
        "rma_repair_product_uom": "product_uom",
        "rma_repair_location_id": "location_id",
        "rma_repair_partner_id": "partner_id",
        "rma_repair_address_id": "address_id",
        "rma_repair_partner_invoice_id": "partner_invoice_id",
        "rma_repair_picking_id": "picking_id",
        "rma_repair_lot_id": "lot_id",
    }

    @api.model
    def default_get(self, fields_list):
        res = super().default_get(fields_list)
        for context_key, field_name in self._RMA_REPAIR_CONTEXT_FIELDS.items():
            key = f"default_{context_key}"
            if field_name in fields_list and key in self.env.context:
                res[field_name] = self.env.context[key]
        return res

    def action_view_repair_rma(self):
        return {
            "name": "RMAs - " + self.name,
            "type": "ir.actions.act_window",
            "view_mode": "tree,form",
            "res_model": "rma",
            "domain": [("id", "in", self.rma_ids.ids)],
        }
