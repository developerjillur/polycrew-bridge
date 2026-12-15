# Contributing

Thanks for helping. PolyCrew Bridge is small on purpose: a standard-library Python core that runs the AI coding CLIs
you already have. Changes that keep it that way are the easiest to take.

## Set up

```bash
git clone https://github.com/developerjillur/polycrew-bridge
cd polycrew-bridge
./setup.sh
polycrew doctor
```

For the picture and design features, add Pillow: `pip install Pillow` in the same environment.

## Run the tests

```bash
make smoke   # a quick check: syntax, version, release tests
make test    # the whole offline suite, about 10 to 25 minutes
```

The suite never calls a real model. Stand-in CLIs in `tests/fakes/` play Codex, Antigravity, Gemini CLI and Claude Code.
A new feature comes with tests that use them. The `tests/live_*` scripts do call real CLIs on your own plans: run them
only when you mean to, and never in CI.

## House rules

- The core stays standard library only and runs on Python 3.9. Pillow is an optional extra for `design`.
- Never weaken, skip or special-case a test to make it pass. If a test is wrong, say so in the pull request.
- A claim in the README or docs must match what the code does. `polycrew check` helps with that.
- No keys, tokens, account names or personal paths in code, tests, docs or issues.
- One change per pull request, with a short description of what changed and how you checked it.

## Where help is most welcome

- **Gemini CLI and Antigravity as hosts**: `polycrew connect` registers the bridge in both; a proven model round trip from each, and fixes for what it turns up, are next.
- **Linux**: a confined-check backend in place of macOS `sandbox-exec`, so the Linux CI job can run the whole suite.
- **Windows**: not supported yet; a plan or a first port is welcome.
- **New targets**: another AI coding CLI as an adapter in `polycrew_bridge/adapters/`.

Open an issue first for anything large, so we can agree on the shape before you build it.

## Conduct and security

Everyone here follows the [Code of Conduct](CODE_OF_CONDUCT.md). Report a vulnerability privately, as described in
[SECURITY.md](SECURITY.md), never in a public issue.
