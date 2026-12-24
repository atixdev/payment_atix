# Part of payment_atix. See LICENSE file for full copyright and licensing details.
# Copyright (c) 2026 Global Bridge Connections S.A.C.

from datetime import timedelta
import hashlib
import json
from unittest.mock import patch

import requests

from odoo import fields
from odoo.exceptions import AccessError
from odoo.tests import tagged
from odoo.tools import file_open

from odoo.addons.payment.tests.http_common import PaymentHttpCommon
from odoo.addons.payment_atix import const, uninstall_hook
from odoo.addons.payment_atix.tests.common import AtixCommon


@tagged('post_install', '-at_install')
class TestPaymentAtix(AtixCommon):

    def test_01_installation_defaults(self):
        """Provider atix and card payment method exist, with no example API keys."""
        provider = self.env.ref('payment_atix.payment_provider_atix')
        self.assertEqual(provider.code, 'atix')
        self.assertIn(self.payment_method, provider.payment_method_ids)
        self.assertFalse(self._initial_apikey_pen)
        self.assertFalse(self._initial_apikey_usd)
        self.assertEqual(
            provider.redirect_form_view_id,
            self.env.ref('payment_atix.redirect_form'),
        )

    def test_02_supported_currencies_only_pen_and_usd(self):
        """Only PEN and USD are returned as supported currencies."""
        supported = self.atix._get_supported_currencies()
        self.assertEqual(set(supported.mapped('name')), {'PEN', 'USD'})

    def test_03_sandbox_and_production_endpoints(self):
        """state='test' uses Sandbox URLs; state='enabled' uses Production URLs."""
        self.atix.state = 'test'
        self.assertEqual(
            self.atix._atix_get_authenticate_url(),
            const.ENDPOINTS['test']['authenticate'],
        )
        self.assertEqual(
            self.atix._atix_get_result_url(),
            const.ENDPOINTS['test']['result'],
        )
        self.assertEqual(self.atix._atix_get_env_label(), 'sandbox')

        self.atix.state = 'enabled'
        self.assertEqual(
            self.atix._atix_get_authenticate_url(),
            const.ENDPOINTS['enabled']['authenticate'],
        )
        self.assertEqual(
            self.atix._atix_get_result_url(),
            const.ENDPOINTS['enabled']['result'],
        )
        self.assertEqual(self.atix._atix_get_env_label(), 'producción')

    def test_04_apikey_per_currency_and_missing_key_skips_call(self):
        """Correct key is selected per currency; missing key sets error without calling ATIX."""
        self.atix.write({'atix_apikey_pen': 'dummy_pen', 'atix_apikey_usd': False})

        tx_usd = self._create_transaction(flow='redirect', currency_id=self.currency_usd.id)
        with patch('odoo.addons.payment_atix.models.payment_transaction.requests.post') as mock_post:
            rendering_values = tx_usd._get_specific_rendering_values({})
            mock_post.assert_not_called()

        self.assertEqual(tx_usd.state, 'error')
        self.assertEqual(rendering_values['api_url'], '/payment/status')

        tx_pen = self._create_transaction(flow='redirect', currency_id=self.currency_pen.id)
        mock_resp = self._mock_http_response(
            json_data=[{
                'Url': 'https://gateway.atix.com.pe/Pay?token=tok_pen_1',
                'Token': 'tok_pen_1',
            }]
        )
        with patch(
            'odoo.addons.payment_atix.models.payment_transaction.requests.post',
            return_value=mock_resp,
        ) as mock_post:
            tx_pen._get_specific_rendering_values({})
            mock_post.assert_called_once()
            sent_body = json.loads(mock_post.call_args.kwargs['data'])
            self.assertEqual(sent_body['Apikey'], 'dummy_pen')
            self.assertEqual(sent_body['Version'], 'V1.1')
            self.assertEqual(mock_post.call_args.kwargs['headers'], {'Content-Type': 'text/plain'})
            self.assertEqual(mock_post.call_args.kwargs['timeout'], 30)

    def test_05_redirect_form_rendering_and_pending_state(self):
        """Custom redirect form renders GET with preserved query params, saves token, sets pending."""
        tx = self._create_transaction(flow='redirect', currency_id=self.currency_pen.id)
        mock_resp = self._mock_http_response(
            json_data=[{
                'Url': 'https://gateway.atix.com.pe/Pay?token=tok_abc&lang=es',
                'Token': 'tok_abc',
            }]
        )
        with patch(
            'odoo.addons.payment_atix.models.payment_transaction.requests.post',
            return_value=mock_resp,
        ):
            processing_values = tx._get_processing_values()

        self.assertEqual(tx.atix_token, 'tok_abc')
        self.assertEqual(tx.state, 'pending')
        form_html = processing_values['redirect_form_html']
        self.assertIn('method="get"', form_html.lower())
        self.assertIn('action="https://gateway.atix.com.pe/Pay"', form_html)
        self.assertIn('name="token"', form_html)
        self.assertIn('value="tok_abc"', form_html)
        self.assertIn('name="lang"', form_html)
        self.assertIn('value="es"', form_html)

    def test_06_token_extraction_from_field_and_query(self):
        """Token is extracted from Token field first, or from ?token= query parameter."""
        tx1 = self._create_transaction(
            flow='redirect', reference='ATIX-TOK-1', currency_id=self.currency_pen.id
        )
        resp1 = self._mock_http_response(
            json_data=[{'Url': 'https://gateway.atix.com.pe/Pay?x=1', 'Token': 'from_field'}]
        )
        with patch(
            'odoo.addons.payment_atix.models.payment_transaction.requests.post',
            return_value=resp1,
        ):
            tx1._get_specific_rendering_values({})
        self.assertEqual(tx1.atix_token, 'from_field')

        tx2 = self._create_transaction(
            flow='redirect', reference='ATIX-TOK-2', currency_id=self.currency_pen.id
        )
        resp2 = self._mock_http_response(
            json_data=[{'Url': 'https://gateway.atix.com.pe/Pay?token=from_query&foo=bar'}]
        )
        with patch(
            'odoo.addons.payment_atix.models.payment_transaction.requests.post',
            return_value=resp2,
        ):
            tx2._get_specific_rendering_values({})
        self.assertEqual(tx2.atix_token, 'from_query')

    def test_07_authentication_errors_set_error_state(self):
        """Timeout, connection error, HTTP 500, non-JSON, empty list, missing Url -> error."""
        cases = [
            ('timeout', requests.exceptions.Timeout("timed out"), None),
            ('conn', requests.exceptions.ConnectionError("refused"), None),
            ('http500', None, self._mock_http_response(status_code=500, json_data=[])),
            ('nonjson', None, self._mock_http_response(status_code=200, invalid_json=True)),
            ('empty', None, self._mock_http_response(status_code=200, json_data=[])),
            (
                'no_url',
                None,
                self._mock_http_response(status_code=200, json_data=[{'Error': 'Denied'}]),
            ),
        ]
        for idx, (label, exc, response) in enumerate(cases, start=1):
            tx = self._create_transaction(
                flow='redirect',
                reference=f'ATIX-ERR-{idx}-{label}',
                currency_id=self.currency_pen.id,
            )
            patch_kwargs = {'side_effect': exc} if exc else {'return_value': response}
            with patch(
                'odoo.addons.payment_atix.models.payment_transaction.requests.post',
                **patch_kwargs,
            ):
                rendering_values = tx._get_specific_rendering_values({})
            self.assertEqual(tx.state, 'error', f"Case {label} must set error state")
            self.assertEqual(rendering_values['api_url'], '/payment/status')
            if label == 'no_url':
                self.assertIn('Denied', tx.state_message or '')

    def test_08_apikey_never_leaks_in_processing_values_or_form_html(self):
        """API keys never appear in processing_values or rendered redirect form HTML."""
        tx = self._create_transaction(flow='redirect', currency_id=self.currency_pen.id)
        mock_resp = self._mock_http_response(
            json_data=[{
                'Url': 'https://gateway.atix.com.pe/Pay?token=tok_safe',
                'Token': 'tok_safe',
            }]
        )
        with patch(
            'odoo.addons.payment_atix.models.payment_transaction.requests.post',
            return_value=mock_resp,
        ):
            processing_values = tx._get_processing_values()

        serialized = repr(processing_values)
        self.assertNotIn('dummy_pen', serialized)
        self.assertNotIn('dummy_usd', serialized)
        self.assertNotIn('dummy_pen', processing_values['redirect_form_html'])
        self.assertNotIn('dummy_usd', processing_values['redirect_form_html'])

    def test_09_result_approved_list_and_dict_via_process_and_apply_updates(self):
        """ResultCode 00 sets done with atix_reference_code and provider_reference (list & dict)."""
        for idx, payload_builder in enumerate(
            [
                lambda ref, amt: [{
                    'ResultCode': '00',
                    'ReferenceCode': 'REF-LIST-001',
                    'Reference': ref,
                    'TotalAmount': amt,
                }],
                lambda ref, amt: {
                    'ResultCode': '00',
                    'ReferenceCode': 'REF-DICT-002',
                    'Reference': ref,
                    'TotalAmount': amt,
                },
            ],
            start=1,
        ):
            tx = self._create_transaction(
                flow='redirect',
                reference=f'ATIX-OK-{idx}',
                currency_id=self.currency_pen.id,
            )
            tx.write({'atix_token': f'tok_ok_{idx}'})
            tx._set_pending()
            mock_resp = self._mock_http_response(json_data=payload_builder(tx.reference, tx.amount))
            with patch(
                'odoo.addons.payment_atix.models.payment_transaction.requests.post',
                return_value=mock_resp,
            ), patch.object(
                type(tx), '_process', wraps=type(tx)._process
            ) as spy_process, patch.object(
                type(tx), '_apply_updates', wraps=type(tx)._apply_updates
            ) as spy_apply:
                tx._atix_check_status()
                spy_process.assert_called_once()
                spy_apply.assert_called_once()

            expected_code = 'REF-LIST-001' if idx == 1 else 'REF-DICT-002'
            self.assertEqual(tx.state, 'done')
            self.assertEqual(tx.atix_reference_code, expected_code)
            self.assertEqual(tx.provider_reference, expected_code)

    def test_10_result_canceled_and_other_codes(self):
        """ResultCode -99 sets cancel; ResultCode 01 leaves transaction unchanged."""
        tx_cancel = self._create_transaction(
            flow='redirect', reference='ATIX-CANCEL-1', currency_id=self.currency_pen.id
        )
        tx_cancel.write({'atix_token': 'tok_cancel_1'})
        tx_cancel._set_pending()
        tx_cancel._process('atix', {'ResultCode': '-99', 'Reference': tx_cancel.reference})
        self.assertEqual(tx_cancel.state, 'cancel')

        tx_other = self._create_transaction(
            flow='redirect', reference='ATIX-OTHER-1', currency_id=self.currency_pen.id
        )
        tx_other.write({'atix_token': 'tok_other_1'})
        tx_other._set_pending()
        tx_other._process(
            'atix',
            {'ResultCode': '01', 'Reference': tx_other.reference, 'TotalAmount': tx_other.amount},
        )
        self.assertEqual(tx_other.state, 'pending')

    def test_11_reference_and_amount_validation(self):
        """Mismatched Reference does not approve; mismatched TotalAmount -> error; match -> done."""
        tx_bad_ref = self._create_transaction(
            flow='redirect', reference='ATIX-REF-LOCAL', currency_id=self.currency_pen.id
        )
        tx_bad_ref.write({'atix_token': 'tok_bad_ref'})
        tx_bad_ref._set_pending()
        with patch.object(type(tx_bad_ref), '_atix_post_chatter_warning') as spy_chatter:
            tx_bad_ref._process(
                'atix',
                {
                    'ResultCode': '00',
                    'ReferenceCode': 'REF-BAD',
                    'Reference': 'OTHER-REF',
                    'TotalAmount': tx_bad_ref.amount,
                },
            )
            spy_chatter.assert_called_once()
        self.assertEqual(tx_bad_ref.state, 'pending')
        self.assertFalse(tx_bad_ref.atix_reference_code)

        tx_bad_amt = self._create_transaction(
            flow='redirect', reference='ATIX-AMT-BAD', currency_id=self.currency_pen.id
        )
        tx_bad_amt.write({'atix_token': 'tok_bad_amt'})
        tx_bad_amt._set_pending()
        tx_bad_amt._process(
            'atix',
            {
                'ResultCode': '00',
                'ReferenceCode': 'REF-AMT-BAD',
                'Reference': tx_bad_amt.reference,
                'TotalAmount': tx_bad_amt.amount + 10.0,
            },
        )
        self.assertEqual(tx_bad_amt.state, 'error')

        tx_ok_amt = self._create_transaction(
            flow='redirect', reference='ATIX-AMT-OK', currency_id=self.currency_pen.id
        )
        tx_ok_amt.write({'atix_token': 'tok_ok_amt'})
        tx_ok_amt._set_pending()
        tx_ok_amt._process(
            'atix',
            {
                'ResultCode': '00',
                'ReferenceCode': 'REF-AMT-OK',
                'Reference': tx_ok_amt.reference,
                'TotalAmount': tx_ok_amt.amount,
            },
        )
        self.assertEqual(tx_ok_amt.state, 'done')

    def test_12_idempotency_double_done(self):
        """Applying ResultCode 00 twice does not re-confirm or alter a finalized transaction."""
        tx = self._create_transaction(
            flow='redirect', reference='ATIX-IDEMP-1', currency_id=self.currency_pen.id
        )
        tx.write({'atix_token': 'tok_idemp_1'})
        tx._set_pending()

        payload = {
            'ResultCode': '00',
            'ReferenceCode': 'REF-IDEMP-1',
            'Reference': tx.reference,
            'TotalAmount': tx.amount,
        }
        tx._process('atix', payload)
        self.assertEqual(tx.state, 'done')

        with patch.object(type(tx), '_set_done') as spy_done:
            tx._process('atix', {**payload, 'ReferenceCode': 'REF-IDEMP-2'})
            spy_done.assert_not_called()
        self.assertEqual(tx.atix_reference_code, 'REF-IDEMP-1')

        with patch('odoo.addons.payment_atix.models.payment_transaction.requests.post') as mock_post:
            tx._atix_check_status()
            mock_post.assert_not_called()

    def test_15_cron_respects_six_hour_window(self):
        """Cron queries pending ATIX transactions created within 6 hours and skips older ones."""
        tx_recent = self._create_transaction(
            flow='redirect', reference='ATIX-CRON-RECENT', currency_id=self.currency_pen.id
        )
        tx_recent.write({'atix_token': 'tok_cron_recent'})
        tx_recent._set_pending()

        tx_old = self._create_transaction(
            flow='redirect', reference='ATIX-CRON-OLD', currency_id=self.currency_pen.id
        )
        tx_old.write({'atix_token': 'tok_cron_old'})
        tx_old._set_pending()

        old_dt = fields.Datetime.now() - timedelta(hours=7)
        self.env.cr.execute(
            "UPDATE payment_transaction SET create_date = %s WHERE id = %s",
            [old_dt, tx_old.id],
        )
        tx_old.invalidate_recordset(['create_date'])

        mock_resp = self._mock_http_response(
            json_data=[{
                'ResultCode': '00',
                'ReferenceCode': 'REF-CRON-1',
                'Reference': tx_recent.reference,
                'TotalAmount': tx_recent.amount,
            }]
        )
        with patch(
            'odoo.addons.payment_atix.models.payment_transaction.requests.post',
            return_value=mock_resp,
        ) as mock_post:
            self.env['payment.transaction']._cron_atix_check_pending_transactions()
            self.assertEqual(mock_post.call_count, 1)

        self.assertEqual(tx_recent.state, 'done')
        self.assertEqual(tx_old.state, 'pending')

    def test_16_return_url_computed_per_provider(self):
        """Return URL ends with /payment_atix/status/{{{tokenid}}} and handles multi-recordsets."""
        provider_copy = self.atix.copy({'name': 'ATIX Second'})
        providers = self.atix | provider_copy
        providers._compute_payment_atix_return_url()

        for provider in providers:
            self.assertTrue(
                provider.payment_atix_return_url.endswith('/payment_atix/status/{{{tokenid}}}')
            )
            self.assertNotIn('//payment_atix/', provider.payment_atix_return_url)

    def test_17_neutralize_clears_keys_and_unpublishes(self):
        """data/neutralize.sql clears ATIX API keys, unpublishes and disables providers."""
        self.atix.write({
            'atix_apikey_pen': 'dummy_pen',
            'atix_apikey_usd': 'dummy_usd',
            'is_published': True,
            'state': 'enabled',
        })
        with file_open('payment_atix/data/neutralize.sql', 'r') as sql_file:
            sql_script = sql_file.read()
        self.env.cr.execute(sql_script)
        self.atix.invalidate_recordset(
            ['atix_apikey_pen', 'atix_apikey_usd', 'is_published', 'state']
        )

        self.assertFalse(self.atix.atix_apikey_pen)
        self.assertFalse(self.atix.atix_apikey_usd)
        self.assertFalse(self.atix.is_published)
        self.assertEqual(self.atix.state, 'disabled')

    def test_18_uninstall_hook_runs_cleanly(self):
        """uninstall_hook executes reset_payment_provider without error."""
        with patch('odoo.addons.payment_atix.reset_payment_provider') as spy_reset:
            uninstall_hook(self.env)
            spy_reset.assert_called_once_with(self.env, 'atix')

    def test_19_logs_never_contain_api_keys(self):
        """Module logs never leak configured API keys on success or failure."""
        tx = self._create_transaction(
            flow='redirect', reference='ATIX-LOG-1', currency_id=self.currency_pen.id
        )
        with self.assertLogs('odoo.addons.payment_atix', level='INFO') as log_ctx:
            with patch(
                'odoo.addons.payment_atix.models.payment_transaction.requests.post',
                side_effect=requests.exceptions.Timeout("timeout"),
            ):
                tx._get_specific_rendering_values({})

        combined_logs = '\n'.join(log_ctx.output)
        self.assertIn('payment_atix:', combined_logs)
        self.assertNotIn('dummy_pen', combined_logs)
        self.assertNotIn('dummy_usd', combined_logs)

    def test_20_provider_data_record_is_noupdate(self):
        """Provider data XML ID has noupdate=True so -u payment_atix preserves API keys."""
        imd = self.env['ir.model.data'].search([
            ('module', '=', 'payment_atix'),
            ('name', '=', 'payment_provider_atix'),
        ], limit=1)
        self.assertTrue(imd)
        self.assertTrue(imd.noupdate)

    def test_21_webhook_signature_helper(self):
        """Pure SHA-256 webhook signature verifier accepts valid digest and rejects tampering."""
        event = 'payment.completed'
        reference = 'SO001'
        result_code = '00'
        security_key = 'dummy_webhook_secret'
        valid_sig = hashlib.sha256(
            f'{event}{reference}{result_code}{security_key}'.encode('utf-8')
        ).hexdigest()

        self.assertTrue(
            self.atix._atix_verify_webhook_signature(
                event, reference, result_code, security_key, valid_sig
            )
        )
        self.assertFalse(
            self.atix._atix_verify_webhook_signature(
                event, reference, result_code, security_key, '0' * 64
            )
        )

    def test_22_manual_action_requires_system_group(self):
        """Manual status check action is restricted to base.group_system."""
        tx = self._create_transaction(
            flow='redirect', reference='ATIX-ACL-1', currency_id=self.currency_pen.id
        )
        portal_user = self.env.ref('base.demo_user0', raise_if_not_found=False)
        if portal_user and not portal_user.has_group('base.group_system'):
            with self.assertRaises(AccessError):
                tx.with_user(portal_user).action_atix_check_status()


@tagged('post_install', '-at_install')
class TestPaymentAtixController(AtixCommon, PaymentHttpCommon):

    def test_13_return_route_valid_missing_and_final(self):
        """GET /payment_atix/status/<token> handles valid, missing, and finalized tokens."""
        tx = self._create_transaction(
            flow='redirect', reference='ATIX-HTTP-1', currency_id=self.currency_pen.id
        )
        tx.write({'atix_token': 'tok_http_valid'})
        tx._set_pending()

        mock_resp = self._mock_http_response(
            json_data=[{
                'ResultCode': '00',
                'ReferenceCode': 'REF-HTTP-1',
                'Reference': tx.reference,
                'TotalAmount': tx.amount,
            }]
        )
        url = self._build_url('/payment_atix/status/tok_http_valid')
        with patch(
            'odoo.addons.payment_atix.models.payment_transaction.requests.post',
            return_value=mock_resp,
        ) as mock_post:
            response = self.url_open(url, allow_redirects=False)
            self.assertIn(response.status_code, (302, 303))
            self.assertTrue(response.headers['Location'].endswith('/payment/status'))
            self.assertEqual(mock_post.call_count, 1)

        tx.invalidate_recordset(['state', 'atix_reference_code'])
        self.assertEqual(tx.state, 'done')

        # Repeated return on finalized transaction must NOT call ATIX again.
        with patch(
            'odoo.addons.payment_atix.models.payment_transaction.requests.post'
        ) as mock_post_repeat:
            response_repeat = self.url_open(url, allow_redirects=False)
            self.assertIn(response_repeat.status_code, (302, 303))
            self.assertTrue(response_repeat.headers['Location'].endswith('/payment/status'))
            mock_post_repeat.assert_not_called()

        # Unknown token redirects cleanly without 500 error.
        unknown_url = self._build_url('/payment_atix/status/non_existent_token_999')
        with patch(
            'odoo.addons.payment_atix.models.payment_transaction.requests.post'
        ) as mock_post_unknown:
            response_unknown = self.url_open(unknown_url, allow_redirects=False)
            self.assertIn(response_unknown.status_code, (302, 303))
            self.assertTrue(response_unknown.headers['Location'].endswith('/payment/status'))
            mock_post_unknown.assert_not_called()

    def test_14_legacy_routes_return_404(self):
        """Legacy routes /payment/atix/authenticate and /payment/atix/update_token return 404."""
        for route in ('/payment/atix/authenticate', '/payment/atix/update_token'):
            response = self.url_open(self._build_url(route), allow_redirects=False)
            self.assertEqual(response.status_code, 404)
