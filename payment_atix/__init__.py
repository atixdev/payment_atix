from . import controllers
from . import models

from odoo.addons.payment import reset_payment_provider, setup_provider


def post_init_hook(env):
    setup_provider(env, 'atix')
    atix_providers = env['payment.provider'].with_context(active_test=False).search([
        ('code', '=', 'atix'),
    ])
    atix_providers._atix_ensure_card_payment_method()


def uninstall_hook(env):
    reset_payment_provider(env, 'atix')
