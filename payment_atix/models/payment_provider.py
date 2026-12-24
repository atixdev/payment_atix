# Part of payment_atix. See LICENSE file for full copyright and licensing details.
# Copyright (c) 2026 Global Bridge Connections S.A.C.

import hashlib
import hmac

from odoo import api, fields, models

from odoo.addons.payment_atix import const


class PaymentProvider(models.Model):
    _inherit = 'payment.provider'

    code = fields.Selection(
        selection_add=[('atix', 'ATIX')],
        ondelete={'atix': 'set default'},
    )
    atix_apikey_pen = fields.Char(
        string="API Key (PEN)",
        groups='base.group_system',
        copy=False,
        help="ATIX API key used for transactions in Peruvian Soles (PEN).",
    )
    atix_apikey_usd = fields.Char(
        string="API Key (USD)",
        groups='base.group_system',
        copy=False,
        help="ATIX API key used for transactions in US Dollars (USD).",
    )
    payment_atix_return_url = fields.Char(
        string="Return URL",
        compute='_compute_payment_atix_return_url',
        help=(
            "Return URL to register in the ATIX merchant dashboard for both approved and "
            "rejected payment redirects."
        ),
    )

    # === COMPUTE METHODS === #

    @api.depends('code', 'website_id')
    def _compute_payment_atix_return_url(self):
        for provider in self:
            if provider.code == 'atix':
                base_url = (provider.get_base_url() or '').rstrip('/')
                provider.payment_atix_return_url = (
                    f'{base_url}{const.RETURN_URL_PATH}/{const.RETURN_URL_PLACEHOLDER}'
                )
            else:
                provider.payment_atix_return_url = False

    # === BUSINESS METHODS === #

    def _get_supported_currencies(self):
        """Override of `payment` to restrict ATIX to PEN and USD."""
        supported_currencies = super()._get_supported_currencies()
        if self.code == 'atix':
            supported_currencies = supported_currencies.filtered(
                lambda c: c.name in const.SUPPORTED_CURRENCIES
            )
        return supported_currencies

    def _get_default_payment_method_codes(self):
        """Override of `payment` to return the default payment method codes for ATIX."""
        self.ensure_one()
        if self.code != 'atix':
            return super()._get_default_payment_method_codes()
        return const.DEFAULT_PAYMENT_METHOD_CODES

    def _get_redirect_form_view(self, is_validation=False):
        """Override of `payment` to fall back to the ATIX redirect form template."""
        self.ensure_one()
        if self.code == 'atix' and not self.redirect_form_view_id:
            return self.env.ref('payment_atix.redirect_form')
        return super()._get_redirect_form_view(is_validation=is_validation)

    def _atix_get_env_label(self):
        """Return the environment label ('sandbox' or 'producción') used in logs."""
        self.ensure_one()
        return 'sandbox' if self.state == 'test' else 'producción'

    def _atix_get_endpoint(self, operation):
        """Return the ATIX gateway endpoint for the given operation and provider state."""
        self.ensure_one()
        env_key = 'test' if self.state == 'test' else 'enabled'
        return const.ENDPOINTS[env_key][operation]

    def _atix_get_authenticate_url(self):
        """Return the ATIX authentication endpoint URL."""
        self.ensure_one()
        return self._atix_get_endpoint('authenticate')

    def _atix_get_result_url(self):
        """Return the ATIX transaction status query endpoint URL."""
        self.ensure_one()
        return self._atix_get_endpoint('result')

    def _atix_get_apikey(self, currency_code):
        """Return the configured ATIX API key for the given ISO currency code.

        Uses sudo() solely to read the system-restricted API key server-side during
        public/portal checkout; the key is never returned to the browser.
        """
        self.ensure_one()
        provider_sudo = self.sudo()
        if currency_code == 'PEN':
            return (provider_sudo.atix_apikey_pen or '').strip()
        if currency_code == 'USD':
            return (provider_sudo.atix_apikey_usd or '').strip()
        return ''

    @staticmethod
    def _atix_verify_webhook_signature(
        event, reference, result_transaction_code, security_key, signature
    ):
        """Verify an ATIX webhook SHA-256 signature in constant time.

        No webhook route is exposed in this release; this pure helper is provided
        for future activation.
        """
        if not all((event, reference, result_transaction_code, security_key, signature)):
            return False
        payload = f'{event}{reference}{result_transaction_code}{security_key}'.encode('utf-8')
        expected = hashlib.sha256(payload).hexdigest()
        return hmac.compare_digest(expected.lower(), str(signature).strip().lower())
