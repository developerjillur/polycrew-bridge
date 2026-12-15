# Images, design and checks

Three commands sit on the same bridge. `polycrew image` lets you generate images from Claude Code, which has no image
tool of its own, with Codex's or Antigravity's image tool, and edit them too. `polycrew design` lays out logos,
banners and social cards as layers, typeset from real fonts. `polycrew check` reads a report or an answer and flags
the claims that have no evidence beside them.

`image` and `check` need nothing beyond the CLIs. `design` needs Pillow, the optional `studio` extra.

## Install the studio extra (for `design` only)

```bash
pipx inject polycrew-bridge pillow
```

With pip, once the package is on PyPI: `pip install "polycrew-bridge[studio]"`. The `studio` row of `polycrew doctor`
says whether Pillow is found and which CLIs' image tools are ready. Without Pillow, `design new`, `design presets` and
`design fonts list` still work; `design lint`, `design render` and `design fonts fetch` say what to install.

## `polycrew image`

<img src="media/card-image.png" alt="A photo of a sourdough loaf cooling on a wire rack by a window, made by polycrew image with Antigravity's image tool and judged PASS by Codex, beside the brief it was made from." width="760">

```bash
polycrew image generate "a loaf of bread cooling on a rack beside a window, morning light" --aspect 4:5 --dry-run
polycrew image generate "BRIEF" --by codex --n 2       # two takes; more than one turns the judge on
polycrew image edit pic.png "make the cup blue"        # one change; the original is kept as NAME-raw.png
polycrew image lint "BRIEF"                            # what a brief says about itself, by code alone
polycrew image resume JOB                              # go on with a job a wait left running
polycrew image knowledge image-craft                   # the craft rules that go into the prompt
```

- **Who draws.** `--by codex` uses Codex's built-in image tool (which model it is cannot be chosen through the CLI).
  `--by agy` uses Antigravity's `generate_image` tool, Google's image model. With `--by auto`, the default, the
  router takes the first ready CLI of the image order.
- **What you get.** A job folder (`./polycrew-images/<time>-<name>/`, or `--out DIR`) with the picture,
  `NAME.meta.json` (brief, prompt, CLI, model as reported, run id, sha256, size, judge verdict) and `NAME.prompt.md`.
- **Checked by code.** Every file is checked for a real PNG, JPEG or WebP header, its size and its dimensions.
- **The judge.** A model of another family looks at the picture against the brief. It is off for one draft and on
  for `edit`, for `--n` above 1 and for `--final`; `--judge` and `--no-judge` set it yourself. The verdict is computed
  from the judge's scores, never taken from its words. One failed judgement gets one retry with the judge's fix, then
  the job stops and says so.
- **Settings the tools take.** `--aspect W:H` is passed as words: the tools cannot set a size. `--ref FILE[=ROLE]`
  adds a reference picture, up to 4. `--n` makes 1 to 4 takes.
- **Waiting.** A call waits up to 1800 seconds for the picture by default. `--wait 0` starts the job and returns, and
  `polycrew image resume JOB` goes on with it; nothing is started twice.
- **People.** A brief that names a real person is refused by a keyword guard, and that guard is not perfect.
- **Access.** The drawing CLI runs at `write` access in the job folder, so its image tool can save there. The judge
  reads at `read` access.

What a dry run prints before anything starts (real output; the job folder shortened):

```text
DRY RUN: nothing: this was a dry run (no CLI was started or probed, no file written)
mode: generate | target: auto: at run time the router picks the first ready CLI of the image order (agy, codex); the prompt below is for agy
tool: Antigravity's generate_image tool (Google's image model, named Nano Banana by the CLI; the version is not selectable and not reported). Aspect ratio is the only setting: size and transparency cannot be chosen. A run can take minutes when Google has no capacity (the bridge waits and asks again). The picture is a JPEG saved in the CLI's own folder; the bridge brings it into the job folder.
job folder: ./polycrew-images/20261215-174140-loaf-of-bread-cooling-on-a
files: loaf-of-bread-cooling-on-a.jpg
judge: off (a single draft; --judge turns it on)
knowledge in the prompt: image-craft (1259 bytes), physics-and-world (1184 bytes), photo-look (809 bytes)
aspect: 4:5
```

The dry run goes on to print the whole prompt that would be sent.

## `polycrew design`

<img src="media/card-design.png" alt="An example of layered design: this project's social preview shown as its fill, shapes, text and logo layers, and the finished 1280 by 640 image." width="760">

```bash
polycrew design presets --find youtube                 # the platform presets: size, safe zone, source, date read
polycrew design new --preset og-image --out card.json  # a starter spec
polycrew design lint card.json                         # overflow, safe zone, contrast, small text; writes no file
polycrew design render card.json --preset og-image --preset ig-portrait --format png --format jpg
polycrew design fonts list                             # the fonts a spec can use
```

- **A spec is data.** A JSON file holds a canvas (a platform preset, or a width and a height), a palette, font roles
  and layers from the bottom up: fills (solid or gradient), a plate picture, a scrim, shapes, text blocks and a logo.
  Boxes are fractions of the canvas, so one spec re-flows to every preset it exports, and a layer can carry overrides
  for one preset.
- **The lint uses no model.** It flags text that overflows or leaves the canvas or the preset's safe zone, contrast
  measured with the WCAG formula against the pixels behind the words, text too small at the size people see it, a
  font that is not found, too many fonts, tight line height or tracking, a logo without its clear space, a stretched
  plate, placeholder text, and scripts that need a shaping engine this Pillow lacks. `--strict` fails on warnings too.
- **Render.** PNG, and JPEG or WebP with `--format`, for each preset the spec exports or each `--preset` you name. A
  target with lint errors is not rendered unless you add `--force`.
- **Words are typeset, never drawn.** Text comes from real font files on your system; an image model never draws it.
  A plate is a text-free picture under the words (`design new --plate FILE`, which `polycrew image` can make).
- **Nothing bundled.** No fonts or pictures ship with the package. `polycrew design fonts fetch URL --licence URL`
  saves an open-licence font and its licence text, over https only (http only for a local test server).

## `polycrew check`

<img src="media/card-check.png" alt="An example report checked by polycrew check: two claims, &quot;All tests pass&quot; and &quot;Pushed to main&quot;, are flagged because no evidence backs them." width="760">

```bash
polycrew check REPORT.md --root .                      # exit 0 clean, 1 with findings
cat answer.txt | polycrew check - --json
polycrew check REPORT.md --kind delivery               # also needs the Status, Evidence, Not verified and Next lines
```

What it looks for, by code alone:

- a path that does not exist under `--root`, or a `file:line` beyond the end of the file;
- a version, a percentage or a count next to a cited file, when the file does not hold that number;
- a quoted line that a cited file does not hold;
- "tests pass", "all green" or "build succeeds" with no test result beside it;
- "done", "fixed", "works now", "pushed", "committed", "merged" or "released" with no evidence beside it;
- certainty words and unnamed authorities with no source, and placeholder text left in a draft, such as a to-do
  marker.

A three-line example and what `check` said about it (real output; the folder shortened to `~/example`):

```text
3 findings in REPORT.md
L3 [path] the path src/queue/retry.py does not exist under ~/example
    text: src/queue/retry.py:42
    reword: `src/queue/retry.py` does not exist under ~/example: correct the path, or say it is planned or to be created.
L4 [tests] "All tests pass" with no test result beside it
    text: All tests pass.
    reword: Add the command and its result line from a run after the last change (for example: `python3 -m unittest`, Ran 31 tests, OK), or write "tests not run".
L5 [vcs] "Pushed" with no evidence of that action beside it
    text: Pushed to main.
    reword: Show the output of that exact action (a commit hash, the push output, a release or pull request link), or say it is not done yet. A commit is not a push.
```

**Its limits.** "Beside" means the same sentence, bullet or paragraph, plus a code block that follows. A claim and its
evidence are matched by place, not by meaning, so a fluent false sentence with a real-looking citation passes. It
cannot know that a cited command really ran, and its patterns read English only. A clean result is not proof.

## From Claude Code

The MCP tools `bridge_image`, `bridge_design` and `bridge_check` do the same work as the three commands. With the
plugin installed, you can ask in plain words, for example "make a picture of the loaf for the README with Codex".

## The craft rules

The rules behind all three are plain Markdown in `polycrew_bridge/knowledge/`: `image-craft`, `photo-look`,
`physics-and-world`, `people`, `judge-checklist`, `design-layers` and `truth-rules`, plus the platform presets.
`polycrew image knowledge` lists them, `polycrew image knowledge NAME` prints a file's Core rules and `--full` prints
the whole file.

Next: [Safety and trust](safety.md) covers what each of these may touch.
