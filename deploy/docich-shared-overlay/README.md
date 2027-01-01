# docich-shared-overlay.service (ADR 0006 stage 3 / ledger PR 6)

docich-owned shared overlay runner. This is the **placement-only** half of
the migration: the unit and runner exist in the repo so they can be reviewed
and staged, but nothing here switches production. The legacy
`soren-shared-overlay.service` (soviet_now `start_shared_overlay_service.sh`)
keeps owning the display until the owner flag is flipped per the ledger
(§5: 5〜15 秒の枠・サイドバー欠落、encoder/ゲーム窓は不変).

## Layout

- `bin/docich-shared-overlay-run` — wrapper. Sources `$SOREN_RUNTIME_REPO/.env`
  (default `/home/ubuntu/soren`), then exits `75` unless
  `DOCICH_SHARED_OVERLAY_OWNER=docich`. With the flag set it reproduces the
  legacy wrapper contract: env defaults (`SOREN_SHARED_OVERLAY_PORT=8092`,
  `SOREN_DIRECT_TWICA_PROXY_PORT=18081`, `SOREN_ACTIVE_GAME_CONTEXT_FILE`,
  ...), `SOREN_SHARED_OVERLAY_ATTACH=1` only verifies
  `/tmp/.X11-unix/X${DISP#:}` exists (no Xvfb/WM start, no name/display
  kills), stale pidfiles are deleted as metadata only, and the stacking loop
  (`lib/shared_overlay_stacking.sh`) keeps `^Shared overlay` below /
  `^docich-present` above, with the yield PiP above the presenter.
- `overlays/shared_overlay.mjs` — CLI entrypoint (browser + HTTP server).
- `overlays/shared_overlay_server.mjs` — loopback HTTP surface and readiness
  state (`/healthz`, `/__soren_overlay/broadcast/state`, surface routes).
- `overlays/direct_overlay.mjs`, `direct_broadcast_overlay_legacy.mjs`,
  `broadcast_state_loader.mjs`, `twica_overlay_proxy.mjs`,
  `twica_legacy_owner.mjs` — ported delivery logic. All docich canonical
  modules (`direct_stage_config`, `direct_overlay_surface_selection`,
  `direct_game_stage_dom`, `direct_overlay_visibility`,
  `browser_overlay_installer`, `shared_overlay_geometry`,
  `active_game_context`, `direct_broadcast_overlay_state`,
  `direct_broadcast_overlay.html`) are referenced locally; there is no
  `games/soviet_now` import or path dependency.
- Playwright is resolved from this checkout first, then from
  `SOREN_RUNTIME_REPO`/`DOCICH_ROOT` `node_modules` (the VM keeps it under
  `/home/ubuntu/soren/node_modules`), so docich needs no vendored
  `node_modules`.

## Pre-cutover checks (no production change)

```bash
bash -n bin/docich-shared-overlay-run
python3 -m pytest tests/test_docich_shared_overlay_ownership.py -q
node --test tests/test_docich_shared_overlay.mjs
systemd-analyze verify deploy/docich-shared-overlay/docich-shared-overlay.service
bin/docich-shared-overlay-install --status      # read-only snapshot
```

`bin/docich-shared-overlay-install` mirrors `bin/docich-stream-install`:
`--status` reports the unit placement/hash, `is-enabled`/`is-active`, the
runner's executability, the `DOCICH_SHARED_OVERLAY_OWNER` enum (never other
`.env` values), the legacy unit's state, the `:99` X11 socket and
`127.0.0.1:8092/healthz` reachability. `--install --confirm-unit-placement`
copies the unit to `/etc/systemd/system` (root:root 0644) and runs
`daemon-reload` only — it never enables, starts, restarts, stops or disables
anything, and refuses to overwrite a different installed unit.

## Cutover (owner operation, not part of this PR)

1. Stage the unit: `bin/docich-shared-overlay-install --install --confirm-unit-placement`
   (places the unit and `daemon-reload`; do **not** enable/start yet).
2. Set `DOCICH_SHARED_OVERLAY_OWNER=docich` in `/home/ubuntu/soren/.env`.
3. `systemctl stop soren-shared-overlay.service && systemctl start docich-shared-overlay.service`
   (expect the documented 5〜15 s gap with rails/sidebar missing).
4. Verify `curl -s 127.0.0.1:8092/healthz` reports `ready:true` and
   `/__soren_overlay/broadcast/state` returns `version:1`.

## Rollback

`systemctl stop docich-shared-overlay.service`, set
`DOCICH_SHARED_OVERLAY_OWNER=soren` (or remove it), then
`systemctl start soren-shared-overlay.service`. The docich unit exits `75`
while the flag is unset, so it can safely be enabled before the flag flip —
it simply idles.
