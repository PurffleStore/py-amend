# Plans and payment

The same approach as in PyTrack: **Gumroad** takes the payment (cards, tax, receipts, renewals, cancellations), and the application
checks the license key of the purchase. Card data never reaches the application.

## Plans

One plan covers a whole company.

| | Free | Pro | Premium |
|---|---|---|---|
| Price a month (suggestion) | $0 | $19 | $49 |
| PDFs processed a month | 10 | 300 | unlimited |
| Pages in a PDF | 30 | 200 | unlimited |
| Models | 1 | 10 | unlimited |
| Training samples for each model | 3 | 15 | unlimited |
| Accounts | 2 | 10 | unlimited |
| Correcting by hand, sending for training | yes | yes | yes |
| Chat | standard requests | free wording and questions | free wording and questions |

The limits are in `PLANS` in `app/billing.py`. A PDF counts once, also when it is processed again; a failed one does not count.
When a plan ends, everything made before stays usable, but nothing beyond the Free limits can be added.

The limits always apply, also before the set-up below: every company is then on Free and larger plans cannot be bought.
Only `BILLING_ENFORCE=false` in `.env` switches them off.

## Set-up (once)

1. On Gumroad, create a product of the type **Membership**, for example “Py-Amend”. Do not reuse the PyTrack product: its buyers could then activate this application.
2. Add two tiers named exactly **Pro** and **Premium**, each with a **monthly** price.
3. On the **Content** tab, add a **license key** block. It also shows the product ID.
4. Copy `.env.example` to `.env` in the folder `backend` (on Railway: enter the variables there) and fill in `GUMROAD_PRODUCT_ID` and `GUMROAD_PRODUCT_URL`.
   If your prices are not 19 and 49, also change the two price lines: Gumroad decides what is charged, the application only shows these.
5. Restart the application. Pro and Premium can now be bought.
6. Make a test purchase: while signed in to Gumroad as the seller, open the checkout from the Plan page. Nothing is charged. Paste the key you get.
7. Publish the product when it works.

## How it works

1. An administrator chooses a plan on the page “Plan”. Gumroad's payment form opens with the tier and e-mail address filled in.
2. Gumroad sends a receipt with a license key.
3. The administrator pastes the key. The server asks Gumroad (`POST /v2/licenses/verify`), stores the plan and lifts the limits at once.
4. The key is checked again when the last check is older than 12 hours, and with “Check now”.

| Gumroad says | Plan |
|---|---|
| paid | the bought tier |
| cancelled | the bought tier until the paid period ends |
| payment failed, ended, refunded, charged back, or key unknown | Free |

If Gumroad cannot be reached, the last known plan stays and the next try is 15 minutes later. A key works for one company at a time.
An upgrade on Gumroad keeps the key; press “Check now” afterwards.

PyTrack's optional Gumroad ping is left out: Gumroad cannot reach an application on 127.0.0.1, and the regular check covers it.

## Trying it without Gumroad

`python -m tests.fake_gumroad` starts a stand-in and prints the settings and two keys. Set `GUMROAD_API_BASE` only for such a test.
The automatic tests are in `tests/test_billing.py`.
