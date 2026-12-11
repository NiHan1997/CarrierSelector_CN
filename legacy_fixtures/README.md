# Legacy 6.5.2 fixtures

- `fake_phone.py` — original offline iPhone simulator, copied unchanged for
  porting/read-only end-to-end scenarios.
- `d5/` — original ECDSA/IPCC fixtures, used by `test_legacy_crypto.py`.

The legacy 6.5.2 release/packaging/ARM/launcher tests target the old CLI and
packaging pipeline, not the RC3 GUI/core architecture. Their applicable core
scenarios are covered by `test_core_audit.py` (bind/reset/update/rollback,
identity, signatures, cache, retry/partial recovery, eSIM).
