# docich-bgm.service

ADR 0006 stage 4 / migration ledger PR 17 placement assets.

This unit is staged here for review. Installation copies the unit and reloads
systemd; it does not enable or start the service. The runner and pulse guard
exit `75` until `DOCICH_BGM_OWNER=docich` is explicitly set in the runtime
environment. `75` is a successful, non-restarting exit in both BGM units, so
the inactive owner can remain enabled without causing a restart loop.

## Layout

- `bin/docich-bgm-run` — common fallback BGM worker. It reads the runtime
  `.env`, uses the same state files and `soren-bgm-loop` player tag as the
  legacy worker, and keeps the fallback blocked for `sorengame`, `soren91`,
  `hanjuku-hero`, and `external-video-view`.
- `bin/docich-bgm-wait-pulse` — fail-closed prerequisite. It verifies the
  canonical user PulseAudio endpoint and `soren_null` sink; it never starts or
  autospawns a PulseAudio server.
- `deploy/docich-bgm/docich-bgm.service` — system unit pinned to
  `user@1001.service` and `unix:/run/user/1001/pulse/native`.
- `bin/docich-bgm-install` — `--status` is read-only;
  `--install --confirm-unit-placement` only places the reviewed unit and runs
  `systemctl daemon-reload`. It never enables, starts, stops, restarts,
  disables either unit, edits `.env`, or touches PulseAudio.

## Pre-cutover checks (no production change)

```bash
bash -n bin/docich-bgm-run bin/docich-bgm-wait-pulse bin/docich-bgm-install
python3 -m pytest tests/test_docich_bgm_service.py -q
systemd-analyze verify deploy/docich-bgm/docich-bgm.service
bin/docich-bgm-install --status      # read-only snapshot
```

Before switching, also verify the legacy rollback path. The installed legacy
unit must be the reviewed copy that pins the shared PulseAudio endpoint and
treats owner-gate exit `75` as successful. Older installed units predate that
contract. `bin/docich-bgm-install --status` reports the legacy unit byte match
and pulse-guard executable bit as fixed enums/hashes; compare the bytes before
replacing anything:

```bash
sha256sum \
  /home/ubuntu/soren/deploy/soren-bgm/soren-bgm.service \
  /home/ubuntu/docich/games/soviet_now/deploy/soren-bgm/soren-bgm.service \
  /etc/systemd/system/soren-bgm.service
test -x /home/ubuntu/soren/wait_soren_bgm_pulse.sh
```

## Cutover (owner operation)

1. Stage the docich unit without starting it:
   `bin/docich-bgm-install --install --confirm-unit-placement`.
2. If the legacy installed unit differs from the reviewed copy, stage the
   reviewed rollback unit and reload systemd. This does not restart the active
   legacy service:

   ```bash
   sudo install -o root -g root -m 0644 \
     /home/ubuntu/soren/deploy/soren-bgm/soren-bgm.service \
     /etc/systemd/system/soren-bgm.service
   sudo systemctl daemon-reload
   ```

3. Enable `docich-bgm.service` without starting it. Do not disable
   `soren-bgm.service`; both units are owner-gated, and keeping the legacy unit
   enabled preserves the boot-time rollback path:

   ```bash
   sudo systemctl enable docich-bgm.service
   ```

4. Set `DOCICH_BGM_OWNER=docich` in `/home/ubuntu/soren/.env` atomically,
   preserving all unrelated settings and the file mode. Do not print the file.
5. Stop the legacy owner and start the docich owner:

   ```bash
   sudo systemctl stop soren-bgm.service
   sudo systemctl start docich-bgm.service
   ```

6. Verify the fixed facts below. While the active game is excluded from
   fallback BGM, `state=blocked` / `reason=excluded_game` with no tagged player
   is the correct idle state, not a failure:

   ```bash
   systemctl is-active soren-bgm.service       # inactive
   systemctl is-active docich-bgm.service      # active
   bin/docich-bgm-install --status             # owner=docich, resolved docich unit
   cat /home/ubuntu/soren/tmp/state/bgm_worker.json
   ```

   The state file's `worker_pid` must match the docich unit `MainPID`. During
   an ordinary fallback-BGM corner, `player_pid` must be nonzero and the tagged
   `ffplay` process must be inside the `docich-bgm.service` cgroup. Runtime
   diagnostics must report one active owner (`ownership=single_active`,
   `unit=docich-bgm.service`) and must not report `corner_bgm_split_brain` or a
   PulseAudio cgroup entanglement.

## Rollback

```bash
sudo systemctl stop docich-bgm.service
# Set DOCICH_BGM_OWNER=soren (or remove the assignment) in the runtime .env.
sudo systemctl start soren-bgm.service
```

Then verify the same state-file, unit, diagnostics, PulseAudio cgroup, and
player ownership facts for `soren-bgm.service`.
