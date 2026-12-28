# Connect a Pi subscription

Run these commands from a trusted Factory checkout in your own local terminal, outside a ticket or Codex session. Login must run as a foreground job with all three streams attached to your controlling terminal. The command checks this at entry and again before attaching Pi. It uses the local Docker socket at `/var/run/docker.sock`. See the [Pi image instructions](../../README.md#a-second-harness).

Login and status select the Pi 1.10.0 image by the checkout’s content-derived tag. The December 28 account probes verified `agentic-pi-harness:c49cd1ae8f0b` with image ID `sha256:85410520e1bf58e74f1ac411284a9536a6208b79b113d5ef236dc71da059219b`. Both commands check the created container’s immutable image ID before starting Pi or its setup helper. A different build requires independent verification and an update to the recorded identity.

## ChatGPT

```sh
python3 skills/agentic-run/scripts/pi_accounts.py status chatgpt
python3 skills/agentic-run/scripts/pi_accounts.py login chatgpt
python3 skills/agentic-run/scripts/pi_accounts.py status chatgpt
```

A missing volume on the first check means the owner still needs to sign in. Login runs Pi’s official `auth login openai` and stores its result in `agentic-pi-signin`. Complete Sign in with ChatGPT in the browser. Pi listens on loopback inside its container. The command publishes no port. When the browser redirects to localhost, copy the full redirect address from its address bar and paste it only into Pi’s interactive prompt. The browser may show a connection error at that address. Keep all three terminal streams attached and terminal recording off.

Before inference, verify this app’s included allowance in ChatGPT and disable credit use. Stop if credit use, entitlement or remaining allowance is unclear. The authorised additional spend is zero. [OpenAI app usage controls](https://help.openai.com/en/articles/20001542-using-your-chatgpt-plan-in-other-apps-and-sites)

## Gemini

The owner deferred Gemini sign-in. Check its separate configuration with the following command.

```sh
python3 skills/agentic-run/scripts/pi_accounts.py status gemini
```

When the owner chooses to connect Gemini, verify eligibility for Pi under the personal Google AI Ultra plan, current pilot dates, included allowance and zero additional billing. The December 2026 probe record cites a pilot through 9 January 2027. Then run the following in the owner’s terminal. [Google plan eligibility for other apps](https://aistudio.google.com/docs/google-ai-plan-in-other-apps)

```sh
python3 skills/agentic-run/scripts/pi_accounts.py login gemini
python3 skills/agentic-run/scripts/pi_accounts.py status gemini
```

Follow Pi’s official `auth login google-ai-ultra` prompts. Only the Google volume `agentic-pi-signin-google-ai-ultra` is mounted. This flow publishes no host port.

## Volume access and time limits

Both commands inspect the named volume, create the Pi container with volume copying disabled, and inspect the volume again while that container holds it. They accept only the selected local volume with no driver options. Pi starts by the validated container’s full ID. If someone removes that container during maintenance, rerun the command to validate the current volume.

Login can create the selected volume. Before Pi starts, an offline helper inherits the mount from the login container by ID and runs its immutable image, even if the local tag changes. It sets only the sign-in directory’s owner and mode to the image user and `0700`. The helper has a read-only root filesystem and only the `CHOWN` and `FOWNER` capabilities. Pi itself runs as the image user with all capabilities dropped.

Status uses a read-only mount, disables networking and asks Pi to skip refresh. The Linux Docker Engine local driver reuses an existing volume before it checks creation options. On a missing volume it rejects `volume-opt=size=existing-only` before allocating storage. The focused test records the corresponding Docker Desktop 4.102.0 Engine 29.10.1 code paths.

The command locks `~/.local/state/agentic-pi-accounts` before changing the terminal and holds the lock through restoration. A second login from the same operator home leaves the active login’s input and mode intact. If Docker loses a create reply, the command looks up that attempt by its exact name and ownership label under the lock. It removes an inactive match by full ID. The next invocation from the same operator home also removes abandoned containers in Docker’s created, exited or dead state. If a previous Pi process is still running, wait for it to finish or reach its deadline. If cleanup is unverified, check the local daemon before trying again.

Both login flows allow up to ten minutes for the browser, MFA and terminal prompts. Offline directory setup and the status probe each allow up to one minute in the container. Each container allows ten more seconds for termination. All Docker calls share a host deadline of eleven minutes for login or two minutes for status, including setup and cleanup. The final ten seconds are reserved for removal. A slow setup shortens the time available at the prompt. MAN-164 will measure these estimates at the first authorised login.

Login turns off local echo before setup, so the interactive Docker client inherits a terminal with echo off. During setup and exit verification, the terminal’s suspend (`Ctrl-Z`) and quit (`Ctrl-\`) signals cancel login and trigger cleanup. Kernel job control protects terminal changes by both the command and its attached client if another job takes the foreground. Login discards queued input when the client returns or is interrupted. Echo stays off through exit verification, container cleanup and the result message. On return to the shell, login discards any late paste as it restores the original terminal settings. It only clears input or changes settings while it owns the foreground.

Login succeeds only after the local daemon reports a zero exit code for that exact Pi container and confirms removal. Detaching while Pi is running interrupts login. Missing exit evidence, including an event lost from Docker’s recent history, leaves completion unverified. Run the offline status command to check what Pi stored.

## Interpret status

Exit zero means Pi reported OAuth configured for that provider. An expired fabricated token produced the same response in the 28 December 2026 probe. Validity, expiry, entitlement and billing remain unverified.

A missing configuration calls for owner login. An explicit report of invalid, stale or expired credentials calls for owner reauthentication. Unexpected fields or conflicting indications leave the status unverified. An API key is refused. For an unverified result, check the local daemon and image and whether the command timed out before attempting account changes. Status emits only local summaries. Login uses the operator’s terminal directly and disables container logging.

Neither login nor local OAuth configuration grants a dispatch right. Model, usage, permission and billing checks still apply before any inference. Restrict Docker socket access to trusted operators because it controls both sign-in volumes.
