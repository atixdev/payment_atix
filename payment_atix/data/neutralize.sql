-- Disable ATIX payment providers and clear API keys on database neutralization.
UPDATE payment_provider
   SET atix_apikey_pen = NULL,
       atix_apikey_usd = NULL,
       is_published = FALSE,
       state = 'disabled'
 WHERE code = 'atix';
