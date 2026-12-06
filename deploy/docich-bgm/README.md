# docich-bgm.service

ADR 0006 stage 4 / migration ledger PR 17 placement assets.

This unit is only staged here. Installation copies the unit and reloads
systemd; it does not enable or start the service. The runner exits 75 until
`DOCICH_BGM_OWNER=docich` is explicitly set in the runtime environment.
