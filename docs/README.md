# Documentation Index

This repository separates product requirements, technical design, and execution plans into dedicated directories so design intent and verified implementation stay distinct.

| Location | Role |
| --- | --- |
| [prd/](prd/README.md) | Product requirements, user experience, and release scope |
| [design/](design/README.md) | System architecture, kernel contracts, interfaces, and design decisions |
| [exec-plans/](exec-plans/README.md) | Active and completed execution plans (`active/`, `completed/`) |
| [Acceptance Criteria & Test Layer Map](testing/acceptance-criteria.md) | Core behavioral acceptance criteria mapped to L1/L2/L3 test layers |
| [Coding conventions](coding-conventions.md) | Code style, boundaries, UI bundler rules, and local verification checks |
| [Hermes compatibility runbook](runbooks/hermes-compatibility.md) | Release-by-release integration tests with isolated Ollama inference |
| [Tested Hermes Agent versions](hermes-compatibility-matrix.md) | Recorded test results and coverage by release |
| [Upstream issue candidates](upstream-issue-candidates.md) | Proposed upstream improvements for `NousResearch/hermes-agent` |

Additional sections (`operations/`, `prototypes/`) will be added when concrete documents exist for them.
