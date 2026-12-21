# Copyright 2026 metaodoo.com
# License AGPL-3.0 or later (https://www.gnu.org/licenses/agpl).

from odoo import SUPERUSER_ID, api

from odoo.addons.rma_repair.hooks import (  # pylint: disable=odoo-addons-relative-import
    update_repair_operation,
)


def migrate(cr, version):
    env = api.Environment(cr, SUPERUSER_ID, {})
    update_repair_operation(env)
