#!/usr/bin/env bash
set -euo pipefail

UPSTREAM_URL="https://github.com/neospektra/bambu-farm-monitor.git"
UPSTREAM_COMMIT="255880c"
TMP_DIR=".upstream_tmp"

echo "Cloning upstream at pinned commit ${UPSTREAM_COMMIT}..."
rm -rf "${TMP_DIR}"
git clone "${UPSTREAM_URL}" "${TMP_DIR}"
git -C "${TMP_DIR}" checkout "${UPSTREAM_COMMIT}"

echo "Removing forbidden upstream files (SEC-03)..."
rm -f "${TMP_DIR}/scripts/install-windows.ps1"
rm -f "${TMP_DIR}/web/settings.html" "${TMP_DIR}/web/setup.html"

echo "Done. Review and merge upstream application files into this repo, then remove ${TMP_DIR}."
echo "Remember to remove [program:config-api] from supervisord.conf and wire app/log_sanitizer.py, app/status_serializer.py, and app/mqtt_pushall.py."
