# bash-commander

A small, pi-style MCP tool server for turning an MCP client (Amazon Quick, Claude Desktop, anything that speaks MCP) into a usable coding harness on Linux.

Thirteen tools, one loopback bridge, no telemetry, no configuration tool the model can use to widen its own sandbox.

## Tools

| Tool | What it does |
|---|---|
| `read` | Numbered lines (`12→text`), `offset`/`limit`, hard caps, truncation notice with the next offset |
| `write` | Whole-file write (creates parents, 2 MiB cap) |
| `edit` | Exact-string replace; missing or non-unique matches fail with candidate line numbers and context |
| `apply_patch` | Codex-style `*** Begin Patch` envelope: add / update (multi-hunk) / move / delete, one call |
| `grep` | ripgrep directly (`--json`), `path:line:text`, total count, `files_only` |
| `find` | fd directly, glob pattern, newest first |
| `ls` | Directory listing, directories first |
| `bash` | One shell command in the root, returns exit code and truncated output |
| `exec_command` | Starts a command; returns `exit=…` if it finished or `session=…` if it is still running |
| `write_stdin` | Poll or write to that session; `""` polls, `"\u0003"` sends SIGINT |
| `repo_map` | git branch/status, manifests, file mix, hot files, top-level dirs — orientation in one call |
| `read_block` | The enclosing function/class around a line or symbol |
| `symbol_outline` | Functions/classes/types with line anchors for `read_block` |

## Install

Requirements: Linux, Python 3.10+, `rg`, `fd`, `node`/`npx` (for supergateway), `tailscale` (for the HTTPS entry).

```sh
git clone git@github.com:HeZeBang/bash-commander.git
cd bash-commander
./deploy/install.sh
```

`install.sh` writes `~/.config/quick-pi-mcp/{config.json,token.env}` (0700/0600), installs and starts `quick-pi-mcp-bridge.service`, and maps `https://<host>.<tailnet>.ts.net/code` to `127.0.0.1:8012` with `tailscale serve` (tailnet only — never Funnel).

Two deployment details matter:

- `tailscale serve --set-path /code` strips the prefix, so supergateway listens on `/` while the public URL stays `/code`.
- The bridge runs `--stateful`: `exec_command`/`write_stdin` need the same MCP session, and the client must echo the `Mcp-Session-Id` header it gets from `initialize`.

Add it in the MCP client:

| Field | Value |
|---|---|
| URL | `https://<host>.<tailnet>.ts.net/code` |
| Auth | Custom header `Authorization: Bearer <token from token.env>` |
| Host | from this desktop |

## Config

`~/.config/quick-pi-mcp/config.json`:

```json
{
  "root": "~/work",
  "read":  { "max_lines": 2000, "max_bytes": 49152 },
  "grep":  { "max_matches": 100, "max_files": 200 },
  "find":  { "limit": 200 },
  "bash":  { "timeout_s": 120, "max_output_bytes": 65536 },
  "write": { "max_bytes": 2097152 },
  "blocked_commands": ["sudo", "dd", "mkfs", "mount", "shutdown"]
}
```

Working directory is fixed to `root`: relative paths resolve there, absolute paths must stay inside it (symlinks are resolved first). There is intentionally no tool that changes the root or the config.

## Security model

- Every path is realpath-checked against `root`; escapes return `outside_root`.
- `blocked_commands` prefix-matches the first token of `bash`/`exec_command`.
- Output, read and write sizes are capped so one call cannot flood the client's context.
- No telemetry, no usage stats, no tool history on disk, no `set_config_value`.
- The bridge binds `127.0.0.1`; the only ingress is the tailnet-only `tailscale serve` path with a Bearer token.
- It is **not** a sandbox: tools run as your user. Use a container if you need isolation.

## Verify

```sh
python3 -m unittest discover -s tests -v
systemctl --user is-active quick-pi-mcp-bridge
tailscale serve status | grep /code
TOKEN=$(cut -d= -f2 ~/.config/quick-pi-mcp/token.env)
curl -sS --noproxy '*' -H "Authorization: Bearer $TOKEN" \
     -H 'Content-Type: application/json' -H 'Accept: application/json, text/event-stream' \
     -d '{"jsonrpc":"2.0","id":1,"method":"tools/list","params":{}}' \
     https://<host>.<tailnet>.ts.net/code | head -c 400
```

## Smoke test

```sh
MCP_URL=https://<host>.<tailnet>.ts.net/code \
MCP_TOKEN=$(cut -d= -f2 ~/.config/quick-pi-mcp/token.env) \
python3 scripts/probe.py
```

It performs initialize → tools/list → read → ls → exec_command → write_stdin → outside_root and prints one line per step.

## Uninstall

```sh
systemctl --user disable --now quick-pi-mcp-bridge
tailscale serve --set-path /code off
rm -rf ~/.config/quick-pi-mcp ~/.config/systemd/user/quick-pi-mcp-bridge.service
```

## License

MIT.
