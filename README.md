# Payment Provider: ATIX (`payment_atix`)

Official ATIX payment provider module for **Odoo 20.0** (`20.0.1.0.0`).

Accept online card payments in Peruvian Soles (**PEN**) and US Dollars (**USD**) in Odoo Website eCommerce, customer portal invoices, and payment links using Odoo's standard redirect checkout flow.

## Features

- Standard Odoo 20 redirect flow using `payment.generic_redirect_form` (no custom JavaScript and no external browser scripts).
- Multi-currency support for **PEN** and **USD**, with independent API keys per currency (you may configure one or both).
- Sandbox (test) and Production (live) environments controlled by Odoo 20's `is_live` toggle.
- Server-to-server status verification against the ATIX API on customer return (`GET /payment_atix/status/<token>`).
- Automatic background reconciliation via scheduled action every 2 minutes for pending transactions created within the last 6 hours.
- Manual status check server action available to System Administrators on payment transactions.
- Database neutralization support (`data/neutralize.sql`) that clears API keys and unpublishes ATIX providers.

## Requirements

- **Odoo 20.0** (Community or Enterprise, on-premise or Odoo.sh) with `payment` and `website_sale` modules.
- An active **ATIX merchant account** with API credentials (API Key for PEN and/or API Key for USD).
- Access to the ATIX Merchant Dashboard (`dashboard.atix.com.pe`) to configure the return URLs.

### Data sent to ATIX

When initiating a payment session, the Odoo server sends the following fields to the ATIX gateway:

- Transaction amount (`totalamount`)
- Currency code (`PEN` or `USD`)
- Odoo transaction reference (`reference`)
- Customer email (`email`)

API keys are never sent to the customer's browser.

## Installation

1. Copy the `payment_atix/` directory into your Odoo 20.0 custom addons path.
2. Restart the Odoo server.
3. Activate Developer Mode, go to **Apps**, click **Update Apps List**, search for **Proveedor de pago: ATIX** (`payment_atix`), and install the module.

## Configuration

1. Go to **Accounting / Invoicing -> Configuration -> Payment Providers** (or **Website -> Configuration -> Payment Providers**) and open **ATIX**.
2. Enter your **API Key (PEN)** and/or **API Key (USD)** in the Credentials tab (visible only to System Administrators).
3. Set the **Live Mode** (`is_live`) toggle:
   - Disabled (`False`): **Sandbox** environment for testing.
   - Enabled (`True`): **Production** environment for live payments.
4. Copy the read-only **Return URL** displayed on the provider form:
   ```text
   https://<your-odoo-domain>/payment_atix/status/{{{tokenid}}}
   ```
5. In the ATIX Merchant Dashboard (`dashboard.atix.com.pe`), paste this exact URL into both the **Approved Redirect URL** and **Rejected/Canceled Redirect URL** fields (ATIX replaces `{{{tokenid}}}` with the payment token upon redirect).
6. Publish the provider on your website and verify the **Card** payment method is enabled.

## Testing in Sandbox Mode

1. Leave **Live Mode** disabled (`is_live = False`) and configure your ATIX Sandbox API key(s).
2. Perform a test checkout in PEN or USD from the Website shop, an invoice payment link, or the customer portal.
3. Complete or cancel the payment on the ATIX Sandbox page.
4. You will be redirected back to Odoo (`/payment_atix/status/<token>` -> `/payment/status`), where Odoo verifies the final status server-to-server with ATIX and updates the transaction automatically.

## Support

For technical support or inquiries, contact [soporte@atix.com.pe](mailto:soporte@atix.com.pe).

## License

This module is licensed under the **Odoo Proprietary License v1.0 (OPL-1)**. See [LICENSE](LICENSE) for details.
