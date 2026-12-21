# Copyright 2024 Antoni Marroig(APSL-Nagarro)<amarroig@apsl.net>
# License AGPL-3.0 or later (https://www.gnu.org/licenses/agpl).

from odoo.tests import Form

from odoo.addons.base.tests.common import BaseCommon


class RMARepairOrderTest(BaseCommon):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.warehouse_company = cls.env["stock.warehouse"].search(
            [("company_id", "=", cls.env.user.company_id.id)], limit=1
        )
        cls.rma_loc = cls.warehouse_company.rma_loc_id
        cls.res_partner = cls.env["res.partner"].create({"name": "Test"})
        cls.operation = cls.env.ref("rma.rma_operation_return")
        cls.operation.action_create_repair = False
        cls.action_create_repair = "manual_after_receipt"
        cls.rma = cls.env["rma"].create(
            {
                "product_id": cls.env.ref("product.product_delivery_01").id,
                "product_uom_qty": 2,
                "location_id": cls.rma_loc.id,
                "partner_id": cls.res_partner.id,
                "operation_id": cls.operation.id,
            }
        )
        repair_form = Form(
            cls.env["repair.order"].with_context(
                default_rma_repair_product_id=cls.rma.product_id.id,
                default_rma_repair_rma_ids=[cls.rma.id],
                default_rma_repair_location_id=cls.rma.location_id.id,
            )
        )
        cls.repair_order = repair_form.save()
        cls.rma_without_repair = cls.env["rma"].create(
            {
                "product_id": cls.env.ref("product.product_delivery_01").id,
                "product_uom_qty": 2,
                "location_id": cls.rma_loc.id,
                "partner_id": cls.res_partner.id,
                "operation_id": cls.operation.id,
            }
        )

    @classmethod
    def _receive_rma(cls, rma):
        rma.reception_move_id.picking_id.button_validate()

    def test_repair_status(self):
        """The repair status follows the linked repair order."""
        self.assertEqual(self.rma.repair_status, "to_repair")
        self.assertEqual(self.rma_without_repair.repair_status, "no_repair")
        self.repair_order.action_repair_start()
        self.assertEqual(self.rma.repair_status, "in_repair")
        self.repair_order.action_repair_end()
        self.assertEqual(self.rma.repair_status, "repaired")

    def test_refund_after_repair_operation(self):
        """The refund is allowed only once the repair order is done."""
        operation = self.env.ref("rma_repair.rma_operation_repair_refund")
        vals = {
            "product_id": self.env.ref("product.product_delivery_01").id,
            "product_uom_qty": 1,
            "location_id": self.rma_loc.id,
            "partner_id": self.res_partner.id,
            "operation_id": operation.id,
        }
        rma_cancelled = self.env["rma"].create(vals)
        rma_done = self.env["rma"].create(vals)
        for rma in (rma_cancelled, rma_done):
            rma.action_confirm()
            self._receive_rma(rma)
            self.assertFalse(rma.can_be_refunded)
            rma._create_repair()
            self.assertTrue(rma.repair_id)
            self.assertFalse(rma.can_be_refunded)

        rma_cancelled.repair_id.action_repair_cancel()
        self.assertEqual(rma_cancelled.repair_status, "repair_cancelled")
        self.assertFalse(rma_cancelled.can_be_refunded)

        rma_done.repair_id.action_repair_start()
        rma_done.repair_id.action_repair_end()
        self.assertEqual(rma_done.repair_status, "repaired")
        self.assertTrue(rma_done.can_be_refunded)

    def test_action_create_repair_order(self):
        action_result = self.rma.action_create_repair_order()
        ctx = action_result.get("context", {})
        expected = {
            "default_rma_repair_rma_ids": [self.rma.id],
            "default_rma_repair_product_id": self.rma.product_id.id,
            "default_rma_repair_location_id": self.rma.location_id.id,
            "default_rma_repair_partner_id": self.rma.partner_id.id,
            "default_rma_repair_product_qty": self.rma.product_uom_qty,
            "default_rma_repair_product_uom": self.rma.product_uom.id,
            "default_rma_repair_address_id": self.rma.partner_shipping_id.id,
            "default_rma_repair_partner_invoice_id": self.rma.partner_invoice_id.id,
            "default_rma_repair_picking_id": self.rma.reception_move_id.picking_id.id,
        }
        for key, expected_value in expected.items():
            self.assertIn(key, ctx, f"Missing context key: {key}")
            self.assertEqual(ctx[key], expected_value, f"Wrong value for {key}")

        # The action context must not carry plain ``default_<field>`` keys:
        # they would be applied to the stock moves created when the repair is
        # processed (``stock.move.product_qty``/``rma_ids`` share those names).
        leaked = {key for key in ctx if not key.startswith("default_rma_repair_")}
        self.assertFalse(leaked, f"Action context leaks generic keys: {leaked}")

        self.assertEqual(self.rma.repair_id, self.repair_order)
        self.assertEqual(self.rma.repair_id.product_id, self.repair_order.product_id)
        self.assertEqual(self.rma.repair_id.product_qty, self.repair_order.product_qty)
        self.assertEqual(self.rma.repair_id.location_id, self.repair_order.location_id)

    def test_action_create_repair_order_with_lot(self):
        product = self.env.ref("product.product_delivery_01")
        product.tracking = "lot"
        lot = self.env["stock.lot"].create(
            {
                "name": "RMA-LOT-1",
                "product_id": product.id,
                "company_id": self.env.company.id,
            }
        )
        rma = self.env["rma"].create(
            {
                "product_id": product.id,
                "lot_id": lot.id,
                "product_uom_qty": 1,
                "location_id": self.rma_loc.id,
                "partner_id": self.res_partner.id,
                "operation_id": self.operation.id,
            }
        )
        ctx = rma.action_create_repair_order()["context"]
        self.assertEqual(ctx["default_rma_repair_lot_id"], lot.id)

    def test_rma_repair_context_does_not_leak_to_stock_move(self):
        """The context of a repair order created from an RMA must not leak.

        It used to keep ``default_product_qty``, which the ORM applied to the
        ``stock.move`` records created while the context was active. Odoo 17
        refuses any write on ``stock.move.product_qty``, so completing the
        repair crashed with "set the product_qty field instead of
        product_uom_qty" whenever the order had been opened from an RMA.
        """
        ctx = self.rma.action_create_repair_order()["context"]
        repair_order = self.env["repair.order"].with_context(**ctx).create({})
        self.assertEqual(repair_order.product_qty, self.rma.product_uom_qty)
        self.assertEqual(repair_order.rma_ids.ids, self.rma.ids)
        move = (
            self.env["stock.move"]
            .with_context(**ctx)
            .create(
                {
                    "name": repair_order.name,
                    "product_id": repair_order.product_id.id,
                    "product_uom": repair_order.product_id.uom_id.id,
                    "product_uom_qty": repair_order.product_qty,
                    "location_id": self.rma.location_id.id,
                    "location_dest_id": self.rma.location_id.id,
                }
            )
        )
        self.assertEqual(move.product_qty, repair_order.product_qty)
        # A leaked ``default_rma_ids`` would relink the RMA to that move.
        self.assertFalse(move.rma_ids)

    def test_rma_repair_order_done(self):
        self.rma.action_confirm()
        self._receive_rma(self.rma)
        self.repair_order.action_repair_start()
        self.repair_order.action_repair_end()
        self.assertTrue(self.rma.can_be_returned)
        self.assertFalse(self.rma.can_be_replaced)
        self.assertFalse(self.rma.can_be_refunded)

    def test_rma_repair_order_cancel(self):
        self.rma.action_confirm()
        self._receive_rma(self.rma)
        self.repair_order.action_repair_start()
        self.repair_order.action_repair_cancel()
        self.assertFalse(self.rma.can_be_returned)
        self.assertTrue(self.rma.can_be_replaced)
        self.assertTrue(self.rma.can_be_refunded)

    def test_action_view_rma_repair_order(self):
        self.assertEqual(
            self.rma.action_view_rma_repair_order(),
            {
                "type": "ir.actions.act_window",
                "view_mode": "form",
                "res_model": "repair.order",
                "res_id": self.repair_order.id,
            },
        )

    def test_action_view_repair_rma(self):
        self.assertEqual(
            self.repair_order.action_view_repair_rma(),
            {
                "name": "RMAs - " + self.repair_order.name,
                "type": "ir.actions.act_window",
                "view_mode": "tree,form",
                "res_model": "rma",
                "domain": [("id", "in", self.repair_order.rma_ids.ids)],
            },
        )

    def test_manually_create_repair_after_confirm(self):
        """
        ensure repair can't be created after confirm unless operation allows it

        - by default ("manual_after_receipt"), repair is not allowed after confirm
        - when set to "manual_on_confirm", repair becomes allowed
        - verify repair is created and no longer allowed afterward
        """

        self.assertFalse(self.operation.action_create_repair)
        self.rma_without_repair.action_confirm()
        self.assertFalse(self.rma_without_repair.can_be_repaired)
        self.operation.action_create_repair = "manual_on_confirm"
        self.assertTrue(self.rma_without_repair.can_be_repaired)
        self.rma_without_repair._create_repair()
        self.assertTrue(self.rma_without_repair.repair_id)
        self.assertFalse(self.rma_without_repair.can_be_repaired)

    def test_automatically_create_repair_on_confirm(self):
        """
        test that repair is automatically created on confirm if operation allows it

        - with "automatic_on_confirm", repair is created during confirmation
        - verify repair is not manually allowed after confirm
        """
        self.operation.action_create_repair = "automatic_on_confirm"
        self.rma_without_repair.action_confirm()
        self.assertFalse(self.rma_without_repair.can_be_repaired)
        self.assertTrue(self.rma_without_repair.repair_id)

    def test_manually_create_repair_after_receipt(self):
        """
        test manual repair creation after receipt if operation allows it

        - with "manual_after_receipt", repair isn't allowed after confirm
        - after receipt, repair becomes allowed
        - verify repair is created and no longer allowed afterward
        """

        self.operation.action_create_repair = "manual_after_receipt"
        self.rma_without_repair.action_confirm()
        self.assertFalse(self.rma_without_repair.can_be_repaired)
        self._receive_rma(self.rma_without_repair)
        self.assertEqual(self.rma_without_repair.state, "received")
        self.assertTrue(self.rma_without_repair.can_be_repaired)
        self.assertEqual(self.rma_without_repair.repair_status, "to_repair")
        self.rma_without_repair._create_repair()
        self.assertTrue(self.rma_without_repair.repair_id)
        self.assertFalse(self.rma_without_repair.can_be_repaired)

    def test_automatically_create_repair_after_receipt(self):
        """
        Test automatic repair creation after receipt

        - with "automatic_after_receipt", repair isn't allowed after confirm
        - repair is auto-created on receipt
        - verify repair is created and no longer allowed afterward
        """

        self.operation.action_create_repair = "automatic_after_receipt"
        self.rma_without_repair.action_confirm()
        self.assertFalse(self.rma_without_repair.can_be_repaired)
        self._receive_rma(self.rma_without_repair)
        self.assertEqual(self.rma_without_repair.state, "received")
        self.assertFalse(self.rma_without_repair.can_be_repaired)
        self.assertTrue(self.rma_without_repair.repair_id)
        self.assertFalse(self.rma_without_repair.can_be_repaired)
