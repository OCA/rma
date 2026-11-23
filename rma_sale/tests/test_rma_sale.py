# Copyright 2020 Tecnativa - Ernesto Tejeda
# Copyright 2022-2025 Tecnativa - Víctor Martínez
# Copyright 2023 Tecnativa - Pedro M. Baeza
# License AGPL-3.0 or later (https://www.gnu.org/licenses/agpl).

from odoo import Command
from odoo.exceptions import ValidationError
from odoo.tests import Form, new_test_user
from odoo.tests.common import users
from odoo.tools import mute_logger

from odoo.addons.rma.tests.test_rma import TestRma


class TestRmaSaleBase(TestRma):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.so_model = cls.env["sale.order"]
        cls.product_1 = cls.product_product.create(
            {"name": "Product test 1", "type": "consu", "is_storable": True}
        )
        cls.product_2 = cls.product_product.create(
            {"name": "Product test 2", "type": "consu", "is_storable": True}
        )
        cls.partner.email = "partner@rma"
        cls.report_model = cls.env["ir.actions.report"]
        cls._partner_portal_wizard(cls.partner)
        cls.wh = cls.env.ref("stock.warehouse0")
        cls.env["stock.quant"]._update_available_quantity(
            cls.product_1, cls.wh.lot_stock_id, 20
        )
        cls.env["stock.quant"]._update_available_quantity(
            cls.product_2, cls.wh.lot_stock_id, 20
        )

    @classmethod
    def _create_sale_order(cls, products):
        order_form = Form(cls.so_model)
        order_form.partner_id = cls.partner
        for product_info in products:
            with order_form.order_line.new() as line_form:
                line_form.product_id = product_info[0]
                line_form.product_uom_qty = product_info[1]
        return order_form.save()

    @classmethod
    def _partner_portal_wizard(cls, partner):
        wizard_all = (
            cls.env["portal.wizard"]
            .with_context(**{"active_ids": [partner.id]})
            .create({})
        )
        wizard_all.user_ids.action_grant_access()

    @classmethod
    def _rma_sale_wizard(cls, order):
        wizard_id = order.action_create_rma()["res_id"]
        wizard = cls.env["sale.order.rma.wizard"].browse(wizard_id)
        wizard.operation_id = cls.operation
        return wizard


class TestRmaSale(TestRmaSaleBase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.sale_order = cls._create_sale_order([[cls.product_1, 5]])
        cls.sale_order.action_confirm()
        # Maybe other modules create additional lines in the create
        # method in sale.order model, so let's find the correct line.
        cls.order_line = cls.sale_order.order_line.filtered(
            lambda r: r.product_id == cls.product_1
        )
        cls.order_out_picking = cls.sale_order.picking_ids
        cls.order_out_picking.move_ids.quantity = 5
        cls.order_out_picking.button_validate()

    def test_sale_order_line_get_delivery_move(self):
        # Example of a use case: sale order with a partner from existing res.company
        self.order_out_picking.move_ids.write(
            {
                "location_dest_id": self.env.ref(
                    "stock.stock_location_inter_company"
                ).id,
            }
        )
        self.assertIn(
            self.order_out_picking.move_ids, self.order_line.get_delivery_move()
        )

    def test_create_rma_from_picking(self):
        partner_shipping = self.env["res.partner"].create(
            {
                "name": "Test partner shipping",
                "parent_id": self.partner.id,
            }
        )
        self.sale_order.partner_shipping_id = partner_shipping
        return_wizard_form = Form(
            self.env["stock.return.picking"]
            .sudo()
            .with_context(
                active_id=self.order_out_picking.id,
                active_model=self.order_out_picking._name,
            )
        )
        return_wizard_form.create_rma = True
        return_wizard_form.rma_operation_id = self.operation
        return_wizard = return_wizard_form.save()
        res = return_wizard.action_create_returns_all()
        new_picking = self.env[res["res_model"]].browse(res["res_id"])
        new_rma = new_picking.move_ids.rma_receiver_ids
        self.assertTrue(new_rma)
        self.assertEqual(new_rma.partner_id, self.partner)
        self.assertEqual(new_rma.partner_shipping_id, partner_shipping)

    def test_rma_sale_computes_onchange(self):
        rma = self.env["rma"].new()
        # No m2m values when everything is selectable
        self.assertFalse(rma.allowed_picking_ids)
        self.assertFalse(rma.allowed_move_ids)
        self.assertFalse(rma.allowed_product_ids)
        # Partner selected
        rma.order_id = self.sale_order
        rma.partner_id = self.partner
        self.assertFalse(rma.order_id)
        self.assertEqual(rma.allowed_picking_ids._origin, self.order_out_picking)
        # Order selected
        rma.order_id = self.sale_order
        self.assertEqual(rma.allowed_picking_ids._origin, self.order_out_picking)
        rma.picking_id = self.order_out_picking
        self.assertEqual(rma.allowed_move_ids._origin, self.order_out_picking.move_ids)
        self.assertEqual(rma.allowed_product_ids._origin, self.product_1)
        # Onchanges
        rma.product_id = self.product_1
        rma._onchange_order_id()
        self.assertFalse(rma.product_id)
        self.assertFalse(rma.picking_id)

    def test_create_rma_with_so(self):
        rma_vals = {
            "partner_id": self.partner.id,
            "order_id": self.sale_order.id,
            "product_id": self.product_1.id,
            "product_uom_qty": 5,
            "location_id": self.sale_order.warehouse_id.rma_loc_id.id,
            "operation_id": self.operation.id,
        }
        rma = self.env["rma"].create(rma_vals)
        rma.action_confirm()
        self.assertTrue(rma.reception_move_id)
        self.assertFalse(rma.reception_move_id.origin_returned_move_id)
        # Receive the product
        rma.reception_move_id.quantity = rma.product_uom_qty
        rma.reception_move_id.picking_id.button_validate()
        # Now do a replacement for testing the issue of a new SO line created for P2
        delivery_form = Form(
            self.env["rma.delivery.wizard"].with_context(
                active_ids=rma.ids, rma_delivery_type="replace"
            )
        )
        delivery_form.product_id = self.product_2
        delivery_form.product_uom_qty = 5
        delivery_wizard = delivery_form.save()
        delivery_wizard.action_deliver()
        rma.delivery_move_ids.quantity = rma.product_uom_qty
        rma.delivery_move_ids.picking_id.button_validate()
        self.assertEqual(len(self.sale_order.order_line), 1)

    @mute_logger("odoo.models.unlink")
    def test_rma_rma_refund_from_so(self):
        self.operation.action_create_delivery = "manual_after_receipt"
        self.operation.action_create_refund = "manual_after_receipt"
        self.company.rma_new_rma_button_from_rma = True
        self.product_1.invoice_policy = "delivery"
        order = self.sale_order
        order.user_id = self.user_rma
        order._create_invoices()
        self.assertEqual(order.invoice_status, "invoiced")
        self.assertEqual(self.order_line.qty_delivered, 5)
        self.assertEqual(self.order_line.qty_invoiced, 5)
        wizard = self._rma_sale_wizard(order)
        rma = self.env["rma"].browse(wizard.create_and_open_rma()["res_id"])
        self.assertEqual(rma.order_id, order)
        rma.reception_move_id.quantity = rma.product_uom_qty
        rma.reception_move_id.picking_id.button_validate()
        self.assertEqual(rma.state, "received")
        res = rma.action_return()
        wizard_form = Form(self.env[res["res_model"]].with_context(**res["context"]))
        wizard = wizard_form.save()
        wizard.action_deliver()
        picking = rma.delivery_move_ids.picking_id
        picking.move_ids.quantity = rma.product_uom_qty
        picking.button_validate()
        self.assertEqual(rma.state, "returned")
        self.assertTrue(rma.can_be_new_rma)
        res = rma.action_create_rma()
        wizard_form = Form(self.env[res["res_model"]].with_context(**res["context"]))
        wizard = wizard_form.save()
        rma_extra = self.env["rma"].browse(wizard.create_and_open_rma()["res_id"])
        self.assertFalse(rma_extra.order_id)
        rma_extra.reception_move_id.quantity = rma_extra.product_uom_qty
        rma_extra.reception_move_id.picking_id.button_validate()
        self.assertEqual(rma_extra.state, "received")
        self.assertTrue(rma_extra.can_be_refunded_with_invoice)
        rma_extra.action_refund()
        self.assertEqual(rma_extra.state, "refunded")
        self.assertTrue(rma_extra.refund_line_id.sale_line_ids)
        self.assertEqual(rma.move_id.sale_line_id, self.order_line)
        self.assertEqual(rma_extra.refund_id.invoice_user_id, self.user_rma)
        self.assertFalse(rma_extra.can_be_new_rma)
        with self.assertRaisesRegex(
            ValidationError, "This RMA cannot perform a new RMA."
        ):
            rma_extra.action_create_rma()

    @mute_logger("odoo.models.unlink")
    def test_rma_rma_rma_refund_from_so(self):
        self.operation.action_create_delivery = "manual_after_receipt"
        self.operation.action_create_refund = "manual_after_receipt"
        self.company.rma_new_rma_button_from_rma = True
        self.product_1.invoice_policy = "delivery"
        order = self.sale_order
        order.user_id = self.user_rma
        order._create_invoices()
        self.assertEqual(order.invoice_status, "invoiced")
        self.assertEqual(self.order_line.qty_delivered, 5)
        self.assertEqual(self.order_line.qty_invoiced, 5)
        wizard = self._rma_sale_wizard(order)
        rma = self.env["rma"].browse(wizard.create_and_open_rma()["res_id"])
        self.assertEqual(rma.order_id, order)
        rma.reception_move_id.quantity = rma.product_uom_qty
        rma.reception_move_id.picking_id.button_validate()
        self.assertEqual(rma.state, "received")
        res = rma.action_return()
        wizard_form = Form(self.env[res["res_model"]].with_context(**res["context"]))
        wizard = wizard_form.save()
        wizard.action_deliver()
        picking = rma.delivery_move_ids.picking_id
        picking.move_ids.quantity = rma.product_uom_qty
        picking.button_validate()
        self.assertEqual(rma.state, "returned")
        self.assertTrue(rma.can_be_new_rma)
        res = rma.action_create_rma()
        wizard_form = Form(self.env[res["res_model"]].with_context(**res["context"]))
        wizard = wizard_form.save()
        rma_extra = self.env["rma"].browse(wizard.create_and_open_rma()["res_id"])
        self.assertFalse(rma_extra.order_id)
        rma_extra.reception_move_id.quantity = rma_extra.product_uom_qty
        rma_extra.reception_move_id.picking_id.button_validate()
        self.assertEqual(rma_extra.state, "received")
        res = rma_extra.action_return()
        wizard_form = Form(self.env[res["res_model"]].with_context(**res["context"]))
        wizard = wizard_form.save()
        wizard.action_deliver()
        picking_extra = rma_extra.delivery_move_ids.picking_id
        picking_extra.move_ids.quantity = rma_extra.product_uom_qty
        picking_extra.button_validate()
        self.assertEqual(rma_extra.state, "returned")
        self.assertTrue(rma_extra.can_be_new_rma)
        res = rma_extra.action_create_rma()
        wizard_form = Form(self.env[res["res_model"]].with_context(**res["context"]))
        wizard = wizard_form.save()
        rma_extra2 = self.env["rma"].browse(wizard.create_and_open_rma()["res_id"])
        self.assertFalse(rma_extra2.order_id)
        rma_extra2.reception_move_id.quantity = rma_extra.product_uom_qty
        rma_extra2.reception_move_id.picking_id.button_validate()
        self.assertEqual(rma_extra2.state, "received")
        self.assertTrue(rma_extra2.can_be_refunded_with_invoice)
        rma_extra2.action_refund()
        self.assertEqual(rma_extra2.state, "refunded")
        self.assertTrue(rma_extra2.refund_line_id.sale_line_ids)
        self.assertEqual(rma.move_id.sale_line_id, self.order_line)
        self.assertEqual(rma_extra2.refund_id.invoice_user_id, self.user_rma)
        self.assertFalse(rma_extra2.can_be_new_rma)
        with self.assertRaisesRegex(
            ValidationError, "This RMA cannot perform a new RMA."
        ):
            rma_extra2.action_create_rma()

    @mute_logger("odoo.models.unlink")
    def test_rma_rma_refund_from_so_without_invoice(self):
        self.operation.action_create_delivery = "manual_after_receipt"
        self.operation.action_create_refund = "manual_after_receipt"
        self.company.rma_new_rma_button_from_rma = True
        self.product_1.invoice_policy = "delivery"
        order = self.sale_order
        self.assertEqual(self.order_line.qty_delivered, 5)
        self.assertEqual(self.order_line.qty_invoiced, 0)
        wizard = self._rma_sale_wizard(order)
        rma = self.env["rma"].browse(wizard.create_and_open_rma()["res_id"])
        self.assertEqual(rma.order_id, order)
        rma_group = rma.procurement_group_id
        self.assertEqual(rma_group.sale_id, order)
        rma.reception_move_id.quantity = rma.product_uom_qty
        rma.reception_move_id.picking_id.button_validate()
        self.assertEqual(rma.state, "received")
        res = rma.action_return()
        wizard_form = Form(self.env[res["res_model"]].with_context(**res["context"]))
        wizard = wizard_form.save()
        wizard.action_deliver()
        self.assertNotEqual(rma.procurement_group_id, rma_group)
        self.assertFalse(rma.procurement_group_id.sale_id)
        picking = rma.delivery_move_ids.picking_id
        picking.move_ids.quantity = rma.product_uom_qty
        picking.button_validate()
        self.assertEqual(rma.state, "returned")
        self.assertEqual(len(order.order_line), 1)
        self.assertTrue(rma.can_be_new_rma)
        res = rma.action_create_rma()
        wizard_form = Form(self.env[res["res_model"]].with_context(**res["context"]))
        wizard = wizard_form.save()
        rma_extra = self.env["rma"].browse(wizard.create_and_open_rma()["res_id"])
        self.assertFalse(rma_extra.order_id)
        rma_extra.reception_move_id.quantity = rma_extra.product_uom_qty
        rma_extra.reception_move_id.picking_id.button_validate()
        self.assertEqual(rma_extra.state, "received")
        rma_extra.action_refund_without_invoice()
        self.assertEqual(rma_extra.state, "refunded")
        self.assertFalse(rma_extra.refund_line_id)
        self.assertEqual(rma.move_id.sale_line_id, self.order_line)
        self.assertFalse(rma_extra.refund_id)
        self.assertFalse(rma_extra.can_be_new_rma)
        self.assertEqual(self.order_line.qty_delivered, 0)
        self.assertEqual(self.order_line.qty_invoiced, 0)
        self.assertTrue(rma.reception_move_id.to_refund)

    @mute_logger("odoo.models.unlink")
    def test_create_rma_from_so_with_invoice(self):
        self.operation.action_create_refund = "manual_after_receipt"
        self.product_1.invoice_policy = "delivery"
        order = self.sale_order
        order._create_invoices()
        self.assertEqual(order.invoice_status, "invoiced")
        self.assertEqual(self.order_line.qty_delivered, 5)
        self.assertEqual(self.order_line.qty_invoiced, 5)
        wizard = self._rma_sale_wizard(order)
        rma = self.env["rma"].browse(wizard.create_and_open_rma()["res_id"])
        self.assertEqual(rma.partner_id, order.partner_id)
        self.assertEqual(rma.order_id, order)
        self.assertEqual(rma.picking_id, self.order_out_picking)
        self.assertEqual(rma.move_id, self.order_out_picking.move_ids)
        self.assertEqual(rma.product_id, self.product_1)
        self.assertEqual(rma.product_uom_qty, self.order_line.product_uom_qty)
        self.assertEqual(rma.product_uom, self.order_line.product_uom)
        self.assertEqual(rma.state, "confirmed")
        self.assertEqual(
            rma.reception_move_id.origin_returned_move_id,
            self.order_out_picking.move_ids,
        )
        self.assertEqual(
            rma.reception_move_id.picking_id + self.order_out_picking,
            order.picking_ids,
        )
        user = new_test_user(self.env, login="test_refund_with_so")
        order.user_id = user.id
        # Receive the RMA
        rma.action_confirm()
        rma.reception_move_id.quantity = rma.product_uom_qty
        rma.reception_move_id.picking_id.button_validate()
        # Refund the RMA
        rma.action_refund()
        self.assertEqual(self.order_line.qty_delivered, 0)
        self.assertEqual(self.order_line.qty_invoiced, 0)
        self.assertEqual(rma.refund_id.user_id, user)
        self.assertEqual(rma.refund_id.invoice_line_ids.sale_line_ids, self.order_line)
        self.assertEqual(order.invoice_status, "no")
        # Cancel the refund
        rma.refund_id.button_cancel()
        self.assertEqual(self.order_line.qty_delivered, 5)
        self.assertEqual(self.order_line.qty_invoiced, 5)
        self.assertEqual(order.invoice_status, "invoiced")
        # And put it to draft again
        rma.refund_id.button_draft()
        self.assertEqual(self.order_line.qty_delivered, 0)
        self.assertEqual(self.order_line.qty_invoiced, 0)
        self.assertEqual(order.invoice_status, "no")
        self.assertEqual(rma.state, "refunded")

    @mute_logger("odoo.models.unlink")
    def test_create_rma_from_so_without_invoice(self):
        self.operation.action_create_refund = "manual_after_receipt"
        self.product_1.invoice_policy = "delivery"
        order = self.sale_order
        self.assertEqual(order.invoice_status, "to invoice")
        self.assertEqual(self.order_line.qty_delivered, 5)
        self.assertEqual(self.order_line.qty_invoiced, 0)
        wizard = self._rma_sale_wizard(order)
        rma = self.env["rma"].browse(wizard.create_and_open_rma()["res_id"])
        self.assertEqual(rma.partner_id, order.partner_id)
        self.assertEqual(rma.order_id, order)
        self.assertEqual(rma.picking_id, self.order_out_picking)
        self.assertEqual(rma.move_id, self.order_out_picking.move_ids)
        self.assertEqual(rma.product_id, self.product_1)
        self.assertEqual(rma.product_uom_qty, self.order_line.product_uom_qty)
        self.assertEqual(rma.product_uom, self.order_line.product_uom)
        self.assertEqual(rma.state, "confirmed")
        self.assertEqual(
            rma.reception_move_id.origin_returned_move_id,
            self.order_out_picking.move_ids,
        )
        self.assertEqual(
            rma.reception_move_id.picking_id + self.order_out_picking,
            order.picking_ids,
        )
        user = new_test_user(self.env, login="test_refund_with_so")
        order.user_id = user.id
        # Receive the RMA
        rma.action_confirm()
        rma.reception_move_id.quantity = rma.product_uom_qty
        rma.reception_move_id.picking_id.button_validate()
        # Refund the RMA
        rma.action_refund_without_invoice()
        self.assertEqual(self.order_line.qty_delivered, 0)
        self.assertEqual(self.order_line.qty_invoiced, 0)
        self.assertFalse(rma.refund_id)
        self.assertEqual(order.invoice_status, "no")
        self.assertEqual(rma.state, "refunded")

    @users("partner@rma")
    def test_create_rma_from_so_portal_user(self):
        order = self.sale_order
        wizard_obj = (
            self.env["sale.order.rma.wizard"].sudo().with_context(active_id=order.id)
        )
        line_vals = [
            Command.create(
                {
                    "product_id": order.order_line.product_id.id,
                    "sale_line_id": order.order_line.id,
                    "quantity": order.order_line.product_uom_qty,
                    "allowed_quantity": order.order_line.qty_delivered,
                    "uom_id": order.order_line.product_uom.id,
                    "picking_id": order.picking_ids[0].id,
                    "operation_id": self.operation.id,
                },
            )
        ]
        wizard = wizard_obj.create(
            {
                "line_ids": line_vals,
                "location_id": order.warehouse_id.rma_loc_id.id,
            }
        )
        rma = wizard.sudo().create_rma(from_portal=True)
        self.assertEqual(rma.order_id, order)
        self.assertIn(order.partner_id, rma.message_partner_ids)
        self.assertEqual(order.rma_count, 1)

    def test_create_recurrent_rma(self):
        """An RMA of a product that had an RMA in the past should be possible"""
        wizard = self._rma_sale_wizard(self.sale_order)
        rma = self.env["rma"].browse(wizard.create_and_open_rma()["res_id"])
        rma.reception_move_id.quantity = rma.product_uom_qty
        rma.reception_move_id.picking_id.button_validate()
        wizard = self._rma_sale_wizard(self.sale_order)
        self.assertEqual(
            wizard.line_ids.quantity,
            0,
            "There shouldn't be any allowed quantities for RMAs",
        )
        delivery_form = Form(
            self.env["rma.delivery.wizard"].with_context(
                active_ids=rma.ids,
                rma_delivery_type="return",
            )
        )
        delivery_form.product_uom_qty = rma.product_uom_qty
        delivery_wizard = delivery_form.save()
        delivery_wizard.action_deliver()
        picking = rma.delivery_move_ids.picking_id
        picking.move_ids.quantity = rma.product_uom_qty
        picking.button_validate()
        # The product is returned to the customer, so we should be able to make
        # another RMA in the future
        wizard = self._rma_sale_wizard(self.sale_order)
        self.assertEqual(
            wizard.line_ids.quantity,
            rma.product_uom_qty,
            "We should be allowed to return the product again",
        )

    def test_report_rma(self):
        wizard = self._rma_sale_wizard(self.sale_order)
        rma = self.env["rma"].browse(wizard.create_and_open_rma()["res_id"])
        rma.operation_id = self.operation_replace
        res = self.env["ir.actions.report"]._render_qweb_html("rma.report_rma", rma.ids)
        res = str(res[0])
        self.assertRegex(res, self.sale_order.name)
        self.assertRegex(res, self.operation_replace.name)

    def test_manual_refund_no_quantity_impact(self):
        """If the operation is meant for a manual refund, the delivered quantity
        should not be updated."""
        self.operation.action_create_refund = "manual_after_receipt"
        order = self.sale_order
        order_line = order.order_line
        self.assertEqual(order_line.qty_delivered, 5)
        wizard = self._rma_sale_wizard(order)
        rma = self.env["rma"].browse(wizard.create_and_open_rma()["res_id"])
        self.assertFalse(rma.reception_move_id.sale_line_id)
        rma.action_confirm()
        rma.reception_move_id._set_quantity_done(rma.product_uom_qty)
        rma.reception_move_id.picking_id.button_validate()
        self.assertEqual(order.order_line.qty_delivered, 5)

    def test_no_manual_refund_quantity_impact(self):
        """If the operation is meant for a manual refund, the delivered quantity
        should not be updated."""
        self.operation.action_create_refund = "update_quantity"
        order = self.sale_order
        order_line = order.order_line
        self.assertEqual(order_line.qty_delivered, 5)
        wizard = self._rma_sale_wizard(order)
        rma = self.env["rma"].browse(wizard.create_and_open_rma()["res_id"])
        self.assertEqual(rma.reception_move_id.sale_line_id, order_line)
        self.assertFalse(rma.can_be_refunded)
        rma.reception_move_id._set_quantity_done(rma.product_uom_qty)
        rma.reception_move_id.picking_id.button_validate()
        self.assertEqual(order.order_line.qty_delivered, 0)
        delivery_form = Form(
            self.env["rma.delivery.wizard"].with_context(
                active_ids=rma.ids,
                rma_delivery_type="return",
            )
        )
        delivery_form.product_uom_qty = rma.product_uom_qty
        delivery_wizard = delivery_form.save()
        delivery_wizard.action_deliver()
        picking = rma.delivery_move_ids.picking_id
        picking.move_ids._set_quantity_done(rma.product_uom_qty)
        picking.button_validate()
        self.assertEqual(order.order_line.qty_delivered, 5)

    def test_grouping_reception(self):
        sale_order = self._create_sale_order([[self.product_1, 5], [self.product_2, 5]])
        sale_order.action_confirm()
        sale_order.picking_ids.move_ids.quantity = 5
        sale_order.picking_ids.button_validate()
        wizard = self._rma_sale_wizard(sale_order)
        rmas = self.env["rma"].search(wizard.create_and_open_rma()["domain"])
        self.assertEqual(len(rmas.reception_move_id.group_id), 1)
        self.assertEqual(len(rmas.reception_move_id.picking_id), 1)

    def test_return_different_product(self):
        self.operation.action_create_delivery = False
        self.operation.different_return_product = True
        self.operation.action_create_refund = "update_quantity"
        order = self.sale_order
        order_line = order.order_line
        self.assertEqual(order_line.qty_delivered, 5)
        wizard = self._rma_sale_wizard(order)
        with self.assertRaises(
            ValidationError, msg="Complete the replacement information"
        ):
            rma = self.env["rma"].browse(wizard.create_and_open_rma()["res_id"])
        return_product = self.product_product.create(
            {"name": "return Product test 1", "type": "consu", "is_storable": True}
        )
        wizard.line_ids.return_product_id = return_product
        rma = self.env["rma"].browse(wizard.create_and_open_rma()["res_id"])
        self.assertEqual(rma.reception_move_id.sale_line_id, order_line)
        self.assertEqual(rma.reception_move_id.product_id, return_product)
        self.assertFalse(rma.can_be_refunded)
        rma.reception_move_id._set_quantity_done(rma.product_uom_qty)
        rma.reception_move_id.picking_id.button_validate()
        self.assertEqual(order.order_line.qty_delivered, 5)

    def test_reception_grouped_even_from_different_sale_order(self):
        """
        ensure that RMAs linked to different sale orders are grouped and the procurement
        group is not linked to any of the so
        """
        sale_order1 = self._create_sale_order([[self.product_1, 5]])
        sale_order1.action_confirm()
        sale_order1.picking_ids.move_ids.quantity = 5
        sale_order1.picking_ids.button_validate()
        rma1 = self.env["rma"].create(
            {
                "partner_id": self.partner.id,
                "product_id": self.product_1.id,
                "product_uom_qty": 5,
                "move_id": sale_order1.order_line.move_ids.id,
                "order_id": sale_order1.id,
                "operation_id": self.operation.id,
            }
        )
        sale_order2 = self._create_sale_order([[self.product_1, 5]])
        sale_order2.action_confirm()
        sale_order2.picking_ids.move_ids.quantity = 5
        sale_order2.picking_ids.button_validate()
        rma2 = self.env["rma"].create(
            {
                "partner_id": self.partner.id,
                "product_id": self.product_1.id,
                "product_uom_qty": 5,
                "move_id": sale_order2.order_line.move_ids.id,
                "order_id": sale_order2.id,
                "operation_id": self.operation.id,
            }
        )
        (rma1 + rma2).action_confirm()

        self.assertEqual(
            rma1.reception_move_id.picking_id, rma2.reception_move_id.picking_id
        )
        self.assertFalse(rma1.procurement_group_id.sale_id)

    def test_reception_grouped_from_same_sale_order(self):
        """
        ensure that RMAs linked to same sale orders are grouped and the procurement
        group is linked to the so
        """
        sale_order = self._create_sale_order([[self.product_1, 5], [self.product_2, 5]])
        sale_order.action_confirm()
        sale_order.picking_ids.move_ids.quantity = 5
        sale_order.picking_ids.button_validate()
        sale_line1 = sale_order.order_line.filtered(
            lambda sol: sol.product_id == self.product_1
        )
        sale_line2 = sale_order.order_line.filtered(
            lambda sol: sol.product_id == self.product_2
        )
        rma1 = self.env["rma"].create(
            {
                "partner_id": self.partner.id,
                "product_id": self.product_1.id,
                "product_uom_qty": 5,
                "move_id": sale_line1.move_ids.id,
                "order_id": sale_order.id,
                "operation_id": self.operation.id,
            }
        )
        rma2 = self.env["rma"].create(
            {
                "partner_id": self.partner.id,
                "product_id": self.product_2.id,
                "product_uom_qty": 5,
                "move_id": sale_line2.move_ids.id,
                "order_id": sale_order.id,
                "operation_id": self.operation.id,
            }
        )
        (rma1 + rma2).action_confirm()

        self.assertEqual(
            rma1.reception_move_id.picking_id, rma2.reception_move_id.picking_id
        )
        self.assertEqual(rma1.procurement_group_id.sale_id, sale_order)

    def test_not_rma_return_grouping_flow(self):
        self.company.rma_return_grouping = False
        order = self.sale_order
        self.assertEqual(len(order.order_line), 1)
        wizard = self._rma_sale_wizard(order)
        rma = self.env["rma"].browse(wizard.create_and_open_rma()["res_id"])
        rma_group = rma.procurement_group_id
        self.assertEqual(rma_group.sale_id, order)
        self.assertEqual(rma.order_id, order)
        reception_move = rma.reception_move_id
        reception_move.picking_id.button_validate()
        self.assertEqual(rma.state, "received")
        res = rma.action_return()
        wizard_form = Form(self.env[res["res_model"]].with_context(**res["context"]))
        wizard = wizard_form.save()
        wizard.action_deliver()
        self.assertNotEqual(rma.procurement_group_id, rma_group)
        self.assertFalse(rma.procurement_group_id.sale_id)
        picking = rma.delivery_move_ids.picking_id
        picking.button_validate()
        self.assertEqual(rma.state, "returned")
        self.assertFalse(rma.delivery_move_ids.sale_line_id)
        self.assertFalse(rma.procurement_group_id.sale_id)
        self.assertEqual(len(order.order_line), 1)


class TestRmaSaleLineWithoutStockMoves(TestRmaSaleBase):
    """Order lines delivered outside the stock flow, as sales recorded in a previous
    system: there is no delivery move to return.
    """

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.operation = cls.operation_refund
        cls.sale_order = cls._create_sale_order([[cls.product_1, 5]])
        cls.order_line = cls.sale_order.order_line
        cls.order_line.write({"price_unit": 20, "discount": 10})
        cls.sale_order.action_confirm()
        cls.sale_order.picking_ids.action_cancel()
        cls.order_line.qty_delivered = 5

    def _create_and_receive_rma(self, quantity):
        wizard = self._rma_sale_wizard(self.sale_order)
        # There is no delivery order to choose in the line
        with Form(wizard) as wizard_form:
            with wizard_form.line_ids.edit(0) as line_form:
                line_form.quantity = quantity
        rma = self.env["rma"].browse(wizard.create_and_open_rma()["res_id"])
        rma.reception_move_id.quantity = quantity
        rma.reception_move_id.picking_id.button_validate()
        return rma

    def test_refund_takes_the_order_line_data(self):
        rma = self._create_and_receive_rma(2)
        self.assertEqual(rma.sale_line_id, self.order_line)
        self.assertFalse(rma.move_id)
        rma.action_refund()
        self.assertEqual(rma.refund_line_id.price_unit, 20)
        self.assertEqual(rma.refund_line_id.discount, 10)
        # The line was not delivered through stock moves, so neither the
        # reception nor the refund are linked to it
        self.assertFalse(rma.refund_line_id.sale_line_ids)
        self.assertFalse(rma.reception_move_id.sale_line_id)
        self.assertEqual(self.order_line.qty_delivered, 5)
        self.assertEqual(self.order_line.qty_invoiced, 0)

    def test_refund_rectifies_the_order_invoice(self):
        invoice = self.sale_order._create_invoices()
        invoice.action_post()
        rma = self._create_and_receive_rma(5)
        rma.action_refund()
        self.assertEqual(rma.refund_id.reversed_entry_id, invoice)
        self.assertEqual(rma.refund_line_id.price_unit, 20)
        self.assertEqual(rma.refund_line_id.discount, 10)
        self.assertFalse(rma.refund_line_id.sale_line_ids)
        self.assertEqual(self.order_line.qty_invoiced, 5)
        self.assertEqual(self.sale_order.invoice_status, "invoiced")
