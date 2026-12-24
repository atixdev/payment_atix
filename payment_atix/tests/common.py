# Part of payment_atix. See LICENSE file for full copyright and licensing details.
# Copyright (c) 2026 Global Bridge Connections S.A.C.

from unittest.mock import MagicMock

from odoo.addons.payment.tests.common import PaymentCommon


class AtixCommon(PaymentCommon):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()

        cls.currency_pen = cls.env['res.currency'].with_context(active_test=False).search(
            [('name', '=', 'PEN')], limit=1
        )
        cls.currency_pen.active = True
        cls.currency_usd = cls.env['res.currency'].with_context(active_test=False).search(
            [('name', '=', 'USD')], limit=1
        )
        cls.currency_usd.active = True

        installed_provider = cls.env.ref('payment_atix.payment_provider_atix')
        cls._initial_apikey_pen = installed_provider.atix_apikey_pen
        cls._initial_apikey_usd = installed_provider.atix_apikey_usd

        cls.atix = cls._prepare_provider(
            'atix',
            update_values={
                'atix_apikey_pen': 'dummy_pen',
                'atix_apikey_usd': 'dummy_usd',
                'state': 'test',
            },
        )
        cls.provider = cls.atix
        cls.currency = cls.currency_pen
        cls.payment_method = cls.env.ref('payment.payment_method_card')

    @staticmethod
    def _mock_http_response(status_code=200, json_data=None, invalid_json=False):
        response = MagicMock()
        response.status_code = status_code
        if invalid_json:
            response.json.side_effect = ValueError("Invalid JSON")
        else:
            response.json.return_value = json_data
        return response
