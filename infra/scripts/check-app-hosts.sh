#!/usr/bin/env bash
# Read-only smoke test during coexistence with the application-hosted public site.
set -Eeuo pipefail
base=${1%/}
[[ "$base" =~ ^https://[A-Za-z0-9.-]+(:[0-9]+)?$ ]] || { echo 'Expected an HTTPS origin.' >&2; exit 1; }

read_endpoint() {
  # Never follow a redirect to a different host and accidentally count it as healthy.
  curl --proto '=https' --fail --silent --show-error --location --max-redirs 0 \
    --retry 5 --retry-connrefused --retry-delay 3 --max-time 15 "$1"
}

config=$(read_endpoint "$base/radar-hosts.js")
if [[ "$config" == *'window.radarPublicOrigin = null;' ]]; then
  echo 'Single-host configuration detected.'
  exit 0
fi
[[ "$config" == "window.radarPublicOrigin = \"$base\";" ]] || { echo 'Unexpected host configuration.' >&2; exit 1; }
for app in workspace admin; do
  target="https://$app.${base#https://}"
  login=/radar/login
  if [[ "$app" == admin ]]; then login=/admin/login; fi
  app_config=$(read_endpoint "$target/radar-hosts.js")
  [[ "$app_config" == "$config" ]] || { echo "Unexpected $app configuration." >&2; exit 1; }
  page=$(read_endpoint "$target$login")
  [[ "$page" == *'<div id="root">'* ]] || { echo "Missing $app login page." >&2; exit 1; }
  read_endpoint "$target/health" | python3 -c '
import json, sys
if json.load(sys.stdin).get("status") != "ok":
    raise SystemExit("Unhealthy API")
'
  redirect=$(curl --proto '=https' --fail --silent --show-error --max-time 15 --output /dev/null \
    --write-out '%{http_code} %{redirect_url}' "$base$login?check=1")
  [[ "$redirect" == "302 $target$login?check=1" ]] || { echo "Unexpected $app redirect." >&2; exit 1; }
  echo "$app sign-in route, host configuration, API and legacy redirect passed."
done
