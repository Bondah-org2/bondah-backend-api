# Coins and store purchases

How BondCoins move and how they are bought. Store setup and verification: [IN_APP_PURCHASES.md](IN_APP_PURCHASES.md).

## The ledger

Every balance change goes through `dating/services/wallet_service.py`. Nothing else may update `Wallet` balances.

- Each change locks the wallet row and writes a `WalletTransaction` with a unique `idempotency_key`. Repeating an operation with the same key returns the first result and moves nothing, so retries, double taps and redelivered webhooks are safe.
- The database refuses negative `available_balance` and `locked_balance`.
- `payment_method` on a ledger row is its kind (`purchase`, `match_request`, `gift_sent` and so on). The API also exposes it as `kind`.

| Operation | Effect |
|---|---|
| `credit` / `debit` | Add to or take from the available balance. |
| `hold` | Move coins from available to locked. The row stays `pending`. |
| `capture` | Spend a hold (row becomes `completed`), optionally paying a recipient the full amount. |
| `release` | Return a hold to available (row becomes `cancelled`). |
| `credit_purchase` | Credit bought coins; outstanding coin debt is paid first. |
| `claw_back` | A store refund: take back what is left, record the rest as `coin_debt`, flag the wallet after 2 refunds in 90 days. |

### Escrow rules

| Action | Hold | Accepted | Rejected or no answer in 7 days |
|---|---|---|---|
| Like (match request) | 5 coins (`LIKE_COST`), server-set | Paid to the bondmaker | Refunded |
| Private visibility | 10 coins | Paid to the bondmaker, visible 30 days | Refunded |
| Public visibility | Free | Visible 30 days | Nothing to refund |

`dating.tasks.expire_stale_coin_holds` runs hourly (Celery beat) and refunds anything undecided after 7 days.

Bondmaker earnings (`total_earnings`) only count `match_request_earning`, `private_visibility_earning` and `gift_converted`.

## Buying coins

The app buys with `expo-iap` and the server verifies every transaction with Apple / Google before crediting (see [IN_APP_PURCHASES.md](IN_APP_PURCHASES.md)):

1. The user buys `bondah_coins_<amount>` in the store sheet; the purchase carries the user's store account token.
2. The app sends the transaction to `POST /api/v1/iap/purchases/verify/`. The server fetches it from the store, checks it and credits it once.
3. The coin amount comes from our `BondcoinPackage` catalog, never from the app. The ledger key `purchase:<store>:<store transaction id>` makes each store transaction count once.
4. The app finishes (consumes) the store transaction only when the server says `finish: true`; unfinished ones are re-sent at launch and on return to the app.

Packages: 5, 10, 20, 30, 50 and 100 coins at $3 a coin (migration `0099_coin_packages_three_dollars`).

## Subscriptions (Pro and Prime)

| Product ID | Plan | Period | Reference price |
|---|---|---|---|
| `bondah_pro_monthly` | Pro | 1 month | $9.99 |
| `bondah_pro_3month` | Pro | 3 months | $24.99 |
| `bondah_prime_monthly` | Prime | 1 month | $19.99 |
| `bondah_prime_3month` | Prime | 3 months | $49.99 |

Create them as auto-renewing subscriptions in both stores (same IDs; on Google Play one subscription per ID with a single base plan, `p1m` or `p3m`; on the App Store all four in one subscription group). Migration `0071_seed_subscription_plans` creates the plans and ends any subscription without a store transaction (those were created through the old open API without paying).

| | Free | Pro | Prime |
|---|---|---|---|
| Swipes (likes and passes) | 10 a day | Unlimited | Unlimited |
| Undo | No | Yes | Yes |
| Read receipts | No | No | Yes |
| Swipe deck | Own country | Own country | Any country (`?scope=global` or `?country=`) |

Bondmakers always see read receipts.

How it works:

- `dating/services/subscription_service.py` computes a user's entitlements from their active `UserSubscription` rows (cached for up to 60 seconds, never past the expiry) and is the only place features are decided.
- Purchases, App Store Server Notifications and Google Play notifications (renewal, cancellation, refund, expiration, billing issue with grace) update one `UserSubscription` per store subscription (`store` + `original_transaction_id`). Each update re-reads the subscription's current state from the store, so notifications arriving out of order cannot roll it back.
- The daily limit is counted in `DailySwipeCount` per user and local day. The app sends `X-Timezone`; the limit resets at the user's midnight. Over the limit, `users/interact/` answers 429 with `code: "swipe_limit"` and `resets_at`.
- Endpoints: `GET subscriptions/plans/`, `GET subscriptions/current/` (entitlements), `GET swipes/quota/`, `POST users/interact/undo/` (Pro and Prime).

## Admin

The admin app (Bondah-Admin-System) has:

- **Finance > Subscriptions** (`withdrawals` permission): active, billing-issue and ended subscriptions by plan.
- **Overview**: active Pro and Prime counts, billing issues and net store revenue.
- **Finance > Flagged wallets** (`withdrawals` permission): repeated refunders and coin debt, with "Reviewed" to clear the flag.
- **Finance > Store events** (`withdrawals` permission): every App Store / Google Play notification, its payload, and Retry for failed ones.
- **Settings** (principal admin only): the gift conversion rate.
