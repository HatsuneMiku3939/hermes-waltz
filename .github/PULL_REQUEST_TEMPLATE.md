## Summary

<!-- What problem does this solve, and why is this approach appropriate for Waltz? -->

## Related issue

<!-- Link the issue or design discussion, if applicable. Small fixes and documentation updates do not require a separate issue. -->

## Changes and impact

<!-- Describe behavior changes, compatibility/migration implications, and any effects on permissions, data handling, polling, or delivery. For recipe-only changes, describe required tools and permissions. -->

## Verification

<!-- List commands and scenarios actually tested, results, and any checks not run. Distinguish offline tests, simulated integration, and real end-to-end verification. Use sanitized evidence only. -->

## Checklist

Mark applicable items; explain any skipped or non-applicable checks above.

- [ ] The change fits Waltz's responsibilities and does not unnecessarily duplicate existing Hermes functionality.
- [ ] The kernel/adapter boundary, quiet-by-default behavior, and read-only polling policy are preserved where applicable.
- [ ] Authorization, route/session/profile isolation, untrusted input handling, and retry/idempotency implications have been considered where applicable.
- [ ] Relevant tests and documentation are updated, or the reason they are not needed is explained.
- [ ] No credentials, personal data, or local runtime databases are included.
- [ ] Larger changes follow the repository's ExecPlan conventions where applicable.
