# Copyright 2026 metaodoo.com
# License AGPL-3.0 or later (https://www.gnu.org/licenses/agpl).

from unittest.mock import patch

from odoo.tests import TransactionCase

from ..hooks import update_repair_operation


class TestRmaOperation(TransactionCase):
    def test_repair_operation_updated(self):
        operation = self.env.ref("rma.rma_operation_return")
        self.assertEqual(operation.name, "Repair and return to customer")
        self.assertEqual(operation.action_create_receipt, "automatic_on_confirm")
        self.assertEqual(operation.action_create_repair, "automatic_on_confirm")
        self.assertEqual(operation.action_create_delivery, "manual_after_receipt")

    def test_update_repair_operation_without_record(self):
        """The hook is a no-op when the base operation is missing."""
        with patch("odoo.api.Environment.ref", return_value=False):
            update_repair_operation(self.env)
