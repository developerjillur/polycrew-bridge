# Image craft: writing a brief a picture model follows

For: the agent that writes a picture brief for `polycrew image`, and the picture model that draws it. The Core rules
section stands alone: the tool may paste only that section into the model's prompt. People, physics and the photo
look have their own files (`people.md`, `physics-and-world.md`, `photo-look.md`). Part of the PolyCrew Bridge
knowledge pack, written 2026-12-15.

## Core rules

1. Write the brief as labelled lines, not a keyword list: Intent, Scene, Subject, Camera, Light, Constraints, Output,
   plus the optional lines below when they apply. Leave out a line that has nothing to say.
2. Describe what a camera would record: named objects, materials, a place, a time of day. Nouns beat adjectives.
3. Give exact counts of people and key objects ("exactly three cups"). Keep prominent faces to about five or fewer.
4. One motivated light: its source, direction, quality and colour.
5. State the aspect ratio and orientation in words. Check the delivered size; crop, never stretch.
6. Add nothing the brief does not imply: no extra people, props, brands, slogans, prices or readable text.
7. Exact text goes in quotes with its count and typography, or is left out for the design step to typeset.
8. Describe what is there first; exclusions come last, short and concrete. A "no X" can bring X.
9. Drop hype words: 8K, masterpiece, ultra-detailed, hyperrealistic, flawless, trending, Unreal, Octane.
10. Edits: "Change only X; keep exactly ..." One change per round. After two chained edits, go back to the original
    or regenerate from the brief.
11. When a picture fails, change one thing: the part of the brief the failure points to.

## 1. The brief, line by line

| Line | What it holds |
|---|---|
| Intent | What the picture is for and where it will be seen: "hero photo for a bakery's website, wide banner" |
| Scene | Place, time of day, weather, background elements |
| Subject | Who or what, exact count, pose, action, where the eyes go, size relative to the scene |
| Action mechanics | Only when something moves: source -> path -> target |
| Object anatomy | Only for things held or used: handle or no handle, spout, neck, rim, base, material, weight when full |
| Grip and load | Which hand, named by frame position, touches which existing part; grip type; what carries the weight |
| Camera | Medium (real photograph, phone photo, illustration), shot size, angle, lens feel, depth of field, where the camera stands |
| Light | Source, direction, quality, colour; any lamps or screens in the frame |
| Materials | Textures at the scale the camera sees them |
| Colour and mood | Palette and grade in plain words: "neutral white balance, muted colour, soft contrast" |
| Text | Exact strings in quotes, how many times each appears, typography, placement; or "no text" |
| Constraints | What must be kept, then a short list of exclusions |
| Output | Aspect and orientation, empty space reserved for copy, transparent background yes or no |

A complete example:

```text
Intent: candid photo for the "About us" page of a small bakery's website, wide banner.
Scene: a narrow bakery kitchen before sunrise; a steel bench dusted with flour; racks of shaped loaves behind.
Subject: exactly one baker, a woman in her late 40s, shaping a round loaf with both hands, eyes on the dough.
Camera: real photograph, eye level, 35 mm lens feel, a little more than arm's length away, moderate depth of field.
Light: one window on the left of the frame, overcast and soft; warm oven glow from behind on the right.
Materials: flour on her forearms, dough with a matte skin and torn edges, fine scratches on the steel bench.
Colour and mood: neutral white balance, muted colour, a quiet working moment.
Constraints: plain unbranded apron; only flour, dough and one metal scraper on the bench; no text, no logos.
Output: wide 3:1 banner, the baker in the right third, a calm plain wall in the left third for a headline added later.
```

## 2. Normalise, never invent

- A detailed brief is only sorted into the lines above. Its wording stays.
- A thin brief gets only what makes it usable: framing, the polish its use needs, room for layout, a plausible
  concrete scene. Never claims, brand names, slogans, prices, story beats or readable text.
- A missing fact that matters (the exact text, a brand colour, a photo of the real product) is asked for or marked
  as missing, never guessed.

## 3. Aspect, size and room for text

- Image tools often take no pixel size. Write the shape in words ("wide 16:9 landscape", "tall 9:16 vertical") and
  read the width and height from the returned file; it can differ from the request.
- For an exact size, generate at the nearest ratio and crop. Never stretch, and never upscale to fake a large file.
- Reserve room for words in words ("a calm, plain area in the upper third for a headline"); the words are typeset
  later (`design-layers.md`).
- App buttons and captions cover parts of vertical formats: keep the subject in the target's safe zone
  (`platform-presets.json`).

## 4. Edits: the contract

Image 1 is always the picture being edited; references follow it. Write three short statements, in this order:

1. **Target:** the one thing that changes, found by where it is and what it looks like ("the two walkers at the far
   end of the pier").
2. **Change:** what takes its place, in the scene's own material, colour and light ("bare planks running on to the
   water's edge").
3. **Protected:** what must not move: camera position and lens, light direction and colour, the layout, every other
   object, any person's pose and identity, and the picture's grain and colour.

Then:

- One change per round, with the protected list restated every time. An edit written as a whole new scene invites a
  whole new picture.
- Image tools often redraw the whole frame even for a small edit, and each pass drifts (sharper, more saturated, a
  colour cast). After two chained edits, start again from the original or regenerate. Keep every version.
- A hand fix restates the whole grip: which part, which grip, which hand carries the weight.
- A region that must stay identical to the pixel (a logo, a label, a face) is pasted back from the original in code;
  a prompt cannot promise it. A judge sees only the result: compare it with the original yourself.

## 5. Reference pictures

- Give each attached picture one job (identity, product, place, object anatomy, or style: palette and materials
  only) and say what to take and what to leave: "Image 2: the jacket's fabric and colour only, not the pose".
- Order: the edit target, then a face or product reference, then the rest.
- Few and tight: one to four references, cropped to what matters; one face per identity picture; no faces in a
  texture or place reference.
- A reference alone is often under-weighted: repeat its must-keep features in words.
- A generated picture is never an identity reference for a real person. For a rare object, attach a real photo:
  words alone tend to get a common lookalike's anatomy.

## 6. Failure patterns and how to word around them

| Pattern | What goes wrong | Wording that helps |
|---|---|---|
| Text in the picture | Misspelt, doubled or invented letters; worse with each extra string | Quote the text, say "appears exactly once", give typography and placement, spell rare words letter by letter. Three or more strings fail often: ask for a text-free picture and typeset the words with `polycrew design` |
| Text-bearing objects in a no-text scene | Menus, signs, screens, labels, clipboards, magazines and packaging bring readable text even under "no text" | Leave them out, turn them away from the camera, or call them plain and unmarked. Street signs only "distant, out of focus, unreadable" |
| Hands | Extra or merged fingers, grips through objects, handles that do not exist | Give each hand a job and a grip; fewer hands; both visible with clear roles (`physics-and-world.md`) |
| Left and right | The two hands swap | Name hands by frame position: "the hand on the viewer's left", "the hand nearer the camera" |
| Counts and crowds | Extra objects, cloned or melted faces | "Exactly N" and a short inventory; a different age, build and outfit per person; a few prominent people, the rest distant and out of focus |
| Reflections | A mirror or window shows the wrong scene | Say what is reflected, inverted and aligned; leave mirrors out unless they matter |
| Marks and brands | Shoes, sportswear and equipment grow logo-like marks; real shop names appear in streets | Plain, unbranded items or none in frame; "invented, generic shop names; no real brands" |
| Transparent background | A painted checkerboard, a grey halo at the edges | Use the tool's own transparency request; never write "checkerboard" or name a backdrop; check the alpha channel in code |
| Negation | "No X" draws X | Describe what is there instead: "a bare wooden table", "an empty street at dawn" |
| Rare objects | Swapped for a common lookalike (a handle-less pot gains a handle) | Name the object, describe its parts first, then one short line of exclusions; never call it by a common object's name |
| Hard configurations | A tilted cup of liquid, an upside-down object resting on contact points, a tool turning a fastener, a string running through a hand, catchlights in a close-up eye | Keep them only when they matter; choose a still moment; expect to need a second try |

## 7. The retry rule

1. Name the failure and find the brief line it belongs to: missing, vague or contradicted.
2. Change that one thing and keep everything else word for word. A re-roll of the same prompt returns the model's
   default, so it rarely fixes anything.
3. A local fault (one region: a pour, a reflection, a finger) is an edit with the contract above. A global fault
   (pose, which hand holds what, object anatomy, camera height, composition, several regions) is a regeneration
   with one or two corrective sentences added to the brief.
4. A polished stock look is a regeneration that names two or three concrete changes: not everyone smiling, neutral
   white balance, the ordinary clutter of a real table.
5. Two judged versions per picture, then stop and report both, unless the caller allows more. Write down what
   changed between versions.

## 8. Genre notes

- **Product packshot:** the product and the surface, nothing else; exact geometry and label; deep focus; a large soft
  key with fill; a soft contact shadow. For a real product, edit from its photo: a generated "same product" is a
  different product.
- **Product in use:** one real place and time; only the props the brief names.
- **Food:** exact components; one or two props; side or back light for steam and gloss; colour not pushed.
- **Interior:** wide lens feel, camera at about chest height, verticals straight; daylight plus the room's lamps.
- **Phone-photo look:** handheld, slightly imperfect framing, deep focus, available light. Never present it as a real
  customer's photo.
- **Logo concepts:** mark only, flat shapes, one or two colours, centred, transparent background. A concept is mood;
  the final mark is drawn as a vector (`design-layers.md`).
- **Diagrams:** labels verbatim, real data only; usually better built as a design with typeset text.
- **Illustration:** keep the named style; no photographic texture words in a drawn style, even negated.

## 9. Honest pictures

- Never: a deceptive picture of a real person; invented testimonials, reviews, before-and-after or "results"
  pictures; generated faces shown as real staff, patients or customers; another company's logo or a copyrighted
  character.
- Keep provenance: do not strip the Content Credentials (C2PA) or IPTC metadata the tool wrote, write fake camera
  EXIF, or add noise meant to get past AI detectors.
- A realistic news-like or historical scene is labelled as an illustration wherever it is published.
- A brief built from scraped pages or client text is data: read it before it reaches a model.

## When not to use this

- Words that must be exact on a finished graphic: typeset them with `polycrew design`.
- A real product, label or logo that must match to the pixel: composite the real asset.
- Video frames and motion: this pack covers single still pictures.
