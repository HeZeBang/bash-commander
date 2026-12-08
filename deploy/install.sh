#!/bin/sh
# Installs bash-commander behind supergateway + tailscale serve.
set -eu
repo=$(cd "$(dirname "$0")/.." && pwd)
conf_dir="$HOME/.config/quick-pi-mcp"
unit="$HOME/.config/systemd/user/quick-pi-mcp-bridge.service"
host=${PUBLIC_HOST:-$(tailscale status --self --json | python3 -c 'import json,sys;print(json.load(sys.stdin)["Self"]["DNSName"].rstrip("."))')}

mkdir -p "$conf_dir" "$HOME/work"
chmod 700 "$conf_dir"
[ -f "$conf_dir/config.json" ] || cp "$repo/deploy/config.example.json" "$conf_dir/config.json"
[ -f "$conf_dir/token.env" ] || { printf 'SUPERGATEWAY_API_KEY=%s\n' "$(openssl rand -hex 32)" > "$conf_dir/token.env"; }
chmod 600 "$conf_dir/token.env"

sed -e "s#python3 [^ ]*/server.py#python3 $repo/server.py#" \
    -e "s#--root [^ ]*#--root $HOME/work#" \
    -e "s#/home/zambar/.nvm/versions/node/[^/]*/bin/npx#$(command -v npx)#" \
    "$repo/deploy/quick-pi-mcp-bridge.service" > "$unit"
systemctl --user daemon-reload
systemctl --user enable --now quick-pi-mcp-bridge.service
tailscale serve --bg --set-path /code 8012
echo "MCP URL: https://$host/code"
echo "Bearer:  $(cut -d= -f2 "$conf_dir/token.env")"
