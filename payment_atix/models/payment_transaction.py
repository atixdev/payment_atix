from datetime import timedelta
import json
import logging
from urllib.parse import parse_qsl, urlsplit, urlunsplit

import requests

from odoo import _, api, fields, models, modules
from odoo.exceptions import AccessError, UserError
from odoo.tools import SQL

from odoo.addons.payment_atix import const

_logger = logging.getLogger(__name__)


class PaymentTransaction(models.Model):
    _inherit = 'payment.transaction'

    atix_token = fields.Char(
        string="ATIX Token",
        readonly=True,
        copy=False,
        index='btree_not_null',
    )
    atix_reference_code = fields.Char(
        string="ATIX Reference Code",
        readonly=True,
        copy=False,
    )

    def _get_specific_rendering_values(self, processing_values):
        """Override of `payment` to create an ATIX payment session server-side."""
        res = super()._get_specific_rendering_values(processing_values)
        if self.provider_code != 'atix':
            return res

        fallback_redirect = {
            'api_url': '/payment/status',
            'http_method': 'get',
            'url_params': {},
        }

        if self.state in ('done', 'cancel', 'error'):
            _logger.warning(
                "payment_atix: render skipped for finalized tx %s (id=%s, state=%s)",
                self.reference,
                self.id,
                self.state,
            )
            return fallback_redirect

        # Do not create a new ATIX session if this pending transaction already has a token,
        # preventing token overwrite and potential duplicate charges.
        if self.state == 'pending' and self.atix_token:
            _logger.warning(
                "payment_atix: tx %s already pending with token; skipping re-authentication "
                "(id=%s, currency=%s, env=%s)",
                self.reference,
                self.id,
                self.currency_id.name,
                self.provider_id._atix_get_env_label(),
            )
            return fallback_redirect

        currency_code = self.currency_id.name
        if currency_code not in const.SUPPORTED_CURRENCIES:
            msg = _("Currency %s is not supported by ATIX.", currency_code)
            _logger.warning(
                "payment_atix: unsupported currency for tx %s (id=%s, currency=%s, env=%s)",
                self.reference,
                self.id,
                currency_code,
                self.provider_id._atix_get_env_label(),
            )
            self.with_context(payment_safe_write=True)._set_error(msg)
            return fallback_redirect

        api_key = self.provider_id._atix_get_api_key(currency_code)
        if not api_key:
            msg = _("ATIX API key is not configured for currency %s.", currency_code)
            _logger.warning(
                "payment_atix: missing API key for tx %s (id=%s, currency=%s, env=%s)",
                self.reference,
                self.id,
                currency_code,
                self.provider_id._atix_get_env_label(),
            )
            self.with_context(payment_safe_write=True)._set_error(msg)
            return fallback_redirect

        try:
            action_url, url_params, token = self._atix_authenticate(api_key, currency_code)
        except UserError as err:
            self.with_context(payment_safe_write=True)._set_error(str(err))
            return fallback_redirect

        self.with_context(payment_safe_write=True).write({'atix_token': token})
        self.with_context(payment_safe_write=True)._set_pending()
        _logger.info(
            "payment_atix: session initialized for tx %s (id=%s, currency=%s, env=%s)",
            self.reference,
            self.id,
            currency_code,
            self.provider_id._atix_get_env_label(),
        )
        return {
            'api_url': action_url,
            'http_method': 'get',
            'url_params': url_params,
        }

    def _atix_authenticate(self, api_key, currency_code):
        """Authenticate against ATIX and return (action_url, url_params, token)."""
        self.ensure_one()
        url = self.provider_id._atix_get_authenticate_url()
        env_label = self.provider_id._atix_get_env_label()

        inner_data = {
            'totalamount': self.currency_id.round(self.amount),
            'currency': currency_code,
            'reference': self.reference,
            'email': self.partner_email or self.partner_id.email or '',
        }
        payload = {
            'Apikey': api_key,
            'Version': const.API_VERSION,
            'Data': json.dumps(inner_data),
        }

        try:
            response = requests.post(
                url,
                headers={'Content-Type': 'text/plain'},
                data=json.dumps(payload),
                timeout=const.API_TIMEOUT,
            )
        except requests.exceptions.Timeout:
            _logger.warning(
                "payment_atix: authenticate timeout for tx %s (id=%s, currency=%s, env=%s)",
                self.reference,
                self.id,
                currency_code,
                env_label,
            )
            raise UserError(
                _("Could not connect to ATIX: the request timed out. Please try again later.")
            )
        except requests.exceptions.RequestException:
            _logger.warning(
                "payment_atix: authenticate connection error for tx %s (id=%s, currency=%s, env=%s)",
                self.reference,
                self.id,
                currency_code,
                env_label,
            )
            raise UserError(
                _("Could not connect to the ATIX payment gateway. Please try again later.")
            )

        if response.status_code != 200:
            _logger.warning(
                "payment_atix: authenticate HTTP error for tx %s (id=%s, currency=%s, env=%s, http=%s)",
                self.reference,
                self.id,
                currency_code,
                env_label,
                response.status_code,
            )
            raise UserError(
                _("The ATIX payment gateway returned an unexpected error. Please try again later.")
            )

        try:
            body = response.json()
        except ValueError:
            _logger.warning(
                "payment_atix: authenticate non-JSON response for tx %s (id=%s, currency=%s, env=%s, http=%s)",
                self.reference,
                self.id,
                currency_code,
                env_label,
                response.status_code,
            )
            raise UserError(
                _("Invalid response received from the ATIX payment gateway.")
            )

        if not isinstance(body, list) or not body or not isinstance(body[0], dict):
            _logger.warning(
                "payment_atix: authenticate unexpected payload format for tx %s (id=%s, currency=%s, env=%s)",
                self.reference,
                self.id,
                currency_code,
                env_label,
            )
            raise UserError(
                _("Unexpected response format received from the ATIX payment gateway.")
            )

        item = body[0]
        payment_url = (item.get('Url') or '').strip() if isinstance(item.get('Url'), str) else ''
        if not payment_url:
            gateway_msg = item.get('Error') or item.get('Message') or ''
            if not isinstance(gateway_msg, str):
                gateway_msg = ''
            gateway_msg = gateway_msg.strip()
            if api_key and api_key in gateway_msg:
                gateway_msg = ''
            _logger.warning(
                "payment_atix: authenticate missing Url for tx %s (id=%s, currency=%s, env=%s)",
                self.reference,
                self.id,
                currency_code,
                env_label,
            )
            raise UserError(
                gateway_msg or _("ATIX did not return a payment URL. Please try again later.")
            )

        parsed = urlsplit(payment_url)
        if parsed.scheme not in ('http', 'https') or not parsed.netloc:
            _logger.warning(
                "payment_atix: authenticate invalid Url for tx %s (id=%s, currency=%s, env=%s)",
                self.reference,
                self.id,
                currency_code,
                env_label,
            )
            raise UserError(
                _("ATIX returned an invalid payment URL. Please try again later.")
            )

        url_params = dict(parse_qsl(parsed.query, keep_blank_values=True))
        raw_token = item.get('Token')
        token = (
            raw_token.strip()
            if isinstance(raw_token, str) and raw_token.strip()
            else (url_params.get('token') or '').strip()
        )
        if not token:
            _logger.warning(
                "payment_atix: authenticate missing token for tx %s (id=%s, currency=%s, env=%s)",
                self.reference,
                self.id,
                currency_code,
                env_label,
            )
            raise UserError(
                _("ATIX did not return a payment token. Please try again later.")
            )

        action_url = urlunsplit((parsed.scheme, parsed.netloc, parsed.path, '', ''))
        return action_url, url_params, token

    def _atix_fetch_status(self):
        """Query ATIX for the transaction result without modifying database state."""
        self.ensure_one()
        if self.provider_code != 'atix' or not self.atix_token:
            return {}

        url = self.provider_id._atix_get_result_url()
        env_label = self.provider_id._atix_get_env_label()

        try:
            response = requests.post(
                url,
                headers={'Content-Type': 'text/plain'},
                data=json.dumps({'Token': self.atix_token}),
                timeout=const.API_TIMEOUT,
            )
        except requests.exceptions.Timeout:
            _logger.warning(
                "payment_atix: result query timeout for tx %s (id=%s, currency=%s, env=%s)",
                self.reference,
                self.id,
                self.currency_id.name,
                env_label,
            )
            return {}
        except requests.exceptions.RequestException:
            _logger.warning(
                "payment_atix: result query connection error for tx %s (id=%s, currency=%s, env=%s)",
                self.reference,
                self.id,
                self.currency_id.name,
                env_label,
            )
            return {}

        if response.status_code != 200:
            _logger.warning(
                "payment_atix: result query HTTP error for tx %s (id=%s, currency=%s, env=%s, http=%s)",
                self.reference,
                self.id,
                self.currency_id.name,
                env_label,
                response.status_code,
            )
            return {}

        try:
            body = response.json()
        except ValueError:
            _logger.warning(
                "payment_atix: result query non-JSON response for tx %s (id=%s, currency=%s, env=%s, http=%s)",
                self.reference,
                self.id,
                self.currency_id.name,
                env_label,
                response.status_code,
            )
            return {}

        if isinstance(body, list):
            if not body or not isinstance(body[0], dict):
                return {}
            data = body[0]
        elif isinstance(body, dict):
            data = body
        else:
            return {}

        _logger.info(
            "payment_atix: result received for tx %s (id=%s, currency=%s, env=%s, result_code=%s)",
            self.reference,
            self.id,
            self.currency_id.name,
            env_label,
            data.get('ResultCode'),
        )
        return dict(data)

    def _atix_lock_for_update(self):
        """Acquire a non-blocking row lock on this transaction to prevent concurrent processing."""
        self.ensure_one()
        self.env.cr.execute(
            SQL(
                "SELECT id FROM %s WHERE id = %s FOR UPDATE SKIP LOCKED",
                SQL.identifier(self._table),
                self.id,
            )
        )
        return bool(self.env.cr.fetchone())

    def _atix_check_status(self, run_processing=False):
        """Fetch ATIX status for pending/draft ATIX transactions and record updates."""
        for tx in self:
            if tx.provider_code != 'atix' or not tx.atix_token or tx.state not in ('draft', 'pending'):
                continue
            if not tx._atix_lock_for_update():
                _logger.info(
                    "payment_atix: skipping locked tx %s (id=%s)",
                    tx.reference,
                    tx.id,
                )
                continue
            tx.invalidate_recordset(['state', 'atix_token', 'atix_reference_code'])
            if tx.state not in ('draft', 'pending') or not tx.atix_token:
                continue

            data = tx._atix_fetch_status()
            if not data:
                continue

            result_code = str(data.get('ResultCode') or '').strip()
            if result_code not in (const.RESULT_CODE_DONE, const.RESULT_CODE_CANCELED):
                _logger.info(
                    "payment_atix: tx %s unchanged (id=%s, currency=%s, env=%s, result_code=%s)",
                    tx.reference,
                    tx.id,
                    tx.currency_id.name,
                    tx.provider_id._atix_get_env_label(),
                    result_code or 'empty',
                )
                continue

            payment_data = {
                **data,
                'reference': tx.reference,
                'token': tx.atix_token,
            }
            tx._record(payment_data)
            if run_processing:
                if not modules.module.current_test:
                    # Commit payment.data and release the row lock before _run_processing()
                    # opens a separate cursor using FOR UPDATE SKIP LOCKED.
                    self.env.cr.commit()
                tx._run_processing()

    @api.model
    def _extract_reference(self, provider_code, payment_data):
        """Override of `payment` to extract the Odoo transaction reference from ATIX data."""
        if provider_code != 'atix':
            return super()._extract_reference(provider_code, payment_data)
        return payment_data.get('reference')

    def _extract_amount_data(self, payment_data):
        """Override of `payment` to extract amount data when ATIX reports TotalAmount on approval."""
        if self.provider_code != 'atix':
            return super()._extract_amount_data(payment_data)
        result_code = str(payment_data.get('ResultCode') or '').strip()
        if result_code != const.RESULT_CODE_DONE:
            return None
        total_amount = payment_data.get('TotalAmount')
        if total_amount in (None, '', False):
            return None
        try:
            amount = float(total_amount)
        except (TypeError, ValueError):
            return {
                'amount': -1.0,
                'currency_code': self.currency_id.name,
            }
        return {
            'amount': amount,
            'currency_code': self.currency_id.name,
        }

    def _apply_updates(self, payment_data):
        """Override of `payment` to update the transaction based on ATIX result data."""
        if self.provider_code != 'atix':
            return super()._apply_updates(payment_data)

        self.ensure_one()
        if self.state in ('done', 'cancel', 'error'):
            _logger.info(
                "payment_atix: ignoring update for finalized tx %s (id=%s, state=%s)",
                self.reference,
                self.id,
                self.state,
            )
            return

        result_code = str(payment_data.get('ResultCode') or '').strip()
        raw_ref_code = payment_data.get('ReferenceCode')
        reference_code = raw_ref_code.strip() if isinstance(raw_ref_code, str) and raw_ref_code.strip() else False
        env_label = self.provider_id._atix_get_env_label()

        atix_reference = payment_data.get('Reference')
        if atix_reference not in (None, '', False) and str(atix_reference).strip() != self.reference:
            _logger.warning(
                "payment_atix: reference mismatch for tx %s (id=%s, currency=%s, env=%s, result_code=%s)",
                self.reference,
                self.id,
                self.currency_id.name,
                env_label,
                result_code,
            )
            mismatch_msg = _(
                "ATIX returned a mismatched transaction reference; the payment was not approved."
            )
            self._log_message_on_linked_documents(mismatch_msg)
            if hasattr(self, 'message_post'):
                self.message_post(body=mismatch_msg)
            return

        if result_code == const.RESULT_CODE_DONE:
            total_amount = payment_data.get('TotalAmount')
            if total_amount not in (None, '', False):
                try:
                    parsed_amount = float(total_amount)
                except (TypeError, ValueError):
                    _logger.warning(
                        "payment_atix: invalid TotalAmount for tx %s (id=%s, currency=%s, env=%s)",
                        self.reference,
                        self.id,
                        self.currency_id.name,
                        env_label,
                    )
                    self.with_context(payment_safe_write=True)._set_error(
                        _("ATIX returned an invalid transaction amount.")
                    )
                    return
                if self.currency_id.compare_amounts(parsed_amount, self.amount) != 0:
                    _logger.warning(
                        "payment_atix: amount mismatch for tx %s (id=%s, currency=%s, env=%s)",
                        self.reference,
                        self.id,
                        self.currency_id.name,
                        env_label,
                    )
                    self.with_context(payment_safe_write=True)._set_error(
                        _("The amount returned by ATIX does not match the transaction amount.")
                    )
                    return

            vals = {}
            if reference_code:
                vals['atix_reference_code'] = reference_code
                vals['provider_reference'] = reference_code
            if vals:
                self.with_context(payment_safe_write=True).write(vals)
            self.with_context(payment_safe_write=True)._set_done()
            _logger.info(
                "payment_atix: tx %s marked done (id=%s, currency=%s, env=%s, result_code=%s)",
                self.reference,
                self.id,
                self.currency_id.name,
                env_label,
                result_code,
            )
        elif result_code == const.RESULT_CODE_CANCELED:
            vals = {}
            if reference_code:
                vals['atix_reference_code'] = reference_code
                vals['provider_reference'] = reference_code
            if vals:
                self.with_context(payment_safe_write=True).write(vals)
            self.with_context(payment_safe_write=True)._set_canceled(
                state_message=_("Transaction canceled by ATIX.")
            )
            _logger.info(
                "payment_atix: tx %s marked canceled (id=%s, currency=%s, env=%s, result_code=%s)",
                self.reference,
                self.id,
                self.currency_id.name,
                env_label,
                result_code,
            )
        else:
            _logger.info(
                "payment_atix: tx %s unchanged (id=%s, currency=%s, env=%s, result_code=%s)",
                self.reference,
                self.id,
                self.currency_id.name,
                env_label,
                result_code or 'empty',
            )

    def action_request_payment_atix_status(self):
        """Manually query ATIX transaction status and process immediately (admins only)."""
        if not self.env.user.has_group('base.group_system'):
            raise AccessError(_("Only System Administrators can manually query ATIX status."))
        self._atix_check_status(run_processing=True)

    @api.model
    def _cron_request_payment_atix_status(self):
        """Poll ATIX for pending/draft transactions created within the last 6 hours."""
        cutoff = self.env.cr.now() - timedelta(hours=const.CRON_LOOKBACK_HOURS)
        # Sudo is required for the scheduled job to inspect pending ATIX transactions across companies.
        txs = self.sudo().search([
            ('provider_code', '=', 'atix'),
            ('state', 'in', ('draft', 'pending')),
            ('atix_token', '!=', False),
            ('atix_reference_code', '=', False),
            ('create_date', '>=', cutoff),
        ])
        txs._atix_check_status(run_processing=False)
