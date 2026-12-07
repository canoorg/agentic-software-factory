# Checklist e2e (the end-to-end project: Gherkin, Cucumber, Playwright, one container stack)

- Three layers, dependencies downward only: feature files in the words of the story, steps, adapters (API module, database module, browser). A step holds no selector and no URL.
- One feature file per user story, one scenario per end-to-end test; each names what it proves that no lower test can. Variants and error cases belong one level below.
- A test acts only through what a user reaches (the browser, the public API) and judges what a user sees; selectors by roles and texts, not by CSS classes.
- Exactly one file defines the stack, and it lives in this project. Every run starts its own stack from the built images under a project name of its own, without fixed host ports, and takes it down again, also when a test fails. The tests run beside the stack, not in it.
- Images come from the builds of the pipelines, pinned by digest, never from a hand change in a running container. No service gets a profile, a flag or a code path for the stack.
- A test creates its data and removes all of it, also when it fails. Database access only through the generated module, no SQL as a string. Against the cloud a test uses the public API only.
- A wait ends at an event or a condition with a deadline, never after a fixed time.
- No cluster, no `kubectl`: what the platform shows about itself is a proof of the platform lane.
- **Evidence.** The one command of the project (`make e2e`) green before stopping (skill `agentic-verification-before-completion`); a flaky test is a race: fixed, not repeated (skill `agentic-systematic-debugging`).
