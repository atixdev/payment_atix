# Part of payment_atix. See LICENSE file for full copyright and licensing details.
# Copyright (c) 2026 Global Bridge Connections S.A.C.

# Currencies supported by the ATIX payment gateway.
SUPPORTED_CURRENCIES = ('PEN', 'USD')

# Shared Odoo payment method codes linked to ATIX by default.
DEFAULT_PAYMENT_METHOD_CODES = {'card'}

# ATIX API protocol parameters.
API_VERSION = 'V1.1'
API_TIMEOUT = 30

# Return route path and ATIX placeholder replaced with the transaction token.
RETURN_URL_PATH = '/payment_atix/status'
RETURN_URL_PLACEHOLDER = '{{{tokenid}}}'

# ATIX gateway endpoints grouped by Odoo provider state ('test' = Sandbox, 'enabled' = Production).
ENDPOINTS = {
    'test': {
        'authenticate': (
            'https://gateway.atix.com.pe/PaymentGatewayJWS_Sandbox/'
            'Service1.svc/GBCPE_AuthenticateUser'
        ),
        'result': (
            'https://gateway.atix.com.pe/PaymentGatewayJWS_Sandbox/'
            'Service1.svc/GBCPE_ResultTransaction'
        ),
    },
    'enabled': {
        'authenticate': (
            'https://gateway.atix.com.pe/PaymentGatewayJWS/'
            'Service1.svc/GBCPE_AuthenticateUser'
        ),
        'result': (
            'https://gateway.atix.com.pe/PaymentGatewayJWS/'
            'Service1.svc/GBCPE_ResultTransaction'
        ),
    },
}

# ATIX result codes returned by GBCPE_ResultTransaction.
RESULT_CODE_APPROVED = '00'
RESULT_CODE_CANCELED = '-99'

# Transaction states and cron reconciliation window.
PENDING_TX_STATES = ('draft', 'pending')
FINAL_TX_STATES = ('done', 'cancel', 'error')
CRON_LOOKBACK_HOURS = 6
