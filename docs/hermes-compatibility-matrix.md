# Tested Hermes Agent Versions

This is a record of observed Waltz compatibility, not a support promise or a minimum-version policy. Use the [compatibility runbook](runbooks/hermes-compatibility.md) to reproduce the full suite. An unlisted release has no recorded result.

| Hermes Agent release | Waltz version and revision | Coverage | Observed result |
| --- | --- | --- | --- |
| [v1.0.4](https://github.com/NousResearch/hermes-agent/releases/tag/v1.0.4) (`3158e0779add50282a6fa69e16e4eb2a26a9a623`) | 0.13.0, `73675b8996c3` plus the compatibility-suite worktree changes | **Full isolated suite** | **12 passed, 0 failed, 0 skipped** on 2026-12-17 JST. Real Ollama Light and Full Triage; Full wrote to SQLite via `waltz_record_triage` without stdout fallback. |
| [v1.0.5](https://github.com/NousResearch/hermes-agent/releases/tag/v1.0.5) (`e84079c39520fd83a678a41cbeaab2c01dc4c114`) | 0.13.0, `73675b8996c3` plus the compatibility-suite worktree changes | **Full isolated suite** | **12 passed, 0 failed, 0 skipped** on 2026-12-17 JST (192.76 seconds). The same tests passed as on v1.0.4, including real Ollama Light and Full Triage and a `waltz_record_triage` ledger write without stdout fallback. |
| [v1.0.6](https://github.com/NousResearch/hermes-agent/releases/tag/v1.0.6) (`bfc3c81caa2837c53baa6930c3c9a458b1c0acc0`) | 0.15.0, `9805cfc` plus the `test_04` two-step wake assertion update | **Full isolated suite** | **15 passed, 0 failed, 0 skipped** on 2026-12-18 JST (163.47 seconds). Covered multi-profile lifecycle and Webapp host isolation, two-step wake delivery (`waltz_get_wake_payload`), and real Ollama Light and Full Triage (`waltz_record_triage` without stdout fallback). |

The v1.0.4 and v1.0.5 runs used Ollama 0.30.7; the v1.0.6 run used Ollama 0.40.24. All three runs used `qwen3:4b-instruct` (digest `0edcdef34593eac1aa2be9c7d06c432dcf81945adca5eca2f27662c18f168ba0`), a 65,536-token runtime context, and `q8_0` KV cache. They covered connector dispatch with synthetic provider responses, gateway delivery to a recording channel, durable timers, and server-side Webapp integration. Live Google accounts, Discord network delivery, and browser rendering were not tested.

When adding a result, record the release tag and peeled commit, Waltz revision (including any local changes), run date, suite scope, pass/fail/skip counts, and any gaps. For real inference, include the Ollama version, model digest, context length, and KV cache setting. Keep smoke results and setup failures distinct from full-suite passes.
