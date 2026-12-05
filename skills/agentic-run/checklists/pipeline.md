# Pipeline (GitLab CI files, shared templates)

Read on top of the checklist of the repo when the diff changes a pipeline file.

- Every job image is pinned by digest; an `include` of shared templates names a commit or a tag that cannot move, never a branch.
- Every job runs one command that also runs without GitLab (a Make target) and carries a `timeout`.
- A job that changes something outside the job (apply, deploy, image push, signing, release) runs only on the protected default branch; its `rules` say so explicitly, and no job runs for a pipeline source it is not meant for.
- A job gets an identity only when it needs one: `id_tokens` with the audience of exactly that job, never a stored variable that holds a credential.
- No job prints a secret: no `set -x` around a credential, no dump of the environment; artifacts hold no credential and expire.
- A manual job exists only where the spec names it, cannot run on another branch, and gates with `allow_failure: false` where the pipeline must wait for it.
- The order of jobs is deterministic: a job that reads an artifact or needs a result names that job in `needs`.
- **Evidence.** The rules above are checked statically in the check of the repo where a tool can read them (lint of the pipeline file, a test over the rendered job list); the pipeline of the pushed ticket branch is green before stopping (skill `agentic-verification-before-completion`).
