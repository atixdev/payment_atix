from datetime import datetime
import hashlib
import json
from unittest.mock import patch

import requests

from odoo import Command, modules
from odoo.exceptions import AccessError
from odoo.tests import tagged
from odoo.tools import convert_file, file_open, mute_logger

from odoo.addons.payment.tests.http_common import PaymentHttpCommon
from odoo.addons.payment_atix import const, uninstall_hook
from odoo.addons.payment_atix.tests.common import AtixCommon

REQUESTS_POST_PATH = 'odoo.addons.payment_atix.models.payment_transaction.requests.post'


@tagged('post_install', '-at_install')
class TestPaymentAtix(AtixCommon):

    # 1. Installation, dedicated card method, no sample keys
    def test_01_installation_provider_and_card_method(self):
        provider = self.env.ref('payment_atix.payment_provider_atix')
        self.assertEqual(provider.code, 'atix')
        self.assertFalse(self.initial_apikey_pen)
        self.assertFalse(self.initial_apikey_usd)
        self.assertEqual(
            provider._get_redirect_form_view(),
            self.env.ref('payment.generic_redirect_form'),
        )
        card_methods = self.env['payment.method'].with_context(active_test=False).search([
            ('provider_id', '=', provider.id),
            ('code', '=', 'card'),
        ])
        self.assertEqual(len(card_methods), 1)
        self.assertEqual(card_methods.provider_id, provider)

        # Creating a second ATIX provider also guarantees its own card method.
        second_provider = self.env['payment.provider'].create({
            'name': 'ATIX Secondary',
            'code': 'atix',
            'is_live': False,
        })
        second_cards = self.env['payment.method'].with_context(active_test=False).search([
            ('provider_id', '=', second_provider.id),
            ('code', '=', 'card'),
        ])
        self.assertEqual(len(second_cards), 1)
        self.assertNotEqual(card_methods.id, second_cards.id)

    # 1b. Multi-company copy does not duplicate 'card' payment method and is strictly idempotent
    def test_01b_multicompany_copy_provider_single_card_method(self):
        second_company = self.env['res.company'].create({'name': 'ATIX Second Company'})
        copied_provider = self.atix.copy({'company_id': second_company.id})
        self.assertEqual(copied_provider.code, 'atix')
        self.assertEqual(copied_provider.company_id, second_company)

        PaymentMethod = self.env['payment.method'].with_context(active_test=False)
        orig_cards = PaymentMethod.search([
            ('provider_id', '=', self.atix.id),
            ('code', '=', 'card'),
        ])
        copied_cards = PaymentMethod.search([
            ('provider_id', '=', copied_provider.id),
            ('code', '=', 'card'),
        ])
        self.assertEqual(len(orig_cards), 1)
        self.assertEqual(len(copied_cards), 1)
        self.assertNotEqual(orig_cards.id, copied_cards.id)
        self.assertEqual(copied_cards.provider_id, copied_provider)

        # Calling _ensure_atix_payment_method repeatedly (including with archived card) stays idempotent.
        copied_cards.write({'active': False})
        all_atix = self.env['payment.provider'].with_context(active_test=False).search([
            ('code', '=', 'atix'),
            ('company_id', 'in', (self.atix.company_id.id, second_company.id)),
        ])
        all_atix._ensure_atix_payment_method()
        for provider in all_atix:
            self.assertEqual(
                PaymentMethod.search_count([('provider_id', '=', provider.id), ('code', '=', 'card')]),
                1,
            )

    # 2. Supported currencies: PEN and USD only
    def test_02_supported_currencies_pen_and_usd_only(self):
        supported = self.atix._get_supported_currencies()
        self.assertEqual(set(supported.mapped('name')), {'PEN', 'USD'})

    # 3. Sandbox vs Production URLs (is_live=False vs is_live=True)
    def test_03_sandbox_and_production_urls(self):
        self.atix.is_live = False
        self.assertEqual(
            self.atix._atix_get_authenticate_url(),
            'https://gateway.atix.com.pe/PaymentGatewayJWS_Sandbox/Service1.svc/GBCPE_AuthenticateUser',
        )
        self.assertEqual(
            self.atix._atix_get_result_url(),
            'https://gateway.atix.com.pe/PaymentGatewayJWS_Sandbox/Service1.svc/GBCPE_ResultTransaction',
        )
        self.assertEqual(self.atix._atix_get_env_label(), 'sandbox')

        self.atix.is_live = True
        self.assertEqual(
            self.atix._atix_get_authenticate_url(),
            'https://gateway.atix.com.pe/PaymentGatewayJWS/Service1.svc/GBCPE_AuthenticateUser',
        )
        self.assertEqual(
            self.atix._atix_get_result_url(),
            'https://gateway.atix.com.pe/PaymentGatewayJWS/Service1.svc/GBCPE_ResultTransaction',
        )
        self.assertEqual(self.atix._atix_get_env_label(), 'producción')

    # 4. API key per currency; missing key -> error and ATIX is not called
    def test_04_api_key_per_currency_and_missing_key(self):
        self.atix.write({
            'atix_apikey_pen': 'dummy_pen',
            'atix_apikey_usd': False,
        })
        tx_usd = self._create_transaction(
            flow='redirect',
            reference='ATIX-NO-USD-KEY',
            currency_id=self.currency_usd.id,
        )
        with patch(REQUESTS_POST_PATH) as mock_post, mute_logger(
            'odoo.addons.payment_atix.models.payment_transaction'
        ):
            rendering = tx_usd._get_specific_rendering_values({})
        mock_post.assert_not_called()
        self.assertEqual(tx_usd.state, 'error')
        self.assertEqual(rendering['api_url'], '/payment/status')

        tx_pen = self._create_transaction(
            flow='redirect',
            reference='ATIX-WITH-PEN-KEY',
            currency_id=self.currency_pen.id,
        )
        mock_resp = self._mock_http_response(
            200,
            [{'Url': 'https://gateway.atix.com.pe/pay?token=tok_pen_1&lang=es', 'Token': 'tok_pen_1'}],
        )
        with patch(REQUESTS_POST_PATH, return_value=mock_resp) as mock_post:
            rendering = tx_pen._get_specific_rendering_values({})
        mock_post.assert_called_once()
        sent_body = json.loads(mock_post.call_args.kwargs['data'])
        self.assertEqual(sent_body['Apikey'], 'dummy_pen')
        self.assertEqual(sent_body['Version'], 'V1.1')
        self.assertEqual(json.loads(sent_body['Data'])['currency'], 'PEN')
        self.assertEqual(tx_pen.state, 'pending')
        self.assertEqual(rendering['http_method'], 'get')

    # 5. GET redirect form with query params, token saved, pending, and retry behavior
    def test_05_redirect_form_get_params_token_and_retry(self):
        tx = self._create_transaction(flow='redirect', reference='ATIX-REDIRECT-1')
        mock_resp = self._mock_http_response(
            200,
            [{
                'Url': 'https://gateway.atix.com.pe/checkout/start?token=tok_abc_123&mode=card',
                'Token': 'tok_abc_123',
            }],
        )
        with patch(REQUESTS_POST_PATH, return_value=mock_resp) as mock_post:
            rendering = tx._get_specific_rendering_values({})

        self.assertEqual(mock_post.call_count, 1)
        self.assertEqual(tx.atix_token, 'tok_abc_123')
        self.assertEqual(tx.state, 'pending')
        self.assertEqual(rendering['api_url'], 'https://gateway.atix.com.pe/checkout/start')
        self.assertEqual(rendering['http_method'], 'get')
        self.assertEqual(rendering['url_params'], {'token': 'tok_abc_123', 'mode': 'card'})

        # Retry on already pending tx with token does not re-authenticate or overwrite token.
        with patch(REQUESTS_POST_PATH) as mock_post_retry, mute_logger(
            'odoo.addons.payment_atix.models.payment_transaction'
        ):
            retry_rendering = tx._get_specific_rendering_values({})
        mock_post_retry.assert_not_called()
        self.assertEqual(tx.atix_token, 'tok_abc_123')
        self.assertEqual(tx.state, 'pending')
        self.assertEqual(retry_rendering['api_url'], '/payment/status')

    # 6. Token extracted from Token field and from ?token= query parameter
    def test_06_token_extraction_from_field_and_query(self):
        tx1 = self._create_transaction(flow='redirect', reference='ATIX-TOK-FIELD')
        resp1 = self._mock_http_response(
            200,
            [{'Url': 'https://gateway.atix.com.pe/pay?token=from_query', 'Token': 'from_field'}],
        )
        with patch(REQUESTS_POST_PATH, return_value=resp1):
            tx1._get_specific_rendering_values({})
        self.assertEqual(tx1.atix_token, 'from_field')

        tx2 = self._create_transaction(flow='redirect', reference='ATIX-TOK-QUERY')
        resp2 = self._mock_http_response(
            200,
            [{'Url': 'https://gateway.atix.com.pe/pay?token=from_query_only'}],
        )
        with patch(REQUESTS_POST_PATH, return_value=resp2):
            tx2._get_specific_rendering_values({})
        self.assertEqual(tx2.atix_token, 'from_query_only')

    # 7. Authentication error handling -> error state, no redirect to ATIX
    def test_07_authenticate_errors(self):
        error_cases = [
            ('timeout', {'side_effect': requests.exceptions.Timeout('timed out')}),
            ('connection', {'side_effect': requests.exceptions.ConnectionError('conn err')}),
            ('http_500', {'return_value': self._mock_http_response(500, {})}),
            ('non_json', {'return_value': self._mock_http_response(200, json_error=ValueError('bad json'))}),
            ('empty_list', {'return_value': self._mock_http_response(200, [])}),
            ('missing_url', {'return_value': self._mock_http_response(200, [{'Error': 'Merchant inactive'}])}),
        ]
        for idx, (label, patch_kwargs) in enumerate(error_cases, start=1):
            tx = self._create_transaction(flow='redirect', reference=f'ATIX-ERR-{idx}-{label}')
            with patch(REQUESTS_POST_PATH, **patch_kwargs), mute_logger(
                'odoo.addons.payment_atix.models.payment_transaction'
            ):
                rendering = tx._get_specific_rendering_values({})
            self.assertEqual(tx.state, 'error', f"Expected error state for case {label}")
            self.assertNotIn('gateway.atix.com.pe', rendering.get('api_url', ''))
            if label == 'missing_url':
                self.assertIn('Merchant inactive', tx.state_message or '')

    # 8. API keys never leak into processing_values or rendered redirect form HTML
    def test_08_api_key_not_exposed_in_processing_values_or_form_html(self):
        tx = self._create_transaction(flow='redirect', reference='ATIX-NO-LEAK')
        mock_resp = self._mock_http_response(
            200,
            [{'Url': 'https://gateway.atix.com.pe/pay?token=tok_safe', 'Token': 'tok_safe'}],
        )
        with patch(REQUESTS_POST_PATH, return_value=mock_resp):
            processing_values = tx._get_processing_values()

        serialized = str(processing_values)
        self.assertNotIn('dummy_pen', serialized)
        self.assertNotIn('dummy_usd', serialized)
        redirect_html = processing_values.get('redirect_form_html') or ''
        self.assertNotIn('dummy_pen', redirect_html)
        self.assertNotIn('dummy_usd', redirect_html)
        self.assertIn('tok_safe', redirect_html)

    # 9. ResultCode '00' -> done with atix_reference_code and provider_reference (list and dict)
    def test_09_result_code_done_list_and_dict(self):
        for idx, payload in enumerate([
            [{
                'ResultCode': '00',
                'ReferenceCode': 'ATIX-REF-LIST',
                'TotalAmount': self.amount,
                'Reference': 'ATIX-DONE-1',
            }],
            {
                'ResultCode': '00',
                'ReferenceCode': 'ATIX-REF-DICT',
                'TotalAmount': self.amount,
                'Reference': 'ATIX-DONE-2',
            },
        ], start=1):
            tx = self._create_transaction(flow='redirect', reference=f'ATIX-DONE-{idx}')
            tx.with_context(payment_safe_write=True).write({'atix_token': f'tok_done_{idx}'})
            tx.with_context(payment_safe_write=True)._set_pending()
            mock_resp = self._mock_http_response(200, payload)
            with patch(REQUESTS_POST_PATH, return_value=mock_resp):
                tx._atix_check_status(run_processing=True)
            self._atix_process_queued_data(tx)

            expected_ref = 'ATIX-REF-LIST' if idx == 1 else 'ATIX-REF-DICT'
            self.assertEqual(tx.state, 'done')
            self.assertEqual(tx.atix_reference_code, expected_ref)
            self.assertEqual(tx.provider_reference, expected_ref)

    # 10. ResultCode '-99' -> cancel; '01' -> unchanged
    def test_10_result_code_cancel_and_other_unchanged(self):
        tx_cancel = self._create_transaction(flow='redirect', reference='ATIX-CANCEL-1')
        tx_cancel.with_context(payment_safe_write=True).write({'atix_token': 'tok_cancel_1'})
        tx_cancel.with_context(payment_safe_write=True)._set_pending()
        resp_cancel = self._mock_http_response(200, [{
            'ResultCode': '-99',
            'ReferenceCode': 'ATIX-REF-CANCEL',
            'TotalAmount': 0,
            'Reference': 'ATIX-CANCEL-1',
        }])
        with patch(REQUESTS_POST_PATH, return_value=resp_cancel):
            tx_cancel._atix_check_status(run_processing=True)
        self._atix_process_queued_data(tx_cancel)
        self.assertEqual(tx_cancel.state, 'cancel')
        self.assertEqual(tx_cancel.atix_reference_code, 'ATIX-REF-CANCEL')

        tx_wait = self._create_transaction(flow='redirect', reference='ATIX-WAIT-1')
        tx_wait.with_context(payment_safe_write=True).write({'atix_token': 'tok_wait_1'})
        tx_wait.with_context(payment_safe_write=True)._set_pending()
        resp_wait = self._mock_http_response(200, [{
            'ResultCode': '01',
            'Reference': 'ATIX-WAIT-1',
        }])
        with patch(REQUESTS_POST_PATH, return_value=resp_wait):
            tx_wait._atix_check_status(run_processing=True)
        self.assertEqual(self._atix_process_queued_data(tx_wait), 0)
        self.assertEqual(tx_wait.state, 'pending')

    # 11. Reference mismatch -> not approved; TotalAmount mismatch -> error; matching -> done
    def test_11_reference_and_amount_validation(self):
        tx_ref = self._create_transaction(flow='redirect', reference='ATIX-REF-ORIG')
        tx_ref.with_context(payment_safe_write=True).write({'atix_token': 'tok_ref_mismatch'})
        tx_ref.with_context(payment_safe_write=True)._set_pending()
        resp_ref = self._mock_http_response(200, [{
            'ResultCode': '00',
            'ReferenceCode': 'REF-BAD',
            'TotalAmount': self.amount,
            'Reference': 'OTHER-REFERENCE',
        }])
        with patch(REQUESTS_POST_PATH, return_value=resp_ref), mute_logger(
            'odoo.addons.payment_atix.models.payment_transaction'
        ):
            tx_ref._atix_check_status(run_processing=True)
            self._atix_process_queued_data(tx_ref)
        self.assertEqual(tx_ref.state, 'pending')
        self.assertFalse(tx_ref.atix_reference_code)

        tx_amt = self._create_transaction(flow='redirect', reference='ATIX-AMT-BAD')
        tx_amt.with_context(payment_safe_write=True).write({'atix_token': 'tok_amt_bad'})
        tx_amt.with_context(payment_safe_write=True)._set_pending()
        resp_amt = self._mock_http_response(200, [{
            'ResultCode': '00',
            'ReferenceCode': 'REF-AMT-BAD',
            'TotalAmount': self.amount + 50.0,
            'Reference': 'ATIX-AMT-BAD',
        }])
        with patch(REQUESTS_POST_PATH, return_value=resp_amt), mute_logger(
            'odoo.addons.payment_atix.models.payment_transaction',
            'odoo.addons.payment.models.payment_transaction',
        ):
            tx_amt._atix_check_status(run_processing=True)
            self._atix_process_queued_data(tx_amt)
        self.assertEqual(tx_amt.state, 'error')

        tx_ok = self._create_transaction(flow='redirect', reference='ATIX-AMT-OK')
        tx_ok.with_context(payment_safe_write=True).write({'atix_token': 'tok_amt_ok'})
        tx_ok.with_context(payment_safe_write=True)._set_pending()
        resp_ok = self._mock_http_response(200, [{
            'ResultCode': '00',
            'ReferenceCode': 'REF-AMT-OK',
            'TotalAmount': self.amount,
            'Reference': 'ATIX-AMT-OK',
        }])
        with patch(REQUESTS_POST_PATH, return_value=resp_ok):
            tx_ok._atix_check_status(run_processing=True)
            self._atix_process_queued_data(tx_ok)
        self.assertEqual(tx_ok.state, 'done')

    # 12. Idempotency: duplicate '00' update does not reprocess
    def test_12_idempotency_duplicate_done(self):
        tx = self._create_transaction(flow='redirect', reference='ATIX-IDEM-1')
        tx.with_context(payment_safe_write=True).write({'atix_token': 'tok_idem_1'})
        tx.with_context(payment_safe_write=True)._set_pending()
        resp = self._mock_http_response(200, [{
            'ResultCode': '00',
            'ReferenceCode': 'REF-IDEM-1',
            'TotalAmount': self.amount,
            'Reference': 'ATIX-IDEM-1',
        }])
        with patch(REQUESTS_POST_PATH, return_value=resp) as mock_post:
            tx._atix_check_status(run_processing=True)
            self._atix_process_queued_data(tx)
            tx._atix_check_status(run_processing=True)
        self.assertEqual(mock_post.call_count, 1)
        self.assertEqual(tx.state, 'done')
        self.assertEqual(tx.atix_reference_code, 'REF-IDEM-1')

        # Direct second _apply_updates call is also a no-op.
        tx._apply_updates({
            'ResultCode': '00',
            'ReferenceCode': 'REF-IDEM-2',
            'TotalAmount': self.amount,
            'Reference': 'ATIX-IDEM-1',
        })
        self.assertEqual(tx.atix_reference_code, 'REF-IDEM-1')

    # 15. Cron respects 6-hour lookback window
    def test_15_cron_respects_six_hour_window(self):
        with self.mock_datetime_and_now(datetime(2026, 6, 1, 8, 0, 0)):
            tx_old = self._create_transaction(flow='redirect', reference='ATIX-CRON-OLD')
            tx_old.with_context(payment_safe_write=True).write({'atix_token': 'tok_cron_old'})
            tx_old.with_context(payment_safe_write=True)._set_pending()

        with self.mock_datetime_and_now(datetime(2026, 6, 1, 14, 0, 0)):
            tx_recent = self._create_transaction(flow='redirect', reference='ATIX-CRON-RECENT')
            tx_recent.with_context(payment_safe_write=True).write({'atix_token': 'tok_cron_recent'})
            tx_recent.with_context(payment_safe_write=True)._set_pending()

        with self.mock_datetime_and_now(datetime(2026, 6, 1, 15, 0, 0)):
            resp = self._mock_http_response(200, [{
                'ResultCode': '00',
                'ReferenceCode': 'REF-CRON-OK',
                'TotalAmount': self.amount,
                'Reference': 'ATIX-CRON-RECENT',
            }])
            with patch(REQUESTS_POST_PATH, return_value=resp) as mock_post:
                self.env['payment.transaction']._cron_request_payment_atix_status()
            self._atix_process_queued_data(tx_recent)

        self.assertEqual(mock_post.call_count, 1)
        self.assertEqual(tx_old.state, 'pending')
        self.assertEqual(tx_recent.state, 'done')

    # 16. Return URL ends with /payment_atix/status/{{{tokenid}}} across multiple providers
    def test_16_return_url_multiple_providers(self):
        website_a = self.env['website'].create({'name': 'Site A', 'domain': 'https://shop-a.example.com/'})
        website_b = self.env['website'].create({'name': 'Site B', 'domain': 'https://shop-b.example.com'})
        provider_a = self.env['payment.provider'].create({
            'name': 'ATIX A',
            'code': 'atix',
            'website_id': website_a.id,
        })
        provider_b = self.env['payment.provider'].create({
            'name': 'ATIX B',
            'code': 'atix',
            'website_id': website_b.id,
        })
        providers = provider_a | provider_b
        providers._compute_payment_atix_return_url()
        self.assertEqual(
            provider_a.payment_atix_return_url,
            'https://shop-a.example.com/payment_atix/status/{{{tokenid}}}',
        )
        self.assertEqual(
            provider_b.payment_atix_return_url,
            'https://shop-b.example.com/payment_atix/status/{{{tokenid}}}',
        )

    # 17. Neutralization clears API keys and unpublishes ATIX providers
    def test_17_neutralize_clears_keys(self):
        self.atix.write({
            'atix_apikey_pen': 'dummy_pen',
            'atix_apikey_usd': 'dummy_usd',
            'is_published': True,
        })
        self.env.flush_all()
        with file_open('payment_atix/data/neutralize.sql') as sql_file:
            self.env.cr.execute(sql_file.read())
        self.env.invalidate_all()
        self.assertFalse(self.atix.atix_apikey_pen)
        self.assertFalse(self.atix.atix_apikey_usd)
        self.assertFalse(self.atix.is_published)

    # 18. Uninstall hook runs cleanly without errors
    def test_18_uninstall_hook_runs_cleanly(self):
        uninstall_hook(self.env)
        self.assertEqual(self.atix.code, 'none')

    # 19. Logs never contain dummy API keys or full tokens
    def test_19_logs_do_not_contain_secrets(self):
        tx = self._create_transaction(flow='redirect', reference='ATIX-LOG-CHECK')
        secret_token = 'tok_super_secret_987654321'
        auth_resp = self._mock_http_response(
            200,
            [{'Url': f'https://gateway.atix.com.pe/pay?token={secret_token}', 'Token': secret_token}],
        )
        status_resp = self._mock_http_response(
            200,
            [{
                'ResultCode': '00',
                'ReferenceCode': 'REF-LOG-1',
                'TotalAmount': self.amount,
                'Reference': 'ATIX-LOG-CHECK',
            }],
        )
        with self.assertLogs('odoo.addons.payment_atix', level='INFO') as captured:
            with patch(REQUESTS_POST_PATH, return_value=auth_resp):
                tx._get_specific_rendering_values({})
            with patch(REQUESTS_POST_PATH, return_value=status_resp):
                tx._atix_check_status(run_processing=True)

        joined_logs = '\n'.join(captured.output)
        self.assertIn('payment_atix:', joined_logs)
        self.assertNotIn('dummy_pen', joined_logs)
        self.assertNotIn('dummy_usd', joined_logs)
        self.assertNotIn(secret_token, joined_logs)

    # 20. Module update preserves configured API keys (noupdate="1")
    def test_20_module_update_preserves_api_keys(self):
        imd = self.env['ir.model.data'].search([
            ('module', '=', 'payment_atix'),
            ('name', '=', 'payment_provider_atix'),
        ], limit=1)
        self.assertTrue(imd.noupdate)
        self.atix.write({
            'atix_apikey_pen': 'dummy_pen_kept',
            'atix_apikey_usd': 'dummy_usd_kept',
        })
        convert_file(
            self.env,
            'payment_atix',
            'data/payment_provider_data.xml',
            {},
            mode='update',
            noupdate=False,
        )
        self.atix.invalidate_recordset(['atix_apikey_pen', 'atix_apikey_usd'])
        self.assertEqual(self.atix.atix_apikey_pen, 'dummy_pen_kept')
        self.assertEqual(self.atix.atix_apikey_usd, 'dummy_usd_kept')

    # Extra: Manual action access control + pure webhook signature helper
    def test_21_manual_action_access_and_webhook_signature(self):
        tx = self._create_transaction(flow='redirect', reference='ATIX-ACCESS-1')
        portal_user = self.env['res.users'].create({
            'name': 'Non Admin User',
            'login': 'atix_non_admin_test',
            'email': 'nonadmin@example.com',
            'group_ids': [Command.set([self.env.ref('base.group_portal').id])],
        })
        self.env.invalidate_all()
        with self.assertRaises(AccessError):
            tx.with_user(portal_user).action_request_payment_atix_status()

        raw = 'payment.completedTX-00100test_secret_key'.encode('utf-8')
        expected_sig = hashlib.sha256(raw).hexdigest()
        self.assertTrue(
            self.atix._atix_verify_webhook_signature(
                'payment.completed', 'TX-001', '00', 'test_secret_key', expected_sig
            )
        )
        self.assertFalse(
            self.atix._atix_verify_webhook_signature(
                'payment.completed', 'TX-001', '00', 'test_secret_key', 'invalid_sig'
            )
        )
        self.assertFalse(
            self.atix._atix_verify_webhook_signature('', 'TX-001', '00', 'test_secret_key', expected_sig)
        )

    # 22. Commit before _run_processing outside tests, never inside tests or cron
    def test_22_commit_before_run_processing_outside_tests(self):
        # Case A: Inside tests (current_test=True), no commit is performed before _run_processing.
        tx_in_test = self._create_transaction(flow='redirect', reference='ATIX-COMMIT-TEST')
        tx_in_test.with_context(payment_safe_write=True).write({'atix_token': 'tok_commit_test'})
        tx_in_test.with_context(payment_safe_write=True)._set_pending()
        resp_in_test = self._mock_http_response(200, [{
            'ResultCode': '00',
            'ReferenceCode': 'REF-COMMIT-TEST',
            'TotalAmount': self.amount,
            'Reference': 'ATIX-COMMIT-TEST',
        }])
        test_events = []
        orig_record = type(tx_in_test)._record
        orig_run_processing = type(tx_in_test)._run_processing

        def spy_record(rec, *args, **kwargs):
            test_events.append('record')
            return orig_record(rec, *args, **kwargs)

        def spy_run_processing(rec, *args, **kwargs):
            test_events.append('run_processing')
            return orig_run_processing(rec, *args, **kwargs)

        with patch(REQUESTS_POST_PATH, return_value=resp_in_test), \
                patch.object(modules.module, 'current_test', True), \
                patch.object(tx_in_test.env.cr, 'commit', side_effect=lambda: test_events.append('commit')) as mock_commit, \
                patch.object(type(tx_in_test), '_record', spy_record), \
                patch.object(type(tx_in_test), '_run_processing', spy_run_processing):
            tx_in_test._atix_check_status(run_processing=True)

        mock_commit.assert_not_called()
        self.assertEqual(test_events, ['record', 'run_processing'])
        self._atix_process_queued_data(tx_in_test)
        self.assertEqual(tx_in_test.state, 'done')

        # Case B: Outside tests (current_test=False) with run_processing=True,
        # commit() runs strictly after _record() and before _run_processing().
        tx_prod = self._create_transaction(flow='redirect', reference='ATIX-COMMIT-PROD')
        tx_prod.with_context(payment_safe_write=True).write({'atix_token': 'tok_commit_prod'})
        tx_prod.with_context(payment_safe_write=True)._set_pending()
        resp_prod = self._mock_http_response(200, [{
            'ResultCode': '00',
            'ReferenceCode': 'REF-COMMIT-PROD',
            'TotalAmount': self.amount,
            'Reference': 'ATIX-COMMIT-PROD',
        }])
        prod_events = []

        def mock_record(rec, *args, **kwargs):
            prod_events.append('record')

        def mock_run_processing(rec, *args, **kwargs):
            prod_events.append('run_processing')

        with patch(REQUESTS_POST_PATH, return_value=resp_prod), \
                patch.object(modules.module, 'current_test', False), \
                patch.object(tx_prod.env.cr, 'commit', side_effect=lambda: prod_events.append('commit')) as mock_commit, \
                patch.object(type(tx_prod), '_record', mock_record), \
                patch.object(type(tx_prod), '_run_processing', mock_run_processing):
            tx_prod._atix_check_status(run_processing=True)

        mock_commit.assert_called_once()
        self.assertEqual(prod_events, ['record', 'commit', 'run_processing'])

        # Case C: Cron calls with run_processing=False must never commit or run_processing.
        tx_cron = self._create_transaction(flow='redirect', reference='ATIX-COMMIT-CRON')
        tx_cron.with_context(payment_safe_write=True).write({'atix_token': 'tok_commit_cron'})
        tx_cron.with_context(payment_safe_write=True)._set_pending()
        resp_cron = self._mock_http_response(200, [{
            'ResultCode': '00',
            'ReferenceCode': 'REF-COMMIT-CRON',
            'TotalAmount': self.amount,
            'Reference': 'ATIX-COMMIT-CRON',
        }])
        cron_events = []

        with patch(REQUESTS_POST_PATH, return_value=resp_cron), \
                patch.object(modules.module, 'current_test', False), \
                patch.object(tx_cron.env.cr, 'commit', side_effect=lambda: cron_events.append('commit')) as mock_commit, \
                patch.object(type(tx_cron), '_record', lambda rec, *a, **kw: cron_events.append('record')), \
                patch.object(type(tx_cron), '_run_processing', lambda rec, *a, **kw: cron_events.append('run_processing')):
            tx_cron._atix_check_status(run_processing=False)

        mock_commit.assert_not_called()
        self.assertEqual(cron_events, ['record'])


@tagged('post_install', '-at_install')
class TestPaymentAtixController(AtixCommon, PaymentHttpCommon):

    # 13. HTTP return route: valid token, nonexistent token (no 500), finalized transaction
    def test_13_http_return_route(self):
        tx = self._create_transaction(flow='redirect', reference='ATIX-HTTP-1')
        tx.with_context(payment_safe_write=True).write({'atix_token': 'tok_http_valid'})
        tx.with_context(payment_safe_write=True)._set_pending()

        resp_done = self._mock_http_response(200, [{
            'ResultCode': '00',
            'ReferenceCode': 'REF-HTTP-1',
            'TotalAmount': self.amount,
            'Reference': 'ATIX-HTTP-1',
        }])
        with patch(REQUESTS_POST_PATH, return_value=resp_done) as mock_post:
            res = self.url_open('/payment_atix/status/tok_http_valid', allow_redirects=False)
        self.assertIn(res.status_code, (302, 303))
        self.assertTrue(res.headers.get('Location', '').endswith('/payment/status'))
        self.assertEqual(mock_post.call_count, 1)
        tx.invalidate_recordset(['state', 'atix_reference_code'])
        self.assertEqual(tx.state, 'done')
        self.assertEqual(tx.atix_reference_code, 'REF-HTTP-1')

        # Repeated return on finalized transaction does not call ATIX again.
        with patch(REQUESTS_POST_PATH) as mock_post_again:
            res_again = self.url_open('/payment_atix/status/tok_http_valid', allow_redirects=False)
        self.assertIn(res_again.status_code, (302, 303))
        self.assertTrue(res_again.headers.get('Location', '').endswith('/payment/status'))
        mock_post_again.assert_not_called()

        # Unknown token redirects cleanly to /payment/status without 500.
        with patch(REQUESTS_POST_PATH) as mock_post_unknown:
            res_unknown = self.url_open('/payment_atix/status/nonexistent_token_xyz', allow_redirects=False)
        self.assertIn(res_unknown.status_code, (302, 303))
        self.assertTrue(res_unknown.headers.get('Location', '').endswith('/payment/status'))
        mock_post_unknown.assert_not_called()

    # 14. Legacy endpoints must return 404
    def test_14_legacy_routes_return_404(self):
        res_auth = self.url_open('/payment/atix/authenticate', allow_redirects=False)
        self.assertEqual(res_auth.status_code, 404)
        res_update = self.url_open('/payment/atix/update_token', allow_redirects=False)
        self.assertEqual(res_update.status_code, 404)
