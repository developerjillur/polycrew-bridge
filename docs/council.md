# Council: several model families on one question

For a plan, a design choice or a hunt for gaps, where one model's view is not enough, `polycrew council` runs a
multi-model council: it seats models of different families (Claude, GPT, Gemini). Each answers alone, then each votes
on the others' points. A program counts the votes; no model judges another for the bridge. You chair, and you decide.

## Ask a question

```bash
polycrew council "Postgres or Redis for the job queue? Choose one." docs/queue.md --mode decide --wait 540
```

Files and folders after the question are the material, read in the working folder (`-C DIR` names another). A long
question can come from a file with `-f question.md`; the question itself is refused over 60,000 characters, so put
long material in files.

## What comes back

A real council on a small `stats.py`, two members named with `--by`, in `decide` mode. Lines are cut where `...`
stands; the words are as printed.

```bash
polycrew council "For this small stats module, should top_three return a new sorted list or use heapq.nlargest? Answer for readability and for lists of a million items." stats.py --mode decide --by codex --by agy --wait 540
```

```text
council k-a3675673 | decide | ended | round 2 of 2 | 2 of 2 members answered
question: For this small stats module, should top_three return a new sorted list or use heapq.nlargest? Answer for readability and for lists of a million items.
A codex: answered, confidence 0.97, kept its position
   Keep heapq.nlargest(3, scores). It reads like the docstring, returns a fresh descending list, and uses constant auxiliary space for three results. On one million shuffled integers, it took 26.72 ms versus 313.02 ms for sorting. The standard-library import is a reasonable cost. I would choose sorted(scores, reverse=True)[:3] if representative workloads consistently contained long ordered runs and measured speed mattered more than memory, or if the module had an explicit zero-import teaching requirement.
B agy: answered, confidence 0.91, kept its position
   Use heapq.nlargest(3, scores) to replace the buggy sorted(scores)[:3] at stats.py:11. For readability, it names the exact operation ('3 largest, highest first') and prevents forgetting reverse=True; for 1,000,000 items, it uses O(1) auxiliary memory instead of allocating an ~8 MB+ full-list copy and runs much faster on unsorted inputs. Its costs are one stdlib import and slower wall-clock execution on already-sorted (especially ascending) in-memory lists in CPython; only a verified pre-sorted in-memory workload with ample RAM or a zero-import beginner constraint would justify sorted(scores, reverse=True)[:3].

Disputed: yours to decide: 1
- B3 [improvement, high] On unsorted 1,000,000-item inputs, heapq.nlargest(3, scores) performs O(N) work instead of an O(N log N) full sort. | why: With k=3 fixed, most items fail a single top < elem check and heap replacements take O(log 3), avoiding ~20 million comparisons and cache-missing swaps across a 1,000,000-slot buffer. (from B agy) | of 1 others: 0 agree, 1 disagree
    A codex: disagree | The heap complexity is correct, but the estimated 20 million comparisons do not follow from unsortedness alone. Sorting one million wrapped values arranged in two ascending runs required exactly 2 million less-than comparisons.

Agreed (another member agrees, nobody disputes): 13
- A1 [risk, high] The current implementation returns the wrong scores. | why: stats.py:10 promises the three highest scores, highest first. The ascending slice at stats.py:11 returned [1, 4, 7] for [4, 1, 9, 7] instead of [9, 7, 4]. (from A codex) | of 1 others: 1 agree, 0 disagree
...
What the members would need to know:
- A codex: Are million-item score lists usually shuffled, already ordered, or nearly sorted?
- A codex: How frequently is top_three called on large lists?
- B agy: Are the 1,000,000-item inputs typically unsorted data or already-sorted in-memory lists in CPython?
- B agy: Should top_three accept single-pass iterables and generators, or only sequences like average() in stats.py:6?
- B agy: Is stats.py production utility code or a zero-import beginner exercise?

You are the chair: these are other models' claims, and an agreed point is still a claim. Check what you act on, decide, and grade the members' runs with `polycrew grade RUN 1-5`. Ask one member more with `polycrew send SESSION "..."`.
```

The disputed point comes first, with the other member's reason for disagreeing. Thirteen points were agreed, and
each member lists what it would still need to know.

## Modes

| `--mode` | Each member is asked to |
|---|---|
| `consult` (default) | advise what should be done and why, and name the risks of its own advice |
| `plan` | judge the plan it is pointed at: what will fail, what is missing or out of order, whether to go ahead |
| `gaps` | find what is missing: cases not handled, questions not answered, claims not supported |
| `improve` | rank concrete changes by what they buy for what they cost, and say what to leave alone |
| `decide` | choose between the options, say what the choice costs and what would change its mind |

## How a council runs

1. **Round 1, alone.** Each member answers in one shape: a position, up to eight points (each a claim, its reason,
   its kind: risk, gap, improvement, fact or objection, and its weight), open questions, and how sure it is.
2. **Round 2, the vote.** Every point gets an id (A1, B2). Each member is sent the others' positions and points as
   claims, votes agree, disagree or unsure on each id with a one-line reason, adds what everyone missed, and gives its
   final position and whether it moved.
3. **Round 3, optional** (`--rounds 3`): one more vote on what is still disputed or was added in round 2, with both
   sides shown. `--rounds 1` stops after the answers alone.

## Reading the tally

- Disputed points come first, with each side's reason; then agreed points (another member agrees, nobody disputes);
  then points nobody took a side on.
- Each point carries its count, for example `of 2 others: 1 agree, 0 disagree, 1 silent`. "Of N others" counts every
  member the point was put to, so a member that failed in the vote reads as silent, and the text names it.
- A vote counts only on a point that member was shown; a vote on any other id is dropped. In the last round, a
  "disagree" on its own point withdraws it.
- With fewer than two usable first answers there is no vote, and with members of one family only, the text says so.

## Who sits

| Option | Effect |
|---|---|
| default | two members, from different families first, picked by the picker for a plan task |
| `--panel 3` | three members |
| `--by codex --by agy` | name the members yourself (`TARGET[:MODEL[:EFFORT]]`) |
| `--lens security --lens cost` | give each member a seat to argue from |
| `--from RUN` | put an agent's finished work on the table; no member comes from that run's family |

Members get read access and no shared notes. A member at its usage limit is a missing answer: nobody waits for a
reset.

## Collecting it

The bridge has no daemon. A council moves when you collect it: `--wait S` on the start, or later:

```bash
polycrew council --show COUNCIL_ID --wait 540    # collect; starts the next round when one is due
polycrew council --list
polycrew council --cancel COUNCIL_ID             # stop it and keep what was already answered
```

Two collectors cannot start one round twice. A council whose round has all its answers and waits for you is listed in
`polycrew inbox`.

## Smaller forms of the same idea

- **`--peer` on a run.** When the author's work is done (and passes your check, if you gave one), a model of another
  family reads it. A `fix-first` or `rework` verdict with a blocker or major finding goes back to the author once, in
  the same conversation. See [Cross-model code review](cross-model-code-review.md).
- **`--consult N` on a run.** The agent may end a turn with one line `ASK-PEER: question`. The bridge asks one model
  of another family (read access, the same folder) and hands the answer back as an opinion to weigh, at most N times
  (up to 5). `--consult-by TARGET` names who answers.

## What crosses between vendors

A council member sees the other members' points. A peer reader sees the author's report. A consult answerer sees the
agent's question and the first 2,000 characters of your task. Each flag is your choice, and each one moves text from
one vendor to another.

## From Claude Code

The MCP tool `bridge_council` starts, shows, lists and cancels councils. With the plugin installed, you can ask in
plain words: "Put this migration plan to a council of Codex and Gemini."
