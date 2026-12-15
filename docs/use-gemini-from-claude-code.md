# Use Gemini from Claude Code: video, audio, frame by frame

Claude Code cannot watch a video or hear an audio file. Gemini can, and you can use Gemini from Claude Code for it:
PolyCrew Bridge reaches Google's Gemini models through the Antigravity CLI (`agy`), and `polycrew eye` hands a media
file to it with your question. The Gemini CLI is also a target, but experimental: its run path is checked against a
stand-in CLI and its signed-out answer, and no signed-in run has been tested yet.

You need Antigravity installed and signed in, and `ffmpeg` and `ffprobe` on the PATH for frame-by-frame reads and
large files.

## Watch and listen

```bash
polycrew eye demo.mp4 "Shot list with times, the words spoken, the on-screen text" --wait
polycrew eye talk.mp3 "Transcribe it with times" --wait
```

Gemini opens the file itself; nothing is decoded into Claude's context. It hears the sound whole and sees the picture
at about one frame a second, so the words come through complete and a cut time is good to about a second. A plain
run on a video ends with a reminder of that.

## Who takes in what

| Reader | Video file | Audio file | Pictures |
|---|---|---|---|
| Gemini on Antigravity (`--by agy`, the default) | yes: sound whole, picture about one frame a second | yes | yes |
| GPT through the Codex CLI (`--by codex`) | no: neither picture nor sound reaches the model; the bridge sends frames as picture sheets | no | yes, read exactly |
| GPT through an optional API gateway | the API has no video part: sound plus frame sheets | yes | yes, less surely than through the CLI |

The gateway row is optional; see [The API gateway is optional](gateway-optional.md).

## Frame by frame

At one frame a second, an event one to three frames long can fall between the frames the model sees: an 8-second
clip at 30 fps has 240 frames, and the model looks at about 8 of them. No reader can be told to sample faster, so the
bridge changes the file before it is sent.

```bash
polycrew eye demo.mp4 "On which frame does the cut land, and is there a flash frame?" --range 1:02-1:03 --wait
polycrew eye demo.mp4 "What is on screen in this frame?" --at 3.35 --pad 0.1 --tile 1 --wait
polycrew eye demo.mp4 "Does the title pop or fade in?" --range 3.1-3.6 --by agy --by codex --wait
```

- `--range FROM-TO` (seconds or M:SS) takes every frame of that stretch. `--at T` takes every frame around one moment,
  `--pad` seconds on each side (0.25 by default). `--step S` takes one frame every S seconds, for a longer stretch.
- Every chosen frame becomes a picture with its own time under it, in seconds to three decimals, drawn as
  seven-segment digits with ffmpeg (no font is needed). Gemini gets the pictures as a video of one picture a second;
  GPT gets the same pictures as image sheets.
- `--tile 9` (the default) puts nine frames on one picture, to find the frames. `--tile 1` gives each frame a picture
  of its own, to read what is in it. `--tile 4` puts four on one.
- Two readers (`--by agy --by codex`) answer the same question side by side.

A real answer from Antigravity, one of two readers asked about frames 3.100 to 3.600 of a short test clip (the
question: "At which counter times is a small lime-green square visible?"; the demo folder shortened to `~/demo`):

```text
run r-2fe80519 | session s-2d848e | state done | agy | 2m | 43k tokens | 2 tool calls
frames read: confirmed at both ends (2 pictures, frames 0003.100 to 0003.600: the first counter, the last counter and the count it gives match what was sent)

In [exact.mp4](file://~/demo/home/cache/frames/d68d5f4dca509e2d/exact.mp4), the small lime-green square (in the upper-left area of the orange frame) is visible at two counter times:

- `0003.333`
- `0003.367`

It is not present in any of the preceding frames (`0003.100`, `0003.133`, `0003.167`, `0003.200`, `0003.233`, `0003.267`, `0003.300`) or any of the following frames (`0003.400`, `0003.433`, `0003.467`, `0003.500`, `0003.533`, `0003.567`, `0003.600`), across all 16 frames shown in the 2 pictures.

FRAMES READ: first 0003.100; last 0003.600; pictures 2

follow-up in the same context: polycrew send s-2d848e "..."
```

**A check of reading, not a proof.** The reader has to end its answer with `FRAMES READ: first ...; last ...;
pictures N`. It is not told those values, so it has to read them off the pictures. The result then says
`frames read: confirmed at both ends` or `NOT CONFIRMED`, and `polycrew eye` exits 1 on the second. Both ends and the
count agreeing does not show that every frame between them was looked at.

**Limits.** One call carries at most 600 pictures as a video, or 24 picture sheets. More is refused with the count,
never trimmed. Find the second with a plain look first, then read that stretch frame by frame.

## Long and large files

Antigravity (as of version 1.5.31) takes about 17 MiB of video, audio and pictures in one request. The bridge counts
a run's media before it starts:

- video and audio files that would not fit together go in as smaller copies, made with ffmpeg and kept in a cache for
  up to a week (pictures are not made smaller: too many of them are refused);
- a file too long for one readable copy is watched in parts (five minutes each for a video), one run per part, then
  one run answers from the notes. Run the same command again and it goes on where it stopped;
- every file stays in a conversation's later requests, so send a further file to a new session, not with
  `polycrew send`.

If the CLI changes its limit, `targets.agy.media_budget_mb` changes the figure the bridge uses.

## When another agent needs a look

A Codex or Claude Code run whose task names a video or an audio file, or has one attached, may end a turn with one
line:

```text
ASK-EYE: /full/path/to/demo.mp4 | Is the error dialog on screen at 0:42?
```

The bridge has the file watched on Antigravity at read access, gives the report back, and the agent goes on in the
same conversation. Two looks a run by default; `--eye N` allows up to 5, and `--eye 0` none. The file has to sit in
the run's folder, an `--add-dir` folder, or among its attached files.

## Plain tasks for Gemini

```bash
polycrew run agy "Read docs/ and list every claim about rate limits that the code does not back up." --access read --wait
```

Antigravity has two real access levels:

- **`write`**: it edits files in its folder and has no shell. A task that needs one ends on a line
  `BLOCKED: needs a shell`.
- **`full`**: everything, including a shell that writes wherever your account can. It needs `polycrew trust on`.

A read or write run is told not to open paths outside its folder; give it outside files with `--attach` or
`--add-dir`. Antigravity's own MCP servers and web tools answer only at full access.

Antigravity's image tool also makes pictures: `polycrew image generate "BRIEF" --by agy`. See
[Images, design and checks](images-design-check.md).

## From a script

```bash
polycrew ask agy -C /path/to/folder -a /path/to/folder/clip.mp4 -k video "What happens in this clip, shot by shot?"
```

A relative `-a` path is read from the folder you run the command in, not from `-C`. In Python,
`client.watch(path, question)` does the same and starts Antigravity in the file's own folder, so the file is read in
place. See [Call Codex and Gemini from scripts and Python](scripts-and-python-client.md).
