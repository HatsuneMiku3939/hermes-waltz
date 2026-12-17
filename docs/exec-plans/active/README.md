# Active Execution Plans

- [Two-Step Wake Delivery & Delegated Payload Fetch (`v0.14.0`)](two-step-wake-delivery.md): Replace inline multi-kilobyte `ctx.inject_message` wake payloads with a two-line `outbox_id` pointer trigger and a fail-closed `waltz_get_wake_payload` tool invoked via `delegate_task`.

Completed plans are archived under [`../completed/`](../completed/README.md).
