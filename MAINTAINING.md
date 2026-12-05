# Maintaining the iMCP bridge plugin

This repository is the sole active source of truth for both the Stavrobot
plugin and its host-side iMCP bridge. The plugin contract remains at the
repository root:
`manifest.json`, `_bridge.py`, `config.json.example`, `imcp_call/`, and
`imcp_list_tools/`. Host runtime code is maintained alongside it under
`bridge/`, `stavrobot_imcp/`, and `scripts/`.

## Canonical ownership and migration provenance

The supported install URL is
`https://github.com/diegopetrucci/stavrobot-imcp-plugin`. The plugin runner
requires `manifest.json` at the root of the installable bundle. Publish or
install this repository root; do not restore the former `plugin/imcp/` subtree
layout or publish a host-bridge-only checkout. Keep the root manifest and the
root plugin directories in place when changing the co-located host source.

`https://github.com/diegopetrucci/stavrobot-imcp` is the read-only predecessor
for the migration. The original import was the predecessor branch
`chore/imcp-1.6-catch-up`
([PR #4](https://github.com/diegopetrucci/stavrobot-imcp/pull/4)) at
`6cff19f7b1d1f5bdd791892f476b79bf1cadff4b`; at that time predecessor `main`
was one commit behind it. Later, predecessor `main` through `c208488` (PRs #5
stdio transport and #6 iMCP 1.8.2 credential/1.8.3 services) was ported here.
Keep this branch/SHA as exact provenance; do not silently substitute
predecessor `main` when reviewing or restoring the migration.

The predecessor remains available as a rollback reference, is not an active
publishing source, and has not been archived by this change. Archive it only
after consumers, deployment configuration, and rollback checks have migrated
to this repository. Until then, keep it read-only. If a rollback is required,
restore the last known-good reviewed plugin bundle and host revision using the
deployment runbook; do not publish a rollback from the predecessor. The
existing-deployment reconciliation required before archival is documented in
[`DEPLOY.md`](DEPLOY.md#existing-predecessor-deployment-reconciliation-before-archival).

The live `config.json` is installation configuration and is ignored by git.
Never copy it, credentials, caches, or other local configuration into source
control.

## Host transport compatibility

The host bridge requires iMCP **1.8.2 or newer** (minimum unchanged; documented through 1.9.0) and launches the app's bundled
`Contents/MacOS/imcp-server` through the official MCP SDK stdio client. The
plugin runner never launches that process and does not speak stdio; it
continues to use the authenticated HTTP `POST` contract at `bridge_url`, signed with
`Authorization: IMCP-HMAC-V1 ts=, nonce=, tag=` and checked via the
`IMCP-Response-MAC` response header (the token is an HMAC key, never sent), JSON operation names, response envelope, and `truncated`
behavior. Transport changes must not change that plugin-facing contract.

The MACs cover the method, exact request target, timestamp, nonce, and body
hash (request) and the request tag, status, and body hash (response); `_bridge.py`
is the source of truth for the wire format. The bridge also accepts `Bearer`
as deprecated legacy; the plugin never sends it.

iMCP 1.9.0 can trust clients by code signature, but it doesn't verify interpreter clients such as python, so the bridge still connects through approval plus the client credential file.

The first bridge-side session may cause iMCP to show a **Connection Request**
for `stavrobot-imcp-bridge`; an operator must review and approve it manually.
The bridge keeps a session after first use, pings it before each request, and
relaunches a fresh stdio child if it exited. It never replays a `call_tool`
whose dispatch or result is uncertain; such a failure is returned as
`unknown_outcome`. Only a read-only `list_tools` request may be retried after
approval or startup recovery. The timeout ladder remains 15 seconds for the
bridge, 20 seconds for this HTTP client, and 30 seconds for the synchronous
plugin-runner. The bridge's `--call-timeout` is 10 seconds by default and must
stay strictly below 11 seconds (`call timeout + shutdown timeout < 18s`, with a
7-second minimum stdio teardown floor).

Rollback to the prior custom TCP transport means deploying a prior repository
revision as a complete unit; see
[`DEPLOY.md`](DEPLOY.md#stdio-transport-migration-and-rollback).

## Runner compatibility notes

`imcp_call` declares its `arguments` parameter as `type: "object"` deliberately.
The current plugin runner accepts unknown parameter types as a
forward-compatible schema behavior and skips primitive type validation for
that field, even though the current `PLUGIN.md` list documents only primitive
parameter types. The tool still validates that the received value is a JSON
object and defaults an omitted `arguments` value to `{}`.

The runner recognizes any exact top-level argument object shaped
`{"filename": ..., "data": ...}` as its `{filename,data}` file-transport marker
before invoking the tool. Therefore an MCP call whose entire top-level
`arguments` value has exactly those two keys collides with file materialization;
wrap those fields under another key when calling such an MCP tool.

The HTTP client uses a 20-second total wall-clock deadline: it is above the
bridge's 15-second outer deadline so the bridge can return its final response,
but below the synchronous runner's 30-second kill limit. The urllib socket
timeout is no greater than this total deadline.

## Running the tests

Tests are isolated from live iMCP access. From the repository root, use the
existing Python 3.14 environment when available:

```sh
./.venv/bin/python -m pytest -q tests/test_tools.py
```

Run the host-focused checks with:

```sh
./.venv/bin/python -m pytest -q tests/test_bridge.py tests/test_bridge_sdk.py tests/test_transport.py tests/test_check_bridge.py tests/test_create_token.py tests/test_login_service.py tests/test_probe_imcp.py
```

Run the complete suite with:

```sh
./.venv/bin/python -m pytest -q
```

`.github/workflows/ci.yml` runs that complete command in a fresh Python 3.14
virtual environment after installing `requirements.txt`.

The tests use local fixtures and mocks only; they do not start the installed
iMCP app, invoke a live iMCP tool, or verify network access from Stavrobot
`plugin-runner`.
