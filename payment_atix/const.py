# Constants for the ATIX payment provider integration.

SUPPORTED_CURRENCIES = ('PEN', 'USD')

DEFAULT_PAYMENT_METHOD_CODES = {'card'}

API_VERSION = 'V1.1'
API_TIMEOUT = 30

SANDBOX_BASE_URL = 'https://gateway.atix.com.pe/PaymentGatewayJWS_Sandbox/Service1.svc'
LIVE_BASE_URL = 'https://gateway.atix.com.pe/PaymentGatewayJWS/Service1.svc'

AUTHENTICATE_ENDPOINT = 'GBCPE_AuthenticateUser'
RESULT_ENDPOINT = 'GBCPE_ResultTransaction'

RETURN_ROUTE = '/payment_atix/status'
RETURN_TOKEN_PLACEHOLDER = '{{{tokenid}}}'

RESULT_CODE_DONE = '00'
RESULT_CODE_CANCELED = '-99'

CRON_LOOKBACK_HOURS = 6
