# Roll out the workspace and admin hosts

This release keeps the six public pages on the existing server. It adds an optional
second and third hostname to the same Caddy instance, React build and FastAPI
service. The database, users, roles, queues and scheduler stay in place. There
is no schema migration for the split. The [Webflow contact form](contact-messages.md)
can send anonymous messages to the workspace API while the public site stays online.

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

## Enable the split before changing the public website

1. Rehearse on an isolated development domain with two available subdomains,
   synthetic users, a captured inbox and sandbox billing. Use the same verified
   release for the API, web and workers. With the mode unset or set to
   `single`, the existing single-host routes remain available.
2. Create DNS records for `workspace` and `admin` pointing directly to the
   current application server. Use A records and add AAAA only for working IPv6.
   Avoid CNAMEs to the public domain because it will move to Webflow. Keep the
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
  `/radar/login` from the existing public site and the Webflow preview once the
  preview links target the environment under test.
- Check direct workspace links for digest runs, password resets with a fragment,
  and billing returns with query parameters.
- With synthetic accounts in development, confirm registration and email
  verification, login, reload, password recovery, a digest email link and
  workspace navigation. Confirm the admin login refuses a subscriber and that
  regular and super-admin permissions are preserved. Check independent logout.
- Use the sandbox to verify checkout success, cancellation and portal returns
  on the originating app. Keep the existing signed Stripe webhook active during
  this phase. The workspace also accepts `/api/v1/webhooks/stripe` for migration.
  The legacy browser acceptance runner limits each session to one origin.
  Keep that guard enabled and test cross-host transitions separately.

## Roll back during coexistence

If returning to a single host, use the manual deployment procedure with
`RADAR_HOST_MODE=single` and the same verified release. The production workflow
requires both application subdomains and will fail verification in single mode.
Check the original public, workspace and admin URLs. Split-only URLs stop serving
in single mode. Revert any direct app links or webhook changes before disabling
the split. Keep the DNS records until cached links and outstanding reset or
checkout sessions are accounted for. No database rollback is required.

## Separate Webflow cutover

Before moving the apex, confirm Webflow sign-in and registration links point
directly to the workspace. The cutover does not rely on legacy redirects.
Move the Stripe endpoint to the workspace with the matching signing secret and
verify signed delivery, without relying on redirects for POST requests.
Recheck contact delivery and confirm how plan updates, legal versions and consent
records will stay in sync with the app. Then retire the public routes and
apex certificate responsibility from Caddy in a subsequent release.
