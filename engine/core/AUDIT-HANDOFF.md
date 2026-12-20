# CarrierSelector 7.0 — audit handoff

Scope: current RC3 sources, original embedded catalog/test fixtures, approved phone artwork, build scripts and tests. Excluded: downloaded CDN cache, device identifiers, bindings, baselines, personal logs, preferences, build output, Python venv and backups.

Do not change device state, clear cache, disable Gatekeeper, or publish a release during audit. Use fake devices for automatic tests. Preserve exact model/board/iOS build checks, Apple package signatures, independent SIM selection, standard RESET, internal recovery and explicit confirmations. A zero return code alone is not proof of success. Keep all confirmations within the main window. Record reproducible findings with file:line, evidence, severity, and regression tests; fix only confirmed defects and request independent Codex review. Do not treat Linux test results as native macOS/Windows certification. Gatekeeper and notarization remain separate from local app execution. Check image redistribution rights before publication.

Run: python -m unittest -q test_gui_backend test_device_art test_fetch_device_art test_gui_window test_rc2_regressions test_gui_polish
