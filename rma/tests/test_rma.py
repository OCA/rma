# Copyright 2020 Tecnativa - Ernesto Tejeda
# Copyright 2023 Michael Tietz (MT Software) <mtietz@mt-software.de>
# Copyright 2025 Tecnativa - Víctor Martínez
# License AGPL-3.0 or later (https://www.gnu.org/licenses/agpl).

from odoo import Command
from odoo.exceptions import UserError, ValidationError
from odoo.tests import Form, new_test_user, users
from odoo.tools import mute_logger

from odoo.addons.base.tests.common import BaseCommon

from .. import hooks


class TestRma(BaseCommon):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.user_rma = new_test_user(
            cls.env,
            login="user_rma",
            groups="rma.rma_group_user_own,stock.group_stock_user",
        )
        cls.user_stock = new_test_user(
            cls.env,
            login="user_stock",
            groups="stock.group_stock_user",
        )
        cls.res_partner = cls.env["res.partner"]
        cls.product_product = cls.env["product.product"]
        cls.company = cls.env.user.company_id
        cls.sale_journal = cls.env["account.journal"].search(
            [("company_id", "=", cls.company.id), ("type", "=", "sale")], limit=1
        ) or cls.env["account.journal"].create(
            {
                "name": "Customer Invoices",
                "code": "INV",
                "type": "sale",
                "company_id": cls.company.id,
            }
        )
        cls.warehouse_company = cls.env["stock.warehouse"].search(
            [("company_id", "=", cls.company.id)], limit=1
        )
        cls.rma_loc = cls.warehouse_company.rma_loc_id
        cls.product = cls.product_product.create(
            {"name": "Product test 1", "type": "consu", "is_storable": True}
        )
        cls.product_2 = cls.product_product.create(
            {"name": "Product test 2", "type": "consu", "is_storable": True}
        )
        cls.account_receiv = cls.env["account.account"].create(
            {
                "name": "Receivable",
                "code": "RCV00",
                "account_type": "asset_receivable",
                "reconcile": True,
            }
        )
        cls.account_income = cls.env["account.account"].create(
            {
                "name": "Product Sales",
                "code": "REV00",
                "account_type": "income",
            }
        )
        cls.company.income_account_id = cls.account_income
        cls.partner = cls.res_partner.create(
            {
                "name": "Partner test",
                "property_account_receivable_id": cls.account_receiv.id,
                "property_payment_term_id": cls.env.ref(
                    "account.account_payment_term_30days"
                ).id,
            }
        )
        cls.partner_invoice = cls.res_partner.create(
            {
                "name": "Partner invoice test",
                "parent_id": cls.partner.id,
                "type": "invoice",
            }
        )
        cls.partner_shipping = cls.res_partner.create(
            {
                "name": "Partner shipping test",
                "parent_id": cls.partner.id,
                "type": "delivery",
            }
        )
        cls.finalization_reason_1 = cls.env["rma.finalization"].create(
            {"name": ("[Test] It can't be repaired and customer doesn't want it")}
        )
        cls.finalization_reason_2 = cls.env["rma.finalization"].create(
            {"name": "[Test] It's out of warranty. To be scrapped"}
        )
        cls.env.ref("rma.group_rma_manual_finalization").user_ids |= cls.env.user
        cls.warehouse = cls.env.ref("stock.warehouse0")
        # Operation data
        cls.operation_replace = cls.env["rma.operation"].create(
            {
                "name": "Test replace",
                "action_create_receipt": "automatic_on_confirm",
                "action_create_delivery": "manual_after_receipt",
                "action_create_refund": False,
            }
        )
        cls.operation_return = cls.env["rma.operation"].create(
            {
                "name": "Test return",
                "action_create_receipt": "automatic_on_confirm",
                "action_create_delivery": "manual_after_receipt",
                "action_create_refund": False,
            }
        )
        cls.operation_refund = cls.env["rma.operation"].create(
            {
                "name": "Test refund",
                "action_create_receipt": "automatic_on_confirm",
                "action_create_delivery": False,
                "action_create_refund": "manual_after_receipt",
            }
        )
        # Ensure grouping
        cls.env.company.rma_return_grouping = True
        cls.operation = cls.operation_replace
        cls.operation_no_group = cls.operation.copy(
            {
                "name": f"{cls.operation.name} (no group)",
                "prevent_delivery_grouping": True,
            }
        )

    @classmethod
    def _create_rma(
        cls, partner=None, product=None, qty=None, location=None, operation=None
    ):
        vals = {}
        if partner:
            vals["partner_id"] = partner.id
        if product:
            vals["product_id"] = product.id
        if qty:
            vals["product_uom_qty"] = qty
        if location:
            vals["location_id"] = location.id
        if operation:
            vals["operation_id"] = operation.id
        elif operation is None:
            vals["operation_id"] = cls.operation.id
        vals["user_id"] = cls.env.user.id
        return cls.env["rma"].create(vals)

    def _create_confirm_receive(
        self, partner=None, product=None, qty=None, location=None, operation=None
    ):
        rma = self._create_rma(partner, product, qty, location, operation)
        rma.action_confirm()
        rma.reception_move_id.quantity = rma.product_uom_qty
        rma.reception_move_id.picking_id.button_validate()
        return rma

    def _receive_and_replace(self, partner, product, qty, location):
        rma = self._create_confirm_receive(partner, product, qty, location)
        delivery_form = Form(
            self.env["rma.delivery.wizard"].with_context(
                active_ids=rma.ids,
                rma_delivery_type="replace",
            )
        )
        delivery_form.product_id = rma.product_id
        delivery_form.product_uom_qty = qty
        delivery_wizard = delivery_form.save()
        delivery_wizard.action_deliver()
        return rma

    def _create_delivery(self):
        picking_type = self.env["stock.picking.type"].search(
            [
                ("code", "=", "outgoing"),
                "|",
                ("warehouse_id.company_id", "=", self.company.id),
                ("warehouse_id", "=", False),
            ],
            limit=1,
        )
        picking_form = Form(
            record=self.env["stock.picking"].with_context(
                default_picking_type_id=picking_type.id
            ),
            view="stock.view_picking_form",
        )
        picking_form.partner_id = self.partner
        with picking_form.move_ids.new() as move:
            move.product_id = self.product
            move.product_uom_qty = 10
        with picking_form.move_ids.new() as move:
            move.product_id = self.product_product.create(
                {"name": "Product 2 test", "type": "consu", "is_storable": True}
            )
            move.product_uom_qty = 20
        picking = picking_form.save()
        picking.action_confirm()
        for move in picking.move_ids:
            move.quantity = move.product_uom_qty
        picking.button_validate()
        return picking

    def _create_draft_delivery(self):
        picking_type = self.env["stock.picking.type"].search(
            [
                ("code", "=", "outgoing"),
                "|",
                ("warehouse_id.company_id", "=", self.company.id),
                ("warehouse_id", "=", False),
            ],
            limit=1,
        )
        picking_form = Form(
            record=self.env["stock.picking"].with_context(
                default_picking_type_id=picking_type.id
            ),
            view="stock.view_picking_form",
        )
        picking_form.partner_id = self.partner
        with picking_form.move_ids.new() as move:
            move.product_id = self.product
            move.product_uom_qty = 10
        return picking_form.save()


class TestRmaCase(TestRma):
    def test_post_init_hook(self):
        warehouse = self.env["stock.warehouse"].create(
            {
                "name": "Test warehouse",
                "code": "code",
                "company_id": self.env.company.id,
            }
        )
        hooks.post_init_hook(self.env)
        self.assertTrue(warehouse.rma_in_type_id)
        self.assertEqual(
            warehouse.rma_in_type_id.default_location_dest_id, warehouse.rma_loc_id
        )
        self.assertEqual(
            warehouse.rma_out_type_id.default_location_src_id, warehouse.rma_loc_id
        )
        self.assertTrue(warehouse.rma_loc_id)
        self.assertTrue(warehouse.rma_in_route_id)
        self.assertTrue(warehouse.rma_out_route_id)

    def test_rma_replace_pick_ship(self):
        self.company.rma_new_rma_button_from_rma = True
        self.warehouse.write({"delivery_steps": "pick_ship"})
        rma = self._create_rma(self.partner, self.product, 1, self.rma_loc)
        rma.action_confirm()
        rma.reception_move_id.quantity = 1
        rma.reception_move_id.picking_id.button_validate()
        self.assertEqual(rma.reception_move_id.picking_id.state, "done")
        self.assertEqual(rma.receipt_picking_count, 1)
        self.assertEqual(rma.state, "received")
        res = rma.action_replace()
        wizard_form = Form(self.env[res["res_model"]].with_context(**res["context"]))
        wizard_form.product_id = self.product
        wizard_form.product_uom_qty = rma.product_uom_qty
        wizard = wizard_form.save()
        wizard.action_deliver()
        out_picking = rma.delivery_move_ids.picking_id
        out_picking.move_ids.quantity = 1
        out_picking.button_validate()
        self.assertEqual(out_picking.state, "done")
        self.assertEqual(out_picking.picking_type_id, self.warehouse.pick_type_id)
        next_transfer = out_picking._get_next_transfers()
        self.assertEqual(next_transfer.picking_type_id, self.warehouse.out_type_id)
        self.assertEqual(rma.delivery_picking_count, 2)
        next_transfer.button_validate()
        self.assertEqual(next_transfer.state, "done")
        self.assertEqual(rma.state, "replaced")
        # new rma
        res = rma.action_create_rma()
        wizard_form = Form(self.env[res["res_model"]].with_context(**res["context"]))
        wizard = wizard_form.save()
        new_rma = wizard.create_rma()
        self.assertTrue(new_rma)
        self.assertEqual(new_rma.parent_rma_id, rma)
        self.assertIn(new_rma, rma.child_rma_ids)
        self.assertFalse(rma.can_be_new_rma)

    def test_rma_replace_pick_pack_ship(self):
        self.warehouse.write({"delivery_steps": "pick_pack_ship"})
        rma = self._create_rma(self.partner, self.product, 1, self.rma_loc)
        rma.action_confirm()
        rma.reception_move_id.quantity = 1
        rma.reception_move_id.picking_id.button_validate()
        self.assertEqual(rma.reception_move_id.picking_id.state, "done")
        self.assertEqual(rma.receipt_picking_count, 1)
        self.assertEqual(rma.state, "received")
        res = rma.action_replace()
        wizard_form = Form(self.env[res["res_model"]].with_context(**res["context"]))
        wizard_form.product_id = self.product
        wizard_form.product_uom_qty = rma.product_uom_qty
        wizard = wizard_form.save()
        wizard.action_deliver()
        out_picking = rma.delivery_move_ids.picking_id
        out_picking.move_ids.quantity = 1
        out_picking.button_validate()
        self.assertEqual(out_picking.state, "done")
        self.assertEqual(out_picking.picking_type_id, self.warehouse.pick_type_id)
        next_transfer = out_picking._get_next_transfers()
        self.assertEqual(next_transfer.picking_type_id, self.warehouse.pack_type_id)
        next_transfer.move_ids.quantity = 1
        next_transfer.button_validate()
        self.assertEqual(next_transfer.state, "done")
        next_transfer_extra = next_transfer._get_next_transfers()
        self.assertEqual(
            next_transfer_extra.picking_type_id, self.warehouse.out_type_id
        )
        # 3 pickings: out_picking + next_transfer + next_transfer_extra
        self.assertEqual(rma.delivery_picking_count, 3)

    def test_computed(self):
        # If partner changes, the invoice address is set
        rma = self.env["rma"].new()
        rma.partner_id = self.partner
        self.assertEqual(rma.partner_invoice_id, self.partner_invoice)
        # If origin move changes, the product is set
        uom_ten = self.env["uom.uom"].create(
            {
                "name": "Ten",
                "relative_uom_id": self.env.ref("uom.product_uom_unit").id,
                "relative_factor": 10,
            }
        )
        product_2 = self.product_product.create(
            {
                "name": "Product test 2",
                "type": "consu",
                "is_storable": True,
                "uom_id": uom_ten.id,
            }
        )
        outgoing_picking_type = self.env["stock.picking.type"].search(
            [
                ("code", "=", "outgoing"),
                "|",
                ("warehouse_id.company_id", "=", self.company.id),
                ("warehouse_id", "=", False),
            ],
            limit=1,
        )
        picking_form = Form(
            record=self.env["stock.picking"].with_context(
                default_picking_type_id=outgoing_picking_type.id
            ),
            view="stock.view_picking_form",
        )
        picking_form.partner_id = self.partner
        with picking_form.move_ids.new() as move:
            move.product_id = product_2
            move.product_uom_qty = 15
        picking = picking_form.save()
        picking.button_validate()
        rma.picking_id = picking
        rma.move_id = picking.move_ids
        self.assertEqual(rma.product_id, product_2)
        self.assertEqual(rma.product_uom_qty, 15)
        self.assertEqual(rma.product_uom, uom_ten)
        # If product changes, unit of measure changes
        rma.move_id = False
        rma.product_id = self.product
        self.assertEqual(rma.product_uom, self.product.uom_id)

    def test_ensure_required_fields_on_confirm(self):
        rma = self._create_rma(operation=False)
        with self.assertRaises(ValidationError) as e:
            rma.action_confirm()
        self.assertEqual(
            e.exception.args[0],
            "Required field(s):\nCustomer\nShipping Address\nInvoice Address\nProduct"
            "\nRequested operation",
        )
        rma.partner_id = self.partner.id
        with self.assertRaises(ValidationError) as e:
            rma.action_confirm()
        self.assertEqual(
            e.exception.args[0], "Required field(s):\nProduct\nRequested operation"
        )
        rma.product_id = self.product.id
        rma.location_id = self.rma_loc.id
        with self.assertRaises(ValidationError) as e:
            rma.action_confirm()
        self.assertEqual(e.exception.args[0], "Required field(s):\nRequested operation")
        rma.operation_id = self.operation
        rma.action_confirm()
        self.assertEqual(rma.state, "confirmed")

    def test_confirm_and_receive_and_return(self):
        self.company.rma_new_rma_button_from_rma = True
        partner_shipping = self.env["res.partner"].create(
            {
                "name": "Test partner shipping",
                "parent_id": self.partner.id,
            }
        )
        rma = self._create_rma(self.partner, self.product, 10, self.rma_loc)
        rma.partner_shipping_id = partner_shipping
        rma.action_confirm()
        self.assertEqual(rma.reception_move_id.picking_id.state, "assigned")
        self.assertEqual(rma.reception_move_id.product_id, rma.product_id)
        self.assertEqual(rma.reception_move_id.product_uom_qty, 10)
        self.assertEqual(rma.reception_move_id.product_uom, rma.product_uom)
        self.assertEqual(rma.state, "confirmed")
        rma.reception_move_id.quantity = 9
        with self.assertRaises(ValidationError):
            res = rma.reception_move_id.picking_id.button_validate()
            wizard = (
                self.env[res["res_model"]].with_context(**res["context"]).create({})
            )
            wizard.process()
        rma.reception_move_id.quantity = 10
        rma.reception_move_id.picking_id.button_validate()
        self.assertEqual(rma.reception_move_id.picking_id.state, "done")
        self.assertEqual(rma.reception_move_id.quantity, 10)
        self.assertEqual(rma.state, "received")
        # return
        res = rma.action_return()
        wizard_form = Form(self.env[res["res_model"]].with_context(**res["context"]))
        wizard = wizard_form.save()
        wizard.action_deliver()
        out_picking = rma.delivery_move_ids.picking_id
        out_picking.button_validate()
        self.assertEqual(out_picking.state, "done")
        # new rma
        res = rma.action_create_rma()
        wizard_form = Form(self.env[res["res_model"]].with_context(**res["context"]))
        wizard = wizard_form.save()
        new_rma = wizard.create_rma()
        self.assertTrue(new_rma)
        self.assertEqual(new_rma.partner_id, rma.partner_id)
        self.assertEqual(new_rma.partner_shipping_id, rma.partner_shipping_id)
        self.assertEqual(new_rma.state, "confirmed")
        self.assertEqual(new_rma.operation_id, rma.operation_id)
        self.assertEqual(rma.child_rma_count, 1)
        res = rma.action_view_child_rmas()
        self.assertEqual(res["res_model"], "rma")
        self.assertEqual(res["res_id"], new_rma.id)

    @mute_logger("odoo.models.unlink")
    def test_cancel_01(self):
        # cancel a draft RMA
        rma = self._create_rma(self.partner, self.product)
        rma.action_cancel()
        self.assertEqual(rma.state, "cancelled")
        # cancel a confirmed RMA
        rma = self._create_rma(self.partner, self.product, 10, self.rma_loc)
        rma.action_confirm()
        rma.action_cancel()
        self.assertEqual(rma.state, "cancelled")
        # A RMA is only cancelled from draft and confirmed states
        rma = self._create_confirm_receive(self.partner, self.product, 10, self.rma_loc)
        with self.assertRaises(UserError):
            rma.action_cancel()

    @mute_logger("odoo.models.unlink")
    def test_cancel_02(self):
        self.operation.action_create_delivery = "manual_on_confirm"
        rma = self._create_rma(self.partner, self.product)
        rma.action_confirm()
        self.assertEqual(rma.state, "confirmed")
        reception_picking = rma.reception_move_id.picking_id
        self.assertEqual(reception_picking.state, "assigned")
        res = rma.action_replace()
        delivery_form = Form(self.env[res["res_model"]].with_context(**res["context"]))
        delivery_form.product_id = self.product
        delivery_wizard = delivery_form.save()
        delivery_wizard.action_deliver()
        self.assertEqual(rma.state, "waiting_replacement")
        delivery_picking = rma.delivery_move_ids.picking_id
        self.assertEqual(delivery_picking.state, "confirmed")
        rma.action_cancel()
        self.assertEqual(rma.state, "cancelled")
        self.assertEqual(reception_picking.state, "cancel")
        self.assertEqual(delivery_picking.state, "cancel")

    def test_lock_unlock(self):
        # A RMA is only locked from 'received' state
        rma_1 = self._create_rma(self.partner, self.product, 10, self.rma_loc)
        rma_2 = self._create_confirm_receive(
            self.partner, self.product, 10, self.rma_loc
        )
        self.assertEqual(rma_1.state, "draft")
        self.assertEqual(rma_2.state, "received")
        (rma_1 | rma_2).action_lock()
        self.assertEqual(rma_1.state, "draft")
        self.assertEqual(rma_2.state, "locked")
        # A RMA is only unlocked from 'lock' state and it will be set
        # to 'received' state
        (rma_1 | rma_2).action_unlock()
        self.assertEqual(rma_1.state, "draft")
        self.assertEqual(rma_2.state, "received")

    @users("__system__", "user_rma")
    @mute_logger("odoo.models.unlink")
    def test_action_refund(self):
        rma = self._create_confirm_receive(
            self.partner, self.product, 10, self.rma_loc, self.operation_refund
        )
        reception_picking = rma.reception_move_id.picking_id
        self.assertEqual(reception_picking.origin, rma.name)
        self.assertEqual(rma.state, "received")
        self.assertTrue(rma.can_be_refunded)
        self.assertFalse(rma.can_be_returned)
        self.assertFalse(rma.can_be_replaced)
        rma.action_refund()
        self.assertEqual(rma.refund_id.move_type, "out_refund")
        self.assertEqual(rma.refund_id.state, "draft")
        self.assertFalse(rma.refund_id.invoice_payment_term_id)
        self.assertEqual(rma.refund_line_id.product_id, rma.product_id)
        self.assertEqual(rma.refund_line_id.quantity, 10)
        self.assertEqual(rma.refund_line_id.product_uom_id, rma.product_uom)
        self.assertEqual(rma.refund_line_id.account_id, self.account_income)
        self.assertEqual(rma.state, "refunded")
        self.assertFalse(rma.can_be_refunded)
        self.assertFalse(rma.can_be_returned)
        self.assertFalse(rma.can_be_replaced)
        # A regular user can create the refund but only Invoicing users will be able
        # to edit it and post it
        if self.env.user.login != "__system__":
            return
        with Form(rma.refund_line_id.move_id) as refund_form:
            with refund_form.invoice_line_ids.edit(0) as refund_line:
                refund_line.quantity = 9
        with self.assertRaises(ValidationError):
            rma.refund_id.action_post()
        with Form(rma.refund_line_id.move_id) as refund_form:
            with refund_form.invoice_line_ids.edit(0) as refund_line:
                refund_line.quantity = 10
        rma.refund_id.action_post()
        self.assertFalse(rma.can_be_refunded)
        self.assertFalse(rma.can_be_returned)
        self.assertFalse(rma.can_be_replaced)

    @mute_logger("odoo.models.unlink")
    def test_mass_refund(self):
        # Create, confirm and receive rma_1
        rma_1 = self._create_confirm_receive(
            self.partner, self.product, 10, self.rma_loc, self.operation_refund
        )
        # create, confirm and receive 3 more RMAs
        # rma_2: Same partner and same product as rma_1
        rma_2 = self._create_confirm_receive(
            self.partner, self.product, 15, self.rma_loc, self.operation_refund
        )
        # rma_3: Same partner and different product than rma_1
        product = self.product_product.create(
            {"name": "Product 2 test", "type": "consu", "is_storable": True}
        )
        rma_3 = self._create_confirm_receive(
            self.partner, product, 20, self.rma_loc, self.operation_refund
        )
        # rma_4: Different partner and same product as rma_1
        partner = self.res_partner.create(
            {
                "name": "Partner 2 test",
                "property_account_receivable_id": self.account_receiv.id,
                "company_id": self.company.id,
            }
        )
        rma_4 = self._create_confirm_receive(
            partner, product, 25, self.rma_loc, self.operation_refund
        )
        # all rmas are ready to refund
        all_rmas = rma_1 | rma_2 | rma_3 | rma_4
        self.assertEqual(all_rmas.mapped("state"), ["received"] * 4)
        self.assertEqual(all_rmas.mapped("can_be_refunded"), [True] * 4)
        # Mass refund of those four RMAs
        action = self.env.ref("rma.rma_refund_action_server")
        ctx = dict(self.env.context)
        ctx.update(active_ids=all_rmas.ids, active_model="rma")
        action.with_context(**ctx).run()
        # After that all RMAs are in 'refunded' state
        self.assertEqual(all_rmas.mapped("state"), ["refunded"] * 4)
        # Two refunds were created
        refund_1 = (rma_1 | rma_2 | rma_3).mapped("refund_id")
        refund_2 = rma_4.refund_id
        self.assertEqual(len(refund_1), 1)
        self.assertEqual(len(refund_2), 1)
        self.assertEqual((refund_1 | refund_2).mapped("state"), ["draft"] * 2)
        # One refund per partner
        self.assertNotEqual(refund_1.partner_id, refund_2.partner_id)
        self.assertEqual(
            refund_1.partner_id,
            (rma_1 | rma_2 | rma_3).mapped("partner_invoice_id"),
        )
        self.assertEqual(refund_2.partner_id, rma_4.partner_invoice_id)
        # Each RMA (rma_1, rma_2 and rma_3) is linked with a different
        # line of refund_1
        self.assertEqual(len(refund_1.invoice_line_ids), 3)
        self.assertEqual(
            refund_1.invoice_line_ids.rma_id,
            (rma_1 | rma_2 | rma_3),
        )
        self.assertEqual(
            (rma_1 | rma_2 | rma_3).mapped("refund_line_id"),
            refund_1.invoice_line_ids,
        )
        # rma_4 is linked with the unique line of refund_2
        self.assertEqual(len(refund_2.invoice_line_ids), 1)
        self.assertEqual(refund_2.invoice_line_ids.rma_id, rma_4)
        self.assertEqual(rma_4.refund_line_id, refund_2.invoice_line_ids)
        # Assert product and quantities are propagated correctly
        for rma in all_rmas:
            self.assertEqual(rma.product_id, rma.refund_line_id.product_id)
            self.assertEqual(rma.product_uom_qty, rma.refund_line_id.quantity)
            self.assertEqual(rma.product_uom, rma.refund_line_id.product_uom_id)
        # Less quantity -> error on confirm
        with Form(rma_2.refund_line_id.move_id) as refund_form:
            with refund_form.invoice_line_ids.edit(1) as refund_line:
                refund_line.quantity = 14
        with self.assertRaises(ValidationError):
            refund_1.action_post()
        with Form(rma_2.refund_line_id.move_id) as refund_form:
            with refund_form.invoice_line_ids.edit(1) as refund_line:
                refund_line.quantity = 15
        refund_1.action_post()
        refund_2.action_post()

    def test_replace(self):
        # Create, confirm and receive an RMA
        rma = self._create_confirm_receive(self.partner, self.product, 10, self.rma_loc)
        # Replace with another product with quantity 2.
        product_2 = self.product_product.create(
            {"name": "Product 2 test", "type": "consu", "is_storable": True}
        )
        delivery_form = Form(
            self.env["rma.delivery.wizard"].with_context(
                active_ids=rma.ids,
                rma_delivery_type="replace",
            )
        )
        delivery_form.product_id = product_2
        delivery_form.product_uom_qty = 2
        delivery_wizard = delivery_form.save()
        delivery_wizard.action_deliver()
        self.assertEqual(len(rma.delivery_move_ids.picking_id.move_ids), 1)
        self.assertEqual(rma.delivery_move_ids.product_id, product_2)
        self.assertEqual(rma.delivery_move_ids.product_uom_qty, 2)
        self.assertIn(rma.stock_reference_id, rma.delivery_move_ids.reference_ids)
        self.assertTrue(rma.delivery_move_ids.picking_id.state, "waiting")
        self.assertEqual(rma.state, "waiting_replacement")
        self.assertFalse(rma.can_be_refunded)
        self.assertFalse(rma.can_be_returned)
        self.assertFalse(rma.can_be_replaced)
        self.assertEqual(rma.delivered_qty, 2)
        self.assertEqual(rma.remaining_qty, 8)
        self.assertEqual(rma.delivered_qty_done, 0)
        self.assertEqual(rma.remaining_qty_to_done, 10)
        first_move = rma.delivery_move_ids
        picking = first_move.picking_id
        picking.action_cancel()
        self.assertEqual(picking.state, "cancel")
        self.assertEqual(rma.state, "received")
        self.assertTrue(rma.can_be_replaced)
        # Replace again with another product with the remaining quantity
        product_3 = self.product_product.create(
            {"name": "Product 3 test", "type": "consu", "is_storable": True}
        )
        delivery_form = Form(
            self.env["rma.delivery.wizard"].with_context(
                active_ids=rma.ids,
                rma_delivery_type="replace",
            )
        )
        delivery_form.product_id = product_3
        delivery_wizard = delivery_form.save()
        delivery_wizard.action_deliver()
        second_move = rma.delivery_move_ids - first_move
        self.assertEqual(len(rma.delivery_move_ids), 2)
        new_picking = second_move.picking_id
        self.assertEqual(first_move.product_id, product_2)
        self.assertEqual(first_move.product_uom_qty, 2)
        self.assertEqual(second_move.product_id, product_3)
        self.assertEqual(second_move.product_uom_qty, 10)
        self.assertTrue(new_picking.state, "waiting")
        self.assertEqual(rma.delivered_qty, 10)
        self.assertEqual(rma.remaining_qty, 0)
        self.assertEqual(rma.delivered_qty_done, 0)
        self.assertEqual(rma.remaining_qty_to_done, 10)
        second_move.quantity = 10
        new_picking.button_validate()
        self.assertEqual(new_picking.state, "done")
        self.assertEqual(rma.delivered_qty, 10)
        self.assertEqual(rma.remaining_qty, 0)
        self.assertEqual(rma.delivered_qty_done, 10)
        self.assertEqual(rma.remaining_qty_to_done, 0)
        # The RMA is now in 'replaced' state
        self.assertEqual(rma.state, "replaced")
        self.assertFalse(rma.can_be_refunded)
        self.assertFalse(rma.can_be_returned)
        # Despite being in 'replaced' state,
        # RMAs can't still perform replacements.
        self.assertFalse(rma.can_be_replaced)

    def test_return_to_customer(self):
        # Create, confirm and receive an RMA
        rma = self._create_confirm_receive(self.partner, self.product, 10, self.rma_loc)
        # Return the same product with quantity 2 to the customer.
        delivery_form = Form(
            self.env["rma.delivery.wizard"].with_context(
                active_ids=rma.ids,
                rma_delivery_type="return",
            )
        )
        delivery_form.product_uom_qty = 2
        delivery_wizard = delivery_form.save()
        delivery_wizard.action_deliver()
        picking = rma.delivery_move_ids.picking_id
        self.assertEqual(len(picking.move_ids), 1)
        self.assertEqual(rma.delivery_move_ids.product_id, self.product)
        self.assertEqual(rma.delivery_move_ids.product_uom_qty, 2)
        self.assertIn(rma.stock_reference_id, rma.delivery_move_ids.reference_ids)
        self.assertTrue(picking.state, "waiting")
        self.assertEqual(rma.state, "waiting_return")
        self.assertFalse(rma.can_be_refunded)
        self.assertFalse(rma.can_be_replaced)
        self.assertTrue(rma.can_be_returned)
        self.assertEqual(rma.delivered_qty, 2)
        self.assertEqual(rma.remaining_qty, 8)
        self.assertEqual(rma.delivered_qty_done, 0)
        self.assertEqual(rma.remaining_qty_to_done, 10)
        first_move = rma.delivery_move_ids
        picking = first_move.picking_id
        # Validate the picking
        first_move.quantity = 2
        picking.button_validate()
        self.assertEqual(picking.state, "done")
        self.assertEqual(rma.delivered_qty, 2)
        self.assertEqual(rma.remaining_qty, 8)
        self.assertEqual(rma.delivered_qty_done, 2)
        self.assertEqual(rma.remaining_qty_to_done, 8)
        # Return the remaining quantity to the customer
        delivery_form = Form(
            self.env["rma.delivery.wizard"].with_context(
                active_ids=rma.ids,
                rma_delivery_type="return",
            )
        )
        delivery_wizard = delivery_form.save()
        delivery_wizard.action_deliver()
        second_move = rma.delivery_move_ids - first_move
        second_move.quantity = 8
        self.assertEqual(rma.delivered_qty, 10)
        self.assertEqual(rma.remaining_qty, 0)
        self.assertEqual(rma.delivered_qty_done, 2)
        self.assertEqual(rma.remaining_qty_to_done, 8)
        self.assertEqual(rma.state, "waiting_return")
        # remaining_qty is 0 but rma is not set to 'returned' until
        picking_2 = second_move.picking_id
        picking_2.button_validate()
        self.assertEqual(picking_2.state, "done")
        self.assertEqual(rma.delivered_qty, 10)
        self.assertEqual(rma.remaining_qty, 0)
        self.assertEqual(rma.delivered_qty_done, 10)
        self.assertEqual(rma.remaining_qty_to_done, 0)
        # The RMA is now in 'returned' state
        self.assertEqual(rma.state, "returned")
        self.assertFalse(rma.can_be_refunded)
        self.assertFalse(rma.can_be_returned)
        self.assertFalse(rma.can_be_replaced)

    def test_finish_rma(self):
        # Create, confirm and receive an RMA
        rma = self._create_confirm_receive(self.partner, self.product, 10, self.rma_loc)
        rma.action_finish()
        finalization_form = Form(
            self.env["rma.finalization.wizard"].with_context(
                active_ids=rma.ids,
                rma_finalization_type="replace",
            )
        )
        finalization_form.finalization_id = self.finalization_reason_2
        finalization_wizard = finalization_form.save()
        finalization_wizard.action_finish()
        self.assertEqual(rma.state, "finished")
        self.assertEqual(rma.finalization_id, self.finalization_reason_2)

    def test_mass_return_to_customer(self):
        # Create, confirm and receive rma_1
        rma_1 = self._create_confirm_receive(
            self.partner, self.product, 10, self.rma_loc
        )
        # create, confirm and receive 3 more RMAs
        # rma_2: Same partner and same product as rma_1
        rma_2 = self._create_confirm_receive(
            self.partner, self.product, 15, self.rma_loc
        )
        # rma_3: Same partner and different product than rma_1
        product = self.product_product.create(
            {"name": "Product 2 test", "type": "consu", "is_storable": True}
        )
        rma_3 = self._create_confirm_receive(self.partner, product, 20, self.rma_loc)
        # rma_4: Different partner and same product as rma_1
        partner = self.res_partner.create({"name": "Partner 2 test"})
        rma_4 = self._create_confirm_receive(partner, product, 25, self.rma_loc)
        # all rmas are ready to be returned to the customer
        all_rmas = rma_1 | rma_2 | rma_3 | rma_4
        self.assertEqual(all_rmas.mapped("state"), ["received"] * 4)
        self.assertEqual(all_rmas.mapped("can_be_returned"), [True] * 4)
        all_in_pickings = all_rmas.mapped("reception_move_id.picking_id")
        self.assertEqual(
            all_in_pickings.mapped("picking_type_id"), self.warehouse.rma_in_type_id
        )
        self.assertEqual(
            all_in_pickings.mapped("location_dest_id"), self.warehouse.rma_loc_id
        )
        # Mass return of those four RMAs
        delivery_wizard = (
            self.env["rma.delivery.wizard"]
            .with_context(active_ids=all_rmas.ids, rma_delivery_type="return")
            .create({})
        )
        delivery_wizard.action_deliver()
        # Two pickings were created
        pick_1 = (rma_1 | rma_2 | rma_3).mapped("delivery_move_ids.picking_id")
        pick_2 = rma_4.delivery_move_ids.picking_id
        self.assertEqual(pick_1.picking_type_id, self.warehouse.rma_out_type_id)
        self.assertEqual(pick_1.location_id, self.warehouse.rma_loc_id)
        self.assertEqual(pick_2.picking_type_id, self.warehouse.rma_out_type_id)
        self.assertEqual(pick_2.location_id, self.warehouse.rma_loc_id)
        self.assertEqual(len(pick_1), 1)
        self.assertEqual(len(pick_2), 1)
        self.assertNotEqual(pick_1, pick_2)
        self.assertEqual((pick_1 | pick_2).mapped("state"), ["assigned"] * 2)
        # One picking per partner
        self.assertNotEqual(pick_1.partner_id, pick_2.partner_id)
        self.assertEqual(
            pick_1.partner_id,
            (rma_1 | rma_2 | rma_3).mapped("partner_shipping_id"),
        )
        self.assertEqual(pick_2.partner_id, rma_4.partner_id)
        # Each RMA of (rma_1, rma_2 and rma_3) is linked to a different
        # line of picking_1
        self.assertEqual(len(pick_1.move_ids), 3)
        self.assertEqual(
            pick_1.move_ids.rma_id,
            (rma_1 | rma_2 | rma_3),
        )
        self.assertEqual(
            (rma_1 | rma_2 | rma_3).mapped("delivery_move_ids"),
            pick_1.move_ids,
        )
        # rma_4 is linked with the unique move of pick_2
        self.assertEqual(len(pick_2.move_ids), 1)
        self.assertEqual(pick_2.move_ids.rma_id, rma_4)
        self.assertEqual(rma_4.delivery_move_ids, pick_2.move_ids)
        # Assert product and quantities are propagated correctly
        for rma in all_rmas:
            self.assertEqual(rma.product_id, rma.delivery_move_ids.product_id)
            self.assertEqual(rma.product_uom_qty, rma.delivery_move_ids.product_uom_qty)
            self.assertEqual(rma.product_uom, rma.delivery_move_ids.product_uom)
            rma.delivery_move_ids.quantity = rma.product_uom_qty
        pick_1.button_validate()
        pick_2.button_validate()
        self.assertEqual(all_rmas.mapped("state"), ["returned"] * 4)

    def test_mass_return_to_customer_ungrouped(self):
        """We can choose to avoid the customer returns grouping"""
        self.env.company.rma_return_grouping = False
        # Create, confirm and receive rma_1
        rma_1 = self._create_confirm_receive(
            self.partner, self.product, 10, self.rma_loc
        )
        # create, confirm and receive 3 more RMAs
        # rma_2: Same partner and same product as rma_1
        rma_2 = self._create_confirm_receive(
            self.partner, self.product, 15, self.rma_loc
        )
        # rma_3: Same partner and different product than rma_1
        product = self.product_product.create(
            {"name": "Product 2 test", "type": "consu", "is_storable": True}
        )
        rma_3 = self._create_confirm_receive(self.partner, product, 20, self.rma_loc)
        # rma_4: Different partner and same product as rma_1
        partner = self.res_partner.create({"name": "Partner 2 test"})
        rma_4 = self._create_confirm_receive(partner, product, 25, self.rma_loc)
        # all rmas are ready to be returned to the customer
        all_rmas = rma_1 | rma_2 | rma_3 | rma_4
        self.assertEqual(all_rmas.mapped("state"), ["received"] * 4)
        self.assertEqual(all_rmas.mapped("can_be_returned"), [True] * 4)
        # Mass return of those four RMAs
        delivery_wizard = (
            self.env["rma.delivery.wizard"]
            .with_context(active_ids=all_rmas.ids, rma_delivery_type="return")
            .create({})
        )
        delivery_wizard.action_deliver()
        self.assertEqual(4, len(all_rmas.delivery_move_ids.picking_id))

    def test_rma_from_picking_return(self):
        self.company.rma_new_rma_button_from_rma = True
        # Create a return from a delivery picking
        origin_delivery = self._create_delivery()
        stock_return_picking_form = Form(
            self.env["stock.return.picking"].with_context(
                active_ids=origin_delivery.ids,
                active_id=origin_delivery.id,
                active_model="stock.picking",
            )
        )
        stock_return_picking_form.create_rma = True
        stock_return_picking_form.rma_operation_id = self.operation
        return_wizard = stock_return_picking_form.save()
        for move in origin_delivery.move_ids:
            return_wizard.product_return_moves.filtered(
                lambda x, move=move: x.move_id == move
            ).quantity = move.quantity
        picking_action = return_wizard.action_create_returns()
        # Each origin move is linked to a different RMA
        origin_moves = origin_delivery.move_ids
        self.assertTrue(origin_moves[0].rma_ids)
        self.assertTrue(origin_moves[1].rma_ids)
        rmas = origin_moves.rma_ids
        self.assertEqual(rmas.mapped("state"), ["confirmed"] * 2)
        # Each reception move is linked one of the generated RMAs
        reception = self.env["stock.picking"].browse(picking_action["res_id"])
        reception_moves = reception.move_ids
        self.assertTrue(reception_moves[0].rma_receiver_ids)
        self.assertTrue(reception_moves[1].rma_receiver_ids)
        self.assertEqual(reception_moves.rma_receiver_ids, rmas)
        # Validate the reception picking to set rmas to 'received' state
        reception_moves[0].quantity = reception_moves[0].product_uom_qty
        reception_moves[1].quantity = reception_moves[1].product_uom_qty
        reception.button_validate()
        self.assertEqual(rmas.mapped("state"), ["received"] * 2)
        # return rmas + create rma from stock.picking.return
        rma_1 = rmas[0]
        res = rma_1.action_return()
        wizard_form = Form(self.env[res["res_model"]].with_context(**res["context"]))
        wizard = wizard_form.save()
        wizard.action_deliver()
        out_picking = rma_1.delivery_move_ids.picking_id
        out_picking.button_validate()
        self.assertEqual(out_picking.state, "done")
        self.assertEqual(rma_1.state, "returned")
        self.assertTrue(rma_1.can_be_new_rma)
        stock_return_picking_form = Form(
            self.env["stock.return.picking"].with_context(
                active_ids=out_picking.ids,
                active_id=out_picking.id,
                active_model=out_picking._name,
            )
        )
        stock_return_picking_form.create_rma = True
        stock_return_picking_form.rma_operation_id = self.operation
        return_wizard = stock_return_picking_form.save()
        res = return_wizard.action_create_returns_all()
        in_picking = self.env[res["res_model"]].browse(res["res_id"])
        extra_rma = in_picking.move_ids.rma_receiver_ids
        self.assertEqual(extra_rma.state, "confirmed")
        self.assertEqual(extra_rma.parent_rma_id, rma_1)
        self.assertIn(extra_rma, rma_1.child_rma_ids)
        self.assertFalse(rma_1.can_be_new_rma)

    def test_split(self):
        origin_delivery = self._create_delivery()
        rma_form = Form(self.env["rma"])
        rma_form.partner_id = self.partner
        rma_form.picking_id = origin_delivery
        rma_form.move_id = origin_delivery.move_ids.filtered(
            lambda r: r.product_id == self.product
        )
        rma_form.operation_id = self.operation
        rma = rma_form.save()
        rma.action_confirm()
        reception_picking = rma.reception_move_id.picking_id
        self.assertEqual(
            reception_picking.origin, f"{rma.name} (Return of {origin_delivery.name})"
        )
        rma.reception_move_id.quantity = 10
        reception_picking.button_validate()
        # Return quantity 4 of the same product to the customer
        delivery_form = Form(
            self.env["rma.delivery.wizard"].with_context(
                active_ids=rma.ids,
                rma_delivery_type="return",
            )
        )
        delivery_form.product_uom_qty = 4
        delivery_wizard = delivery_form.save()
        delivery_wizard.action_deliver()
        rma.delivery_move_ids.quantity = 4
        rma.delivery_move_ids.picking_id.button_validate()
        self.assertEqual(rma.state, "waiting_return")
        # Extract the remaining quantity to another RMA
        self.assertTrue(rma.can_be_split)
        split_wizard = (
            self.env["rma.split.wizard"]
            .with_context(
                active_id=rma.id,
                active_ids=rma.ids,
            )
            .create({})
        )
        action = split_wizard.action_split()
        # Check rma is set to 'returned' after split. Check new_rma values
        self.assertEqual(rma.state, "returned")
        new_rma = self.env["rma"].browse(action["res_id"])
        self.assertEqual(new_rma.origin_split_rma_id, rma)
        self.assertEqual(new_rma.delivered_qty, 0)
        self.assertEqual(new_rma.remaining_qty, 6)
        self.assertEqual(new_rma.delivered_qty_done, 0)
        self.assertEqual(new_rma.remaining_qty_to_done, 6)
        self.assertEqual(new_rma.state, "received")
        self.assertFalse(new_rma.can_be_refunded)
        self.assertTrue(new_rma.can_be_returned)
        self.assertTrue(new_rma.can_be_replaced)
        self.assertEqual(new_rma.move_id, rma.move_id)
        self.assertEqual(new_rma.reception_move_id, rma.reception_move_id)
        self.assertEqual(new_rma.product_uom_qty + rma.product_uom_qty, 10)
        self.assertEqual(new_rma.move_id.quantity, 10)
        self.assertEqual(new_rma.reception_move_id.quantity, 10)

    @mute_logger("odoo.models.unlink")
    def test_rma_to_receive_on_delete_invoice(self):
        rma = self._create_confirm_receive(
            self.partner, self.product, 10, self.rma_loc, self.operation_refund
        )
        rma.action_refund()
        self.assertEqual(rma.state, "refunded")
        rma.refund_id.unlink()
        self.assertFalse(rma.refund_id)
        self.assertEqual(rma.state, "received")
        self.assertTrue(rma.can_be_refunded)
        self.assertFalse(rma.can_be_returned)
        self.assertFalse(rma.can_be_replaced)

    def test_rma_picking_type_default_values(self):
        warehouse = self.env["stock.warehouse"].create(
            {"name": "Stock - RMA Test", "code": "SRT"}
        )
        self.assertFalse(warehouse.rma_in_type_id.use_create_lots)
        self.assertTrue(warehouse.rma_in_type_id.use_existing_lots)

    def test_quantities_on_hand(self):
        rma = self._create_confirm_receive(self.partner, self.product, 10, self.rma_loc)
        self.assertEqual(rma.product_id.qty_available, 0)

    def test_autoconfirm_email(self):
        self.company.send_rma_confirmation = True
        self.company.send_rma_receipt_confirmation = True
        self.company.send_rma_draft_confirmation = True
        self.company.rma_mail_confirmation_template_id = self.env.ref(
            "rma.mail_template_rma_notification"
        )
        self.company.rma_mail_receipt_confirmation_template_id = self.env.ref(
            "rma.mail_template_rma_receipt_notification"
        )
        self.company.rma_mail_draft_confirmation_template_id = self.env.ref(
            "rma.mail_template_rma_draft_notification"
        )
        previous_mails = self.env["mail.mail"].search(
            [("partner_ids", "in", self.partner.ids)]
        )
        self.assertFalse(previous_mails)
        # Force the context to mock an RMA created from the portal, which is
        # feature that we get on `rma_sale`. We drop it after the RMA creation
        # to avoid uncontrolled side effects
        ctx = self.env.context
        self.env = self.env(context=dict(ctx, from_portal=True))
        rma = self._create_rma(self.partner, self.product, 10, self.rma_loc)
        self.env = self.env(context=ctx)
        mail_draft = self.env["mail.message"].search(
            [("partner_ids", "in", self.partner.ids)]
        )
        rma.action_confirm()
        mail_confirm = (
            self.env["mail.message"].search([("partner_ids", "in", self.partner.ids)])
            - mail_draft
        )
        self.assertTrue(rma.name in mail_confirm.subject)
        self.assertTrue(rma.name in mail_confirm.body)
        self.assertEqual(
            self.env.ref("rma.mt_rma_notification"), mail_confirm.subtype_id
        )
        # Now we'll confirm the incoming goods picking and the automatic
        # reception notification should be sent
        rma.reception_move_id.quantity = rma.product_uom_qty
        rma.reception_move_id.picking_id.button_validate()
        mail_receipt = (
            self.env["mail.message"].search([("partner_ids", "in", self.partner.ids)])
            - mail_draft
            - mail_confirm
        )
        self.assertTrue(rma.name in mail_receipt.subject)
        self.assertTrue("products received" in mail_receipt.subject)

    def test_replace_picking_type(self):
        """
        Test that by default, the replace operation uses the default delivery route,
        meaning the warehouse's default delivery picking type is applied.

        RMA replacement orders are not separated from regular deliveries, and both use
        the same picking type.
        """
        rma = self._receive_and_replace(self.partner, self.product, 2, self.rma_loc)
        rma_in_type = self.warehouse.rma_in_type_id
        out_type = self.warehouse.out_type_id
        self.assertEqual(rma.reception_move_id.picking_type_id, rma_in_type)
        self.assertEqual(rma.delivery_move_ids.picking_type_id, out_type)

    def test_replace_picking_type_custom_picking_type(self):
        """
        Test that when configured to use a custom route, the replace operation uses a
        custom picking type, separating RMA replacement orders from regular deliveries.

        The custom picking type is applied specifically for RMA replacements, instead
        of the default delivery picking type.
        """
        rma_in_type = self.warehouse.rma_in_type_id
        rma_out_type = self.warehouse.rma_out_type_id
        route = self.env["stock.route"].create(
            {
                "name": "RMA OUT replace",
                "active": True,
                "sequence": 100,
                "product_selectable": True,
                "rule_ids": [
                    Command.create(
                        {
                            "name": "RMA OUT",
                            "action": "pull",
                            "picking_type_id": rma_out_type.id,
                            "location_src_id": self.warehouse.lot_stock_id.id,
                            "location_dest_id": self.env.ref(
                                "stock.stock_location_customers"
                            ).id,
                        },
                    )
                ],
            }
        )
        self.warehouse.rma_out_replace_route_id = route
        rma = self._receive_and_replace(self.partner, self.product, 2, self.rma_loc)
        self.assertEqual(rma.reception_move_id.picking_type_id, rma_in_type)
        self.assertEqual(rma.delivery_move_ids.picking_type_id, rma_out_type)

    def test_grouping_reception_enabled(self):
        rma_1 = self._create_rma(self.partner, self.product, 10, self.rma_loc)
        rma_2 = self._create_rma(self.partner, self.product_2, 10, self.rma_loc)
        (rma_1 | rma_2).action_confirm()
        self.assertEqual(
            rma_1.reception_move_id.picking_id, rma_2.reception_move_id.picking_id
        )

    def test_mass_return_to_customer_grouping_exception_by_operation(self):
        """Company groups deliveries, but the operation forbids grouping
        -> 1 picking per RMA."""
        self.operation.prevent_delivery_grouping = True
        # Create, confirm and receive 4 RMAs all using the "no group" operation
        rma_1 = self._create_confirm_receive(
            self.partner, self.product, 10, self.rma_loc, self.operation_no_group
        )
        rma_2 = self._create_confirm_receive(
            self.partner, self.product, 15, self.rma_loc, self.operation_no_group
        )
        product2 = self.product_product.create(
            {"name": "Product 2 test", "type": "consu", "is_storable": True}
        )
        rma_3 = self._create_confirm_receive(
            self.partner, product2, 20, self.rma_loc, self.operation_no_group
        )
        partner = self.res_partner.create({"name": "Partner 2 test"})
        rma_4 = self._create_confirm_receive(
            partner, product2, 25, self.rma_loc, self.operation_no_group
        )

        all_rmas = rma_1 | rma_2 | rma_3 | rma_4
        self.assertEqual(all_rmas.mapped("state"), ["received"] * 4)

        # Mass return: despite company grouping=True, each RMA must create its own
        # picking
        delivery_wizard = (
            self.env["rma.delivery.wizard"]
            .with_context(active_ids=all_rmas.ids, rma_delivery_type="return")
            .create({})
        )
        delivery_wizard.action_deliver()

        pickings = all_rmas.mapped("delivery_move_ids.picking_id")
        self.assertEqual(len(pickings), 4)
        # Ensure each RMA is tied to a different picking
        self.assertEqual(
            len(set(all_rmas.mapped("delivery_move_ids.picking_id.id"))), 4
        )

    def test_group_reception(self):
        rma1 = self._create_rma(self.partner, self.product, 10, self.rma_loc)
        rma2 = self._create_rma(self.partner, self.product, 10, self.rma_loc)
        partner = self.res_partner.create({"name": "Partner 2 test"})
        rma3 = self._create_rma(partner, self.product, 10, self.rma_loc)
        (rma1 | rma2 | rma3).action_confirm()
        self.assertTrue(rma1.stock_reference_id)
        self.assertTrue(rma3.stock_reference_id)
        self.assertEqual(rma1.stock_reference_id, rma2.stock_reference_id)
        self.assertNotEqual(rma1.stock_reference_id, rma3.stock_reference_id)
        for rma in rma1 | rma2 | rma3:
            self.assertIn(rma.stock_reference_id, rma.reception_move_id.reference_ids)
        self.assertEqual(len((rma1 | rma2).reception_move_id.picking_id), 1)
        self.assertEqual(len((rma1 | rma2 | rma3).reception_move_id.picking_id), 2)

    def test_stock_user_can_confirm_picking_without_rma_acl(self):
        picking = self._create_draft_delivery()
        picking.with_user(self.user_stock).action_confirm()
        self.assertIn(picking.state, ("confirmed", "assigned", "waiting"))

    def test_copy_operation(self):
        operation = self.env.ref("rma.rma_operation_refund")
        new_operation = operation.copy()
        self.assertEqual(new_operation.name, "Refund (copy)")

    def test_split_rma_returned(self):
        rma = self._create_confirm_receive(self.partner, self.product, 2, self.rma_loc)
        self.assertEqual(rma.state, "received")
        delivery_form = Form(
            self.env["rma.delivery.wizard"].with_context(
                active_ids=rma.ids,
                rma_delivery_type="return",
            )
        )
        delivery_form.product_uom_qty = 1
        delivery_wizard = delivery_form.save()
        delivery_wizard.action_deliver()
        delivery_move = rma.delivery_move_ids
        delivery_picking = delivery_move.picking_id
        delivery_move.quantity = 1
        self.assertEqual(delivery_picking.state, "assigned")
        self.assertEqual(rma.state, "waiting_return")
        self.assertTrue(rma.can_be_split)
        split_wizard = (
            self.env["rma.split.wizard"]
            .with_context(
                active_id=rma.id,
                active_ids=rma.ids,
            )
            .create({})
        )
        res = split_wizard.action_split()
        rma_extra = self.env[res["res_model"]].browse(res["res_id"])
        self.assertEqual(rma_extra.state, "received")
        # Because the outgoing picking has not been validated yet,
        # the original RMA must remain in Waiting for return.
        self.assertEqual(rma.state, "waiting_return")
        # Validate the outgoing picking after the split.
        # This marks the delivered unit as done and changes the original
        # RMA to Returned.
        delivery_picking.button_validate()
        self.assertEqual(delivery_picking.state, "done")
        self.assertEqual(rma.delivered_qty_done, 1)
        self.assertEqual(rma.state, "returned")

    def test_message_get_suggested_recipients(self):
        self.partner.email = "customer@example.com"
        rma = self._create_rma(partner=self.partner)

        recipients = rma._message_get_suggested_recipients(reply_discussion=True)

        self.assertIn(self.partner.id, [item["partner_id"] for item in recipients])

    def test_secondary_actions_and_views(self):
        rma = self._create_rma(self.partner, self.product, 3, self.rma_loc)
        self.assertEqual(rma.action_preview()["url"], rma.get_portal_url())
        send_action = rma.action_rma_send()
        self.assertEqual(send_action["res_model"], "mail.compose.message")
        self.assertEqual(send_action["context"]["default_res_ids"], rma.ids)

        rma.action_confirm()
        rma.action_confirm()  # Confirming an already confirmed RMA is a no-op.
        receipt_action = rma.action_view_receipt()
        self.assertEqual(receipt_action["res_id"], rma.reception_move_id.picking_id.id)
        self.assertFalse(rma._action_view_pickings(self.env["stock.picking"])["res_id"])

        other_rma = self._create_rma(self.partner, self.product_2, 1, self.rma_loc)
        other_rma.action_confirm()
        pickings = (rma | other_rma).reception_move_id.picking_id
        pickings |= self._create_delivery()
        self.assertGreater(len(pickings), 1)
        self.assertIn("domain", rma._action_view_pickings(pickings))

        rma.action_cancel()
        rma.action_draft()
        self.assertEqual(rma.state, "draft")

        refund_rma = self._create_confirm_receive(
            self.partner, self.product, 1, self.rma_loc, self.operation_refund
        )
        refund_rma.action_refund()
        self.assertEqual(
            refund_rma.action_view_refund()["res_id"], refund_rma.refund_id.id
        )

    def test_business_validation_branches(self):
        rma_1 = self._create_rma(self.partner, self.product, 2, self.rma_loc)
        rma_2 = self._create_rma(self.partner, self.product_2, 2, self.rma_loc)
        for method_name in (
            "_ensure_can_be_new_rma",
            "_ensure_can_be_returned",
            "_ensure_can_be_replaced",
        ):
            with self.assertRaises(ValidationError):
                getattr(rma_1, method_name)()
            with self.assertRaises(ValidationError):
                getattr(rma_1 | rma_2, method_name)()
        with self.assertRaises(ValidationError):
            rma_1._ensure_can_be_split()

        received = self._create_confirm_receive(
            self.partner, self.product, 2, self.rma_loc
        )
        dozen = self.env.ref("uom.product_uom_dozen")
        with self.assertRaises(ValidationError):
            received._ensure_qty_to_return(1, dozen)
        with self.assertRaises(ValidationError):
            received._ensure_qty_to_extract(1, dozen)
        with self.assertRaises(ValidationError):
            received.unlink()

    def test_split_action_and_replacement_extraction(self):
        rma = self._create_confirm_receive(self.partner, self.product, 4, self.rma_loc)
        rma.create_replace(
            False,
            self.warehouse,
            self.product,
            1,
            self.product.uom_id,
        )
        self.assertTrue(rma.can_be_split)
        split_action = rma.action_split()
        self.assertEqual(split_action["res_model"], "rma.split.wizard")
        extracted = rma.extract_quantity(3, self.product.uom_id)
        self.assertEqual(rma.state, "waiting_replacement")
        self.assertEqual(extracted.state, "received")
        delivery_move = rma.delivery_move_ids
        delivery_move.quantity = 1
        delivery_move.picking_id.button_validate()
        self.assertEqual(rma.state, "replaced")

    def test_procurement_edge_cases(self):
        service = self.product_product.create(
            {"name": "Non-storable RMA service", "type": "service"}
        )
        service_rma = self._create_rma(
            self.partner, service, 1, self.rma_loc, self.operation
        )
        self.assertFalse(service_rma._prepare_reception_procurements())
        self.assertFalse(
            service_rma._prepare_replace_procurements(
                self.warehouse, False, service, 1, service.uom_id
            )
        )

        operation = self.env["rma.operation"].create(
            {
                "name": "Different return product",
                "different_return_product": True,
                "action_create_receipt": "automatic_on_confirm",
                "action_create_delivery": "manual_after_receipt",
            }
        )
        rma = self._create_rma(self.partner, self.product, 1, self.rma_loc, operation)
        with self.assertRaises(ValidationError):
            rma._prepare_reception_procurements()
        rma.return_product_id = self.product_2
        procurements = rma._prepare_reception_procurements()
        self.assertEqual(procurements[0].product_id, self.product_2)

        rma.stock_reference_id = False
        values = rma._prepare_common_procurement_vals()
        self.assertTrue(values["reference_ids"])
        self.assertIn("route_ids", rma._prepare_reception_procurement_vals())
        self.assertIn("route_ids", rma._prepare_delivery_procurement_vals())

    def test_mail_entry_points_and_subtypes(self):
        self.partner.email = "incoming@example.com"
        values = {
            "partner_id": self.partner.id,
            "partner_shipping_id": self.partner.id,
            "partner_invoice_id": self.partner.id,
            "product_id": self.product.id,
            "location_id": self.rma_loc.id,
            "operation_id": self.operation.id,
            "user_id": self.env.user.id,
        }
        rma = self.env["rma"].message_new(
            {
                "subject": "Incoming RMA",
                "body": "<p>Damaged product</p>",
                "author_id": self.partner.id,
                "priority": "0",
            },
            custom_values=values,
        )
        self.assertEqual(rma.partner_id, self.partner)
        self.assertEqual(rma.priority, "0")
        self.assertEqual(rma._creation_subtype(), self.env.ref("rma.mt_rma_draft"))

        rma.action_confirm()
        self.assertEqual(
            rma._track_subtype({"state": "draft"}),
            self.env.ref("rma.mt_rma_notification"),
        )
        rma.action_cancel()
        rma.action_draft()
        self.assertEqual(
            rma._track_subtype({"state": "cancelled"}),
            self.env.ref("rma.mt_rma_draft"),
        )
        rma.with_context(mark_rma_as_sent=True).message_post(body="Sent")
        self.assertTrue(rma.sent)

        empty_author = self.env["rma"].message_new(
            {"subject": "Anonymous", "body": "Plain body"},
            custom_values=values,
        )
        self.assertTrue(empty_author)

    def test_deprecated_grouping_helpers(self):
        rma = self._create_rma(self.partner, self.product, 1, self.rma_loc)
        with self.assertWarns(DeprecationWarning):
            self.assertEqual(rma._delivery_group_key(), rma._get_delivery_group_key())
        with self.assertWarns(DeprecationWarning):
            grouped = rma._group_delivery_if_needed()
        self.assertIsNone(grouped)

    def test_remaining_model_coverage_branches(self):
        rma = self._create_rma(self.partner, self.product, 2, self.rma_loc)
        rma.action_confirm()
        reception_picking = rma.reception_move_id.picking_id
        computed_rma = self.env["rma"].new({"picking_id": reception_picking.id})
        computed_rma._compute_move_id()
        self.assertEqual(computed_rma.move_id, reception_picking.move_ids)

        received = self._create_confirm_receive(
            self.partner, self.product, 2, self.rma_loc
        )
        received.with_context(
            rma_return_grouping=False
        )._prepare_delivery_procurements()
        self.assertTrue(received.stock_reference_id)
        received.stock_reference_id = False
        received._prepare_replace_procurements(
            self.warehouse,
            False,
            self.product,
            1,
            self.product.uom_id,
        )
        self.assertTrue(received.stock_reference_id)

        received.create_return(False, 1, self.product.uom_id)
        received.delivery_move_ids.quantity = 0
        received._compute_delivered_qty()
        self.assertEqual(received.delivered_qty, 1)
        self.assertEqual(
            received.action_view_delivery()["res_id"],
            received.delivery_move_ids.picking_id.id,
        )

        draft = self._create_rma(self.partner, self.product, 1, self.rma_loc)
        self.company.send_rma_draft_confirmation = True
        self.company.rma_mail_draft_confirmation_template_id = self.env.ref(
            "rma.mail_template_rma_draft_notification"
        )
        draft._send_draft_email()
        self.assertTrue(draft.sent)
        draft.action_confirm()
        self.assertNotEqual(draft._creation_subtype(), self.env.ref("rma.mt_rma_draft"))
        self.assertIsNotNone(draft._track_subtype({}))

        anonymous = self.env["rma"].message_new(
            {"subject": "Anonymous RMA", "body": "No custom values"}
        )
        self.assertEqual(anonymous.origin, "Incoming e-mail")
