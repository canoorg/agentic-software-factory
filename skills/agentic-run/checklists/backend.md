# Backend

- No blocking call on an event loop thread. One execution model per endpoint.
- Transaction boundaries are right: nothing half written, no network call inside an open transaction.
- Connections and other resources are released.
- Interfaces and message formats stay backward compatible, or the change is wanted in the ticket.
- Calls across network boundaries have a timeout and a visible error path.
- Configuration per environment, no fixed hosts, ports or credentials.
- Logs without secrets and without personal data.
- **Evidence.** The check from the task runs without a cluster (Testcontainers, Dev Services). A live proof goes through the manifests and Make targets of the GitOps repo, never through `kubectl set image`, `kubectl set env` or hand patches in the cluster. Tests first, then code (skill `agentic-test-driven-development`); before stopping, really run the checks (skill `agentic-verification-before-completion`).
