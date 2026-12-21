# Copyright 2026 metaodoo.com
# License AGPL-3.0 or later (https://www.gnu.org/licenses/agpl).


def update_repair_operation(env):
    """Update the existing generic repair operation.

    The record ``rma.rma_operation_return`` is kept so existing RMAs keep
    their ``operation_id``.  Its data is declared in ``noupdate`` XML, so the
    settings are applied here on install and by the migration script on
    upgrade.
    """
    operation = env.ref("rma.rma_operation_return", raise_if_not_found=False)
    if not operation:
        return
    operation.write(
        {
            "name": "Repair and return to customer",
            "action_create_receipt": "automatic_on_confirm",
            "action_create_repair": "automatic_on_confirm",
            "action_create_delivery": "manual_after_receipt",
        }
    )


def post_init_hook(env):
    update_repair_operation(env)
