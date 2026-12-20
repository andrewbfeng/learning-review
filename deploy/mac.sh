#!/usr/bin/env bash
# Usage: bash deploy/mac.sh install|demo|prod|status|promote HOST KEY [FULL_SHA]
set -euo pipefail
cd "$(dirname "$0")/.."
action=${1:?install, demo, status, prod or promote}
host=${2:?ubuntu@host}
key=${3:?path to private SSH key}
[[ "$host" =~ ^[A-Za-z0-9_]+@[A-Za-z0-9.-]+$ && -f "$key" ]] || exit 2
remote=(ssh -o IdentitiesOnly=yes -o ForwardAgent=no -i "$key")
case "$action" in
  install)
    [[ $(git rev-parse HEAD) == "$(git ls-remote origin refs/heads/main | cut -f1)" ]] || {
      echo 'Use a checkout of current main.' >&2; exit 1;
    }
    # Transfer tracked deployment files only; never transfer the key or local settings.
    git archive HEAD deploy .github/workflows/ci.yml | "${remote[@]}" "$host" \
      'set -eu; dir=$(mktemp -d); tar -x -C "$dir"; sudo -n bash "$dir/deploy/install.sh"'
    ;;
  status)
    "${remote[@]}" "$host" 'systemctl list-timers learning-review-update.timer; sudo -n journalctl -u learning-review-update.service -n 15 --no-pager; for p in 18731 18732; do curl -fsS http://127.0.0.1:$p/health || echo "inactive $p"; echo; done'
    ;;
  demo|prod)
    port=18731
    if [[ "$action" == prod ]]; then port=18732; fi
    echo "http://127.0.0.1:$port   user: review"
    echo "Password will replace your clipboard. Paste it in the browser only."
    "${remote[@]}" "$host" "sudo -n cat /etc/learning-review/$action.password" | tr -d '\n' | pbcopy
    "${remote[@]}" -o ExitOnForwardFailure=yes -N -L "127.0.0.1:$port:127.0.0.1:$port" "$host"
    ;;
  mcp-demo)
    dir="$HOME/.config/learning-review"
    umask 077
    mkdir -p "$dir"
    secret=$(mktemp "$dir/new.XXXXXXXX")
    trap 'rm -f "$secret"' EXIT
    "${remote[@]}" "$host" 'sudo -n cat /etc/learning-review/demo.password' > "$secret"
    grep -Eq '^[0-9a-f]{48}$' "$secret"
    python3 -I -c 'import hmac, pathlib, sys
p = pathlib.Path(sys.argv[1])
p.write_text(hmac.new(p.read_bytes().strip(), b"learning-review/mcp-v1", "sha256").hexdigest())' "$secret"
    mv "$secret" "$dir/demo.password"
    ;;
  promote)
    sha=${4:?Full DEMO commit SHA required}
    [[ "$sha" =~ ^[0-9a-f]{40}$ ]] || exit 2
    read -r -p "Promote DEMO $sha to production? Enter the full SHA again: " approved
    [[ "$approved" == "$sha" ]] || exit 1
    "${remote[@]}" "$host" "sudo -n /usr/bin/python3 -IB /opt/learning-review/ops/delivery.py promote $sha && sudo -n systemctl enable learning-review@prod.service"
    ;;
  *) exit 2 ;;
esac
