#!/usr/bin/env bash
# Production uses the public origin only to derive and verify the two application hosts.
set -Eeuo pipefail
base=${1%/}
environment=${2-production}
[[ "$base" =~ ^https://[A-Za-z0-9.-]+(:[0-9]+)?$ ]] || { echo 'Expected an HTTPS origin.' >&2; exit 1; }
[[ "$environment" == production || "$environment" == development ]] || { echo 'Unknown environment.' >&2; exit 1; }

read_endpoint() {
  local response status
  # Do not follow redirects, even if the destination returns a healthy response.
  if ! response=$(curl --disable --proto '=https' --fail --silent --show-error \
    --retry 5 --retry-connrefused --retry-delay 3 --max-time 15 --write-out $'\n%{http_code}' "$1"); then
    echo "Request failed for $1" >&2
    return 1
  fi
  status=${response##*$'\n'}
  [[ "$status" == 200 ]] || { echo "Unexpected HTTP $status for $1" >&2; return 1; }
  printf '%s' "${response%$'\n'*}"
}

check_api() {
  read_endpoint "$1/health" | python3 -c '
import json, sys
try:
    health = json.load(sys.stdin)
except ValueError:
    raise SystemExit(f"Invalid health response from {sys.argv[1]}")
if not isinstance(health, dict) or health.get("status") != "ok":
    raise SystemExit(f"Unhealthy API at {sys.argv[1]}")
' "$1/health"
}

expected="window.radarPublicOrigin = \"$base\";"
# Only single-host development has an app on the base domain. Split
# deployments must pass both application checks even when the base is offline.
if [[ "$environment" == development ]] && config=$(read_endpoint "$base/radar-hosts.js") &&
    [[ "$config" == *'window.radarPublicOrigin = null;' ]]; then
  read_endpoint "$base/" >/dev/null
  check_api "$base"
  echo 'Single-host development website and API checks passed.'
  exit 0
fi

for app in workspace admin; do
  target="https://$app.${base#https://}"
  login=/radar/login
  if [[ "$app" == admin ]]; then login=/admin/login; fi
  config=$(read_endpoint "$target/radar-hosts.js")
  [[ "$config" == "$expected" ]] || { echo "Unexpected configuration at $target/radar-hosts.js" >&2; exit 1; }
  for path in / "$login"; do
    page=$(read_endpoint "$target$path")
    if [[ "$page" != *'<div id="root">'* || "$page" != *'src="/radar-hosts.js"'* ]]; then
      echo "Missing application markup at $target$path" >&2
      exit 1
    fi
  done
  check_api "$target"
  echo "$app root, sign-in route, host configuration and API checks passed."
done
