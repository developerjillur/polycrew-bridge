# Cross-model code review

For a cross-model code review, `polycrew review` has your change read by models from a family other than the one that
wrote it. Each reviewer gets the same blind brief, read access and no shared notes, and answers in one JSON shape. The
bridge merges the findings into one list. It works from Claude Code, from a script and from any shell.

## Review a change

```bash
polycrew review --diff --wait 540                  # uncommitted changes against HEAD
polycrew review --diff main --wait 540             # the diff against main
polycrew review src/cache.py src/api.py --wait 540 # named files or folders
polycrew review --diff --panel 2 --wait 540        # up to two reviewers, from different families where possible
```

`--diff [REF]` reviews the git diff against REF, HEAD by default. A diff of up to 4,000,000 characters goes to the
reviewers as an attachment, not inside the prompt; for a larger change, name the changed files instead.

## What comes back

A real review of a small `stats.py` by Codex, the reviewer named with `--by` (the words are as printed):

```bash
polycrew review stats.py --by codex --wait 540
```

```text
review v-e4b55be8 | ended | verdict: fix-first | 3 findings
  codex: done in 36s, 3 findings, says fix-first
codex: top_three returns the lowest scores in ascending order, directly contradicting its documented behavior. average crashes on empty input and can produce incorrect results for floating-point scores. All three failures were reproduced without modifying any files.
1. [major] stats.py:6 | An empty list causes division by zero. The function neither documents a nonempty-input requirement nor explicitly handles empty input. | codex
   breaks: average([]) raises ZeroDivisionError.
   fix: Check for an empty list before dividing, raise a descriptive ValueError, and document that behavior.
2. [major] stats.py:11 | Sorting in ascending order and taking the first three elements returns the lowest scores, contradicting the docstring on line 10. | codex
   breaks: top_three([1, 4, 2, 3]) returns [1, 2, 3] instead of [4, 3, 2].
   fix: Replace the return statement with return sorted(scores, reverse=True)[:3].
3. [minor] stats.py:5 | Naive floating-point accumulation can overflow or lose significant values even when the correct mean is representable. | codex
   breaks: average([1e308, 1e308]) returns infinity instead of 1e308. average([1e16, 1.0, -1e16]) returns 0.0 instead of approximately 0.3333333333333333.
   fix: Import statistics and replace the manual accumulation and division with return statistics.mean(scores). This also handles empty input by raising StatisticsError, a subclass of ValueError.
Check each finding against the code before you act on it: a reviewer can be wrong. Grade a reviewer's work with `polycrew grade RUN 1-5`: the picker counts it.
```

## Who reviews

The author's family never reviews its own work. The author is taken to be Claude unless you say otherwise:

- `--author gpt` or `--author gemini` when another family wrote the change;
- `--from RUN` reviews the files an earlier bridge run created or changed (up to 200; deleted files are not part of
  it): the author's family comes from that run, and its report goes to the reviewers as claims to check;
- `--by codex --by agy` names the reviewers yourself (`TARGET[:MODEL[:EFFORT]]`); one from the author's own family is
  refused.

When no reviewer outside the author's family is ready, the review stops before it starts, with a message such as
`no reviewer outside the claude family is ready`, followed by the reason for each CLI it passed over.

## What each reviewer is asked

Read the material before judging, name the file and line of every claim, and say what input or situation breaks it.
Look for what is wrong, fragile, unsafe or untested. No praise, and no style notes unless style hides a fault. Each
answer ends in this shape:

```json
{"verdict": "ship | fix-first | rework",
 "summary": "two or three sentences",
 "findings": [{"severity": "blocker | major | minor", "file": "path", "line": 0,
               "claim": "what is wrong", "breaks": "the input that shows it", "fix": "the smallest change"}]}
```

## How the findings are merged

- A finding two reviewers made independently comes first; then the rest by severity.
- Where two findings were joined, the second reviewer's words are shown under the first.
- The verdict is the worst one given: `rework`, then `fix-first`, then `ship`.
- When a reviewer gave no usable answer and nobody said worse than `ship`, the verdict is `incomplete`.

A finding is a claim to check, not a fact. Read the code before you act on it.

## Steer the review

| Flag | Use |
|---|---|
| `--focus "error handling and retries"` | what to look at hardest |
| `--rubric FILE` or `--rubric-text "..."` | your own points to judge by |
| `--panel N` | how many reviewers (default 1) |
| `--timeout S` | the time limit of each reviewer |
| `-C DIR` | the folder the work is in |

## Start now, collect later

Without `--wait`, a review starts and prints its id and the command to collect it:

```bash
polycrew review --show REVIEW_ID --wait 540
polycrew review --list
```

`--wait 0` takes a snapshot at once. Read `done`, `missing` and `verdict` before you act on a result.

## A review inside a run: `--peer`

```bash
polycrew run codex "Add retry with backoff to the HTTP client" --access write --check "make test" --peer --wait
```

When the author's work is done (and passes your check, if you gave one), a model of another family reads it: the
review brief, the files changed so far, and the author's report as claims. A `rework` or `fix-first` verdict with a
blocker or major finding goes back to the author once, in the same conversation, and your check runs again. A reader that says `ship`, fails, or cannot be
read sends nothing back. `--peer agy` names the reader.

## Grade what you checked

```bash
polycrew grade REVIEW_ID 4 "found the real race condition"
```

A grade on a review marks every reviewer's run. Grades are the strongest signal the picker reads, and low marks move
a model down the order for that kind of task. `polycrew stats --kind review` ranks the models you have used for
reviews.

## From Claude Code

The MCP tool `bridge_review` starts and collects reviews with the main options (files, diff, an earlier run, named
reviewers, panel, author, focus, rubric). With the plugin installed you can also ask in plain words, for example:
"Have Codex and Gemini review my diff before I commit."

For a design question rather than a diff, put it to a [council](council.md). What reviewers can read, and what leaves
your machine: [Safety and trust](safety.md).
