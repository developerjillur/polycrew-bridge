# People: faces and bodies that read as real

For: the agent that writes a brief with a person in it, the picture model (the tool may paste only the Core rules
section into its prompt) and the judge (sections 2 to 11 give what to look for). Part of the PolyCrew Bridge
knowledge pack, written 2026-12-15. The research behind these rules was mostly done on older generators; treat every
check as a flag to look closer, never as proof on its own.

## Core rules

1. Describe one individual, not an ideal: age, build, skin tone and undertone, hair, one or two distinct features
   and a small left-right difference.
2. Detail follows shot size. Pores and fine lines only in a close-up; in a wide shot, spend the words on posture,
   hands and clothes.
3. Say skin as tone, undertone and texture, in plain words. Shine sits on the nose and forehead, in the colour of the
   light. Never ask for brighter skin.
4. Give age as a set of cues (skin, volume, features, hair, styling), not a number alone.
5. Eyes: one catchlight shape from the named light, the same in both eyes; round pupils; off-white whites; both eyes
   on one target.
6. Action, not emotion: say what each person is doing and where they look. Not everyone smiles.
7. Every visible hand has a job and a grip, and five fingers.
8. Clothes fit a body and a life: seams in place, folds with a cause, plain unbranded fabric.
9. Never use beauty or polish words: flawless, porcelain, perfect skin, symmetrical, model-like, glowing eyes.
10. No real, identifiable person without their consent, no look-alikes of public figures, and no minor in any sexual or
    violent context.

## 1. The person lines

Use only the lines that show at the shot size:

```text
Person: <role>, <age or age band>, <build>, <skin tone> skin with a <warm | neutral | cool | olive> undertone.
Face: <one or two distinct features>, <one small left-right difference>, <eye colour, eyelids as seen>.
Hair: <shape and curl size>, <length and density>, <colour from root to tip>, <parting and how it falls>.
Marks: <freckles, moles, scars or birthmarks with place and side>, or none.
Hands: <size against the object held>, <nails>, <what the hands are doing>.
Wardrobe: <garment, fabric, fit, wear>, plain and unbranded.
Doing: <the action, and what the eyes are on>.
```

A person who appears in several pictures keeps the same lines, word for word.

## 2. Eyes

- Name the light so the eyes can echo it: "one window to the left; a small rectangular catchlight in the upper left of
  each eye, the same shape and position in both".
- Pupils round and centred in the iris; a slightly darker ring at the edge of the iris, softer on an older face.
- The whites are off-white with a faint warm tint, never pure white; a little redder and more yellow with age.
- Close-ups show a thin wet line along the lower lid.
- Describe eyelids as the camera sees them ("a single lid with no visible crease", "a double lid", "a fold of skin over
  the inner corner"), never from a group name.
- Both eyes converge on one target the brief names.
- Glasses change the eyes: strong minus lenses shrink them, plus lenses enlarge them; dark lenses hide the eyes and
  reflect the scene in front.

## 3. Skin

- Texture at the right scale. Close-up: "visible pores on the nose and cheeks as small shallow dips, fine lines that
  follow the curve of the face". Medium shot: "natural skin with fine texture, no retouching". Wide shot: nothing
  about pores.
- Avoid the opposite error too: every pore etched sharp, or the same grain laid over lips, eyelids and cheeks alike.
- Shine is small, soft-edged and uncoloured, mostly on the nose and forehead; cheeks stay matte unless the light is a
  hard point source.
- Face, neck, ears and hands share one tone and undertone unless the light explains a difference.
- Darker skin keeps its colour and detail in the shadows. Ask for a large soft light and a gentle highlight along the
  cheekbone, never "brighter exposure". When two skin tones share a frame, light each person on their own terms.
- Normal variation is not a flaw to correct: freckles, redness, darker knuckles and elbows, a pigmented band on a nail.
- A measured tone (for example a point on the Monk Skin Tone Scale, skintone.google, read on 2026-10-31) stays in
  your records; the prompt says the tone in words. Fitzpatrick types are not colour words.

## 4. Faces: individuals, not canons

- Real faces rarely follow drawing canons (equal thirds, an eye's width between the eyes, golden ratios). Write the
  person's own features: "a longer lower face, a wide nose, eyes set slightly apart".
- Name one small, consistent left-right difference: "the left brow sits a little higher", "the mouth corner on the
  right sits slightly lower". Keep it the same in every picture of that person.
- Give the face one thing of its own: a mark, a feature, an angle. An averaged face reads as made.
- In a group, no two faces share features.

## 5. Age

- State the age, then give cues in groups: skin (lines, where and how deep), volume (cheeks, under the eyes), features
  (lip fullness, nose and ears), hair (greying, hairline) and styling (clothes, haircut, glasses).
- Wrinkle load varies a lot at one age: say where the lines are, not a formula.
- Greying is gradual and uneven: "dark hair with scattered grey, more at the temples" fits many people around fifty.
- Older hands show veins, tendons and knuckles; older teeth are a little darker, the whites of the eyes less white.
- Children have their own proportions: a large head for the body, round cheeks, a small nose and mouth. Never an
  adult face shrunk onto a small body. Dress and frame a child for school, play or family.

## 6. Hands

- Check in this order: five fingers, the joints of each, nails, creases.
- A relaxed hand curls in a cascade, the little finger curled most, the fingertips pointing toward one spot.
- An adult palm is about as long as the face from the chin to the bridge of the nose; the whole hand is longer.
- Nails differ a little in length; the thumbnail shows a pale crescent at its base. Veins on a young hand are soft
  and faint, never dark raised cords. Grip and weight: `physics-and-world.md`.

## 7. Hair

- Describe the shape, not the person: straight, wavy with loose S-bends, curly with ringlets of a stated size, or
  tightly coiled. Add length, density, parting and how it falls.
- Colour from root to tip ("dark brown at the roots, a little lighter at the ends"); a flat single colour reads as a
  wig or fresh dye.
- A few flyaways at the hairline; a soft edge against the background, never a cut-out halo. Hair moves only with
  the scene's wind.
- Braids, locs, twists and coils are hair with structure, never an object, a helmet or an odd colour.

## 8. Mouth and teeth

- Off-white teeth with a little shade variation and slightly uneven edges, darker toward the corners.
- A posed smile shows little gum, a laugh more. A closed mouth removes the teeth risk when teeth do not matter.
- Lips have texture, a soft edge and no more gloss than the skin around them.

## 9. Expression and posture

- Write actions, not named emotions. "Brows pulled down and together, lips pressed" beats "an angry face"; "laughing
  at something off camera" beats "a happy expression".
- A broad smile lifts the cheeks and creases the outer eye corners; a polite one lifts only the lip corners.
- In a group, one or two people act and the others listen or wait. Everyone smiling at the camera reads as stock.
- At ease, weight sits on one leg, hips and shoulders tilting opposite ways; feet touch the ground with a shadow.
- Ordinary adults are about seven and a half heads tall; eight heads is an idealised drawing convention.

## 10. Wardrobe fit

- Shoulder seams sit on the shoulder; cuffs end at the wrist bone; collars sit evenly.
- Every fold has a cause: a bend (sleeves bunch at the elbow), tension (diagonal pulls from a button) or gravity.
  Folds with no cause, or one fold repeated, read as made.
- Seams, buttons, zips, straps and patterns continue across the body. Wear matches the story (a work jacket is worn
  at the cuffs). Plain fabrics: printed slogans and maker marks come out garbled.

## 11. Light, lens and distance on a face

- Distance changes a face more than the lens does: a selfie at arm's length widens the nose and middle of the face; a
  portrait from about 1.5 m does not. A phone keeps most of the scene in focus.
- Light the face from a named side so it has a shadow side, with colour and detail kept inside it. A screen or lamp
  tints a face only where its light falls.

## 12. Words that make faces look made

| Avoid | Say instead |
|---|---|
| flawless, perfect skin, porcelain, poreless, airbrushed, glowing skin, smooth skin | pores on the nose and cheeks, small uneven patches of colour, no retouching |
| beautiful, gorgeous, stunning, model-like, supermodel, movie-star looks | an ordinary person, by age, build and two or three plain features |
| symmetrical face, perfect proportions, golden ratio | one small left-right difference and the person's own features |
| pearly white teeth, perfect smile | natural off-white teeth, slightly uneven at the front |
| glowing, piercing, sparkling or mesmerising eyes | eye colour in plain words, a small catchlight from the named light, round pupils |
| fair, wheatish, dusky, exotic, or food words for skin | tone and undertone in plain words: "medium brown skin, warm undertone" |
| glamour lighting, beauty shot, magazine cover, studio-perfect | one motivated light and a plain capture: "window light from the left, unposed" |
| happy, sad, angry expression | the visible action: "laughing at something off camera" |
| everyone smiling, everyone looking at the camera | a different action for each person |
| 8K, hyperrealistic, ultra-detailed skin, every pore | the device, the one light, texture at the right scale |
| group names for hair or eyes ("ethnic hair") | hair shape and curl size; eyelids as seen |

## 13. Casting without defaults

- A neutral "person" is not neutral: picture models fall back on a narrow default look and on stereotypes. State
  age, tone, build and features for every person, from the brief, by visible features, never by a group name.
- Occupation words pull toward stereotypes: the job must not decide the skin tone, age or sex. Vary a cast on purpose
  and write each person's lines separately.
- A disabled person is the subject, doing an everyday thing, with the device drawn correctly. Plain words: "uses a
  wheelchair", not "wheelchair-bound".

## 14. Consent, identity and labels

- **Real people.** Never make a picture of a real, identifiable person without their consent, and never a deceptive
  one (a fake event, an endorsement, intimate content). Do not name a real person in a prompt or ask for a look-alike
  of a public figure. The tool's brief check blocks prompts that clearly name a real person; it is a word check and
  will miss cases, so the rule is the writer's to keep.
- **Identity edits.** Editing a photo of a real person to keep their identity needs that person's consent. Lock the
  identity with a short instruction ("same person as Image 1; do not redesign, beautify or average the face; change
  only the jacket") rather than a long description, which invents a look-alike.
- **Minors.** No sexual content and no sexualising detail, framing or styling involving anyone under 18, and no
  violent or abusive picture of a child. This is a hard refusal, not a warning.
- **Label edits of real photos.** When the input is a real photograph, the result is marked as edited where it is
  published, the original is kept, and the edit never changes what a person did, said or where they were.
- **No stand-ins.** A generated person is never presented as a real customer, patient, employee, witness or expert.
- **Disclosure and provenance.** Follow each platform's rule for realistic synthetic media: people cannot reliably
  tell a generated face from a photograph, so the label has to say it. Keep the metadata the tool wrote.

## When not to use this

- Drawn, cel or cartoon styles: the photographic skin and eye rules do not apply.
- A recurring character across a series needs reference pictures and fixed person lines; video motion (blinks,
  speech, gaze) is out of scope.
