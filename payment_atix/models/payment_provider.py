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
    )
    atix_apikey_usd = fields.Char(
        string="API Key (USD)",
        groups='base.group_system',
        copy=False,
    )
    payment_atix_return_url = fields.Char(
        string="ATIX Return URL",
        compute='_compute_payment_atix_return_url',
        help="Copy this URL into the approved and rejected redirect URL fields in the ATIX dashboard.",
    )

    @api.model_create_multi
    def create(self, vals_list):
        providers = super().create(vals_list)
        if not self.env.context.get('atix_skip_ensure_payment_method'):
            providers.filtered(lambda p: p.code == 'atix')._ensure_atix_payment_method()
        return providers

    def copy(self, default=None):
        copied_providers = super(
            PaymentProvider,
            self.with_context(atix_skip_ensure_payment_method=True),
        ).copy(default=default).with_env(self.env)
        copied_providers.filtered(lambda p: p.code == 'atix')._ensure_atix_payment_method()
        return copied_providers

    @api.depends('code', 'website_id', 'website_id.domain')
    def _compute_payment_atix_return_url(self):
        for provider in self:
            if provider.code == 'atix':
                base_url = (provider.get_base_url() or '').rstrip('/')
                provider.payment_atix_return_url = (
                    f"{base_url}{const.RETURN_ROUTE}/{const.RETURN_TOKEN_PLACEHOLDER}"
                )
            else:
                provider.payment_atix_return_url = False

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
        default_codes = super()._get_default_payment_method_codes()
        if self.code != 'atix':
            return default_codes
        return const.DEFAULT_PAYMENT_METHOD_CODES

    def _get_redirect_form_view(self, is_validation=False):
        """Override of `payment` to use Odoo 20's generic redirect form for ATIX."""
        self.ensure_one()
        if self.code == 'atix':
            return self.redirect_form_view_id or self.env.ref('payment.generic_redirect_form')
        return super()._get_redirect_form_view(is_validation=is_validation)

    def _ensure_atix_payment_method(self):
        """Ensure every ATIX provider owns its dedicated 'card' payment method in Odoo 20."""
        # Sudo is needed during provider setup/installation to create the provider's own card method.
        PaymentMethod = self.env['payment.method'].sudo().with_context(active_test=False)
        if 'provider_id' not in PaymentMethod._fields:
            return
        template_pm = self.env.ref('payment.payment_method_card', raise_if_not_found=False)
        if template_pm:
            template_pm = template_pm.sudo()
        else:
            template_pm = PaymentMethod.search([('code', '=', 'card')], limit=1)
        for provider in self.sudo().filtered(lambda p: p.code == 'atix'):
            existing = PaymentMethod.search([
                ('provider_id', '=', provider.id),
                ('code', '=', 'card'),
            ], limit=1)
            if existing:
                continue
            vals = {
                'name': template_pm.name if template_pm else 'Card',
                'code': 'card',
                'provider_id': provider.id,
                'active': True,
            }
            if template_pm and 'image' in PaymentMethod._fields and template_pm.image:
                vals['image'] = template_pm.image
            if template_pm and 'sequence' in PaymentMethod._fields:
                vals['sequence'] = template_pm.sequence
            PaymentMethod.create(vals)

    def _atix_get_env_label(self):
        """Return a human-readable environment label for logs."""
        self.ensure_one()
        return 'producción' if self.is_live else 'sandbox'

    def _atix_get_api_base_url(self):
        """Return the ATIX base API URL matching the provider's live/sandbox setting."""
        self.ensure_one()
        return const.LIVE_BASE_URL if self.is_live else const.SANDBOX_BASE_URL

    def _atix_get_authenticate_url(self):
        """Return the ATIX session authentication endpoint URL."""
        self.ensure_one()
        return f"{self._atix_get_api_base_url()}/{const.AUTHENTICATE_ENDPOINT}"

    def _atix_get_result_url(self):
        """Return the ATIX transaction status query endpoint URL."""
        self.ensure_one()
        return f"{self._atix_get_api_base_url()}/{const.RESULT_ENDPOINT}"

    def _atix_get_api_key(self, currency_code):
        """Return the configured ATIX API key for the requested currency code."""
        self.ensure_one()
        # Sudo is strictly scoped here to read system-only API keys for server-to-server calls.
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
        """Pure helper to verify an ATIX webhook signature using constant-time comparison."""
        if not all([event, reference, result_transaction_code, security_key, signature]):
            return False
        raw_payload = f"{event}{reference}{result_transaction_code}{security_key}".encode('utf-8')
        expected = hashlib.sha256(raw_payload).hexdigest()
        return hmac.compare_digest(expected, str(signature).strip().lower())
