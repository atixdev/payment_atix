import logging

from odoo import http
from odoo.http import request

from odoo.addons.payment_atix import const

_logger = logging.getLogger(__name__)


class PaymentAtixController(http.Controller):

    @http.route(
        f'{const.RETURN_ROUTE}/<string:token>',
        type='http',
        auth='public',
        methods=['GET'],
        csrf=False,
        save_session=False,
    )
    def atix_return(self, token, **kwargs):
        """Handle customer return from ATIX and verify payment status server-to-server."""
        clean_token = (token or '').strip()
        if clean_token:
            # Sudo is scoped strictly to lookup the matching ATIX transaction by its gateway token.
            tx = request.env['payment.transaction'].sudo().search(
                [
                    ('provider_code', '=', 'atix'),
                    ('atix_token', '=', clean_token),
                ],
                limit=1,
            )
            if tx and tx.state in ('draft', 'pending'):
                tx._atix_check_status(run_processing=True)
            elif tx:
                _logger.info(
                    "payment_atix: return ignored for finalized tx %s (id=%s, state=%s)",
                    tx.reference,
                    tx.id,
                    tx.state,
                )
            else:
                _logger.info("payment_atix: return received for unknown token")
        return request.redirect('/payment/status')
