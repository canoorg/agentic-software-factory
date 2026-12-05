# Frontend

- Accessible: usable with the keyboard, focus visible and kept where the action leads, every control and form field named, contrast sufficient, targets at least 24 px, images with alternative text.
- A state shown to a user comes from the part that serves it (awake only when the service answers), never from a proxy state (a step before it, a timer, another part's flag).
- Every wait a user sees names an honest, measured duration and stays honest when it runs longer: the status keeps updating, a slow or failed answer shows an error and a way to retry.
- Texts a lay user understands: no raw data, IDs or jargon without a plain word for it.
- A page composes components of the library and defines no style of its own.
- Every data fetch has a loading, an empty and an error state.
- No secrets in the bundle. Tokens are not kept in persistent browser storage when the project provides otherwise.
- Texts go through the existing translation, no fixed strings beside it.
- No new dependency for a few lines. Keep an eye on the bundle size.
- Rendering requirements are met: what is built statically does not access runtime data at build time.
- Inputs are validated before they are sent, and the server stays the truth all the same.
- **Evidence.** The check from the task runs locally (unit, browser test, build). Tests first, then code; before stopping, really run the checks (skills `agentic-test-driven-development`, `agentic-verification-before-completion`).
