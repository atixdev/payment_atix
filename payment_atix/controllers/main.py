# Part of payment_atix. See LICENSE file for full copyright and licensing details.
# Copyright (c) 2026 Global Bridge Connections S.A.C.

import logging

from odoo import http
from odoo.http import request

from odoo.addons.payment_atix import const

_logger = logging.getLogger(__name__)


class AtixController(http.Controller):

    @http.route(
        '/payment_atix/status/<string:token>',
        type='http',
        auth='public',
        methods=['GET'],
        csrf=False,
        save_session=False,
    )
    def atix_return_from_checkout(self, token, **kwargs):
        """Handle the browser redirect back from ATIX.

        Never trusts URL parameters for transaction status; instead queries
        GBCPE_ResultTransaction from the server and always redirects to /payment/status.
        """
        clean_token = (token or '').strip()
        if clean_token:
            # Public return route from ATIX: sudo() is strictly scoped to locating
            # the ATIX transaction by token and triggering server-side verification.
            tx = request.env['payment.transaction'].sudo().search(
                [
                    ('provider_code', '=', 'atix'),
                    ('atix_token', '=', clean_token),
                ],
                limit=1,
            )
            if tx and tx.state not in const.FINAL_TX_STATES:
                tx._atix_check_status()
            elif not tx:
                _logger.info("payment_atix: return received for unknown token")

        return request.redirect('/payment/status')
