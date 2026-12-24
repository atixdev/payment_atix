# Part of payment_atix. See LICENSE file for full copyright and licensing details.
# Copyright (c) 2026 Global Bridge Connections S.A.C.

from . import controllers
from . import models

from odoo.addons.payment import reset_payment_provider, setup_provider


def post_init_hook(env):
    setup_provider(env, 'atix')


def uninstall_hook(env):
    reset_payment_provider(env, 'atix')
