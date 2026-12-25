# Server analytics

Delivery is off by default. The release includes migration `20261007_0039`. It does not publish Webflow, configure Google or Stripe, or turn on either build.

## Event boundaries

| Event | Decision | GA4 parameters |
| --- | --- | --- |
| `first_digest_created` | First committed create by an active subscriber in the linked browser. Edits and deletions never reset it. | Optional recent browser session ID |
| `first_digest_completed` | First completed run with a usable briefing that passes release checks, regardless of email settings. Held, blocked, failed and empty results don't qualify. | `run_trigger` of `manual` or `scheduled` |
| `purchase` | First verified positive live subscription payment, through a linked checkout, with an active matching subscription and paid coverage. Only the initial subscription invoice qualifies. | Random transaction UUID, EUR value after discounts excluding tax, separate tax, quantity-one plan item, plan tier and monthly or yearly interval |
| `refund` | A signed live `refund.created` or `refund.updated` with succeeded status matching the payment of a previously sent purchase under the same grant. | Original transaction UUID, positive refunded EUR value excluding tax, tax and item |

One product flag per account and milestone prevents backfill, including after deletion or a missed opt-in. The flags have no client, timestamp or content. Migration seeds them from surviving records. Historical activity deleted before this migration cannot be reconstructed. Account closure discards the flags and the grant. Product transactions use a savepoint for optional capture. Measurement and payment lookups run outside research and billing workflows.

The API confirms the invoice through a read-only Stripe lookup with expanded payments. Only an unambiguous single settled payment with a matching customer, subscription, amount, currency and known tax split qualifies. Multiple, missing and inconsistent payments are suppressed. Stripe refund IDs deduplicate adjustments across webhook types. Partial refunds on the one-item invoice allocate the original tax proportionally with cumulative cent rounding. The total is capped at the original payment. Adjustments for unreported purchases are ignored.

## Consent and retention

The [workspace](workspace-analytics.md) links a current, affirmative v1 preference and GA client cookie to the signed-in non-admin user. The API accepts no account ID from the browser. The issue time, six-calendar-month expiry, client ID and optional recent session ID are private. A new choice or client replaces the prior grant for the account and cancels its events. A first digest save and checkout allocation must also match the browser's host-only receipt. Background completions and payments use the grant in effect at the event and again at dispatch. A receipt can only withdraw consent. It cannot grant consent, identify an account to the caller or sign anyone in.

Withdrawal, expiry and account closure delete the grant and associated queue and payment mappings. Withdrawal requires a request to reach Radar. Clearing browser storage offline cannot notify the server. Delivery can also finish if a request has already left Radar. Google retention and deletion are separate controls. Review these limits and the account-level handling of background events in the privacy notice before release.

## Webflow prerequisite

Before enabling live analytics, add this block inside the existing consent footer's `sync()` function, immediately before `status = next;`. Put the same withdrawal call in the failed-save branch of `decide()` for an explicit rejection. The public page must notify the workspace even when no workspace tab is open. The existing `live` check excludes Webflow staging.

```js
if (live && (next === 'deny' || (!next && status === 'allow'))) {
  void fetch('https://workspace.getresearchradar.com/api/v1/analytics/withdraw', {
    method: 'POST', mode: 'no-cors', credentials: 'include',
    referrerPolicy: 'strict-origin', keepalive: true
  }).catch(() => {});
}
```

This one-way POST is accepted only from the exact public or workspace origin on the workspace host. It does not use a bearer token, read the response or grant CORS access. Verify that the public site's CSP permits this target. Reloading after a rejection repeats the request safely. Test with and without a workspace tab, after logout and after opt-in again.

## Release and operations

1. Apply the migration before using the new API and workers. A schema-only deployment with defaults sends no events. Test with synthetic accounts, a fake Stripe transport and a captured MP request. Never send test traffic to the production stream.
2. Confirm GA4 configuration, registration notice version, consent copy and retention. Keep enhanced measurement, advertising, user-provided data collection and Google Signals off. Verify the signed live Stripe destination includes the two refund event types and read access to invoice payments.
3. Only for a separately approved release, enable the matching Webflow footer and workspace build. Set `GA4_SERVER_ENABLED=true` on the API and research workers. Supply `GA4_API_SECRET` from the web stream's Measurement Protocol settings to the API process only. Keep it out of Git, Vite, Webflow, query logs, proxies and traces. The sender requires production split hosting under `https://getresearchradar.com` and targets only `G-GT60BYE3TB`. Never repurpose the production flag to test a different environment.
4. Monitor counts by event name and status only. The API worker skips locked rows, checks eligibility, commits a claim and rechecks consent before delivery. A 2xx indicates transport acceptance only. Verify GA reporting independently. Only failed Stripe reads and failures before HTTP transmission are retried, at most four attempts overall. A lost response or crash leaves `uncertain`. Never automatically replay these events. A non-2xx is terminal. Events older than 72 hours are skipped.
5. Disable the flag and restart affected processes to stop server collection and delivery. Keep withdrawal available. Review pending rows before reenabling within 72 hours. Reverting the migration drops the private queue and first-occurrence flags.

Local checks use a disposable PostgreSQL database and test credentials. Run `python -m pytest tests/test_analytics.py`, `python -m mypy`, the workspace analytics and session client Node tests, the contract check and both frontend builds. Exercise the consent screens in an offline browser with intercepted tag, API and checkout traffic.
