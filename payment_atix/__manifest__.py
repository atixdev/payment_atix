# Part of payment_atix. See LICENSE file for full copyright and licensing details.
# Copyright (c) 2026 Global Bridge Connections S.A.C.

{
    'name': 'Proveedor de pago: ATIX',
    'version': '19.0.1.0.0',
    'category': 'Accounting/Payment Providers',
    'summary': 'Accept online payments in PEN and USD with the Atix payment gateway',
    'author': 'ATIX',
    'website': 'https://atix.com.pe',
    'support': 'soporte@atix.com.pe',
    'license': 'OPL-1',
    'depends': ['payment', 'website_sale'],
    'data': [
        'views/payment_provider.xml',
        'views/payment_transaction.xml',
        'views/redirect_form.xml',
        'data/payment_provider_data.xml',
        'data/ir_cron.xml',
        'data/action_server.xml',
    ],
    'images': ['static/description/banner.png'],
    'post_init_hook': 'post_init_hook',
    'uninstall_hook': 'uninstall_hook',
    'installable': True,
    'application': False,
}
