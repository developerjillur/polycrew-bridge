# Security

## Reporting a vulnerability

Please report a vulnerability through GitHub's private vulnerability reporting on this repository:
**Security tab, then "Report a vulnerability"** (https://github.com/developerjillur/polycrew-bridge/security/advisories/new).
Do not open a public issue for it. Share only redacted reproductions: no keys, no tokens, no account names.

## What to know before you rely on it

- The bridge runs other AI CLIs as agents with the access level the lead names: `read`, `write` or `full`. `full` removes
  the sandbox and the approval steps of those CLIs, so it is off until you turn it on yourself, in a terminal, with
  `polycrew trust on`. Settings that hold agents back (`polycrew config set`, `polycrew trust`) refuse to run from a
  bridged agent's shell. These are guard rails for honest agents, not a lock against hostile ones.
- Run records (the task, the raw output, the answer) are kept in `~/.polycrew` (or `POLYCREW_HOME`), readable by your
  account only. Treat them as you would the CLIs' own history. `polycrew prune` removes old ones.
- An API gateway key is read when a call is made and never stored, logged or put into an answer.
