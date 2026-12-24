from unittest.mock import Mock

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
        cls.initial_apikey_pen = installed_provider.atix_apikey_pen
        cls.initial_apikey_usd = installed_provider.atix_apikey_usd

        cls.atix = cls._prepare_provider('atix', update_values={
            'atix_apikey_pen': 'dummy_pen',
            'atix_apikey_usd': 'dummy_usd',
            'is_live': False,
        })
        cls.provider = cls.atix
        cls.currency = cls.currency_pen
        cls.payment_method = cls.env['payment.method'].with_context(active_test=False).search(
            [('provider_id', '=', cls.atix.id), ('code', '=', 'card')],
            limit=1,
        ) or cls.payment_method

    @staticmethod
    def _mock_http_response(status_code=200, json_data=None, json_error=None):
        response = Mock()
        response.status_code = status_code
        if json_error is not None:
            response.json.side_effect = json_error
        else:
            response.json.return_value = json_data
        return response
