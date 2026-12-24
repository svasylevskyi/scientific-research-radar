# Workspace and admin hosting

Webflow serves the public domain and redirects www to it. In split mode Caddy
serves only the two application hosts below and manages only their certificates.
The public origin is still needed for navigation, contact CORS and URL generation.
The database, user directory, workers and scheduler stay in place.

| Host with split mode enabled | Entry points | Session |
| --- | --- | --- |
| `getresearchradar.com` | `/`, `/about`, `/plans`, `/contact`, `/privacy`, `/terms` | Anonymous |
| `workspace.getresearchradar.com` | `/` opens `/radar`. Registration, login and password recovery live under `/radar/`. | Subscriber or administrator |
| `admin.getresearchradar.com` | `/` opens `/admin/users`. Sign in at `/admin/login`. | Administrator only |

Both applications call their own origin at `/api/v1`. The user directory is shared.
Each host issues its own host-only refresh cookie and has its own token audience.
An administrator signs in separately on each host. Signing out ends the current
host's session. Password reset is account-wide and invalidates existing sessions.
When changing modes, expect to sign in again. The public site does not read
workspace session state.

## Deploy split hosting

1. Rehearse on an isolated development domain with two available subdomains,
   synthetic users, a captured inbox and sandbox billing. Use the same verified
   release for the API, web and workers. With the mode unset or set to
   `single`, the existing single-host routes remain available.
2. Create DNS records for `workspace` and `admin` pointing directly to the
   current application server. Use A records and add AAAA only for working IPv6.
   Avoid CNAMEs to the public domain hosted by Webflow. Keep the
   apex, www, mail and Webflow records unchanged. Verify public DNS resolution,
   access to ports 80 and 443, and certificate issuance eligibility for both names.
3. For an approved release, set the following values together in the server's
   protected environment file. Use the development parent domain during rehearsal.

   ```dotenv
   PUBLIC_HOST=getresearchradar.com
   RADAR_HOST_MODE=split
   ```

   Compose derives the HTTPS base URL and passes the same mode to every app
   service. Keep the frontend API URL relative. Caddy obtains the certificates.
   No shared domain cookie, wildcard CORS or extra authentication service is needed.
4. Use the [existing deployment process](production-deployment.md), retaining the
   current service profile, backup and active-run checks. Check the release log
   for both subdomain checks. Manual deployments can run the same read-only probe.

   ```bash
   bash infra/scripts/check-app-hosts.sh https://getresearchradar.com production
   ```

   Expect a separate success line for each application. Production requires both
   subdomains and checks TLS, host configuration, root and login documents, and
   API health. The probe never submits credentials or visits the public domain.
   For development, pass the development origin and `development` to allow a
   single host or discover split hosting from that origin.

## Verify the handoff

- Confirm the six public routes still work. Check `/radar/register` and
  `/radar/login` from Webflow. Check that the app hosts redirect public
  document paths back to the public origin and preserve query strings.
- Check direct workspace links for digest runs, password resets with a fragment,
  and billing returns with query parameters.
- With synthetic accounts in development, confirm registration and email
  verification, login, reload, password recovery, a digest email link and
  workspace navigation. Confirm the admin login refuses a subscriber and that
  regular and super-admin permissions are preserved. Check independent logout.
- Use the sandbox to verify checkout success, cancellation and portal returns
  on the originating app. Point Stripe directly at
  `https://workspace.getresearchradar.com/api/v1/webhooks/stripe` in production.
  Keep the matching signing secret and check signed delivery.
- Keep the [Webflow form](contact-messages.md) on the anonymous workspace contact
  API. Check the workspace catalogue against Webflow when prices change.
  Coordinate [legal revisions](admin-public-content.md) with Webflow publishing.

## Deployment boundaries and rollback

The verified web image has separate document roots. Single-host development
uses `/srv/single`, including local public pages for isolated acceptance tests.
Split hosting uses only `/srv/split`, built with `npm run build:split`. This
bundle excludes the marketing routes and sample gallery. Workspace plans,
contact, registration and admin revision history remain available. App hosts
send `X-Robots-Tag: noindex`. Webflow controls public indexing.

Leave `RADAR_HOST_MODE=split` and `PUBLIC_HOST` unchanged when deploying this
cleanup. No schema migration, DNS update or certificate deletion is needed.
If an app regression requires rollback, use the [production deployment
runbook](production-deployment.md) with the previous compatible verified release
and keep both subdomains active. The pre-cleanup release also configures the
public hostname in Caddy, so check its certificate logs. Roll back website
content separately in Webflow. Reverting app images does not move public DNS.
