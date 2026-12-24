-- Clear ATIX API credentials and unpublish ATIX payment providers on neutralization.
UPDATE payment_provider
   SET atix_apikey_pen = NULL,
       atix_apikey_usd = NULL,
       is_published = FALSE
 WHERE code = 'atix';
