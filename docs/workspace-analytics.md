# Workspace consent and GA4

Collection is **off by default**. The build reads `VITE_WORKSPACE_ANALYTICS` once. The existing Docker build and both deployment workflows leave it unset. [Server analytics](server-analytics.md) has its own opt-in, migration and server-only secret.

## What the visitor controls

The workspace uses the public site's `rr_analytics=v1.allow.<Unix milliseconds>` or `v1.deny.<Unix milliseconds>` format. This is a separate choice from the required Terms agreement and Privacy Notice acknowledgment. Missing, expired, malformed, duplicate or unreadable preferences leave analytics off. Closing the prompt leaves the current choice unchanged.

On split hosts, the secure preference lasts six calendar months on the parent domain with Path=/ and SameSite=Lax. The refresh cookie stays host-only. A direct workspace visitor can decide on any Radar screen, including registration. Cookie settings appears below the authentication form and in the signed-in footer. Withdrawal discards pending measurement commands and removes the tag frame, `_ga` and `_ga_GT60BYE3TB`. Each event checks the cookie afresh. Tabs also check on cookie changes, focus, visibility changes, page restoration and a two-second fallback timer.

The Webflow staging address and the production workspace cannot share a cookie. Use an isolated pair of sibling origins to test sharing.

On the live workspace only, an authenticated subscriber who has accepted and has a GA client cookie can link the browser to the account. The same-origin API reads both cookies and issues an HttpOnly revocation receipt. A recent session ID is optional. No extra Google tag is loaded on private routes. Install and test the public withdrawal hook described in the server guide before enabling collection.

## Browser events

| Event | Required outcome | Data |
| --- | --- | --- |
| `begin_registration` | Registration returns 202 and `new_challenge: true`. Resubmission of an existing challenge and resending a code are excluded. | `method=email` |
| `sign_up` | The confirmation request returns 201 with a newly authenticated account. Sign-in, refresh and plan page loads are excluded. | `method=email` |
| `begin_checkout` | The browser initiates a Stripe handoff after the API returns a new matching checkout quote. This includes a genuinely new replacement. Resumes, stale attempts, failed redirects, upgrades and plan selections are excluded. | Approved tier, monthly or yearly interval, EUR net value and one subscription item |

The API reports whether it created a verification challenge. For a newly allocated subscriber checkout it can include `new_checkout` with the code, interval, sandbox flag, EUR currency and net amount in minor units. A verified, tax-inclusive session must reconcile with the reviewed plan after discounts and have no shipping charge. Missing or inconsistent amounts suppress the quote without blocking payment. Recovered and repeated redirects retain their URL and omit the quote. The browser ignores unknown tiers and excludes sandbox sessions from live measurement. Existing clients can ignore both new fields. No tracking identifiers are needed to distinguish a retry.

Browser delivery is best effort. A blocked tag, rapid navigation or an interrupted handoff can lose an event. Never replay a previous action after opt-in. Count a purchase only on separate payment evidence.

## Isolated verification

Use a disposable API, test mail sink and fake Stripe responses. In `frontend/`, run `VITE_WORKSPACE_ANALYTICS=preview npm run dev` on localhost. Preview also supports HTTPS split test hosts outside the production domain. The local cookie is host-only on loopback. Subscribe in browser developer tools before acting and preserve the log through navigations.

```js
window.addEventListener("radar:analytics-preview", event => console.log(event.detail))
```

1. On a fresh session, dismiss or reject. Verify that registration works, the legal checkbox remains independent, and there are no events, Google scripts, GA cookies or requests.
2. Open Cookie settings and accept. Request verification twice, resend, try a wrong code, then confirm successfully. Expect one start and one signup. Visit a synthetic reset link and a digest with private query and fragment values. Neither emits an event.
3. Review a paid plan and cancel. Confirm a fresh checkout with a known quote, then resume it. Expect one checkout event with the verified price excluding tax.
4. Withdraw from a sibling host and in the workspace. Check the first tab, reload and repeat an action. No earlier actions should be sent.
5. Run `node --test tests/workspace-analytics.test.mjs tests/plan-selection.test.mjs`, `npm run contracts:check` and both frontend builds. Backend coverage includes email verification, subscriber billing, checkout replacement and the API contract tests.

## Before live collection

The live code requires the explicit `live` build setting and the exact HTTPS workspace host in split mode. The production build has no such opt-in. Admin never starts the integration. A separate rollout must align the public notice and registration revision, enable the matching Webflow consent code and confirm the GA4 property settings. Keep enhanced measurement, Google Signals, advertising and user-provided data collection off. Check the actual tag payloads and shared attribution with an isolated stream before approving production.

The tag runs only on registration and checkout-capable routes after consent, in a blank same-origin document with no referrer. This keeps it away from form fields and route changes during normal measurement. Same-origin scripts can still access the parent document, so review the third-party tag before activation. The app supplies a fixed workspace origin and title, an empty referrer and no automatic page view. Verify that no form values, private paths, titles, user or provider identifiers, query strings, or fragments leave the browser. Do not send test hits to the production stream.
