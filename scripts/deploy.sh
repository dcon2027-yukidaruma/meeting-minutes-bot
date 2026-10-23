#!/usr/bin/env bash
set -Eeuo pipefail
umask 077
root="${MINUTES_ROOT:-/opt/dcon-minutes}"
release_sha="${MINUTES_RELEASE_SHA:-$(git rev-parse HEAD)}"
[[ "$release_sha" =~ ^[0-9a-f]{40}$ ]] || { echo "Invalid release SHA" >&2; exit 1; }
[[ -f "$root/config/runtime.env" && -f "$root/secrets/google-token.json" ]] || {
  echo "Configure runtime.env and Google OAuth before enabling CD" >&2; exit 1;
}
export MINUTES_ROOT="$root" MINUTES_RELEASE_SHA="$release_sha"
if [[ -f "$root/config/portal.env" ]]; then
  [[ -f "$root/secrets/cloudflared-token" ]] || { echo "Tunnel token is missing" >&2; exit 1; }
  export COMPOSE_PROFILES=portal
fi
release="$root/releases/$release_sha"
mkdir -p "$release"
git archive "$release_sha" | tar -x -C "$release"
previous="$(readlink "$root/current" || true)"

# The Sakura token travels through the Actions secret, never a command argument or build context.
python3 - "$root/config/runtime.env" <<'PY'
import os
import pathlib
import sys
token = os.environ.get('SAKURA_API_KEY', '')
if not token or '\n' in token or '\r' in token:
    raise SystemExit('SAKURA_API_KEY Actions secret is missing or invalid')
path = pathlib.Path(sys.argv[1])
lines = [line for line in path.read_text().splitlines() if not line.startswith('SAKURA_API_KEY=')]
temporary = path.with_suffix('.env.next')
temporary.write_text('\n'.join(lines) + '\nSAKURA_API_KEY=' + token + '\n')
temporary.chmod(0o600)
temporary.replace(path)
PY
unset SAKURA_API_KEY

docker compose --project-name dcon-minutes --file "$release/compose.yaml" \
  --env-file "$root/config/runtime.env" build
docker compose --project-name dcon-minutes --file "$release/compose.yaml" \
  --env-file "$root/config/runtime.env" run --rm --no-deps bot \
  python -c 'from minutes_bot.config import Settings; Settings().validate_runtime()'

rollback() {
  echo "Deployment health check failed; restoring the previous application image" >&2
  if [[ -n "$previous" && -f "$previous/compose.yaml" ]]; then
    export MINUTES_RELEASE_SHA="$(basename "$previous")"
    docker compose --project-name dcon-minutes --file "$previous/compose.yaml" \
      --env-file "$root/config/runtime.env" up -d --no-build --wait --wait-timeout 240
  fi
}
if ! docker compose --project-name dcon-minutes --file "$release/compose.yaml" \
  --env-file "$root/config/runtime.env" up -d --no-build --wait --wait-timeout 240; then
  rollback
  exit 1
fi
ln -sfn "$release" "$root/current"
if [[ "${COMPOSE_PROFILES:-}" == portal ]]; then
  ln -sfn "$release" "$root/portal-current"
fi
echo "Deployment healthy: $release_sha"
