import json
from unittest.mock import Mock

from odoo.addons.payment.tests.common import PaymentCommon


class AtixCommon(PaymentCommon):

    enable_process_patcher = False

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.enable_process_patcher = False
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

    def _atix_process_queued_data(self, tx):
        """Process queued payment.data records for tx in the current test cursor."""
        tx.ensure_one()
        PaymentData = self.env['payment.data'].sudo()
        domain = []
        provider_code_field = PaymentData._fields.get('provider_code')
        if provider_code_field and (provider_code_field.store or provider_code_field.search):
            domain.append(('provider_code', '=', tx.provider_code))
        elif 'provider_id' in PaymentData._fields:
            domain.append(('provider_id', '=', tx.provider_id.id))

        queued_records = PaymentData.search(domain, order='id asc')
        processed = 0
        for pd in queued_records:
            payload = pd.payload
            if isinstance(payload, str):
                try:
                    payload = json.loads(payload)
                except ValueError:
                    continue
            if not isinstance(payload, dict):
                continue
            matches_tx = (
                payload.get('reference') == tx.reference
                or ('transaction_id' in PaymentData._fields and pd.transaction_id == tx)
                or ('reference' in PaymentData._fields and pd.reference == tx.reference)
            )
            if not matches_tx:
                continue
            tx.with_context(payment_safe_write=True)._process(payload)
            if pd.exists():
                pd.unlink()
            processed += 1
        return processed
