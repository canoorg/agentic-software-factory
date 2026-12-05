# Infrastructure

SOLID and DRY are no yardstick here. What counts:

- Least privilege: IAM, RBAC, network rules with default deny. Nothing public by accident.
- No secrets in files, variable files, state or manifests.
- Versions pinned: images, charts, providers, modules.
- Idempotent: a second run changes nothing. Validation, lint and rendering run without errors.
- The cost consequence of the change is named. Nothing runs permanently that is meant to sleep.
- Protection against destruction for data and state.
- What is meant to be the same locally and in the cloud is the same definition and not a copy.
- **Evidence.** Changes to the cluster only through manifests and Make targets, never through `kubectl set`, `kubectl edit` or hand patches; the check is a Make target that reads the state. Before stopping, really run the checks (skill `agentic-verification-before-completion`); when debugging, be systematic, do not guess (skill `agentic-systematic-debugging`).
