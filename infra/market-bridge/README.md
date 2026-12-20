# market-bridge (docich #603 / #581)

Windows kabu / MT5 + Tailscale-limited bridge. PAPER only. No order path.

Status: Step 3 **code side only** (DSH 2026-11-22 judgment). The Windows bridge
and Linux provider are implemented as importable modules plus fake/contract
tests. All markets remain disabled; no Windows host, Tailscale ACL/Serve,
production service, credential or deploy is touched by this change.

## Layout

- `inventory.example.toml` — schema for Windows + Linux inventory (no secrets).
- `runbooks/` — operational runbooks (boot/session/Tailscale/network/auth/data/backup/monitoring/deploy).
- `inventory/` (gitignored) — collected evidence (no secrets).
- `bridge.example.toml` — non-secret structure of the per-market bridge/provider config.
- `mbridge/common/` — wire contract, bridge auth, hard deadlines, atomic publish.
- `mbridge/windows/` — loopback HTTP bridge (`bridge.py`), read-only kabu/MT5
  adapters (`adapters.py`) and the isolated MT5 initialize child (`mt5_child.py`).
- `mbridge/linux/` — authenticated deadline-bounded client (`client.py`) and the
  fail-closed provider (`provider.py`) with health lease and atomic publish.

The Windows terminal SDK (`kabu`/`MetaTrader5`) is always injected or launched
in a separate child; importing these modules never requires a vendor SDK.

## Minimal API (§3)

Only these routes exist, all requiring the market-scoped bridge key:

`GET /v1/health` (liveness only) · `GET /v1/readiness` · `GET /v1/snapshot` ·
`GET /v1/scanner` (stocks only) · `PUT /v1/subscriptions` (quote subscription
only, max 50). No order, cancel, account, proxy or arbitrary URL route exists.

## HMAC replay-cache topology (deployment gate)

`mbridge.common.auth` keeps accepted `(key_id, nonce)` pairs in a bounded, locked
**process-local** cache. The Windows bridge uses `ThreadingHTTPServer`, so its
request threads share that cache; separate server processes or replicas do not.
The cache is also lost when the process exits.

Until a shared, atomic nonce store is implemented and tested, an enabled market
must run exactly one bridge process for each market/key id: no multi-worker
server, duplicate service instance, horizontal replica, or overlapping
blue/green process. A restart while the same key remains valid clears replay
history, so a previously accepted signed request may be replayable during the
remaining `max_skew_s` window. Before restarting an enabled endpoint, rotate its
bridge key through the approved owner-only procedure; do not treat
`source_epoch` as a replay-cache substitute. If that operational constraint
cannot be guaranteed, keep the market disabled until a shared durable store is
available.

This is a deployment limitation, not a current production exposure: all markets
remain disabled and this change does not install, enable, or restart anything.

## Linux desired subscriptions

The PAPER worker never calls the Windows bridge.  For `feed="market-bridge"`, it
atomically writes `<state-dir>/market-data/market-stocks-subscriptions.json` (FX symbols remain fixed in the owner-reviewed MT5 configuration):

```json
{"schema_version":1,"market":"stocks","updated_at":1789516200.0,
"lease_deadline":1789516215.0,"symbols":["JP.7203"]}
```

Symbols on this file are wire-canonical (`JP.7203`, `USDJPY`), lease-bounded,
unique, and capped at 50 (the worker itself writes at most 20 entry symbols).
The Linux provider is the only component that validates this file and forwards it as `PUT /v1/subscriptions`.  Missing, malformed, stale,
wrong-market or over-cap input is never forwarded.  Registration remains
additive-only; this file is a desired quote set, not an unregister/reset request.

## Gates (unchanged)

- All markets disabled; no `enabled`/selector change, no unit replacement or deploy.
- No Tailscale ACL/Serve changes, no Windows-side installation, no real data.
- No broker credential in repo/logs/Actions; only synthetic keys in tests.
- Windows inventory execution and evidence remain an owner task (Step 3 later half).
