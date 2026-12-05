# Manifests (Kubernetes, Kustomize, Helm, ArgoCD)

Read on top of the checklist of the repo when the diff changes a manifest.

- Requests and limits set, probes present.
- Every pod runs as non-root with a read-only root file system, without privilege escalation, with all capabilities dropped and the seccomp profile `RuntimeDefault`.
- Every namespace starts with a network policy that denies all; each opening names source, port and why.
- One service account per workload; its token is mounted only when the workload calls the API; roles are bound in the namespace, without wildcards in verbs or resources, never `cluster-admin`.
- Images are pinned by digest and come from the list of allowed registries; admission verifies the signature.
- A secret reaches the cluster from Vault or through the operator of the platform, never as a `Secret` with data in Git.
- **Evidence.** The rendered manifests (`kustomize build`, `helm template`) pass the static checks of the repo (schema, policies) before stopping; the cluster is changed only through manifests and Make targets (skill `agentic-verification-before-completion`).
