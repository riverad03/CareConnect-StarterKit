# Shared helpers

Source of truth for small helpers used by more than one module: configuration, Genesys API client, EHR access, governed Bedrock calls, events and logging.

Modules don't import from here. A sync script copies the helpers each module declares in its `module.yaml` into `modules/NN-<name>/lib/`. Edit helpers here, then re-sync. CI fails if a module's copy drifts.
