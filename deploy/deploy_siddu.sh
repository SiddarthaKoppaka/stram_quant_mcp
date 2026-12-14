#!/usr/bin/env bash
set -euo pipefail

# Build and roll out stram-quant-mcp under the stram-quant service user on SIDDU.
# Designed to be run by the self-hosted GitHub Actions runner (User=stram-quant) or manually via:
#   sudo -u stram-quant -H bash deploy/deploy_siddu.sh

export XDG_RUNTIME_DIR="${XDG_RUNTIME_DIR:-/run/user/$(id -u)}"
SHA="${GITHUB_SHA:-$(git rev-parse --short HEAD)}"
IMAGE_SHA="localhost/stram-quant-mcp:${SHA}"
IMAGE_DEPLOYED="localhost/stram-quant-mcp:deployed"
QUADLET="${HOME}/.config/containers/systemd/stram-quant-mcp.container"

podman build -f Dockerfile -t "${IMAGE_SHA}" .
podman tag "${IMAGE_SHA}" "${IMAGE_DEPLOYED}"

if [[ -f "${QUADLET}" ]]; then
  sed -i "s|^Image=.*|Image=${IMAGE_DEPLOYED}|" "${QUADLET}"
fi

systemctl --user daemon-reload
systemctl --user restart stram-quant-mcp.service

for _ in $(seq 1 25); do
  if curl -fsS --max-time 3 http://127.0.0.1:8800/health/ready >/dev/null; then
    echo "stram-quant-mcp healthy on ${SHA}"
    exit 0
  fi
  sleep 2
done

echo "stram-quant-mcp health check failed" >&2
systemctl --user status stram-quant-mcp.service --no-pager || true
exit 1
