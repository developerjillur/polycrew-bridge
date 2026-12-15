# The API gateway is optional

Everything in PolyCrew Bridge works without an API gateway and without an API key. A gateway (any OpenAI-compatible
chat completions endpoint that takes audio) adds one thing: GPT hearing an audio file. For video and audio without
one, see [Use Gemini from Claude Code](use-gemini-from-claude-code.md).

## What works with no gateway

- **Watching video and hearing audio:** Gemini on Antigravity, the default reader of `polycrew eye`.
- **Frame by frame:** Gemini reads the labelled frames as a video, and GPT through the Codex CLI reads the same frames
  as picture sheets.
- **Everything else:** `run`, `send`, `review`, `council`, `ask`, `pick`, `image`, `design`, `check`, the MCP server
  and the plugin.

Asking GPT to hear a file with no gateway set is refused, with a message that names the routes that do work:
`--by agy` hears and watches, `--by codex` reads a video's frames as pictures.

## What a gateway adds

The Codex CLI passes neither the picture nor the sound of a media file on to GPT. An endpoint that speaks the OpenAI
chat completions shape can take audio. With one set:

- `polycrew eye talk.mp3 "Transcribe it with times" --by codex --wait` is answered by GPT hearing the file, in parts
  of four minutes for a long one;
- on a whole video (no `--range` or `--at`) that has sound, `--by codex` has GPT hear the sound track first, and puts
  what it heard above its frame sheets.

The chat API has no video part, so a video still goes to GPT as its sound plus frames.

## Set it up

Settings change only in your own terminal: `polycrew config set` refuses an agent's shell and any bridge run.

```bash
polycrew config set gateway.url https://your-endpoint.example/v1/chat/completions
polycrew config set gateway.model MODEL_NAME
polycrew config set gateway.key_env YOUR_KEY_VARIABLE
```

- `gateway.url` is the full chat completions address; the bridge posts to it as it stands.
- `gateway.model` is the model name your endpoint expects, sent as the request's `model`. You need it once
  `gateway.url` is set.
- `polycrew config show` prints the settings, and `polycrew config path` prints where the file is.

## Where the key is read from

The key is read when a call is made, from one of two places:

- **`gateway.key_env`**: the name of an environment variable that holds the key (`OPENAI_API_KEY` unless you set
  another). It is tried first.
- **`gateway.key_cmd`**: a command that prints the key, written as a JSON list (no shell runs it). On macOS, the
  keychain's own reader works:

```bash
polycrew config set gateway.key_cmd '["security", "find-generic-password", "-s", "my-gateway", "-w"]'
```

The key has to be one line of plain characters. It is never written, logged or shown. Once `gateway.url` is set, or
`gateway.key_env` names a variable of its own, that variable is held back from every agent CLI the bridge starts.
While no gateway is set, the default `OPENAI_API_KEY` stays with Codex, because it can be Codex's own sign-in.
`pass_lead_env` turns the whole filter off and passes your environment through unfiltered.

## The two audio forms

Endpoints accept audio in different shapes, so the bridge can send either:

| Form | The audio part of the request |
|---|---|
| `openai` | `{"type": "input_audio", "input_audio": {"data": "<base64>", "format": "mp3"}}`, OpenAI's own form |
| `audio_url` | `{"type": "input_audio", "audio_url": "data:audio/mpeg;base64,<base64>"}`, a data URL some gateways take instead |

`openai` is the default. Set the one your endpoint accepts:

```bash
polycrew config set gateway.audio_form audio_url
```

If the endpoint refuses the audio part, try the other form.

## What the bridge refuses

- plain `http` to an address that is not on this machine itself, because the key would travel unencrypted; use
  `https`;
- an address with a user name or a password in it;
- following a redirect, which would carry the key to another address;
- keeping an answer that broke off or stopped at its length limit: nothing of it is kept, and the call fails.

## Turning it off

`polycrew config set gateway.url ""` sets it back to empty. With no URL the bridge makes no gateway calls:
`polycrew eye --by codex` reads a video's frames as pictures without its sound, and refuses an audio file.
