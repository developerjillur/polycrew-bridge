# Photo look: a natural photograph, not a render

For: the agent that writes a brief for a photograph, the picture model (the tool may paste only the Core rules section
into its prompt) and the judge (the last list says what over-processing looks like). Part of the PolyCrew Bridge
knowledge pack, written 2026-12-15.

## Core rules

1. Say the medium once ("real photograph", "phone photo") and how it was taken: the device class, where the camera
   stands, handheld or on a tripod. Capture conditions, not adjectives.
2. One motivated light, plus the lamps and screens in the scene. Neutral white balance unless a look is asked for.
3. Moderate depth of field: the background stays recognisable. Very shallow focus on everything is a tell.
4. Natural dynamic range: a few bright highlights may clip, shadows may go dark. No HDR glow.
5. One or two specific imperfections, each with a place and a cause. More reads as planted.
6. Frame it the way a person would: slightly off-centre, something cut by the edge, nobody posing unless asked.
7. Leave out polish words: cinematic, golden hour, vibrant, flawless, 8K, masterpiece, hyperrealistic.

## 1. The capture line

Write one line about how the picture was made, and keep it consistent:

- "Real photograph, eye level, 35 mm lens feel, handheld, about 2 m from the subject, moderate depth of field."
- "Phone photo from the main camera, held at chest height, slightly tilted, deep focus, lifted shadows."
- "Product photograph on a tripod, camera slightly above the product, everything in focus."

Picture models tend to treat lens names and f-numbers as hints about the look, not as optics: distance, focus and what is
sharp say more than a camera model. Everyday devices carry a recognisable look (a phone, a compact with direct flash,
a disposable film camera). At most one or two capture flaws, and no contradictory specs: a phone photo does not have
the creamy background blur of a long portrait lens.

## 2. Lens and distance

- Wide, 16 to 24 mm: space and stretched edges; interiors, with vertical lines kept straight.
- 28 to 35 mm: environmental and documentary; street, a person in their place.
- 50 mm: close to the eye's view; lifestyle. 85 mm and longer: compressed background; portraits from a distance.
- Macro: close detail, thin focus. Phone main camera: wide and deep focus, everything sharp.

Perspective comes from where the camera stands: a wide lens close to a face distorts it, across a room it does not.

## 3. Depth of field

- Shallow (f/1.4 to f/2 look): one face against a background that should fall away. Used everywhere, it is a tell.
- Moderate (f/4 to f/5.6 look): the subject sharp, the context readable. The safe default.
- Deep (f/8 to f/11 look): products, groups, architecture, landscapes.
- A frame cannot be sharp everywhere and have a very shallow depth of field at the same time. Name the point of focus
  (the nearer eye, the label, the texture) and keep the key surfaces near one plane.

## 4. Light setups in plain words

- Side window: "soft window light from the left, gentle falloff into shadow" (portraits, food).
- Overcast: "overcast daylight, soft even light, faint shadows" (street, exteriors).
- Hard sun: "midday sun, crisp hard shadows, people squinting" (summer realism).
- On-camera flash: "direct flash, hard shadow behind, slightly blown highlights" (candid, party).
- Studio: "large softbox key at 45 degrees left, white bounce on the right" (products, headshots).
- Practical: "lit only by a desk lamp and the laptop screen"; office: "flat overhead fluorescent light".

"Cinematic lighting" and "dramatic lighting" give a model nothing to act on; name the source instead.

## 5. Colour and white balance

- Daylight is neutral to cool, house lamps warm, office tubes slightly green; mixed light reads as real.
- Ask for "neutral white balance" or "true-to-life colour". Some models drift warm or orange: correct white balance
  after generation when they do. No "vibrant", "HDR" or teal-and-orange grade unless the brief wants that look.
- A brand colour is a small accent in a photograph, never a set where everything matches.

## 6. Dynamic range, grain and noise

- Real cameras clip a window or a sky and let deep shadows go dark; every corner evenly lit is a tell.
- Noise lives in shadows and low light; uniform noise over the whole frame reads as added. Ask for film grain only
  when the brief wants film; a light grain added afterwards, at viewing size, is safer than heavy grain from the model.

## 7. Imperfection and framing

- One or two lived-in details, unbranded, near the edge: a coat on a chair back, a coffee ring.
- A natural crop, something cut by the frame edge; everything centred and fully visible reads as stock.
- People mid-action and unaware of the camera. Clutter in moderation: too clean is a catalogue, too messy is staged.

## 8. What over-processing looks like

A judge marks these as AI or stock tells in a photograph:

- waxy, glossy or airbrushed skin, or the opposite: every pore etched sharp;
- halos around edges, glow, HDR look, oversaturated colour, a warm, sepia or teal-and-orange cast;
- light that is even everywhere with no falloff, or a light that has no source;
- creamy blur behind everything, even in phone pictures; catalogue-tidy, colour-matched, spotless sets;
- everyone smiling or posing at once, model-perfect faces, repeated faces;
- dead-centre, postcard composition;
- painterly or plastic micro-texture, CGI gloss on metal and skin;
- garbled background text, signs and logos the brief never asked for.

## 9. Finishing after generation

- Allowed: crop to the delivery size, convert to sRGB, correct white balance, a gentle curve, light output
  sharpening, the same grade across a series, a light grain at viewing size.
- Not allowed: fake camera EXIF, stripping provenance metadata, noise or edits meant to fool AI detectors.

## When not to use this

- Illustration, flat graphic or painted looks: use the style's own words, no camera words.
- A stylised look the brief asks for (golden-hour fashion, neon night): follow the brief, keep the other rules.
