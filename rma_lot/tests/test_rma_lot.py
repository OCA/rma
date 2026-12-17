# Copyright 2020 Iryna Vyshnevska Camptocamp
# Copyright 2026 Tecnativa - Sergio Teruel
# License AGPL-3.0 or later (http://www.gnu.org/licenses/agpl.html).

from odoo import Command, fields
from odoo.exceptions import UserError
from odoo.tests import Form
from odoo.tools import mute_logger

from odoo.addons.base.tests.common import BaseCommon


class TestRMALot(BaseCommon):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.env.user.group_ids |= cls.env.ref("stock.group_production_lot")
        cls.picking_obj = cls.env["stock.picking"]
        cls.partner = cls.env["res.partner"].create({"name": "Test"})
        cls.product = cls.env["product.product"].create(
            {
                "name": "test_product",
                "type": "consu",
                "is_storable": True,
                "tracking": "lot",
            }
        )
        cls.product_extra = cls.env["product.product"].create(
            {
                "name": "test_product extra",
                "type": "consu",
                "is_storable": True,
                "tracking": "lot",
            }
        )
        cls.lot_1 = cls.env["stock.lot"].create(
            {"name": "000001", "product_id": cls.product.id}
        )
        cls.lot_2 = cls.env["stock.lot"].create(
            {"name": "000002", "product_id": cls.product.id}
        )
        cls.warehouse = cls.env["stock.warehouse"].search(
            [
                ("company_id", "=", cls.env.company.id),
            ],
            limit=1,
        )
        cls.picking_type_out = cls.warehouse.out_type_id
        cls.stock_location = cls.warehouse.lot_stock_id
        cls.customer_location = cls.env.ref("stock.stock_location_customers")
        cls.rma_location = cls.warehouse.rma_loc_id
        cls.lot_extra = cls.env["stock.lot"].create(
            {"name": "000003", "product_id": cls.product_extra.id}
        )
        cls.env["stock.quant"]._update_available_quantity(
            cls.product, cls.stock_location, 1, lot_id=cls.lot_1
        )
        cls.env["stock.quant"]._update_available_quantity(
            cls.product, cls.stock_location, 2, lot_id=cls.lot_2
        )
        cls.env["stock.quant"]._update_available_quantity(
            cls.product_extra, cls.stock_location, 1, lot_id=cls.lot_extra
        )
        cls.picking = cls._create_picking([(cls.product.id, 3, False)])
        cls.picking.action_confirm()
        cls.picking.action_assign()
        cls.picking.button_validate()
        cls.operation = cls.env.ref("rma.rma_operation_replace")
        cls.operation.action_create_delivery = "automatic_on_confirm"

    @classmethod
    def _create_picking(cls, moves_data):
        return cls.env["stock.picking"].create(
            {
                "partner_id": cls.partner.id,
                "picking_type_id": cls.picking_type_out.id,
                "location_id": cls.stock_location.id,
                "location_dest_id": cls.customer_location.id,
                "move_ids": [
                    Command.create(
                        {
                            "product_id": m_data[0],
                            "product_uom_qty": m_data[1],
                            "product_uom": cls.product.uom_id.id,
                            "location_id": cls.stock_location.id,
                            "location_dest_id": cls.customer_location.id,
                            "restrict_lot_id": m_data[2],
                        },
                    )
                    for m_data in moves_data
                ],
            }
        )

    @classmethod
    def create_return_wiz(cls, picking):
        return (
            cls.env["stock.return.picking"]
            .with_context(active_id=picking.id, active_model="stock.picking")
            .create({"create_rma": True})
        )

    def _create_rmas(self, picking, lot_1, lot_2):
        """
        Check the process of creating RMAs when returning products tracked by lot
            - The correct number of RMAs is created
            - The RMAs are correctly associated with the lot
        """
        return_wizard = self.create_return_wiz(picking)
        return_wizard.create_rma = True
        return_wizard.rma_operation_id = self.operation
        self.assertEqual(len(return_wizard.product_return_moves), 2)
        return_wizard.action_create_returns()
        self.assertEqual(picking.rma_count, 2)
        rmas = picking.move_ids.rma_ids
        rma_lot_1 = rmas.filtered(lambda r, lot=lot_1: r.lot_id == lot)
        self.assertTrue(rma_lot_1)
        rma_lot_2 = rmas.filtered(lambda r, lot=lot_2: r.lot_id == lot)
        self.assertTrue(rma_lot_2)
        return rma_lot_1, rma_lot_2

    def test_00(self):
        """
        Check the process of creating RMAs when returning products tracked by lot
            - The correct number of RMAs is created
            - The RMAs are correctly associated with the lot
        """
        rma_lot_1, rma_lot_2 = self._create_rmas(self.picking, self.lot_1, self.lot_2)
        self.assertEqual(rma_lot_1.product_uom_qty, 1)
        self.assertEqual(rma_lot_1.reception_move_id.restrict_lot_id, self.lot_1)
        self.assertEqual(rma_lot_1.reception_move_id.state, "assigned")
        self.assertEqual(rma_lot_2.product_uom_qty, 2)
        self.assertEqual(rma_lot_2.reception_move_id.restrict_lot_id, self.lot_2)
        self.assertEqual(rma_lot_2.reception_move_id.state, "assigned")

    def test_01(self):
        lot_3 = self.env["stock.lot"].create(
            {"name": "000003", "product_id": self.product.id}
        )
        lot_4 = self.env["stock.lot"].create(
            {"name": "000004", "product_id": self.product.id}
        )
        self.env["stock.quant"]._update_available_quantity(
            self.product, self.stock_location, 1, lot_id=lot_3
        )
        self.env["stock.quant"]._update_available_quantity(
            self.product, self.stock_location, 2, lot_id=lot_4
        )
        picking = self._create_picking(
            [(self.product.id, 1, lot_3.id), (self.product.id, 2, lot_4.id)]
        )
        picking.action_confirm()
        picking.action_assign()
        picking.button_validate()
        self.assertEqual(picking.state, "done")
        rma_lot_3, rma_lot_4 = self._create_rmas(picking, lot_3, lot_4)
        self.assertEqual(rma_lot_3.product_uom_qty, 1)
        self.assertEqual(rma_lot_3.reception_move_id.restrict_lot_id, lot_3)
        self.assertEqual(rma_lot_3.reception_move_id.state, "assigned")
        self.assertEqual(rma_lot_4.product_uom_qty, 2)
        self.assertEqual(rma_lot_4.reception_move_id.restrict_lot_id, lot_4)
        self.assertEqual(rma_lot_4.reception_move_id.state, "assigned")

    def test_rma_form(self):
        rma_form = Form(self.env["rma"])
        self.assertFalse(rma_form.product_id)
        rma_form.lot_id = self.lot_1
        self.assertEqual(rma_form.product_id, self.product)
        extra_product = self.env["product.product"].create(
            {
                "name": "test_product (without lots)",
                "type": "consu",
                "is_storable": True,
            }
        )
        rma_form.product_id = extra_product
        self.assertFalse(rma_form.lot_id)

    def test_deliver_same_lot_as_received(self):
        self.operation.deliver_same_lot = True
        rma_lot_1, rma_lot_2 = self._create_rmas(self.picking, self.lot_1, self.lot_2)
        self.assertEqual(rma_lot_1.delivery_move_ids.restrict_lot_id, self.lot_1)
        self.assertEqual(rma_lot_2.delivery_move_ids.restrict_lot_id, self.lot_2)

    @mute_logger("odoo.models.unlink")
    def test_deliver_same_lot_as_received_extra(self):
        self.operation.deliver_same_lot = True
        self.operation.action_create_delivery = "manual_after_receipt"
        rma_lot_1, rma_lot_2 = self._create_rmas(self.picking, self.lot_1, self.lot_2)
        reception_picking = rma_lot_1.reception_move_id.picking_id
        reception_picking.button_validate()
        self.assertEqual(reception_picking.state, "done")
        self.assertEqual(rma_lot_1.product_uom_qty, 1)
        self.assertEqual(rma_lot_1.state, "received")
        self.assertEqual(rma_lot_2.product_uom_qty, 2)
        self.assertEqual(rma_lot_2.state, "received")
        rma_lot_1.lot_id = self.lot_2
        self.assertEqual(rma_lot_1.product_uom_qty, 1)
        rma_lot_1.create_return(
            fields.Datetime.now(),
            rma_lot_1.product_uom_qty,
            rma_lot_1.product_uom,
        )
        delivery_picking = rma_lot_1.delivery_move_ids.picking_id
        self.assertEqual(delivery_picking.state, "assigned")
        delivery_picking.button_validate()
        self.assertEqual(delivery_picking.state, "done")

    def test_deliver_different_lot_as_received(self):
        self.operation.deliver_same_lot = False
        rma_lot_1, rma_lot_2 = self._create_rmas(self.picking, self.lot_1, self.lot_2)
        self.assertFalse(rma_lot_1.delivery_move_ids.restrict_lot_id)
        self.assertFalse(rma_lot_2.delivery_move_ids.restrict_lot_id, self.lot_2)

    @mute_logger("odoo.models.unlink")
    def test_replace_full_process_change_lot(self):
        self.product.tracking = "serial"
        self.operation.action_create_delivery = "manual_after_receipt"
        self.warehouse.rma_out_replace_route_id = self.warehouse.rma_out_route_id
        lot_a = self.env["stock.lot"].create(
            {"name": "lot-a", "product_id": self.product.id}
        )
        self.env["stock.quant"]._update_available_quantity(
            self.product, self.stock_location, 1, lot_id=lot_a
        )
        lot_b = self.env["stock.lot"].create(
            {"name": "lot-b", "product_id": self.product.id}
        )
        self.env["stock.quant"]._update_available_quantity(
            self.product, self.stock_location, 1, lot_id=lot_b
        )
        # create picking
        picking = self._create_picking(
            [(self.product.id, 1, lot_a.id), (self.product.id, 1, lot_b.id)]
        )
        picking.action_confirm()
        picking.action_assign()
        picking.button_validate()
        self.assertEqual(picking.state, "done")
        # create rms
        rma_lot_a, rma_lot_b = self._create_rmas(picking, lot_a, lot_b)
        reception_picking = rma_lot_a.reception_move_id.picking_id
        reception_picking.button_validate()
        self.assertEqual(reception_picking.state, "done")
        self.assertEqual(rma_lot_a.state, "received")
        self.assertEqual(rma_lot_b.state, "received")
        res = rma_lot_a.action_replace()
        wizard_form = Form(self.env[res["res_model"]].with_context(**res["context"]))
        wizard_form.product_id = self.product
        wizard_form.lot_id = lot_a
        wizard = wizard_form.save()
        wizard.action_deliver()
        self.assertEqual(rma_lot_a.state, "waiting_replacement")
        self.assertEqual(rma_lot_a.delivery_move_ids.restrict_lot_id, lot_a)
        self.assertEqual(rma_lot_a.delivery_move_ids.move_line_ids.lot_id, lot_a)
        rma_lot_a.delivery_move_ids.move_line_ids.picked = True
        rma_lot_a.lot_id = lot_b
        self.assertEqual(rma_lot_a.delivery_move_ids.restrict_lot_id, lot_b)
        self.assertEqual(rma_lot_a.delivery_move_ids.move_line_ids.lot_id, lot_b)
        delivery_picking = rma_lot_a.delivery_move_ids.picking_id
        delivery_picking.button_validate()
        self.assertEqual(delivery_picking.state, "done")
        self.assertEqual(rma_lot_a.state, "replaced")

    def test_replace_wizard_lot_change(self):
        self.operation.action_create_delivery = "manual_after_receipt"
        rma_lot_1, rma_lot_2 = self._create_rmas(self.picking, self.lot_1, self.lot_2)
        reception_picking = rma_lot_1.reception_move_id.picking_id
        reception_picking.button_validate()
        self.assertEqual(reception_picking.state, "done")
        self.assertEqual(rma_lot_1.state, "received")
        self.assertEqual(rma_lot_2.state, "received")
        res = rma_lot_1.action_replace()
        wizard_form = Form(self.env[res["res_model"]].with_context(**res["context"]))
        wizard_form.product_id = self.product_extra
        wizard_form.lot_id = self.lot_extra
        wizard = wizard_form.save()
        wizard.action_deliver()
        self.assertEqual(rma_lot_1.state, "waiting_replacement")
        self.assertEqual(rma_lot_1.delivery_move_ids.product_id, self.product_extra)
        self.assertEqual(rma_lot_1.delivery_move_ids.restrict_lot_id, self.lot_extra)

    def test_replace_lot_qty_check_01(self):
        self.product.tracking = "serial"
        self.operation.action_create_delivery = "manual_after_receipt"
        self.warehouse.rma_out_replace_route_id = self.warehouse.rma_out_route_id
        lot_a = self.env["stock.lot"].create(
            {"name": "lot-a", "product_id": self.product.id}
        )
        self.env["stock.quant"]._update_available_quantity(
            self.product, self.stock_location, 1, lot_id=lot_a
        )
        lot_b = self.env["stock.lot"].create(
            {"name": "lot-b", "product_id": self.product.id}
        )
        self.env["stock.quant"]._update_available_quantity(
            self.product, self.stock_location, 1, lot_id=lot_b
        )
        # create picking
        picking = self._create_picking(
            [(self.product.id, 1, lot_a.id), (self.product.id, 1, lot_b.id)]
        )
        picking.action_confirm()
        picking.action_assign()
        picking.button_validate()
        self.assertEqual(picking.state, "done")
        # create rms
        rma_lot_a, rma_lot_b = self._create_rmas(picking, lot_a, lot_b)
        reception_picking = rma_lot_a.reception_move_id.picking_id
        reception_picking.button_validate()
        self.assertEqual(reception_picking.state, "done")
        self.assertEqual(rma_lot_a.state, "received")
        self.assertEqual(rma_lot_b.state, "received")
        res = rma_lot_a.action_replace()
        wizard_form = Form(self.env[res["res_model"]].with_context(**res["context"]))
        wizard_form.product_id = self.product
        wizard_form.lot_id = lot_a
        wizard = wizard_form.save()
        wizard.action_deliver()
        self.assertEqual(rma_lot_a.state, "waiting_replacement")
        delivery_picking_a = rma_lot_a.delivery_move_ids.picking_id
        self.assertEqual(delivery_picking_a.state, "assigned")
        delivery_picking_a.button_validate()
        self.assertEqual(delivery_picking_a.state, "done")
        # Move lot_b to rma_location
        picking_lot_b_transfer = self.env["stock.picking"].create(
            {
                "partner_id": self.partner.id,
                "picking_type_id": self.warehouse.in_type_id.id,
                "location_id": lot_b.location_id.id,
                "location_dest_id": self.rma_location.id,
                "move_ids": [
                    Command.create(
                        {
                            "product_id": self.product.id,
                            "product_uom_qty": 1,
                            "product_uom": self.product.uom_id.id,
                            "location_id": lot_b.location_id.id,
                            "location_dest_id": self.rma_location.id,
                            "restrict_lot_id": lot_b.id,
                        },
                    )
                ],
            }
        )
        picking_lot_b_transfer.action_confirm()
        picking_lot_b_transfer.button_validate()
        self.assertEqual(picking_lot_b_transfer.state, "done")
        self.assertEqual(lot_b.location_id, self.rma_location)
        # replace rma_b (RMA/WH) with same lot
        res = rma_lot_b.action_replace()
        wizard_form = Form(self.env[res["res_model"]].with_context(**res["context"]))
        wizard_form.product_id = self.product
        wizard_form.lot_id = lot_a
        wizard = wizard_form.save()
        with self.assertRaisesRegex(
            UserError,
            "The serial number lot-a is not available",
        ):
            wizard.action_deliver()
        wizard.lot_id = lot_b
        wizard.action_deliver()
        self.assertEqual(rma_lot_b.state, "waiting_replacement")

    def test_replace_lot_qty_check_02(self):
        self.product.tracking = "serial"
        self.operation.action_create_delivery = "manual_after_receipt"
        self.warehouse.rma_out_replace_route_id = self.warehouse.rma_out_route_id
        lot_a = self.env["stock.lot"].create(
            {"name": "lot-a", "product_id": self.product.id}
        )
        self.env["stock.quant"]._update_available_quantity(
            self.product, self.stock_location, 1, lot_id=lot_a
        )
        lot_b = self.env["stock.lot"].create(
            {"name": "lot-b", "product_id": self.product.id}
        )
        self.env["stock.quant"]._update_available_quantity(
            self.product, self.stock_location, 1, lot_id=lot_b
        )
        # create picking
        picking = self._create_picking(
            [(self.product.id, 1, lot_a.id), (self.product.id, 1, lot_b.id)]
        )
        picking.action_confirm()
        picking.action_assign()
        picking.button_validate()
        # create rms
        rma_lot_a, rma_lot_b = self._create_rmas(picking, lot_a, lot_b)
        reception_picking = rma_lot_a.reception_move_id.picking_id
        reception_picking.button_validate()
        self.assertEqual(reception_picking.state, "done")
        self.assertEqual(rma_lot_a.state, "received")
        self.assertEqual(rma_lot_b.state, "received")
        res = rma_lot_a.action_replace()
        wizard_form = Form(self.env[res["res_model"]].with_context(**res["context"]))
        wizard_form.product_id = self.product
        wizard_form.lot_id = lot_a
        wizard = wizard_form.save()
        wizard.action_deliver()
        self.assertEqual(rma_lot_a.state, "waiting_replacement")
        delivery_picking_a = rma_lot_a.delivery_move_ids.picking_id
        self.assertEqual(delivery_picking_a.state, "assigned")
        delivery_picking_a.button_validate()
        self.assertEqual(delivery_picking_a.state, "done")
        # Create lot_c
        lot_c = self.env["stock.lot"].create(
            {"name": "lot-c", "product_id": self.product.id}
        )
        self.env["stock.quant"]._update_available_quantity(
            self.product, self.stock_location, 1, lot_id=lot_c
        )
        # replace rma_c (WH/Stock) with same lot
        res = rma_lot_b.action_replace()
        wizard_form = Form(self.env[res["res_model"]].with_context(**res["context"]))
        wizard_form.product_id = self.product
        wizard_form.lot_id = lot_a
        wizard = wizard_form.save()
        with self.assertRaisesRegex(
            UserError,
            "The serial number lot-a is not available",
        ):
            wizard.action_deliver()
        wizard.lot_id = lot_c
        wizard.action_deliver()
        self.assertEqual(rma_lot_b.state, "waiting_replacement")

    def test_return_lot_qty_check(self):
        self.product.tracking = "serial"
        self.operation.action_create_delivery = "manual_after_receipt"
        lot_a = self.env["stock.lot"].create(
            {"name": "lot-a", "product_id": self.product.id}
        )
        self.env["stock.quant"]._update_available_quantity(
            self.product, self.stock_location, 1, lot_id=lot_a
        )
        lot_b = self.env["stock.lot"].create(
            {"name": "lot-b", "product_id": self.product.id}
        )
        self.env["stock.quant"]._update_available_quantity(
            self.product, self.stock_location, 1, lot_id=lot_b
        )
        # create picking
        picking = self._create_picking(
            [(self.product.id, 1, lot_a.id), (self.product.id, 1, lot_b.id)]
        )
        picking.action_confirm()
        picking.action_assign()
        picking.button_validate()
        # create rms
        rma_lot_a, rma_lot_b = self._create_rmas(picking, lot_a, lot_b)
        reception_picking = rma_lot_a.reception_move_id.picking_id
        reception_picking.button_validate()
        self.assertEqual(reception_picking.state, "done")
        self.assertEqual(rma_lot_a.state, "received")
        self.assertEqual(rma_lot_a.product_uom_qty, 1)
        self.assertEqual(rma_lot_b.state, "received")
        self.assertEqual(rma_lot_b.product_uom_qty, 1)
        # return rma_a
        res = rma_lot_a.action_return()
        wizard_form = Form(self.env[res["res_model"]].with_context(**res["context"]))
        wizard = wizard_form.save()
        wizard.action_deliver()
        self.assertEqual(rma_lot_a.state, "waiting_return")
        delivery_picking_a = rma_lot_a.delivery_move_ids.picking_id
        self.assertEqual(delivery_picking_a.state, "assigned")
        delivery_picking_a.button_validate()
        self.assertEqual(delivery_picking_a.state, "done")
        # return rma_b with same lot
        rma_lot_b.lot_id = lot_a
        res = rma_lot_b.action_return()
        wizard_form = Form(self.env[res["res_model"]].with_context(**res["context"]))
        wizard = wizard_form.save()
        with self.assertRaisesRegex(
            UserError,
            "The serial number lot-a is not available",
        ):
            wizard.action_deliver()
        rma_lot_b.lot_id = lot_b
        wizard.action_deliver()
        self.assertEqual(rma_lot_b.state, "waiting_return")

    def test_change_lot_befere_reception(self):
        self.product.tracking = "serial"
        self.operation.action_create_delivery = "manual_after_receipt"
        lot_a = self.env["stock.lot"].create(
            {"name": "lot-a", "product_id": self.product.id}
        )
        self.env["stock.quant"]._update_available_quantity(
            self.product, self.stock_location, 1, lot_id=lot_a
        )
        lot_b = self.env["stock.lot"].create(
            {"name": "lot-b", "product_id": self.product.id}
        )
        # create picking
        picking = self._create_picking([(self.product.id, 1, lot_a.id)])
        picking.action_confirm()
        picking.action_assign()
        picking.button_validate()
        # create rma
        return_wizard = self.create_return_wiz(picking)
        return_wizard.create_rma = True
        return_wizard.rma_operation_id = self.operation
        return_wizard.action_create_returns()
        rma = picking.move_ids.rma_ids
        self.assertEqual(rma.lot_id, lot_a)
        self.assertEqual(rma.product_uom_qty, 1)
        self.assertEqual(rma.reception_move_id.restrict_lot_id, lot_a)
        reception_picking_rma = rma.reception_move_id.picking_id
        self.assertEqual(reception_picking_rma.state, "assigned")
        rma.lot_id = lot_b
        self.assertEqual(rma.product_uom_qty, 1)
        self.assertEqual(rma.reception_move_id.restrict_lot_id, lot_a)

    def test_return_lot_in_other_company(self):
        """The serial was received in the RMA location of another company (e.g. the
        intercompany RMA of a dropshipping) and a positive quant remains in the
        customers location, so ``lot.location_id`` is empty. Its availability must
        be checked in the RMA of that other company, not in this one.
        """
        self.product.tracking = "serial"
        self.operation.action_create_delivery = "manual_after_receipt"
        lot_a = self.env["stock.lot"].create(
            {"name": "lot-a", "product_id": self.product.id}
        )
        lot_b = self.env["stock.lot"].create(
            {"name": "lot-b", "product_id": self.product.id}
        )
        for lot in lot_a + lot_b:
            self.env["stock.quant"]._update_available_quantity(
                self.product, self.stock_location, 1, lot_id=lot
            )
        picking = self._create_picking(
            [(self.product.id, 1, lot_a.id), (self.product.id, 1, lot_b.id)]
        )
        picking.action_confirm()
        picking.action_assign()
        picking.button_validate()
        rma_lot_a = self._create_rmas(picking, lot_a, lot_b)[0]
        rma_lot_a.reception_move_id.picking_id.button_validate()
        self.assertEqual(rma_lot_a.state, "received")
        other_company = self.env["res.company"].create({"name": "Other company"})
        other_warehouse = self.env["stock.warehouse"].search(
            [("company_id", "=", other_company.id)], limit=1
        )
        quant_model = self.env["stock.quant"].sudo()
        quant_model._update_available_quantity(
            self.product, self.rma_location, -1, lot_id=lot_a
        )
        quant_model._update_available_quantity(
            self.product, other_warehouse.rma_loc_id, 1, lot_id=lot_a
        )
        quant_model._update_available_quantity(
            self.product, self.customer_location, 1, lot_id=lot_a
        )
        self.assertFalse(lot_a.location_id)
        res = rma_lot_a.action_return()
        wizard_form = Form(self.env[res["res_model"]].with_context(**res["context"]))
        wizard_form.save().action_deliver()
        self.assertEqual(rma_lot_a.state, "waiting_return")
