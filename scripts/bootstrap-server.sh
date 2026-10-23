#!/usr/bin/env bash
# One-time administrator setup; no credentials are embedded in this script.
set -Eeuo pipefail
[[ "$EUID" -eq 0 ]] || { echo "Run with sudo" >&2; exit 1; }
target_user="${1:-${SUDO_USER:-}}"
[[ -n "$target_user" && "$target_user" != root ]] || { echo "Specify runner user" >&2; exit 1; }
id "$target_user" >/dev/null
target_group="$(id -gn "$target_user")"
export DEBIAN_FRONTEND=noninteractive
apt-get update
apt-get -o DPkg::Lock::Timeout=120 install -y docker.io docker-compose-v2 git curl rsync python3
systemctl enable --now docker
usermod -aG docker "$target_user"
loginctl enable-linger "$target_user"
install -d -o "$target_user" -g "$target_group" -m 700 /opt/dcon-minutes
install -d -o "$target_user" -g "$target_group" -m 700 \
  /opt/dcon-minutes/config /opt/dcon-minutes/releases /opt/dcon-minutes/runner
install -d -o 10001 -g 10001 -m 700 /opt/dcon-minutes/data
install -d -o 10001 -g 10001 -m 711 /opt/dcon-minutes/secrets
echo "Server prerequisites installed. Reconnect SSH for Docker group membership."
