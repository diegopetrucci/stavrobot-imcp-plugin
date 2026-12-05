# iMCP bridge plugin for Stavrobot

Connects Stavrobot to [iMCP](https://github.com/mattt/iMCP), exposing approved
macOS-native services through a host-side authenticated bridge. Install it when a Stavrobot agent needs to
discover and use those native tools without putting personal-data access in a
group agent.

## Services

When enabled in iMCP (1.8.2+ minimum; documented through 1.9.0) and allowlisted on the bridge:

- Calendar (including `events_update`), Contacts, Reminders (update/delete,
  list create/rename/delete, recurrence, today/upcoming/overdue views, batch)
- Messages (attachments, `chatId`, `messages_attachment_read`), Phone calls,
  Voicemail
- Mail (read-only search/read plus `mail_compose` draft), Notes (create,
  tags), Voice Memos
- Photos (albums, fetch, image fetch, contact sheet, picker)
- Files (folders chosen in iMCP Settings; writes need iMCP's "Allow tools
  that make changes", off by default)
- Music (including playlists), Home (HomeKit; requires the self-signed iMCP
  Helper)
- Location, Maps, Weather, Shortcuts, Capture (camera, audio, screenshot),
  Utilities

Mail, Notes, Voice Memos, Voicemail, and Messages attachments need folder
access granted in iMCP. The bridge caps responses at 256 KiB with a 10 s call
timeout, so large binary results (audio, attachments, captures) may be
truncated or fail; text and transcripts work.

## Prerequisites

- A Mac running iMCP **1.8.2 or newer**, with the bundled
  `Contents/MacOS/imcp-server` executable and the services you want enabled.
- The host bridge, a bridge token, and a tool allowlist prepared by the
  operator (see [`DEPLOY.md`](DEPLOY.md)). The bridge uses the bundled stdio
  server; the plugin only uses the authenticated HTTP contract.

## Install

Tell Stavrobot to install
[`https://github.com/diegopetrucci/stavrobot-imcp-plugin`](https://github.com/diegopetrucci/stavrobot-imcp-plugin).
The operator must prepare the host bridge and its protected token and allowlist
before invoking a tool; the detailed, manual sequence is in
[`DEPLOY.md`](DEPLOY.md).

## Configuration

Configure these values through Stavrobot's trusted plugin settings or another
protected host-side configuration path. Never paste `bridge_token` into agent
chat.

### `bridge_url`

The HTTP URL of the host iMCP bridge.

Default: `http://host.docker.internal:8766/bridge`

The plugin runs inside `plugin-runner`, where `127.0.0.1` and `localhost` refer
to the container rather than the Mac host. Use `host.docker.internal` for the
host bridge.

### `bridge_token`

The shared secret created by the operator for the host bridge (use the random
token from `scripts/create_token.sh`; weak hand-chosen values can be guessed
offline from captured MACs). It is an HMAC key: the plugin signs each request
(`Authorization: IMCP-HMAC-V1`) and verifies the bridge's `IMCP-Response-MAC`,
and the token itself is never sent on the wire. Store it only in the protected
host-side secret/configuration path. The tools never include it in output or
error messages.

Update the host bridge before the plugin. An updated plugin talking to an old
bridge fails closed (`bridge_auth_failed` for `list_tools`, `unknown_outcome`
for `call_tool`).

## Tools

### `imcp_list_tools`

Lists the names and input schemas currently exposed by the authenticated
bridge. The result depends on the iMCP services enabled by the operator and
the host bridge allowlist.

### `imcp_call`

Forwards one exact iMCP tool name and a JSON object of arguments through the
authenticated bridge, preserving its structured result, error, and `truncated`
fields.

## Canonical repository and migration provenance

The official plugin bundle is the repository root: `manifest.json` must remain
at that root, alongside `_bridge.py`, `config.json.example`, `imcp_call/`, and
`imcp_list_tools/`. Do not publish or install a `plugin/imcp/` subtree as a
replacement for this root layout. This checkout also contains the host bridge
and operator source; preparing it does not install the plugin, create a token,
start a bridge, connect to live iMCP, or verify a Stavrobot deployment.

[`diegopetrucci/stavrobot-imcp`](https://github.com/diegopetrucci/stavrobot-imcp)
is the read-only predecessor retained as migration and rollback provenance.
The original import was the predecessor branch `chore/imcp-1.6-catch-up`
([PR #4](https://github.com/diegopetrucci/stavrobot-imcp/pull/4)) at
`6cff19f7b1d1f5bdd791892f476b79bf1cadff4b`; at that time predecessor `main`
was one commit behind it. Later, predecessor `main` through `c208488` (PRs
[#5](https://github.com/diegopetrucci/stavrobot-imcp/pull/5) stdio transport
and [#6](https://github.com/diegopetrucci/stavrobot-imcp/pull/6) iMCP 1.8.2
credential/1.8.3 services) was ported here. The predecessor is not an active publishing source and has not
been archived by this change; archive it only after consumers, deployment
configuration, and rollback checks have migrated to this repository. If
rollback is needed before then, keep it read-only and restore the last
known-good reviewed bundle and host revision using [`DEPLOY.md`](DEPLOY.md);
do not resume publishing from the predecessor.

## Component layout

The integration has separate host, plugin, and operator boundaries:

```text
iMCP app (>=1.8.2; macOS permissions and manual client approval)
  -> bundled Contents/MacOS/imcp-server over stdio
  -> bridge/server.py at 127.0.0.1:8766/bridge (authenticated host bridge)
  -> host.docker.internal:8766/bridge (plugin-runner route)
  -> repository-root plugin contract (Stavrobot plugin bundle)
  -> Stavrobot plugin tools and the approved agent
```

- `bridge/server.py` owns the authenticated HTTP boundary and launches the
  bundled `imcp-server` through the official MCP SDK stdio client. The bridge
  HTTP request/response contract is unchanged; see
  [`bridge/README.md`](bridge/README.md) for its contract and lifecycle.
- The bundled stdio entrypoint is supported only by iMCP **1.8.2 or newer** (documented through 1.9.0). iMCP 1.9.0 can trust clients by code signature, but it doesn't verify interpreter clients such as python, so the bridge still connects through approval plus the client credential file.
  Do not substitute network discovery or a manually selected TCP port.
- The plugin tools are `imcp_list_tools` and `imcp_call`. Host-only source is
  co-located under `bridge/`, `stavrobot_imcp/`, and `scripts/`; it is not part
  of the plugin tool contract. See [`MAINTAINING.md`](MAINTAINING.md).
- The bridge token, host allowlist, and installed plugin configuration are
  separate operator-managed configuration. Keep credentials out of this
  repository, agent chat, command output, and logs.

## Python 3.14 setup and local verification

From the repository root, create the explicit Python 3.14 environment and
install the pinned dependencies:

```sh
python3.14 -m venv .venv
./.venv/bin/python -m pip install -r requirements.txt
```

Run the local suite with:

```sh
./.venv/bin/python -m pytest -v
```

The suite includes [`tests/test_bridge_sdk.py`](tests/test_bridge_sdk.py),
which uses the official MCP Python SDK against a local newline-delimited
fixture. It verifies initialization and readiness cancellation, setup and
in-flight cancellation, reconnect after disconnect without replaying a call,
and idle/in-flight cleanup. These are local fixture checks only; they do not
start the installed iMCP app, invoke a live iMCP tool, or verify network access
from Stavrobot `plugin-runner`.

## Short operator path

For startup after login and automatic bridge crash recovery, prepare the token
and allowlist, then run:

```sh
./.venv/bin/python scripts/install_login_services.py
```

This installs a bridge LaunchAgent and an iMCP app login LaunchAgent. The
login-service prerequisite is an already-installed app at
`/Applications/iMCP.app`; this repository only opens it and does not install
or copy the app. The bridge restarts after exits with a 30-second throttle.
The tmux helper (`scripts/start-stavrobot-imcp-bridge`) and the bridge
LaunchAgent are mutually exclusive supervisors: running both on
`127.0.0.1:8766` causes port-conflict retries and log growth. Stop one
supervisor before starting the other. See the login-startup section in
`DEPLOY.md` for configuration checks and uninstall instructions. After a
reboot, the Mac must be unlocked and the user logged in; this is not a
pre-login daemon.

For an approved deployment, use this sequence rather than treating local tests
as deployment evidence:

1. Read [`DEPLOY.md`](DEPLOY.md), including its safety gates. Select only the
   required iMCP services and permissions, keep the bridge on
   `127.0.0.1:8766`, create the protected token and explicit tool allowlist in
   a trusted host terminal, start the host bridge as directed, and manually
   approve the first iMCP client connection. Start with an approved read-only
   operation.
2. Follow [`MAINTAINING.md`](MAINTAINING.md), then publish the repository
   root as the standalone plugin URL or copy only the root plugin contract
   files (`manifest.json`, `_bridge.py`, `config.json.example`, `imcp_call/`,
   and `imcp_list_tools/`) into the installed plugin bundle. Configure its
   `bridge_url` and `bridge_token` through Stavrobot's trusted settings path.
   The plugin URL uses `host.docker.internal:8766`;
   `127.0.0.1` inside `plugin-runner` is the container, not the host.
3. Follow [DEPLOY.md's plugin-runner reachability checks](DEPLOY.md#6-required-reachability-verification-from-plugin-runner).
   The authenticated check must run from the actual `plugin-runner` as the
   dedicated plugin user. Do not widen the host bind to `0.0.0.0` to work
   around a failed container check, and keep iMCP excluded from every
   `telegram-group-*` agent.

The operator sequence above is not evidence that installation or live
verification has occurred. The deployment runbook remains the source of truth
for manual approvals, secret handling, rollback, and live iMCP/Stavrobot
verification.

## Host bridge command (operator instruction)

The host bridge is authenticated and host-only. Once the manual prerequisites
in [`DEPLOY.md`](DEPLOY.md) are complete, run the repository helper from its
root:

```sh
scripts/start-stavrobot-imcp-bridge
```

The helper requires the protected token at `~/.config/imcp-bridge.token` and a
non-empty, owner-only allowlist at `~/.config/imcp-bridge-tools.json`. It passes
both paths with `--token-file` and `--allowlist-file`, and starts the bridge on
`127.0.0.1:8766/bridge` with the required `--call-timeout 10` setting. It accepts
JSON `POST` operations for `health`, `list_tools`, and `call_tool`; this plugin
HTTP contract is unchanged by the stdio migration. If the optional private
`~/.config/imcp-client.credential` file exists, it also passes
`--client-credential-file` (see DEPLOY.md). This command is documentation only;
it was not run as part of authoring this README, and repository setup and tests
do not start a persistent bridge.

## Secondary feature: metadata probe

The original read-only metadata probe remains available as a secondary
feature, separate from the bridge/plugin deployment. After enabling only the
approved iMCP services and completing any macOS permission prompts, run it in
the logged-in macOS session:

```sh
./.venv/bin/python scripts/probe_imcp.py --timeout 300
```

The probe launches the bundled `imcp-server` over stdio and identifies itself
as `imcp-tools-probe`. iMCP may show a **Connection Request** window on the
first connection; review and approve that client manually. The probe performs
the MCP handshake and requests only `tools/list`; it never invokes an MCP tool,
never retries automatically, and writes only tool names, descriptions, and
input schemas to `docs/imcp-tools.md`. Its outer `--timeout 300` bound covers
the read-only handshake and listing.

## Transport rollback

If the stdio migration cannot be deployed, stop the active bridge supervisor
and deploy the last known-good repository revision as a complete unit, with its
matching requirements; do not mix old transport files with this revision's
dependencies. The full procedure is in
[`DEPLOY.md`](DEPLOY.md#stdio-transport-migration-and-rollback).

## Remove the local environment

To undo the local virtual-environment setup, run:

```sh
rm -rf .venv
```

This removes only the repository's ignored virtual environment. Re-run the
setup commands above to recreate it.
