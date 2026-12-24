# Proveedor de pago: ATIX (`payment_atix`)

Payment provider integration for **Odoo 19.0** (`19.0.1.0.0`) that enables online payments in **PEN** (Peruvian Soles) and **USD** (US Dollars) using the **ATIX** payment gateway through Odoo's standard redirect flow.

## Features

- Standard Odoo 19 online redirect checkout flow (no custom JavaScript or third-party browser scripts).
- Multi-currency API key configuration supporting **PEN**, **USD**, or both independently.
- Sandbox (**Test Mode**) and Production (**Enabled**) environments controlled by Odoo's native provider state.
- Server-side payment verification against ATIX before confirming any transaction, with amount and reference validation.
- Idempotent processing with database row locking (`FOR UPDATE SKIP LOCKED`) to prevent concurrent race conditions.
- Automatic background reconciliation cron every 2 minutes for pending transactions created in the last 6 hours.
- Manual status check server action restricted to system administrators (`base.group_system`).
- Built-in database neutralization script (`data/neutralize.sql`) that clears API keys and unpublishes ATIX providers.

## Requirements

- **Odoo 19.0** (Community or Enterprise, On-Premise or Odoo.sh).
- Required Odoo modules: `payment`, `website_sale`.
- An active **ATIX** merchant account with API keys for **PEN** and/or **USD** (Sandbox keys for testing and Production keys for live payments).

## Installation

1. Copy the `payment_atix/` directory into your Odoo custom addons path.
2. Restart the Odoo server so the new module is detected.
3. Activate **Developer Mode**, open **Apps**, and click **Update Apps List**.
4. Search for **Proveedor de pago: ATIX** (`payment_atix`) and click **Install**.

## Configuration

1. Go to **Website > Configuration > Payment Providers** (or **Accounting > Configuration > Payment Providers**) and open **ATIX**.
2. In the **Credentials** tab (visible to System Administrators only):
   - Enter your **API Key (PEN)** and/or **API Key (USD)**. You may configure only one currency if your store operates in a single currency.
   - Copy the read-only **Return URL** displayed on the form (`<your-base-url>/payment_atix/status/{{{tokenid}}}`).
3. Sign in to the ATIX merchant dashboard (`dashboard.atix.com.pe`) and paste the copied Return URL into both the **approved** and **rejected** redirect URL fields.
4. Set the provider **State**:
   - **Test Mode** to route transactions to the ATIX Sandbox environment.
   - **Enabled** to route transactions to the ATIX Production environment.
5. Publish the provider on your website when ready.

## Testing in Sandbox (Test Mode)

1. Configure your ATIX Sandbox API keys on the **ATIX** payment provider and set its state to **Test Mode**.
2. Place an order in the website checkout (or pay an invoice/payment link) in **PEN** or **USD** and choose **ATIX** (Card).
3. Complete or cancel the payment on the ATIX Sandbox page.
4. Confirm you are redirected back to `/payment/status` and that the payment transaction updates to **Done** (with `atix_reference_code` and `provider_reference`) or **Canceled**.
5. For automated unit tests in an Odoo 19.0 test environment:

```bash
odoo-bin -d test_atix_19 -i payment_atix --test-tags /payment_atix --stop-after-init
```

## Support

- Email: `soporte@atix.com.pe`
- Website: `https://atix.com.pe`

## License

This module is licensed under the **Odoo Proprietary License v1.0 (OPL-1)**.
Copyright (c) 2026 Global Bridge Connections S.A.C. See [LICENSE](LICENSE) for full details.
