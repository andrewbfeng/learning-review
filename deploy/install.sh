#!/usr/bin/env bash
# Run from a trusted checkout on the target host. No downloaded app runs as root.
set -euo pipefail
cd "$(dirname "$0")/.."
root=/opt/learning-review
etc=/etc/learning-review
test "$(id -u)" = 0
. /etc/os-release
[[ "$ID" == ubuntu && "$VERSION_ID" == 24.04 ]]
systemd-analyze verify deploy/learning-review*.service deploy/learning-review-update.timer
python3 -I - <<'PY'
import sqlite3, urllib.request
with urllib.request.urlopen('https://api.github.com/repos/andrewbfeng/learning-review/git/ref/heads/main',timeout=15) as r:
    assert r.status==200
PY
if [[ ! -f "$root/ops/installed" ]]; then
  for path in "$root" "$etc" /etc/systemd/system/learning-review* /var/lib/learning-review-*; do
    if [[ -e "$path" ]]; then echo "Existing installation: $path" >&2; exit 1; fi
  done
  if ss -H -lnt '( sport = :18731 or sport = :18732 )' | grep -q .; then
    echo 'Port already in use' >&2; exit 1
  fi
  install -d -m 755 "$root" "$root/releases"
  install -d -m 700 "$root/ops" "$root/backups" "$etc"
  umask 077
  for stage in demo prod; do
    openssl rand -hex 24 > "$etc/$stage.password"
  done
  touch "$root/ops/installed"
else
  test -s "$etc/demo.password" && test -s "$etc/prod.password" || exit 1
  systemctl stop learning-review-update.timer
  if systemctl is-active --quiet learning-review-update.service; then
    echo 'Wait for the current update to finish and retry' >&2; exit 1
  fi
fi
install -m 600 deploy/delivery.py .github/workflows/ci.yml deploy/learning-review*.service deploy/learning-review-update.timer "$root/ops/"
install -m 644 deploy/learning-review*.service deploy/learning-review-update.timer /etc/systemd/system/
systemctl daemon-reload
systemctl start learning-review-update.service
systemctl enable learning-review@demo.service
systemctl enable --now learning-review-update.timer
curl --fail --silent --show-error http://127.0.0.1:18731/health
echo
