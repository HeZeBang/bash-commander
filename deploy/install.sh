#!/bin/sh
# Installs bash-commander behind supergateway + a tailnet-only tailscale serve path.
set -eu
repo=$(cd "$(dirname "$0")/.." && pwd)
conf_dir="$HOME/.config/quick-pi-mcp"
unit="$HOME/.config/systemd/user/quick-pi-mcp-bridge.service"
root=${ROOT:-$HOME/work}
python=${PYTHON:-$(command -v python3)}
npx=${NPX:-$(command -v npx)}
host=${PUBLIC_HOST:-$(tailscale status --self --json | python3 -c 'import json,sys;print(json.load(sys.stdin)["Self"]["DNSName"].rstrip("."))')}

mkdir -p "$conf_dir" "$root"
chmod 700 "$conf_dir"
[ -f "$conf_dir/config.json" ] || cp "$repo/deploy/config.example.json" "$conf_dir/config.json"
[ -f "$conf_dir/token.env" ] || printf 'SUPERGATEWAY_API_KEY=%s\n' "$(openssl rand -hex 32)" > "$conf_dir/token.env"
chmod 600 "$conf_dir/token.env"

# Paths are substituted as whole placeholders so quotes around --stdio survive.
sed -e "s#@BINPATH@#$(dirname "$npx")#" \
    -e "s#@NPX@#$npx#" \
    -e "s#@PYTHON@#$python#" \
    -e "s#@REPO@#$repo#" \
    -e "s#@ROOT@#$root#" \
    "$repo/deploy/quick-pi-mcp-bridge.service" > "$unit"

systemctl --user daemon-reload
systemctl --user enable --now quick-pi-mcp-bridge.service
# tailscale serve strips the mount prefix, so the bridge serves '/' and the URL is /code.
tailscale serve --bg --set-path /code 8012
echo "MCP URL: https://$host/code"
echo "Bearer:  $(cut -d= -f2 "$conf_dir/token.env")"
