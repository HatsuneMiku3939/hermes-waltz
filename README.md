# Hermes Waltz

An open-source, proactive always-on personal assistant plugin for [Hermes Agent](https://github.com/NousResearch/hermes-agent).

Hermes Waltz pairs a deterministic SQLite workflow and scheduler kernel with customizable Inbox sources and Hermes's native multi-channel gateway. Instead of streaming noisy polling updates, it stays silent when nothing matters and speaks only when a daily brief is due, a user-requested follow-up fires, or a cross-source context switch requires attention.

## Documentation

The canonical product requirements, architecture design, and execution plans live under [`docs/`](docs/README.md):

- [Documentation Index](docs/README.md)
- [Product Requirements (`docs/prd/001-product.md`)](docs/prd/001-product.md)
- [Kernel & Plugin Architecture (`docs/design/001-architecture.md`)](docs/design/001-architecture.md)
- [Execution Plans (`docs/exec-plans/README.md`)](docs/exec-plans/README.md)

## Status

Initial architecture and feasibility spikes are complete; v0.1 implementation has not started yet.
