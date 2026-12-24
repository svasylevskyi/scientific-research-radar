# Remote development on Hetzner

This is a single-server deployment, not a high-availability production system.
The existing scheduler process also delivers briefing emails; no separate email
worker or Redis is needed. Application services run with production security
validation even in the development environment. HTTPS and strong secrets are required.

## What runs

| Mode | Processes | External effects |
| --- | --- | --- |
| `base` (default) | PostgreSQL, Mailpit, API, web proxy | No research worker or scheduler; account emails captured in Mailpit |
| `research` | Base + research worker | Accepted Run now requests make billable OpenAI calls |
| `scheduled` | Research + scheduler/delivery | Due schedules also make billable calls; briefing emails follow SMTP configuration |

The API retains its existing behavior: if a key is configured, it can accept a
run even when no worker is started. That run stays queued. Do not click Run now
in base mode. Deployment refuses queued/running work; start the existing release
in research mode to finish accepted work before upgrading (see recovery below).

Only ports 80/443 are public. Mailpit binds to server loopback port 8025; PostgreSQL
and the API have no host port mappings. The proxy has a fixed address on an
isolated network; Uvicorn trusts forwarded client addresses only from that proxy.
Caddy overwrites incoming forwarded addresses, preserving per-IP rate limits.
Temporary configuration and migration commands use a dedicated `ops` service
on the data network, so they can run while the API occupies its fixed proxy address.
The 172.29.10.0/24 subnet must not overlap an existing server/VPN network.

## 1. Before the first release

The server should already have Ubuntu, Docker Engine/Compose, key-only SSH,
`radaradmin` with sudo, and a Hetzner firewall allowing your IP to SSH and public
HTTP/HTTPS. Keep IPv6 firewall rules consistent if IPv6 is enabled.

Choose a free hostname (for example an available DuckDNS subdomain), point its A
record to this server, and only publish an AAAA record if IPv6 works. Caddy obtains
and renews the certificate when web starts. No custom domain purchase is needed.

After merging the infrastructure PR into main:

```bash
sudo git clone https://github.com/svasylevskyi/scientific-research-radar.git /opt/radar/source
cd /opt/radar/source
sudo install -m 600 infra/development.env.example /etc/radar/development.env
sudo nano /etc/radar/development.env
```

Set PUBLIC_HOST to the hostname only (no scheme or path). Set your admin email.
Keep `RADAR_HOST_MODE=single` until the [workspace and admin DNS records](../docs/app-subdomains.md) are ready.
Generate THREE separate secrets with `openssl rand -hex 32`: database password,
JWT secret, and bootstrap admin password. Paste them into the matching fields.
Keep this file root-owned and mode 600; never paste it into chat or commit it.
POSTGRES_PASSWORD must be hexadecimal for this Compose database URL. Changing it
later requires changing the database role password too; editing the file alone
does not update an existing PostgreSQL volume. Changing the bootstrap password
does not reset an already-created super-admin account's password.

Leave OPENAI_API_KEY unset initially. Mailpit captures account verification and
recovery messages, so no SMTP credentials are needed. All actual model names are
configured in the environment; no model-access assumption is made by deployment.
Deployment uses its own PostgreSQL database. Local development and tests use
separate PostgreSQL instances; see [the testing guide](../docs/testing.md).

## 2. Build and deploy manually

Every push to **main** runs CI and publishes the tested backend/web images only
after all checks pass. In GitHub Actions, wait for that commit's **CI** workflow
to succeed, then select **Deploy development**, branch **main**, mode **base**.
Deployment retrieves that exact CI run's release manifest and uses its immutable
image digests. It does not repeat tests, build images, or publish packages.
The workflow must be on main before GitHub displays its manual trigger.

The first publication may create private GHCR packages. Either make the two
container packages public (they contain code and prompts, never environment
files), or authenticate the server with a read-only `read:packages` credential:

```bash
sudo docker login ghcr.io
```

Do not place a registry token on a command line. Use the password prompt. Package
access must be granted to the repository's GITHUB_TOKEN if publication is denied.

The workflow summary prints a complete command using the full 40-character
commit SHA and the two verified `sha256:...` image digests. Copy its actual values:

```bash
cd /opt/radar/source
sudo git pull --ff-only
sudo bash infra/scripts/deploy.sh FULL_COMMIT_SHA base BACKEND_DIGEST WEB_DIGEST
```

This uses published images; it does not build on the server. Images must exist
before deployment. Only commits already merged into origin/main are accepted.
The source checkout is root-owned because its scripts execute with sudo.

Successful releases save both digests in `/opt/radar/releases/FULL_COMMIT_SHA/image-digests`.
Status, backup, restore, and subsequent operations reuse those pins. Existing
releases without this file still use their SHA tags. The older two-argument
manual command remains available for legacy releases; use the manifest command
for new ones. A previously pinned release cannot be replaced with different
images under the same SHA. Make a new commit for a rebuilt release.

Deployment checks configuration and pulls images before interrupting services.
For updates it stops web/API/scheduler, checks for queued/running research, and
restores the prior services if any remain. It then stops research, creates a
backup, migrates once, and starts the selected mode. Migration or startup failure
leaves services stopped/unhealthy for inspection; no automatic database downgrade
or old-image restart occurs. Brief downtime during development deployment is expected.

### One-time update for existing servers

After merging the CI image-reuse change, update the trusted checkout and installed
restricted SSH command **before the first Deploy development run**:

```bash
cd /opt/radar/source
sudo git pull --ff-only
sudo install -o root -g root -m 755 infra/scripts/ssh-deploy-command.sh /usr/local/sbin/radar-deploy-command
```

The updated command accepts the two image digests as well as the existing
SHA/mode syntax. The SSH entrypoint, authorized key, sudoers rule, WireGuard,
application environment, database, and secrets need no changes. Servers that
only deploy manually need the checkout update but not the installed SSH command.
Do not dispatch deployment until main CI finishes its publication step.

Repository rules that explicitly require named status checks should include
the new **backend-static** check alongside the existing checks. Image publication
is restricted to main and needs the existing GHCR package write permission;
deployment only reads Actions artifacts and no longer writes packages.

### CI artifacts, caching, and recovery

- CI and deployment jobs explicitly use `ubuntu-26.04`, so changes to GitHub's
  `ubuntu-latest` alias do not change our runner OS release. Runner tools still
  receive updates. Application Python/Node versions and container base images
  remain configured separately; existing servers do not need an OS upgrade.
  After changing runner releases, verify full CI and a development deployment
  to exercise the WireGuard/SSH connection as well as the container checks.
- PRs run the same application, database, migration, and container smoke checks,
  but never publish release images. Superseded PR runs are cancelled. Main runs
  and deployments are not cancelled by newer commits.
- Type checking and benchmark structure validation run once in `backend-static`.
  PostgreSQL regressions run with two isolated test workers. The job summary and
  JUnit artifact record elapsed and fixture timings; SQLite has been retired.
  PRs select checks by changed files; main pushes retain full validation and
  publication gates. Require the aggregate **CI passed** check in branch rules;
  see [selection rules and the one-time setup](../docs/testing.md#ci-and-github-actions).
- Buildx caches backend and web layers separately. On frontend-only PRs, CI reuses
  the backend digest from the PR base commit's verified main release instead of
  rebuilding an unchanged backend; the pulled image's revision label must match
  that exact base SHA. Main CI and full PRs still build both images, and every
  combination still passes the same stack/backup/restore smoke test.
- The tested image archive is retained for 7 days. The small verified release
  manifest is retained for 90 days (subject to repository retention policy);
  retain the corresponding GHCR images for releases you may redeploy.
- Dispatching before CI succeeds fails before any server connection. Retry after
  the exact commit's CI is green. A newer failed/running CI attempt is not bypassed
  by an older successful attempt, and PR results cannot authorize deployment.
- Missing/expired manifests or missing registry images fail rather than trigger
  a rebuild during deployment. For the current main commit, run CI manually as
  described below. To recover an already deployed release, use its saved local
  image pins and the normal operator procedures; keep the registry images available.
- The container job tests the same images later published, including the actual
  PostgreSQL backup/restore scripts and readiness failure check. No server-side
  backup, migration, or active-work checks are removed by this optimization.

#### Missing main CI or release artifacts

PR #92 passed its PR checks, but neither deployment attempt could find a main-push
CI run for merge commit `63a889a6d45ffb693edd39d38ad437d9ca1d2f00`. Both stopped in
release verification, before the server connection. The Actions records establish
the missing run; they do not explain why the push trigger was absent.

If a merge has no main CI run, or the current main release artifacts have expired:

1. Open **Actions → CI → Run workflow**, select **main**, and start it.
2. Wait for the whole workflow, including **publish**, to finish successfully.
   Manual main CI runs every check and publishes the exact tested images with the
   same immutable digest manifest as push CI. PRs never authorize deployment;
   manually running a feature branch does not publish a release.
3. Start a **new** **Deploy development** workflow on **main**, selecting the usual
   mode. It accepts a successful push or manual CI run for its exact commit.

Do not repeatedly rerun the old failed deployment if main has advanced: a rerun
retains the old commit, while a new dispatch selects current main. Check that the
CI and deployment commits match. No SSH, environment, secrets, or database updates
are needed for this recovery path, and deployment verification must not be bypassed.

A successful first deploy must pass:

- `sudo bash infra/scripts/status.sh`: API healthy, DB healthy, web running.
- Browser HTTPS opens the landing page and registration page.
- Registration and email confirmation work using Mailpit below.
- Login, refresh, logout, digest creation/editing work.
- Recreating API containers preserves account and digest data.

### Mailpit inbox

From your computer (replace the IP):

```powershell
ssh -i "$env:USERPROFILE\.ssh\radar_dev" -L 8025:127.0.0.1:8025 radaradmin@YOUR_SERVER_IP
```

Open http://localhost:8025 in your browser. Keep the tunnel open. This inbox
contains verification codes and reset links; do not expose it publicly. Messages
are retained on a volume with a 500-message cap. No email goes to actual inboxes.

## 3. Enable research and scheduling deliberately

Add OPENAI_API_KEY and your available OPENAI_RADAR_MODEL to the protected env file.
Use a separate development API project/key and provider spending controls.

Deploy the same SHA in `research` mode to test Run now. Once that succeeds, choose
`scheduled` mode to test recurrence and briefing delivery. Inspect saved schedules
before enabling: an overdue schedule can enqueue immediately under the existing
coalescing rules. CI never includes OpenAI credentials or real SMTP delivery.

API DB readiness probes run separately from /health. Worker probes use progress
heartbeats: research loop/OpenAI polling and successful scheduler ticks. They are
not independent uptime alerts. Docker marks stale probes unhealthy; it restarts
exited containers but does not automatically restart every unhealthy container.

## 4. Backups from day one

```bash
cd /opt/radar/source
sudo bash infra/scripts/backup.sh
```

Backups are custom-format PostgreSQL dumps with SHA-256 checksums under
`/var/backups/radar/development`. Files have restrictive permissions. Seven days
are retained locally; no app secrets are included. Dump files are not encrypted
at rest by this script; protect them like the database.

Add a daily job with `sudo crontab -e`:

```cron
17 3 * * * /bin/bash /opt/radar/source/infra/scripts/backup.sh >> /var/log/radar-backup.log 2>&1
```

The time is the server's time zone (check `timedatectl`). Add log rotation for this
file:

```bash
sudo install -m 644 infra/radar-backup.logrotate /etc/logrotate.d/radar-backup
```

Cron failures are visible in the log. Configure the independent
[Healthchecks alerts](#healthchecksio-monitoring) so missed daily backups reach
an operator.

**Off-server storage is still a setup requirement.** The optional
[encrypted Restic/R2 workflow](../docs/offsite-backups.md) saves fresh database
dumps, application configuration, release pins and cumulative closure manifests.
It includes separate alerts and an isolated remote restore drill. It must be
configured and scheduled explicitly; local dumps or Hetzner snapshots alone do
not establish independent recoverability. Keep the Restic password and credentials
in a password manager outside the server.

Restore verification NEVER overwrites the live database:

```bash
sudo bash infra/scripts/restore.sh /var/backups/radar/development/FILE.dump radar_restore_check
```

It verifies the checksum, creates a new database, restores transactionally, and
prints the migration revision and row counts. Existing destinations are rejected.
If a dump is moved, regenerate its checksum sidecar using the new absolute path
only after comparing its hash with the original checksum. CI exercises this script.
A failed restore may leave an empty destination; inspect/drop it before retrying.

For disaster recovery, restore to a new database and verify with matching code;
plan the database cutover separately. Do not start workers against a restored
copy: it contains historical schedules and delivery records that could send mail
or incur costs again. Restores cannot undo externally accepted email/OpenAI jobs.
Never run `docker compose down -v` on the server; that deletes persistent data.

## 5. Optional direct deployment from GitHub

Initially GitHub publishes images and you run the printed deployment command over
your existing SSH session. This is intentional: your current Hetzner SSH rule only
allows your home IP, not GitHub runners. No infrastructure token is needed in CI.

The deployment job now uses WireGuard on the standard GitHub-hosted runner.
The server listens on UDP 51820, with VPN address `10.77.0.1/32`; the runner uses
`10.77.0.2/32`. Allow inbound UDP 51820 in the Hetzner firewall while keeping public
TCP 22 restricted to your admin IP. Authorize the runner public key as a server peer
with AllowedIPs `10.77.0.2/32`. Restrict tunnel INPUT to TCP 22 from that peer to
`10.77.0.1`, drop other tunnel INPUT, and drop tunnel forwarding in DOCKER-USER.
Start the server tunnel after Docker so that chain exists. No VPN default route,
NAT, DNS override, or access to container networks is required.

The workflow creates a private configuration, permits only the server VPN address
as AllowedIPs, checks TCP 22, and removes the tunnel and key files on exit. Its
concurrency group serializes deployments because they share one runner peer key.
The initial real connection must be tested by a manual workflow run; CI uses dummy
keys and never contacts the deployment server.

Use a separate locked-password account named `radar-deploy` and a dedicated SSH
key, not your personal admin key. Install these scripts as root-owned executables:

```bash
sudo install -m 755 infra/scripts/ssh-entrypoint.sh /usr/local/bin/radar-deploy-entrypoint
sudo install -m 755 infra/scripts/ssh-deploy-command.sh /usr/local/sbin/radar-deploy-command
```

Authorize only this forced command for its public key:

```text
restrict,command="/usr/local/bin/radar-deploy-entrypoint" ssh-ed25519 PUBLIC_KEY
```

Use `visudo -f /etc/sudoers.d/radar-deploy` to grant only:

```text
radar-deploy ALL=(root) NOPASSWD: /usr/local/sbin/radar-deploy-command
```

The wrapper accepts `deploy FULL_SHA MODE [BACKEND_DIGEST WEB_DIGEST]`, validates
the optional digest pair, checks approved branch ancestry, and never
evals SSH input. This key still has deployment authority and must be protected.
The deployment source and wrapper must remain root-owned. Update installed
wrappers intentionally when their reviewed implementation changes.

Create a GitHub Environment `development`, restricted to the `main` branch.
Configure these environment secrets:

| Secret | Value |
| --- | --- |
| `DEV_SSH_KEY` | Dedicated deployment SSH private key, including PEM/OpenSSH boundaries |
| `DEV_SSH_KNOWN_HOSTS` | Verified server SSH public host key prefixed with `10.77.0.1` |
| `DEV_WG_PRIVATE_KEY` | Runner WireGuard private key matching the authorized server peer |

Configure these environment variables:

| Variable | Value |
| --- | --- |
| `DEV_SSH_HOST` | `10.77.0.1` |
| `DEV_SSH_USER` | `radar-deploy` |
| `DEV_WG_ENDPOINT` | Server public IPv4 or hostname followed by `:51820` |
| `DEV_WG_SERVER_PUBLIC_KEY` | Server WireGuard public key |
| `DEV_PUBLIC_URL` | Development site's HTTPS origin, for example `https://radar-dev.example.com`; no path/query/fragment |

Obtain the known-hosts entry over your existing trusted admin SSH connection:

```bash
sudo awk '{print "10.77.0.1 " $1 " " $2}' /etc/ssh/ssh_host_ed25519_key.pub
```

Do not confuse the SSH host key, SSH deployment key, and WireGuard peer keys.
Never commit private keys or paste them into logs or pull requests.
Enable the **repository** variable `DEV_SSH_DEPLOY_ENABLED=true` only after these
settings and server firewall rules are ready and this workflow is merged. The job
condition cannot use an environment-only variable for this switch. Set
`DEV_PUBLIC_URL` before enabling deployment. Development checks `/radar-hosts.js`
there to identify a single-host instance, then checks its landing page and health.
Otherwise it verifies both application subdomains. Production always checks the workspace
and admin hosts directly without contacting the public site. Dispatch Deploy
development from `main`, choosing `scheduled` to retain recurring runs. The
workflow resolves the successful main CI release and deploys its exact image
digests. It does not repeat CI or publication. Failures before SSH leave the
running application unchanged. Active runs still block deployment safely; wait
for them to finish before trying again.

## Healthchecks.io monitoring

Monitoring is opt-in and uses Python's standard library on the host. No SMTP
configuration change is required; application test emails can stay in Mailpit.
Create five checks in a Radar Development project, with email notifications enabled:

| Check | Simple period | Grace time |
| --- | --- | --- |
| radar-dev-backup | 1 day | 1 hour |
| radar-dev-disk | 5 minutes | 10 minutes |
| radar-dev-api | 5 minutes | 10 minutes |
| radar-dev-research-worker | 5 minutes | 10 minutes |
| radar-dev-scheduler | 5 minutes | 10 minutes |

After merging the monitoring changes, update the host script checkout:

```bash
cd /opt/radar/source
sudo git pull --ff-only
sudo test -e /etc/radar/development.monitoring.json || sudo install -o root -g root -m 600 infra/monitoring.example.json /etc/radar/development.monitoring.json
sudo nano /etc/radar/development.monitoring.json
sudo python3 infra/scripts/healthchecks.py validate
```

Replace each placeholder with that check's complete `https://hc-ping.com/UUID`
URL. Keep the URLs out of git, screenshots, tickets and logs. Validation checks
permissions, unique URLs and supported URL format without sending any requests.
Actual configuration files ending in `.monitoring.json` are git-ignored.

Run the first checks and a real backup to establish the initial success signals:

```bash
sudo bash infra/scripts/monitor.sh
sudo bash infra/scripts/backup.sh
```

The monitor checks root filesystem space (at least 3 GiB free, less than 85% used)
and inode availability (at least 15% free). These thresholds assume the current
single-disk layout; add checks for other mounts if database or backups move.
It locates containers by Compose project/service labels, excluding one-off jobs,
requires exactly one running healthy service container, and executes the existing
API/database readiness or worker heartbeat-age probe. It never initiates research.
It does not establish that each research output succeeded or an email reached an inbox.

Healthy checks send success pings. Unhealthy checks withhold pings, allowing the
configured grace period to absorb normal deployments. Independent checks continue
even if a service or ping fails. If a service stays unhealthy, the monitoring host
stops, or outbound connectivity fails, Healthchecks alerts when the grace expires.
Long maintenance can be paused in the Healthchecks dashboard. Pause the research
and scheduler checks when intentionally running base/research-only modes as appropriate;
resume and verify pings when the services are enabled again.

`backup.sh` reports success only after backup, archive validation, checksum and
retention cleanup succeed. It reports failures via `/fail`; monitoring outages do
not change the original backup exit code. With no monitoring file, backup behavior
is unchanged. Deployment-triggered backups do not refresh this check, so they cannot
mask a broken daily backup cron job. This is not a substitute for restore drills.

In `sudo crontab -e`, retain the existing daily backup entry (do not duplicate it)
and add monitoring every five minutes. Example:

```cron
17 3 * * * /bin/bash /opt/radar/source/infra/scripts/backup.sh >> /var/log/radar-backup.log 2>&1
*/5 * * * * /bin/bash /opt/radar/source/infra/scripts/monitor.sh >> /var/log/radar-monitor.log 2>&1
```

Install the updated log rotation configuration:

```bash
sudo install -m 644 infra/radar-backup.logrotate /etc/logrotate.d/radar-backup
sudo systemctl is-active cron
sudo crontab -l
```

`monitor.sh` uses a separate nonblocking lock to avoid overlapping monitor runs
without blocking backups/deployments. Each subprocess and HTTP call has a timeout.
URLs and captured container output are never logged. No logs are sent to Healthchecks.
The optional environment override is `RADAR_ENVIRONMENT=production`; this selects
`/etc/radar/production.monitoring.json` and Compose project `radar-production`.
Use separate checks for production. Monitoring runs from the host checkout, so no
container rebuild or restart is needed for this integration.

Confirm all five checks turn green after the initial manual calls. Use the email
integration's test notification to verify delivery. A later controlled missed-ping
test should use a disposable check, not stop application services. This monitors
server-side readiness; an external public website uptime check is still separate.

## Operations and recovery

```bash
sudo bash infra/scripts/status.sh
sudo bash infra/scripts/logs.sh api
sudo bash infra/scripts/logs.sh research
sudo bash infra/scripts/logs.sh scheduler
```

Scripts use `/etc/radar/development.release` to identify the last successful SHA
and mode. A failed upgrade may have a newer database schema; inspect logs and
migration state before restarting an older release. Preserve the pre-upgrade dump.

To operate the last successful release manually, use a root shell:

```bash
sudo -i
source /opt/radar/source/infra/scripts/common.sh
load_release
# Inspect first, then use one of these as appropriate:
dc ps -a
# dc stop web api scheduler
# dc up -d --wait "${SERVICES[@]}"
```

If work was queued in base mode and you have chosen to execute it, call
`set_release "$SHA" research` then `dc up -d --wait "${SERVICES[@]}"` in this shell.
This starts billable work. Once it finishes, retry the deployment. Never delete
queued rows or clear leases just to bypass the deployment guard.

Backups/deployments/restores share a host lock. Do not manually run migrations
while these scripts or application writers are active. Docker starts enabled
services after reboot; opt-in profiles control creation, not already-created
container restart policies. To suspend research/schedules, stop their containers.

## Reuse for production

The frontend uses relative /api/v1 URLs and the same images work with another host.
RADAR_ENVIRONMENT selects a different env/release file, Compose project, and backup
folder. A separate server is required by this initial fixed-port/fixed-proxy-subnet
layout. Use production.env.example as a starting point, provide real SMTP, and set
RADAR_ENVIRONMENT=production consistently for operations and cron.

For subsequent releases, follow the [production update guide](../docs/production-deployment.md)
to deploy the successful main CI release and its pinned images. The manually
triggered **Deploy production** workflow requires [one-time setup](../docs/production-deployment-setup.md)
of a separate production tunnel, restricted SSH command, and GitHub environment.
It remains disabled until `PROD_SSH_DEPLOY_ENABLED=true` is set as a repository
variable. The manual SSH deployment path remains available.

Before paid launch, add independent backup storage/alerts, restore drills,
production monitoring, provider budget controls, safe database upgrades and
retention policies. Configure separate credentials and integration accounts.
This development setup does not provide database failover or zero-downtime updates.

## Stripe sandbox and live deployments

Follow [the Stripe deployment guide](../docs/stripe-deployment.md) for mode selection,
credentials, live catalogue mapping, webhook events, and acceptance checks.
Migration `20260915_0026` binds each database to one Stripe mode. Production requires
its own database; existing sandbox checkout records cannot be promoted to live.


## Approved retention operations

Radar-controlled host logs in `radar-backup.logrotate` rotate daily with 30
retained rotations. Container stdout/stderr remains bounded by the Compose
`local` logging driver at 3 × 10 MB per container.

The off-site Restic policy is enforced separately from backup success:

- database snapshots: 35 days,
- closure checkpoints: 65 days,
- local PostgreSQL dumps: existing 7-day cleanup.

After configuring a distinct `RADAR_RETENTION_PING_URL`, run and schedule:

```bash
sudo env RADAR_ENVIRONMENT=production python3 infra/scripts/offsite_backup.py retention
```

See [data retention](../docs/data-retention.md) and
[off-site backups](../docs/offsite-backups.md) for the policy and recovery
boundary.
