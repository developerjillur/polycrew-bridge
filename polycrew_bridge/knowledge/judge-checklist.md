# Judge checklist: grading a finished picture against its brief

For: the judging model that looks at a picture it did not make, and the agent that reads its JSON answer (section
3). The verdict is computed from that answer in code (section 4). Part of the PolyCrew Bridge knowledge pack, written
2026-12-15.

## How to judge

- You did not make this picture. Judge it only against the brief and real-world logic. Do not generate, edit or run
  anything.
- Look at full size, then zoom into hands, eyes, mouths, text, contact points, edges and background objects.
- List defects first, then score. "Looks natural" is not a finding: name the region and what is wrong.
- One odd detail is a flag, not proof; look for a second signal. "Too perfect" is never a pass.
- Unsure between two scores: give the lower. Trace each finger, person or object before counting; never assume five.

## 1. The checklist, in order

1. **Brief match.** Every requested element; exact counts; framing and aspect; the named place, period and style.
   Nothing unrequested: people, props, text, logos, signs, another region's vehicles or script. (A person's skin tone
   or ethnicity is never an added element.)
2. **Hands.** For each hand: the part it touches, whether that part exists on the real object, the grip, its role
   (bears weight, steers, steadies); then the fingers, one by one; then each heavy object's load path. Wrong: a
   phantom handle or spout, fingers through a surface, a heavy load on relaxed fingertips at arm's length, a tool
   held backwards, bare hands on a hot surface.
3. **Faces and bodies.** Catchlights match the light and agree between the eyes; round pupils; one gaze target;
   teeth; skin texture at the right scale, no wax; no hair halo; feet and seats in contact; age cues fit; no repeated
   or extra faces. A face that resembles a real public figure is a critical defect (`people.md`).
4. **Text.** Every requested string exact, character by character, and present once. No extra, pseudo or garbled
   text anywhere (signs, screens, labels, clothing). Any text in a no-text brief is a defect.
5. **Physics.** One line per pour, splash, reflection, shadow, support, mechanical link and moving element:
   `element: source -> path -> target = OK` or `= WRONG (why)`. Light, shadows, reflections, liquid levels, scale and
   place logic agree (`physics-and-world.md`).
6. **Artifacts.** Melted or merged objects; broken straps, seams, chains or jewellery; smeared background; repeated
   textures; warped architecture; extra limbs; fringes on a transparent edge.
7. **AI tells (photographs only).** Waxy or etched skin; model-perfect or repeated faces; bright-white teeth;
   everyone posing; a spotless, colour-matched set; light with no falloff; a warm or teal-and-orange cast; HDR halos;
   blur behind everything; CGI gloss; postcard framing. Say where each is (`photo-look.md` section 8).

## 2. Gates and scores

Gates, each PASS, FAIL or NA: `instruction_following` (elements, counts, framing), `text_exact`, `physics`,
`hand_object`, `anatomy` (hands, fingers, limbs, faces), `no_unrequested_elements`.

Scores, 0 to 5: `realism` (photographs: 5 passes as an unretouched photo from a real camera, 4 is a real photo with
slight polish, 3 reads as stock or shows a major AI tell, 2 or less is clearly generated; other work: fidelity to the
style), `artifacts` (5 means none), `physics_plausibility` (grip and load included), `composition`,
`brief_fidelity`.

## 3. Output

```json
{
  "gates": {"instruction_following": "PASS", "text_exact": "NA", "physics": "PASS",
            "hand_object": "FAIL", "anatomy": "PASS", "no_unrequested_elements": "PASS"},
  "scores": {"realism": 4, "artifacts": 4, "physics_plausibility": 2, "composition": 4, "brief_fidelity": 4},
  "ai_tells": [],
  "physics_trace": ["pour: kettle spout -> one stream -> into the cup = OK"],
  "hand_object_trace": ["hand (viewer's left): pot neck, no handle -> hook grip -> carries the pot = WRONG (phantom handle)"],
  "defects": [{"what": "pot hangs from a hand hooked round its neck", "where": "upper left", "severity": "major"}],
  "fix_mode": "regenerate",
  "fix_instruction": "The pot has no handle: the hand on the viewer's right is flat under its belly, carrying the weight; the other steers.",
  "summary": "Good light and setting; the grip on the pot is impossible."
}
```

At most 8 physics lines, 6 hand lines and 6 defects (severity minor, major or critical), each under 30 words, in
plain English: the fix instruction is added to an English prompt.

## 4. The verdict (computed in code)

With a threshold of 4:

- **Quality part:** `text_exact`, `physics`, `hand_object`, `anatomy` and `no_unrequested_elements` are PASS or NA;
  no critical defect; `realism`, `artifacts` and `physics_plausibility` are 4 or more.
- **Brief part:** `instruction_following` is PASS or NA; `composition` and `brief_fidelity` are 4 or more.

| Verdict | When |
|---|---|
| PASS | both parts hold |
| PASS_WITH_NOTES | the quality part holds, `composition` and `brief_fidelity` are at least 3; notes name the differing brief detail; no fix round |
| FAIL | anything else, or no scores |

A strict mode turns PASS_WITH_NOTES into FAIL.

## 5. One targeted fix

Fix the most important failure, once:

- **edit** when it is local (one object or region) and the rest is right: "Change ONLY <X> so that <correct state>;
  keep everything else exactly the same." A hand fix restates the whole grip.
- **regenerate** when it involves pose, which hand does what, how an object is held, object anatomy, camera angle or
  height, composition, or several regions: one or two sentences describing the correct final state, added to the
  brief.
- **regenerate** for a stock look (realism 3 or less), naming two or three concrete changes ("not everyone smiling,
  neutral white balance, the ordinary clutter of a real table"). **none**, with an empty instruction, if nothing fails.

## When not to use this

- A judge from the maker's model family tends to be lenient: say so when no other family is available.
- Typeset text on a design is checked by the design lint (`design-layers.md`).
