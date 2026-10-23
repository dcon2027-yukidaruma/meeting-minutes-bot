#!/usr/bin/env bash
set -Eeuo pipefail
umask 077
root="${MINUTES_ROOT:-/opt/dcon-minutes}"
release_sha="${MINUTES_RELEASE_SHA:-$(git rev-parse HEAD)}"
[[ "$release_sha" =~ ^[0-9a-f]{40}$ ]] || { echo "Invalid release SHA" >&2; exit 1; }
for file in config/runtime.env config/portal.env secrets/cloudflared-token; do
  [[ -f "$root/$file" ]] || { echo "Configure $file before portal deployment" >&2; exit 1; }
done
export MINUTES_ROOT="$root" MINUTES_RELEASE_SHA="$release_sha"
release="$root/releases/$release_sha"
mkdir -p "$release"
git archive "$release_sha" | tar -x -C "$release"
previous="$(readlink "$root/portal-current" || true)"

compose() {
  docker compose --project-name dcon-minutes --profile portal --file "$1/compose.yaml" \
    --env-file "$root/config/runtime.env" "${@:2}"
}
compose "$release" build bot
compose "$release" run --rm --no-deps portal \
  python -c 'from minutes_bot.portal import PortalSettings; PortalSettings().validate_runtime()'
if ! compose "$release" up -d --no-build --wait --wait-timeout 240 portal tunnel; then
  if [[ -n "$previous" && -f "$previous/compose.yaml" ]]; then
    export MINUTES_RELEASE_SHA="$(basename "$previous")"
    compose "$previous" up -d --no-build --wait --wait-timeout 240 portal tunnel
  fi
  exit 1
fi
ln -sfn "$release" "$root/portal-current"
echo "Portal deployment healthy: $release_sha"
