# Part of payment_atix. See LICENSE file for full copyright and licensing details.
# Copyright (c) 2026 Global Bridge Connections S.A.C.

from datetime import timedelta
import json
import logging
from urllib.parse import parse_qs, parse_qsl, urlsplit, urlunsplit

import requests

from odoo import api, fields, models
from odoo.exceptions import AccessError, UserError

from odoo.addons.payment_atix import const

_logger = logging.getLogger(__name__)


class PaymentTransaction(models.Model):
    _inherit = 'payment.transaction'

    atix_token = fields.Char(
        string="ATIX Token",
        readonly=True,
        copy=False,
        index=True,
    )
    atix_reference_code = fields.Char(
        string="ATIX Reference Code",
        readonly=True,
        copy=False,
        index=True,
    )

    # === PAYMENT FLOW METHODS === #

    def _get_specific_rendering_values(self, processing_values):
        """Override of `payment` to authenticate with ATIX and return GET redirect values."""
        if self.provider_code != 'atix':
            return super()._get_specific_rendering_values(processing_values)

        self.ensure_one()
        if self.state in const.FINAL_TX_STATES:
            _logger.info(
                "payment_atix: skipping authentication for finalized tx=%s (ref=%s, state=%s)",
                self.id,
                self.reference,
                self.state,
            )
            return {
                'api_url': '/payment/status',
                'http_method': 'get',
                'url_params': {},
            }

        if self.state == 'pending' and self.atix_token:
            _logger.info(
                "payment_atix: requesting a fresh session for pending tx=%s (ref=%s, env=%s)",
                self.id,
                self.reference,
                self.provider_id._atix_get_env_label(),
            )

        try:
            api_url, url_params, token = self._atix_authenticate()
        except UserError as exc:
            self._set_error(str(exc))
            return {
                'api_url': '/payment/status',
                'http_method': 'get',
                'url_params': {},
            }

        self.write({'atix_token': token})
        self._set_pending()
        return {
            'api_url': api_url,
            'http_method': 'get',
            'url_params': url_params,
        }

    def _atix_authenticate(self):
        """Authenticate the transaction with ATIX and return (api_url, url_params, token)."""
        self.ensure_one()
        currency_code = self.currency_id.name
        env_label = self.provider_id._atix_get_env_label()

        if currency_code not in const.SUPPORTED_CURRENCIES:
            _logger.warning(
                "payment_atix: unsupported currency for tx=%s (ref=%s, currency=%s, env=%s)",
                self.id,
                self.reference,
                currency_code,
                env_label,
            )
            raise UserError(
                self.env._(
                    "Currency %s is not supported by ATIX. Only PEN and USD are supported.",
                    currency_code,
                )
            )

        apikey = self.provider_id._atix_get_apikey(currency_code)
        if not apikey:
            _logger.warning(
                "payment_atix: missing API key for tx=%s (ref=%s, currency=%s, env=%s)",
                self.id,
                self.reference,
                currency_code,
                env_label,
            )
            raise UserError(
                self.env._(
                    "ATIX is not configured for currency %s. Please contact the store administrator.",
                    currency_code,
                )
            )

        data_payload = {
            'totalamount': float(self.currency_id.round(self.amount)),
            'currency': currency_code,
            'reference': self.reference,
            'email': self.partner_email or self.partner_id.email or '',
        }
        request_body = json.dumps({
            'Apikey': apikey,
            'Version': const.API_VERSION,
            'Data': json.dumps(data_payload),
        })
        endpoint_url = self.provider_id._atix_get_authenticate_url()

        try:
            response = requests.post(
                endpoint_url,
                data=request_body,
                headers={'Content-Type': 'text/plain'},
                timeout=const.API_TIMEOUT,
            )
        except requests.exceptions.Timeout:
            _logger.warning(
                "payment_atix: authentication timeout for tx=%s (ref=%s, currency=%s, env=%s)",
                self.id,
                self.reference,
                currency_code,
                env_label,
            )
            raise UserError(
                self.env._(
                    "The ATIX payment gateway did not respond in time. Please try again."
                )
            )
        except requests.exceptions.RequestException:
            _logger.warning(
                "payment_atix: authentication connection error for tx=%s (ref=%s, currency=%s, env=%s)",
                self.id,
                self.reference,
                currency_code,
                env_label,
            )
            raise UserError(
                self.env._(
                    "Could not connect to the ATIX payment gateway. Please try again later."
                )
            )

        if response.status_code != 200:
            _logger.warning(
                "payment_atix: authentication HTTP error for tx=%s (ref=%s, currency=%s, env=%s, http=%s)",
                self.id,
                self.reference,
                currency_code,
                env_label,
                response.status_code,
            )
            raise UserError(
                self.env._(
                    "The ATIX payment gateway returned an unexpected error. Please try again later."
                )
            )

        try:
            payload = response.json()
        except ValueError:
            _logger.warning(
                "payment_atix: non-JSON authentication response for tx=%s (ref=%s, currency=%s, env=%s)",
                self.id,
                self.reference,
                currency_code,
                env_label,
            )
            raise UserError(
                self.env._(
                    "The ATIX payment gateway returned an invalid response. Please try again."
                )
            )

        if isinstance(payload, dict):
            gateway_error = payload.get('Error') or payload.get('Message')
            _logger.warning(
                "payment_atix: unexpected dict response on auth for tx=%s (ref=%s, currency=%s, env=%s)",
                self.id,
                self.reference,
                currency_code,
                env_label,
            )
            raise UserError(
                str(gateway_error).strip()
                if gateway_error
                else self.env._("The ATIX payment gateway returned an unexpected response.")
            )

        if not isinstance(payload, list) or not payload or not isinstance(payload[0], dict):
            _logger.warning(
                "payment_atix: empty or malformed authentication response for tx=%s (ref=%s, currency=%s, env=%s)",
                self.id,
                self.reference,
                currency_code,
                env_label,
            )
            raise UserError(
                self.env._("The ATIX payment gateway returned an unexpected response.")
            )

        item = payload[0]
        raw_url = item.get('Url')
        payment_url = raw_url.strip() if isinstance(raw_url, str) else ''
        if not payment_url:
            gateway_error = item.get('Error') or item.get('Message')
            _logger.warning(
                "payment_atix: missing Url in authentication response for tx=%s (ref=%s, currency=%s, env=%s)",
                self.id,
                self.reference,
                currency_code,
                env_label,
            )
            raise UserError(
                str(gateway_error).strip()
                if gateway_error
                else self.env._("The ATIX payment gateway did not return a payment URL.")
            )

        parsed_url = urlsplit(payment_url)
        if parsed_url.scheme not in ('http', 'https') or not parsed_url.netloc:
            _logger.warning(
                "payment_atix: invalid payment Url format for tx=%s (ref=%s, currency=%s, env=%s)",
                self.id,
                self.reference,
                currency_code,
                env_label,
            )
            raise UserError(
                self.env._("The ATIX payment gateway returned an invalid payment URL.")
            )

        raw_token = item.get('Token')
        token = str(raw_token).strip() if raw_token not in (None, '') else ''
        if not token:
            query_map = parse_qs(parsed_url.query)
            token_values = query_map.get('token') or query_map.get('Token') or []
            token = token_values[0].strip() if token_values else ''
        if not token:
            _logger.warning(
                "payment_atix: missing token in authentication response for tx=%s (ref=%s, currency=%s, env=%s)",
                self.id,
                self.reference,
                currency_code,
                env_label,
            )
            raise UserError(
                self.env._("The ATIX payment gateway did not return a valid payment token.")
            )

        api_url = urlunsplit((parsed_url.scheme, parsed_url.netloc, parsed_url.path, '', ''))
        url_params = dict(parse_qsl(parsed_url.query, keep_blank_values=True))

        _logger.info(
            "payment_atix: authenticated tx=%s (ref=%s, currency=%s, env=%s, http=%s)",
            self.id,
            self.reference,
            currency_code,
            env_label,
            response.status_code,
        )
        return api_url, url_params, token

    # === ODOO 19 PAYMENT PROCESSING HOOKS === #

    def _extract_reference(self, provider_code, payment_data):
        """Override of `payment` to extract the transaction reference from ATIX data."""
        if provider_code != 'atix':
            return super()._extract_reference(provider_code, payment_data)
        return payment_data.get('Reference')

    def _extract_amount_data(self, payment_data):
        """Override of `payment` to extract the amount data from ATIX status payloads.

        ATIX does not return currency in GBCPE_ResultTransaction. When TotalAmount is
        present and numeric, return it alongside the transaction currency so Odoo's
        standard `_validate_amount` verifies it with the currency's rounding.
        Return None when TotalAmount is omitted (or 0 on canceled transactions) to skip
        the standard validation.
        """
        if self.provider_code != 'atix':
            return super()._extract_amount_data(payment_data)

        raw_amount = payment_data.get('TotalAmount')
        if raw_amount is None or (isinstance(raw_amount, str) and not raw_amount.strip()):
            return None

        try:
            amount = float(raw_amount)
        except (TypeError, ValueError):
            # Defer to _apply_updates so an unparseable TotalAmount marks the transaction in error.
            return None

        result_code = str(payment_data.get('ResultCode', '')).strip()
        if result_code == const.RESULT_CODE_CANCELED and amount == 0.0:
            return None

        return {
            'amount': amount,
            'currency_code': self.currency_id.name,
        }

    def _apply_updates(self, payment_data):
        """Override of `payment` to apply ATIX status updates to the transaction."""
        super()._apply_updates(payment_data)
        if self.provider_code != 'atix':
            return

        self.ensure_one()
        if self.state in const.FINAL_TX_STATES:
            _logger.info(
                "payment_atix: ignoring update for finalized tx=%s (ref=%s, state=%s)",
                self.id,
                self.reference,
                self.state,
            )
            return

        result_code = str(payment_data.get('ResultCode', '')).strip()
        remote_reference = payment_data.get('Reference')
        raw_ref_code = payment_data.get('ReferenceCode')
        reference_code = str(raw_ref_code).strip() if raw_ref_code not in (None, '') else ''
        env_label = self.provider_id._atix_get_env_label()

        _logger.info(
            "payment_atix: applying status for tx=%s (ref=%s, currency=%s, env=%s, ResultCode=%s)",
            self.id,
            self.reference,
            self.currency_id.name,
            env_label,
            result_code or 'empty',
        )

        if remote_reference is not None and str(remote_reference).strip() != self.reference:
            warning_message = self.env._(
                "ATIX returned a mismatched reference (%(remote)s) for transaction %(local)s; "
                "the payment was not approved.",
                remote=str(remote_reference).strip(),
                local=self.reference,
            )
            _logger.warning(
                "payment_atix: reference mismatch for tx=%s (expected=%s, received=%s, env=%s)",
                self.id,
                self.reference,
                str(remote_reference).strip(),
                env_label,
            )
            self._atix_post_chatter_warning(warning_message)
            return

        raw_amount = payment_data.get('TotalAmount')
        if raw_amount is not None and (not isinstance(raw_amount, str) or raw_amount.strip()):
            try:
                paid_amount = float(raw_amount)
            except (TypeError, ValueError):
                _logger.warning(
                    "payment_atix: invalid TotalAmount for tx=%s (ref=%s, currency=%s, env=%s)",
                    self.id,
                    self.reference,
                    self.currency_id.name,
                    env_label,
                )
                self._set_error(
                    self.env._("The ATIX payment gateway returned an invalid amount.")
                )
                return

            if (
                result_code == const.RESULT_CODE_APPROVED
                and self.currency_id.compare_amounts(paid_amount, self.amount) != 0
            ):
                _logger.warning(
                    "payment_atix: amount mismatch for tx=%s (ref=%s, currency=%s, env=%s)",
                    self.id,
                    self.reference,
                    self.currency_id.name,
                    env_label,
                )
                self._set_error(
                    self.env._(
                        "The amount reported by ATIX does not match the transaction amount."
                    )
                )
                return

        if result_code == const.RESULT_CODE_APPROVED:
            vals = {}
            if reference_code:
                vals['atix_reference_code'] = reference_code
                vals['provider_reference'] = reference_code
            if vals:
                self.write(vals)
            self._set_done()
        elif result_code == const.RESULT_CODE_CANCELED:
            if reference_code:
                self.write({'atix_reference_code': reference_code})
            self._set_canceled(
                state_message=self.env._("The payment was canceled at the ATIX gateway.")
            )
        else:
            _logger.info(
                "payment_atix: no state change for tx=%s (ref=%s, env=%s, ResultCode=%s)",
                self.id,
                self.reference,
                env_label,
                result_code or 'empty',
            )

    def _atix_post_chatter_warning(self, message):
        """Log a warning message onto linked business documents' chatter when available."""
        self.ensure_one()
        if hasattr(self, '_log_message_on_linked_documents'):
            self._log_message_on_linked_documents(message)
        elif hasattr(self, 'message_post'):
            self.message_post(body=message)

    # === STATUS QUERY, LOCKING, CRON AND MANUAL ACTION === #

    def _atix_fetch_status(self):
        """Query ATIX GBCPE_ResultTransaction and return the parsed dict or {} without writing."""
        self.ensure_one()
        if self.provider_code != 'atix' or not self.atix_token:
            return {}

        endpoint_url = self.provider_id._atix_get_result_url()
        env_label = self.provider_id._atix_get_env_label()
        request_body = json.dumps({'Token': self.atix_token})

        try:
            response = requests.post(
                endpoint_url,
                data=request_body,
                headers={'Content-Type': 'text/plain'},
                timeout=const.API_TIMEOUT,
            )
        except requests.exceptions.Timeout:
            _logger.warning(
                "payment_atix: status query timeout for tx=%s (ref=%s, currency=%s, env=%s)",
                self.id,
                self.reference,
                self.currency_id.name,
                env_label,
            )
            return {}
        except requests.exceptions.RequestException:
            _logger.warning(
                "payment_atix: status query connection error for tx=%s (ref=%s, currency=%s, env=%s)",
                self.id,
                self.reference,
                self.currency_id.name,
                env_label,
            )
            return {}

        if response.status_code != 200:
            _logger.warning(
                "payment_atix: status query HTTP error for tx=%s (ref=%s, currency=%s, env=%s, http=%s)",
                self.id,
                self.reference,
                self.currency_id.name,
                env_label,
                response.status_code,
            )
            return {}

        try:
            payload = response.json()
        except ValueError:
            _logger.warning(
                "payment_atix: non-JSON status response for tx=%s (ref=%s, currency=%s, env=%s)",
                self.id,
                self.reference,
                self.currency_id.name,
                env_label,
            )
            return {}

        if isinstance(payload, list):
            if payload and isinstance(payload[0], dict):
                result = payload[0]
            else:
                _logger.warning(
                    "payment_atix: empty or malformed status list for tx=%s (ref=%s, env=%s)",
                    self.id,
                    self.reference,
                    env_label,
                )
                return {}
        elif isinstance(payload, dict):
            result = payload
        else:
            _logger.warning(
                "payment_atix: unexpected status payload type for tx=%s (ref=%s, env=%s)",
                self.id,
                self.reference,
                env_label,
            )
            return {}

        _logger.info(
            "payment_atix: status fetched for tx=%s (ref=%s, currency=%s, env=%s, http=%s, ResultCode=%s)",
            self.id,
            self.reference,
            self.currency_id.name,
            env_label,
            response.status_code,
            str(result.get('ResultCode', '')).strip() or 'empty',
        )
        return result

    def _atix_try_lock(self):
        """Acquire a non-blocking row lock on the transaction using FOR UPDATE SKIP LOCKED."""
        self.ensure_one()
        self.flush_recordset()
        self.env.cr.execute(
            "SELECT id FROM payment_transaction WHERE id = %s FOR UPDATE SKIP LOCKED",
            [self.id],
        )
        return bool(self.env.cr.fetchone())

    def _atix_check_status(self):
        """Lock, query, and process status for eligible draft/pending ATIX transactions."""
        for tx in self:
            if (
                tx.provider_code != 'atix'
                or not tx.atix_token
                or tx.state in const.FINAL_TX_STATES
            ):
                continue

            if not tx._atix_try_lock():
                _logger.info(
                    "payment_atix: tx=%s (ref=%s) is locked by another worker; skipping",
                    tx.id,
                    tx.reference,
                )
                continue

            tx.invalidate_recordset(
                ['state', 'atix_token', 'atix_reference_code', 'provider_reference']
            )
            if tx.state in const.FINAL_TX_STATES or not tx.atix_token:
                continue

            payment_data = tx._atix_fetch_status()
            if payment_data:
                tx._process('atix', payment_data)

    @api.model
    def _cron_atix_check_pending_transactions(self):
        """Poll ATIX for recent draft/pending transactions without a reference code."""
        cutoff = fields.Datetime.now() - timedelta(hours=const.CRON_LOOKBACK_HOURS)
        transactions = self.search([
            ('provider_code', '=', 'atix'),
            ('state', 'in', list(const.PENDING_TX_STATES)),
            ('atix_token', 'not in', (False, '')),
            ('atix_reference_code', 'in', (False, '')),
            ('create_date', '>=', cutoff),
        ])
        transactions._atix_check_status()

    def action_atix_check_status(self):
        """Manually query ATIX status for selected transactions (system admins only)."""
        if not self.env.user.has_group('base.group_system'):
            raise AccessError(
                self.env._(
                    "Only system administrators can manually query ATIX transaction status."
                )
            )
        self._atix_check_status()
