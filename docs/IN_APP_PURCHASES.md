# In-app purchases (App Store + Google Play)

Coins and Pro / Prime subscriptions are bought in the stores with `expo-iap` in the app and verified by this server with Apple and Google directly. There is no RevenueCat and no third party in between.

## The rules

1. **The app never decides a purchase succeeded.** It sends each store transaction to `POST /api/v1/iap/purchases/verify/`. The server fetches the transaction from Apple / Google, checks it, and only then credits coins or changes the plan.
2. **Every transaction counts once.** One `StorePurchase` row per store transaction (unique `(store, transaction_id)`, and unique Google token hash for coins), locked while it changes. The wallet credit uses the ledger key `purchase:<store>:<transaction id>`. Replays, double taps, two devices and webhooks arriving at the same time cannot credit twice (tested with 6 parallel requests on Postgres).
3. **Coins come from our catalog,** `BondcoinPackage.bondcoin_amount x quantity`, looked up by the product ID the store returns. Never from the app.
4. **The store says who paid.** `GET iap/config/` gives each user a stable UUID (`StoreAccount.token`). The app passes it as `appAccountToken` (iOS) / `obfuscatedAccountId` (Android). The store returns it in its own signed record, so coins go to that account even if another account's session syncs the transaction.
5. **The store transaction is finished only after the server answers `finish: true`.** If the server is unreachable or the store is down (`status: "retry"`, HTTP 503), the transaction stays open; the store hands it back at the next launch or app foreground and the app sends it again.
6. **Refunds take coins back.** What is left is removed and the rest becomes `coin_debt` (paid off first by the next purchase). Balances never go negative. Two refunds in 90 days flag the wallet for review.

## Flow

```
App                         Server                          Store
 | GET iap/config/  ------>  account_token (UUID)
 | requestPurchase(sku, account_token) ------------------->  payment sheet
 | <------------------------------------------- purchase (iOS transactionId / Android purchaseToken)
 | POST iap/purchases/verify/ -> fetch + verify ----------->  App Store Server API / Play Developer API
 |                             credit once / apply plan
 | <- {status, finish, coins, wallet, entitlements}
 | finishTransaction (consume coins) only if finish
```

On launch, sign-in and every return to the foreground the app calls `POST iap/purchases/sync/` with every unfinished transaction the store still holds (max 25 per call). "Restore purchases" asks the store to resend this store account's purchases and syncs them.

### Answers from verify / sync

| `status` | Meaning | `finish` |
|---|---|---|
| `credited` | Coins added to this account | true |
| `already_processed` | Credited before (replay) | true |
| `credited_other_account` | The store record names another Bondah account; they got the coins | true |
| `subscription_active` / `subscription_inactive` | Plan state written from the store's current state | true |
| `pending` | Paid later (Ask to Buy, cash payment); credited when it clears | false |
| `rejected` | Not valid (`detail` says why). Final reasons `sandbox_not_allowed`, `refunded`, `cancelled` finish it | depends |
| `retry` | Store or server unavailable, or a product missing from our catalog (`unknown_product`, logged as an error) | false |

## Endpoints

| Endpoint | Auth | Purpose |
|---|---|---|
| `GET iap/config/` | user | Account token and which stores the server is configured for |
| `POST iap/purchases/verify/` | user, 60/min | One transaction: `{platform: "ios", product_id, transaction_id}` or `{platform: "android", product_id, purchase_token}` |
| `POST iap/purchases/sync/` | user, 60/min | `{purchases: [...]}`, up to 25 |
| `GET iap/purchases/` | user | Own purchase history (cursor pages) |
| `POST webhooks/apple/` | Apple JWS signature | App Store Server Notifications V2 |
| `POST webhooks/google/` | Pub/Sub OIDC token | Google Play real-time developer notifications |

Webhooks are stored first (`StoreNotification`, unique per notification) and applied in Celery (`process_store_notification`, retried with backoff while the store is down). `sweep_google_voided_purchases` runs daily and applies Google refunds a lost notification would have reported.

### What each notification does

- **Apple, consumable:** `REFUND` takes the coins back, `REFUND_REVERSED` gives them back. Others are logged.
- **Apple, subscription:** any notification re-reads the subscription's current state from Apple (`subscription_state`) and writes it. Ordering does not matter because the state always comes fresh from the store.
- **Google, one-time:** `PURCHASED` verifies and credits (covers a purchase whose app never reported back), `CANCELED` cancels a pending one.
- **Google, subscription:** re-reads `subscriptionsv2` and writes it; new active subscriptions are acknowledged (Google refunds unacknowledged ones after 3 days). Credited coin purchases are consumed by the server.
- **Google, voided:** refund for coins or subscriptions.

## Verification details

- **Apple** (`dating/services/iap/apple.py`, `app-store-server-library`): the server calls the App Store Server API `Get Transaction Info` with the transaction ID (production first, then sandbox) and verifies the returned JWS against Apple Root CA G3 (`dating/services/iap/certs/AppleRootCA-G3.cer`, SHA-256 checked at load), our bundle ID, app Apple ID and environment. Notification payloads are verified the same way.
- **Google** (`google.py`, `androidpublisher v3`): `purchases.products.get` for coins (purchase state, `obfuscatedExternalAccountId`, quantity), `purchases.subscriptionsv2.get` for subscriptions, plus `consume`, `acknowledge` and `voidedpurchases.list`.
- **Sandbox:** `IAP_ALLOW_SANDBOX=false` rejects sandbox / test purchases and finishes them in the app. Keep it `true` until App Review and internal testers are done (App Review buys with sandbox accounts against the production server). Sandbox money is never counted as revenue.

## Catalog

Coins: 1 coin = $3 reference price. A like (match request) costs `LIKE_COST = 5` coins.

| Product ID (both stores) | Coins | Reference price |
|---|---|---|
| `bondah_coins_5` | 5 | $15 |
| `bondah_coins_10` | 10 | $30 |
| `bondah_coins_20` | 20 (popular) | $60 |
| `bondah_coins_30` | 30 | $90 |
| `bondah_coins_50` | 50 | $150 |
| `bondah_coins_100` | 100 | $300 |

Migration `0099_coin_packages_three_dollars` sets this and deactivates 300 / 500 / 800 / 1200 / 2000 (old ledger rows keep their reference). The app always shows the store's localized price; `price_usd` is for reports.

Subscriptions are unchanged: `bondah_pro_monthly`, `bondah_pro_3month`, `bondah_prime_monthly`, `bondah_prime_3month` (auto-renewing; on Google one base plan per subscription). On iOS put all four in **one subscription group** so the App Store handles upgrades and downgrades. On Android the app passes the old plan's token with `with-time-proration` (upgrade) or `deferred` (downgrade) so the user is never billed for two plans.

## Server settings

| Variable | Value |
|---|---|
| `IAP_ALLOW_SANDBOX` | `true` until review/testing is done, then `false` |
| `IAP_STORE_FEE_RATE` | `0.15` (store commission used for net revenue) |
| `APPLE_BUNDLE_ID` | `com.bondah.match` |
| `APPLE_APP_APPLE_ID` | Numeric app ID (App Store Connect > App Information). Required for production verification |
| `APPLE_IAP_KEY_ID`, `APPLE_IAP_ISSUER_ID` | App Store Connect > Users and Access > Integrations > In-App Purchase |
| `APPLE_IAP_PRIVATE_KEY` or `APPLE_IAP_PRIVATE_KEY_PATH` | The `.p8` key (text or path). Server only |
| `APPLE_IAP_ONLINE_CHECKS` | `true` (certificate revocation checks) |
| `GOOGLE_PLAY_PACKAGE_NAME` | `com.bondah.match` |
| `GOOGLE_PLAY_SERVICE_ACCOUNT_JSON` or `_PATH` | Service account with Play Console access "View financial data" and "Manage orders and subscriptions" |
| `GOOGLE_RTDN_AUDIENCE` | The audience set on the Pub/Sub push subscription (e.g. the webhook URL) |
| `GOOGLE_RTDN_SERVICE_ACCOUNT` | The service account email the push subscription signs as |

Without the Apple / Google settings the verify endpoint answers `retry` (nothing is lost: the transaction stays open in the store until the server can check it). Without the RTDN settings the Google webhook answers 401.

## Store setup checklist

**App Store Connect**
1. Create the six consumables `bondah_coins_<n>` and the four subscriptions (one subscription group), with prices.
2. Users and Access > Integrations > In-App Purchase: create a key, download the `.p8` once, note key ID and issuer ID.
3. App Information > App Store Server Notifications: Version 2, production URL and sandbox URL `https://<api host>/api/v1/webhooks/apple/`.

**Google Play Console**
1. Monetize > In-app products: change the prices of `bondah_coins_10/30/50/100`, create `bondah_coins_5` and `bondah_coins_20`, deactivate the larger packs.
2. Users and permissions: invite the service account with financial data + orders/subscriptions permissions.
3. Google Cloud: Pub/Sub topic, grant `google-play-developer-notifications@system.gserviceaccount.com` the Publisher role, push subscription to `https://<api host>/api/v1/webhooks/google/` with authentication on (service account + audience = the two RTDN settings).
4. Play Console > Monetization setup: set the topic, send a test notification (it is stored and ignored).

## Admin

**Finance > Store events** lists `StoreNotification` rows (same fields as before, so the admin app did not change) with payload, status, error and Retry. The Django admin also lists `StoreNotification` and `StorePurchase`.

## Tests

`dating/tests/test_iap.py` with `iap_fakes.py`: a fake Apple certificate chain signs real JWS, so the real Apple verifier runs; Google responses are canned. Covers credit once, replays, concurrency, account token ownership, pending, sandbox, refunds and debt, refund reversal, subscriptions, notifications and the voided sweep.

Not covered by tests (needs real store accounts): the real App Store Server API and Play Developer API calls, Pub/Sub delivery, and the payment sheets on devices. Do those with sandbox testers / license testers before turning `IAP_ALLOW_SANDBOX` off.
