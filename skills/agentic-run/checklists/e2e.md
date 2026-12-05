# Checklist e2e (Playwright project with the one Compose file)

- There is exactly one Compose file for the whole; frontend tickets work against the same one. No second stack, no copy per ticket.
- Every run uses a Compose project name of its own (`-p <ticket ID>`) and no fixed host ports; the tests run in the Compose network. After the run: `docker compose -p <ID> down -v`.
- Images come from the local build of the repos or from the registry, never from hand changes in the running container.
- A test checks user behaviour through the interface, not implementation details; selectors by roles and texts, not by CSS classes.
- No cluster, no `kubectl`. Zero trust of the platform (mTLS from Vault, policies) is level 3 and runs in the pipeline.
- **Evidence.** `make e2e-test` green before stopping (skill `agentic-verification-before-completion`); flaky tests are fixed, not repeated (skill `agentic-systematic-debugging`).
