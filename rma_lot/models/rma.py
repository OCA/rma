# Copyright 2024 ACSONE SA/NV
# Copyright 2026 Tecnativa - Sergio Teruel
# License AGPL-3.0 or later (https://www.gnu.org/licenses/agpl).

from odoo import Command, api, fields, models
from odoo.exceptions import UserError, ValidationError
from odoo.tools.float_utils import float_compare, float_is_zero


class Rma(models.Model):
    _inherit = "rma"

    domain_lot_id = fields.Binary(compute="_compute_domain_lot_id")
    lot_id = fields.Many2one(
        comodel_name="stock.lot",
        string="Lot/Serial Number",
        domain="domain_lot_id",
        compute="_compute_lot_id",
        inverse="_inverse_lot_id",
        store=True,
        readonly=False,
        tracking=True,
    )
    product_tracking = fields.Selection(related="product_id.tracking")
    lots_visible = fields.Boolean(compute="_compute_lots_visible")
    lot_id_readonly = fields.Boolean(compute="_compute_lot_id_readonly")

    @api.depends("lot_id", "product_tracking")
    def _compute_product_uom_qty(self):
        with_lots = self.filtered(
            lambda x: x.lot_id
            and (x.move_id or (not x.move_id and x.product_tracking == "serial"))
        )
        for record in with_lots:
            if record.reception_move_id.state == "done":
                # If the reception move has already been done, the quantity will not be
                # changed; furthermore, the compute's super() method will not be called,
                # so the quantity will not be reset
                continue
            if record.move_id:
                smls = record.move_id.move_line_ids.filtered(
                    lambda x, lot=record.lot_id: x.lot_id == lot
                )
                if not smls:
                    # Another lot has been set without the reception being done; we did
                    # not change the quantity (to 0)
                    continue
                record.product_uom_qty = sum(smls.mapped("quantity"))
            elif record.product_tracking == "serial":
                record.product_uom_qty = 1
        return super(Rma, (self - with_lots))._compute_product_uom_qty()

    def _get_lot_id_quant_domain_locations(self):
        """This method retrieves the location(s) that will later be used in
        _domain_lot_id_quant_domain(). It will be useful to extend this method if,
        for example, you want to search across different multi-warehouse
        locations.
        """
        self.ensure_one()
        warehouse = self.warehouse_id
        return warehouse.lot_stock_id + warehouse.rma_loc_id

    def _domain_lot_id_quant_domain(self):
        """This method defines the domain that will be used to obtain the appropriate
        stock.quant values and is useful for extending to other modules.
        """
        self.ensure_one()
        locations = self._get_lot_id_quant_domain_locations()
        return [
            ("product_id", "=", self.product_id.id),
            ("quantity", ">=", self.product_uom_qty),
            ("lot_id", "!=", False),
            ("location_id", "child_of", locations.ids),
        ]

    @api.depends(
        "product_id",
        "product_uom_qty",
        "warehouse_id",
        "move_id",
        "move_id.lot_ids",
        "state",
    )
    def _compute_domain_lot_id(self):
        dp = self.env["decimal.precision"].precision_get("Product Unit")
        for rec in self:
            domain = []
            if (
                rec.product_id
                and rec.product_tracking != "none"
                and rec.state == "draft"
            ):
                if rec.move_id:
                    domain = [("id", "in", rec.move_id.lot_ids.ids)]
                else:
                    domain = [("product_id", "=", rec.product_id.id)]
            elif (
                rec.product_id
                and rec.product_tracking != "none"
                and rec.state != "draft"
            ):
                # Only available lots should be displayed. In pickings, the
                # corresponding stock.quant record is selected directly, so we
                # use the same filters that are used.
                quants = self.env["stock.quant"].search(
                    rec._domain_lot_id_quant_domain()
                )
                available_quants = quants.filtered(
                    lambda x, qty=rec.product_uom_qty: float_compare(
                        x.available_quantity,
                        qty,
                        precision_digits=dp,
                    )
                    >= 0
                )
                domain = [("id", "in", available_quants.mapped("lot_id").ids)]
            rec.domain_lot_id = domain

    @api.depends("product_id.tracking")
    def _compute_lots_visible(self):
        for rec in self:
            rec.lots_visible = rec.product_id.tracking != "none"

    @api.depends("state", "operation_id")
    def _compute_lot_id_readonly(self):
        for rec in self:
            rec.lot_id_readonly = bool(
                rec.state
                not in ("draft", "confirmed", "received", "waiting_replacement")
                or (rec.operation_id and rec.operation_id.deliver_same_lot)
            )

    def _prepare_delivery_procurement_vals(self, scheduled_date=None):
        vals = super()._prepare_delivery_procurement_vals(scheduled_date=scheduled_date)
        if vals.get("restrict_lot_id") and self.reception_move_id.restrict_lot_id:
            if self.reception_move_id.restrict_lot_id.id != vals.get("restrict_lot_id"):
                vals["move_orig_ids"] = [Command.clear()]  # Avoid inconsistencies
        return vals

    def _prepare_reception_procurement_vals(self, reference=None):
        vals = super()._prepare_reception_procurement_vals(reference=reference)
        vals["restrict_lot_id"] = self.lot_id.id
        return vals

    def _prepare_common_procurement_vals(
        self, warehouse=None, scheduled_date=None, reference=None
    ):
        vals = super()._prepare_common_procurement_vals(
            warehouse=warehouse, scheduled_date=scheduled_date, reference=reference
        )
        replace_lot = self.env.context.get("rma_replace_lot_id")
        if replace_lot:
            vals["restrict_lot_id"] = replace_lot.id
        elif self.operation_id.deliver_same_lot:
            vals["restrict_lot_id"] = self.lot_id.id
        return vals

    @api.depends("lot_id")
    def _compute_product_id(self):
        res = super()._compute_product_id()
        for rec in self.filtered(
            lambda x: x.lot_id
            and (
                (x.product_id and x.lot_id.product_id != x.product_id)
                or not x.product_id
            )
        ):
            # We should only change the product if the lot does not match the
            # product or is not set
            rec.product_id = rec.lot_id.product_id
        return res

    @api.depends("product_id")
    def _compute_lot_id(self):
        self.update({"lot_id": False})

    def _inverse_lot_id(self):
        for item in self.filtered(lambda x: x.delivery_move_ids):
            moves = item.delivery_move_ids.filtered(
                lambda x, product=item.product_id: x.restrict_lot_id
                and x.product_id == product
            )
            if moves and all(move.state == "done" for move in moves):
                raise ValidationError(
                    self.env._(
                        "You can't modify the Lot/Serial number "
                        "because all the stock moves have already been done."
                    )
                )
            pending_moves = moves.filtered(lambda x: x.state not in ("cancel", "done"))
            if pending_moves:
                pending_moves._set_restrict_lot_id_from_rma(item.lot_id)

    def _get_lot_internal_locations(self, lot):
        """Internal locations where the lot currently is. ``lot.location_id`` can't
        be used: it is empty as soon as the lot has positive quants in more than one
        location, e.g. after an intercompany dropshipping the serial is delivered to
        the customers location once per company, so a positive quant remains there.
        """
        return lot.quant_ids.filtered(
            lambda q: q.quantity > 0 and q.location_id.usage == "internal"
        ).location_id

    def _get_lot_available_locations(self, lot, action):
        """This method will return the locations where you should search for
        the lot stock to determine if there is any free_qty.
        It is important to always search in RMA/WH because, even if it is a
        replacement (a different product is returned), the product may be
        in either RMA/WH or WH/Stock.
        """
        self.ensure_one()
        locations = self.env["stock.location"]
        # It's important to note the warehouse for the lot, because it may not be
        # the same as the one listed on the RMA if it has been moved
        lot_warehouse = self._get_lot_internal_locations(lot).warehouse_id
        warehouse = lot_warehouse if len(lot_warehouse) == 1 else self.warehouse_id
        locations += warehouse.rma_loc_id
        if action == "replace":
            locations += warehouse.lot_stock_id
        return locations

    def _error_message_lot_available(self, action, qty, uom):
        for item in self:
            # When processing a return with +1 RMA selected, neither the quantity not
            # the unit of measure is specified; you must use the details from the RMA
            # (similar to what is done, in _prepare_delivery_procurements())
            qty = qty or item.product_uom_qty
            uom = uom or item.product_uom
            lot = self.env.context.get("rma_replace_lot_id") or item.lot_id
            if not lot:
                continue
            # It is important to use .sudo() because the lot may be linked to another
            # company or the lot's location may be in another company
            # (rma_inter_company process); in that case, you should NOT check the lot's
            # availability—this will be done in the RMA of the appropriate company.
            lot = lot.sudo()
            lot_company = (
                lot.company_id or item._get_lot_internal_locations(lot).company_id
            )
            if lot_company and item.company_id not in lot_company:
                continue
            product = lot.product_id
            if product.tracking != "serial":
                continue
            free_qty_data = []
            for location in item._get_lot_available_locations(lot, action):
                product_ctx = product.with_context(location=location.id)
                free_qty_item = product_ctx._compute_quantities_dict(
                    lot_id=lot.id, owner_id=False, package_id=False
                )[product.id]["free_qty"]
                free_qty_data.append(free_qty_item)
            if all(
                float_is_zero(f_qty, precision_rounding=uom.rounding)
                for f_qty in free_qty_data
            ):
                msg = self.env._(
                    "The serial number %(serial)s is not available",
                    serial=lot.display_name,
                )
                raise UserError(msg)

    def create_return(self, scheduled_date, qty=None, uom=None):
        self._error_message_lot_available("return", qty, uom)
        return super().create_return(scheduled_date, qty=qty, uom=uom)

    def create_replace(self, scheduled_date, warehouse, product, qty, uom):
        self._error_message_lot_available("replace", qty, uom)
        return super().create_replace(scheduled_date, warehouse, product, qty, uom)
