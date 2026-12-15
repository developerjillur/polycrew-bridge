# Design layers: logos, banners and social cards

For: the designer agent that writes a `polycrew design` spec (layers as data, rendered with Pillow, words typeset from
real font files) and the reviewer who reads its lint. Sizes and safe zones per platform are in
`platform-presets.json`. The Core rules section stands alone. Part of the PolyCrew Bridge knowledge pack, written
2026-12-15.

## Core rules

1. Words are typeset by the design layer, never drawn by the image model. Pictures arrive as text-free plates.
2. Start from the platform preset: exact pixel size, safe zone, keep-out areas. Text and logos stay inside the safe
   zone.
3. Design for the size people see: check the design at its display width, not at the canvas width.
4. One focal point and a clear reading order: entry, headline, support, action or brand.
5. One or two type families, two or three weights, three or four sizes.
6. Text contrast of at least 4.5:1, or 3:1 for large text, measured against the pixels actually behind the text.
7. One grid, even margins, every gap from one spacing scale.
8. A logo sits on a calm ground with its clear space, never on busy detail.
9. Remove every element whose removal loses nothing.
10. Export at the exact size in sRGB: PNG for flat and text-heavy work, JPG or WebP for photographic work.

## 1. The layer stack

Bottom to top. Boxes are fractions of the canvas, so one spec reflows to every export preset; a layer may carry an
override for one preset.

| Layer | Job | Rules |
|---|---|---|
| Canvas | size and background | from a preset, or an explicit width and height |
| Safe zone and keep-outs | constraints, never drawn | insets from each edge, plus rectangles the platform covers (a duration badge, an avatar) |
| Plate | the picture | text-free, cover-fit with a focus point, made at the canvas aspect with the text area left calm |
| Scrim | legibility over the picture | a gradient from the text side, or a solid panel |
| Shapes | blocks, rules, frames, badges | one corner-radius language; at most one effect each |
| Text blocks | headline, support, call to action, small print | font, size and minimum size, maximum lines, alignment, line height, tracking, colour |
| Logo mark | identity | on a calm ground or a plate, with its clear space, at or above its minimum size |

## 2. Canvas, safe zones and keep-outs

- Take the size from a preset and note its read date; platform specs change. In `platform-presets.json`, `safe_zone`
  gives insets in pixels from each edge (`top`, `right`, `bottom`, `left`), `keep_out` lists rectangles as
  `[x0, y0, x1, y1]` in canvas pixels, and `null` means no inset is defined.
- Profile pictures show as a circle; the presets' safe box sits 10 percent inside the circle's square.
- Design for the smallest place it shows: a phone feed, a link preview, a profile header.
- Each export crops differently: check the safe zone of every export.

## 3. Plates, scrims and shapes

- Make the picture at the canvas aspect with the text area calm and empty; never crop a landscape picture into a
  vertical story. Plates carry no words. Set the focus point so the subject survives every crop.
- Cut-outs: check edges on light and dark grounds, give a product a soft contact shadow, match the background's light
  direction. Use only the plate version that passed its judge.
- Scrims: dark about 20 to 40 percent black (up to about 45 percent behind the text), light about 40 to 60 percent
  white, eased rather than linear so most of the change sits near the text; or a solid block or blurred panel.
  At most one opaque panel per design, never over the subject.
- Shapes: one corner-radius language (square, one radius or pill); a nested radius is the outer radius minus the
  padding. At most one effect per element and two kinds of effect per piece. Every badge, frame or arrow holds or
  points to something.

## 4. Typography

### Families and pairing

- One family with contrast in weight and width often beats two. A superfamily (a sans and a serif drawn as one
  design) is the safest pair.
- When pairing, contrast one thing clearly (serif against sans, wide against condensed) and match the rest: x-height,
  stroke weight at the sizes used, era and mood. Give each face one job: display, text or data.
- Equal font sizes are not equal visual sizes. Scale a small-x-height serif up beside a large-x-height sans.
- Choose a face for what it says, not by reflex.
- Patterns to start from: IBM Plex Sans with IBM Plex Serif; Source Sans 3 with Source Serif 4; Archivo, wide for
  display and condensed for text. Check each font's licence file and keep it beside the font.

### Size for the viewer

- Displayed size = canvas size x (display width / canvas width). A post 1080 px wide shown about 390 px wide on a
  phone is scaled by about 0.36: 36 px on the canvas is about 13 px on the screen.
- Working floors on a 1080 px wide social canvas (practice, not a standard): small print 30 px, caption 34 px, body
  36 px, subhead 52 px, headline 72 px; a typical headline is 90 to 180 px.
- Thin weights (100 to 300) only at large sizes; below about 50 px on that canvas use regular or heavier.
- Thumbnails: check at the smallest display width the preset lists; a few words, large and heavy.
- Read from across a room, type grows with distance: a practitioner rule of thumb is about 70 mm cap height at 5 m.

### Scale, hierarchy and setting

- Three or four sizes; neighbouring sizes differ by a ratio of about 1.25, 1.333 or 1.5; on social the headline is at
  least twice the body. Sizes closer than about 12 percent look like a mistake.
- Emphasis is one weight step or one colour, not a size jump. Capitals only for short labels.
- Line length: 45 to 75 characters for reading text; 20 to 45 on a social card.
- Leading: display 0.9 to 1.1 (stacked capitals 0.85 to 1.0); titles about 1.2; body 1.3 to 1.5, or 1.4 to 1.6 from
  three lines up; about 0.05 more for light text on dark.
- Tracking: display -0.01 to -0.03 em, never below -0.04 em; body 0; capital labels +0.05 to +0.12 em.
- Breaks: balance headline lines; no single word alone on the last line; no hyphens in display type; never split a
  name, a date, or a number from its unit.
- Punctuation: real quotation marks and apostrophes, a real ellipsis, a multiplication sign for dimensions, a minus
  sign for negatives, a non-breaking space between a number and its unit. Lining figures for statistics, tabular
  figures in tables.

### Scripts beyond Latin

- Arabic, Devanagari, Bengali and other scripts whose letters join or stack need a shaping engine; for Pillow that is
  its optional libraqm support (`PIL.features.check("raqm")`, not yet tested on a clean machine for this pack).
  Without it, fail the text rather than render broken letters.
- Never letter-space, slant or capitalise such scripts; match their size to the Latin by eye and give more leading.
  Right-to-left scripts mirror the layout. A native reader checks every string you cannot read yourself.

## 5. Composition

- One grid per piece. Margins about 6 to 9 percent of the width on social canvases (60 to 96 px at 1080). Every gap
  from one scale: multiples of 8 px, 4 px for fine steps.
- The gap between groups is at least twice the gap inside a group; about four items per group at most.
- One focal point and one dominant move, on a third. Asymmetric layouts usually beat centring everything; centre only
  a single short line.
- Reading order: entry point, headline, support, call to action or brand. Blurred and greyed, the order still holds.
- Copy budget: a headline of up to about 8 words (2 to 4 on a thumbnail); support up to about 25 words; one call to
  action of up to three words that never wraps. Too much copy is split across slides, never shrunk below the floors.
- The key fact (a date, a price, a deadline) gets its own line, one weight step heavier than the support.
- Thumbnails: the subject fills about 40 to 60 percent of the frame. Vertical formats: faces in the upper two-thirds.
- Align edges exactly: a miss of 2 to 6 px reads as an error, not a choice.

## 6. Colour and contrast

- Pick a strategy: restrained (neutrals and one accent), committed (one strong colour over much of the surface), full
  palette (three or four named roles) or drenched (the surface is the colour).
- Roles: background, surface, ink, muted ink, primary, accent, line; three to six colours. Start from 60/30/10 and
  keep the accent under about 10 percent of the area.
- Gradients: two or three neighbouring hues blended in a perceptual space such as OKLCH, with a little grain against
  banding. Stock gradient presets read as machine-made.
- Colour never carries meaning alone: check the design in greyscale and in a colour-blindness simulation.

### Contrast (WCAG)

- Text needs at least 4.5:1 against its background; large text at least 3:1. Large means at least 18 pt, or 14 pt
  bold (about 24 px or 18.66 px in CSS terms), at the displayed size. Text that is part of a logo is exempt (WCAG 2.2,
  success criterion 1.4.3, https://www.w3.org/WAI/WCAG22/Understanding/contrast-minimum.html, read on 2026-09-23).
- Named in the source notes but not re-read for this pack: 7:1 for body text at level AAA (criterion 1.4.6) and 3:1
  for icons and graphics that carry meaning (criterion 1.4.11).
- Computing it: turn each sRGB channel c (0 to 1) into linear light, c / 12.92 when c is 0.04045 or less, otherwise
  ((c + 0.055) / 1.055) raised to 2.4. Relative luminance L = 0.2126 R + 0.7152 G + 0.0722 B. Contrast =
  (L of the lighter colour + 0.05) / (L of the darker colour + 0.05).
- On a picture, render everything except the text first. For each text box, compute the ratio of the text colour
  against every pixel under the box and take a low percentile of those ratios (the 10th is a good start): stray pixels
  do not decide, a bright or dark patch does.
- Fix contrast with lightness (a scrim, a panel, a lighter or darker text colour), not with a change of hue.

## 7. Logos

- **Principles:** appropriate, distinctive, simple, in that order; one idea. It works in one colour, reversed out of a
  dark ground, at 16 px, and as a stamp; no version depends on a gradient. Avoid the generic: swooshes, globes,
  lightbulbs, leaves, stick figures, a letter in a circle, two symbols fused.
- **Routes:** letter-derived (a monogram or custom letterform), meaning-derived (from the product, place or story),
  abstract (a constructed shape with a stated reason).
- **Making:** image-model concepts are mood only (mark only, flat shapes, one or two colours, transparent
  background). The final mark is drawn as a vector on a geometric construction with optical corrections (round forms
  overshoot the baseline slightly, joins taper). A wordmark is set in a licensed font, outlined and kerned by hand.
- **Tests (render them):** 16, 32 and 48 px; one colour; reversed; on a photograph; beside competitors' marks;
  squinting from a distance.
- **System:** primary lockup, horizontal, stacked, symbol and wordmark, each in full colour, one colour, black and
  white; a mark inside a brand-coloured shape needs its own reversed file. Clear space is defined from the mark (for
  example half the symbol's height on every side, including the symbol-to-wordmark gap). The symbol stays readable at
  16 px and its thinnest stroke is at least one device pixel at the minimum size. A misuse list: no stretching,
  rotating, recolouring, effects, outlines or busy backgrounds.
- **Files:** master SVG, PDF, transparent PNG at 1x, 2x and 3x, and the icon set (the `favicon-`, `apple-touch-icon`,
  `pwa-` and `app-icon-1024` presets). A design tool cannot clear a trademark: recommend a search before launch.

## 8. Critique before export

1. Two-second read: what does a viewer take away, and where does the eye land first?
2. Squint test: blurred and desaturated, does the hierarchy survive?
3. Display-size test: at the preset's display width, is the headline readable?
4. Removal test: delete each element in turn; if nothing is lost, it stays deleted.
5. Swap-the-logo test: if a competitor's logo fits as well, the idea is still generic.
6. Edge and type audit: margins, tangents, near-alignments, rag, breaks, punctuation.

Signs of a template: everything centred; three identical rounded cards; the same layout on every slide; shadow,
glow, outline and gradient on one element; stock clichés (handshakes, lightbulb brains); five or more type sizes.

Fix in this order: concept, hierarchy, layout, type, colour, polish. A fix never changes approved copy, the logo or the
brand colours, and never deletes content the brief needs to pass a check.

## 9. What the lint checks

`polycrew design lint` computes these from the layout and the rendered pixels, with no model: text overflow and
clipped glyphs; text or logo outside the safe zone or inside a keep-out; contrast under 4.5:1 (3:1 for large text);
text under the preset's minimum size at display width; more than three families or a missing font; line height under
1.0 or tracking under -0.04 em; a logo with less clear space than half its height, or under 16 px tall; placeholder
text (lorem ipsum, TODO, "[insert ...]"); joining or stacking scripts with no shaping engine.

## 10. Export

- The preset's exact pixel size; never upscale a plate beyond its own size. sRGB with the profile embedded.
- PNG for flat, text-heavy and transparent work; JPG or WebP at quality 85 to 92 for photographic work; under the
  platform's file-size limit.
- Export every preset from the same spec, then check safe zones and contrast again for each.
- Icons are drawn for their size: simplify the mark for 16 and 32 px instead of only scaling it down.
- File names say what the file is (`launch-og-1200x630.png`); the spec is the master, a PNG an output.
- Provenance: the IPTC digital source type `compositeSynthetic` marks a composite with at least one generated element,
  and `trainedAlgorithmicMedia` a generated picture used as it is
  (https://cv.iptc.org/newscodes/digitalsourcetype/, read on 2026-09-23). Where a platform or a law requires it, label
  realistic generated people, places or products as AI-generated.

## When not to use this

- Print (bleed, CMYK, folds, paper sizes), motion graphics, and app or site interfaces: each has its own rules.
