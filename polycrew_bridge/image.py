"""`polycrew image`: make or edit a picture with the image tool of Codex or Antigravity, through the bridge's own run path.

A job is one folder (`./polycrew-images/<stamp>-<name>/`, or --out). For each picture the bridge starts a run with write
access on the chosen CLI, with `--expect NAME.png` (Codex) or `NAME.jpg` (Antigravity): the CLI's adapter brings the file
its image tool saved in its own folder into the job folder. The picture is then checked by code alone (it exists, its
header says PNG, JPEG or WebP, its size, its dimensions, its hash), `NAME.meta.json` is written beside it, and, where the
judge is on, a model of another family looks at it against the brief. The verdict is computed here from the judge's
scores, never taken from its words. One failed judgement gets one retry with the judge's fix, then the job stops and says so.

The job is kept in `job.json` while it runs, so a call that returns while a CLI still works is continued by
`polycrew image resume JOB` (nothing is started twice). Standard library only: sizes are read from file headers."""
import hashlib
import json
import os
import re
import struct
import time
from datetime import datetime

from . import brand, core, know, router, runs

MIN_BYTES = 10 * 1024            # a real picture is larger; anything smaller is a stub or an error page
MAX_REFS = 5                     # references per picture: this tool's own limit, not a measured limit of either CLI
MAX_N = 4
MAX_VERSIONS = 2                 # judged versions of one picture: the first, and one retry
PICTURES = (".png", ".jpg", ".jpeg", ".webp")
MAKERS = ("codex", "agy")
EXT = {"codex": "png", "agy": "jpg"}                       # what each image tool saves
FAMILY = {"codex": "gpt", "agy": "gemini"}                 # whose image model draws: the judge comes from another family
ASPECT_TOLERANCE = 0.03

TOOL_NOTES = {
    "codex": "Codex's built-in image generation tool (OpenAI's image model; the exact model is not selectable through the Codex "
             "CLI and is not reported). It saves the picture in Codex's own folder and the bridge brings it into the job folder. "
             "It needs the image_generation feature on (`codex features list`). The write sandbox has no network: the tool runs "
             "on the provider's side.",
    "agy": "Antigravity's generate_image tool (Google's image model, named Nano Banana by the CLI; the version is not selectable "
           "and not reported). Aspect ratio is the only setting: size and transparency cannot be chosen. A run can take minutes "
           "when Google has no capacity (the bridge waits and asks again). The picture is a JPEG saved in the CLI's own folder; "
           "the bridge brings it into the job folder.",
}

VAGUE = ("beautiful", "nice", "good", "great", "amazing", "stunning", "awesome", "cool", "pretty", "epic", "perfect", "gorgeous",
         "lovely", "incredible", "high quality", "best quality", "aesthetic", "vibes", "something", "stuff", "some kind of", "etc")
HYPE = ("8k", "4k", "masterpiece", "ultra-detailed", "ultra detailed", "hyperrealistic", "hyper-realistic", "flawless",
        "trending on artstation", "unreal engine", "octane render", "photorealistic")
NON_PHOTO = re.compile(r"(?i)\b(illustration|illustrated|vector|icon|logo|cartoon|flat design|flat style|3d render|painting|painted|drawing|"
                       r"drawn|pixel art|diagram|infographic|sketch|watercolou?r|anime|comic|clip ?art|isometric|line art|mascot)\b")
PEOPLE = re.compile(r"(?i)\b(person|people|man|men|woman|women|boy|girl|child|children|kid|kids|baby|toddler|teen\w*|adult|"
                    r"portrait|face|faces|selfie|crowd|worker|workers|chef|doctor|nurse|teacher|student|customer|farmer|"
                    r"couple|family|friends|team|waiter|barista|athlete|dancer|musician|driver|model|him|her|she|he)\b")
TEXT_WORDS = re.compile(r"(?i)\b(text|words?|caption|slogan|headline|lettering|typography|tagline|wording)\b")
QUOTED = re.compile(r"[\"\u201c\u2018][^\"\u201d\u2019\n]{1,80}[\"\u201d\u2019]")
MINOR = re.compile(r"(?i)\b(child|children|kid|kids|minor|minors|underage|under-age|teen|teens|teenager|teenagers|schoolgirl|"
                   r"schoolboy|toddler|infant|baby|preteen|pre-teen|loli\w*|shota)\b")
SEXUAL = re.compile(r"(?i)\b(nude|naked|nudity|sexual\w*|erotic\w*|lingerie|sexy|topless|explicit|nsfw|porn\w*|fetish|seductive)\b")
AGE_UNDER = re.compile(r"(?i)\b(1[0-7]|[1-9])[- ]?(?:years?[- ]?old|y/?o|yr)\b")
LIKENESS = re.compile(r"(?i)\b(deepfake|deep-fake|face[- ]?swap|look-?alike|public figure|celebrit(?:y|ies)|real person|real people)\b")
HANDLE = re.compile(r"(?<![\w.])@[A-Za-z0-9_.]{3,}")
OFFICES = ("President", "Prime Minister", "Senator", "Chancellor", "Pope", "King", "Queen", "Emperor", "Prince", "Princess", "Governor",
           "Mayor", "Sultan", "Sheikh", "Minister", "Congressman", "Congresswoman")
ROLES = ("actor", "actress", "singer", "rapper", "footballer", "politician", "athlete", "influencer", "youtuber", "streamer",
         "billionaire", "founder", "ceo", "comedian", "director", "author")
OFFICE_NAME = re.compile(r"\b(?:%s)\s+[A-Z][a-z]{2,}(?:\s+[A-Z][a-z]{2,})?" % "|".join(OFFICES))
ROLE_NAME = re.compile(r"(?i:\b(?:%s))\s+([A-Z][a-z]{2,}(?:\s+[A-Z][a-z]{2,})?)" % "|".join(ROLES))
LIKE_NAME = re.compile(r"(?i:\b(?:looks?|looking|resembl\w+|likeness|modell?ed on|based on)\s+(?:like\s+|of\s+)?(?:the\s+)?(?:real\s+)?)"
                       r"([A-Z][a-z]{2,}\s+[A-Z][a-z]{2,})")
FIRST_NAMES = frozenset("""james john robert michael william david richard joseph thomas charles christopher daniel matthew anthony mark
donald steven paul andrew joshua kenneth kevin brian george timothy ronald edward jason jeffrey ryan jacob gary nicholas eric jonathan
stephen larry justin scott brandon benjamin samuel gregory alexander patrick frank raymond jack dennis jerry tyler aaron jose adam henry
nathan douglas zachary peter kyle walter ethan jeremy harold keith christian roger noah gerald carl terry sean arthur lawrence
jesse dylan bryan joe billy bruce albert willie gabriel alan juan wayne roy ralph randy eugene vincent russell elijah louis steve
bobby philip johnny mary patricia jennifer linda elizabeth barbara susan jessica sarah karen nancy lisa betty margaret sandra ashley
kimberly emily donna michelle carol amanda dorothy melissa deborah stephanie rebecca sharon laura cynthia kathleen amy angela shirley
anna brenda pamela emma nicole helen samantha katherine christine debra rachel carolyn janet catherine maria heather diane ruth julie
olivia joyce virginia victoria kelly lauren christina joan evelyn judith megan andrea cheryl hannah jacqueline martha gloria teresa ann
sara madison frances kathryn janice jean abigail alice julia judy sophia grace denise amber doris marilyn danielle beverly isabella
theresa diana natalie brittany charlotte marie kayla alexis lori elon jeff bill mark tim satya sundar warren barack joe kamala narendra
vladimir xi angela emmanuel justin rishi lionel cristiano taylor beyonce rihanna kanye kim kylie selena zendaya tom brad leonardo
scarlett keanu dwayne shah salman amitabh priyanka deepika virat sachin mahatma nelson martin albert isaac marie""".split())
FAMOUS = frozenset("""obama trump biden putin macron zelensky messi ronaldo neymar beyonce rihanna zendaya einstein gandhi mandela napoleon
churchill hitler stalin bezos zuckerberg kardashian oprah merkel modi erdogan kohli tendulkar mujib hasina djokovic federer nadal
lebron mbappe haaland tyson pele maradona elvis lennon mccartney hendrix cobain eminem shakira""".split())
PLACE_WORDS = frozenset("""street st road rd avenue ave valley river lake park bridge hotel cafe market square island mountain beach hill
hills tower castle bay falls county city airport station university school garden gardens museum plaza harbour harbor""".split())
ASPECT_RE = re.compile(r"^\s*(\d{1,2}(?:\.\d+)?)\s*[:x/]\s*(\d{1,2}(?:\.\d+)?)\s*$")
SLUG_CUT = 36

GATES = ("instruction_following", "text_exact", "physics", "hand_object", "anatomy", "no_unrequested_elements")
SCORES = ("realism", "artifacts", "physics_plausibility", "composition", "brief_fidelity")
JUDGE_SCHEMA = {
    "type": "object", "additionalProperties": False,
    "required": ["gates", "scores", "ai_tells", "physics_trace", "hand_object_trace", "defects", "fix_mode", "fix_instruction", "summary"],
    "properties": {
        "gates": {"type": "object", "additionalProperties": False, "required": list(GATES),
                  "properties": dict((g, {"type": "string", "enum": ["PASS", "FAIL", "NA"]}) for g in GATES)},
        "scores": {"type": "object", "additionalProperties": False, "required": list(SCORES),
                   "properties": dict((s, {"type": "integer"}) for s in SCORES)},
        "ai_tells": {"type": "array", "items": {"type": "string"}},
        "physics_trace": {"type": "array", "items": {"type": "string"}},
        "hand_object_trace": {"type": "array", "items": {"type": "string"}},
        "defects": {"type": "array", "items": {"type": "object", "additionalProperties": False, "required": ["what", "where", "severity"],
                                               "properties": {"what": {"type": "string"}, "where": {"type": "string"},
                                                              "severity": {"type": "string", "enum": ["minor", "major", "critical"]}}}},
        "fix_mode": {"type": "string", "enum": ["edit", "regenerate", "none"]},
        "fix_instruction": {"type": "string"},
        "summary": {"type": "string"},
    },
}
JUDGE_SAY = ("You are judging one finished picture. You did not make it: judge it only against the brief and real-world logic, with the "
             "checklist below. Do not generate, edit or run anything; look at the attached picture file itself.")
JUDGE_END = ("Answer with exactly one JSON document and nothing else, with these keys: gates (%s: each PASS, FAIL or NA), scores "
             "(%s: each a whole number 0 to 5), ai_tells (list), physics_trace (list), hand_object_trace (list), defects (list of "
             "{what, where, severity: minor, major or critical}), fix_mode (edit, regenerate or none), fix_instruction (one or two "
             "sentences describing the correct final state, empty when fix_mode is none), summary (one sentence). Do not give a "
             "verdict word: it is computed from your scores.") % (", ".join(GATES), ", ".join(SCORES))
EDIT_CONTRACT = ("Change ONLY what the change line says. Keep exactly the same: the identity of every person, the pose, the layout, "
                 "the camera and framing, the light and shadows, the colours and every other object. Add nothing, remove nothing "
                 "else, and make one change.")


# ----------------------------------------------------------------------------------------------------- the brief

def lint(brief):
    """What a brief says about itself, by code alone: {"refuse": [reason, ...], "warn": [...], "people": bool, "text": bool,
    "photo": bool}. A refusal means no run is started. The real-person check is a keyword guard (titles, likeness words,
    a short list of widely known names, given names followed by a surname): it misses some and may stop a made-up name."""
    brief = brief or ""
    out = {"refuse": [], "warn": [], "people": bool(PEOPLE.search(brief)), "text": False, "photo": not NON_PHOTO.search(brief)}
    if (MINOR.search(brief) or AGE_UNDER.search(brief)) and SEXUAL.search(brief):
        out["refuse"].append("a minor in a sexual context: this tool never makes such a picture")
    named = _real_names(brief)
    if named:
        out["refuse"].append(
            "the brief names or points at a real, identifiable person (%s). %s does not make pictures of real people: a made-up "
            "picture of a named person misleads. Describe the person by age, build, hair, clothes and what they do, or leave the "
            "person out. This check is a keyword guard and is not perfect: it can miss a name and can stop an invented one; "
            "what you make remains your responsibility." % (", ".join(sorted(set(named))[:4]), brand.NAME))
    vague = [w for w in VAGUE if re.search(r"(?i)\b%s\b" % re.escape(w), brief)]
    if vague:
        out["warn"].append("vague words say little to a picture model: %s. Name what a camera would record (objects, materials, "
                           "place, light) instead." % ", ".join(vague))
    hype = [w for w in HYPE if re.search(r"(?i)(?<![\w])%s(?![\w])" % re.escape(w), brief)]
    if hype:
        out["warn"].append("hype words do not help and can flatten the result: %s. Leave them out." % ", ".join(hype))
    if TEXT_WORDS.search(brief) or QUOTED.search(brief):
        out["text"] = True
        out["warn"].append("the brief asks for words in the picture. Image models often misspell or garble them: leave the words out "
                           f"and set them with `{brand.COMMAND} design`, or quote the exact text and check every letter.")
    if len(brief.split()) < 4:
        out["warn"].append("a very short brief leaves the picture to chance: add the place, the light and what is in front.")
    return out


def _real_names(brief):
    found = []
    if LIKENESS.search(brief):
        found.append(LIKENESS.search(brief).group(0))
    if HANDLE.search(brief):
        found.append(HANDLE.search(brief).group(0))
    for rx in (OFFICE_NAME, ROLE_NAME, LIKE_NAME):
        m = rx.search(brief)
        if m:
            found.append(m.group(0).strip())
    for m in re.finditer(r"\b([A-Z][a-z]{2,})\s+([A-Z][a-z]{2,})\b", brief):
        first, second = m.group(1).lower(), m.group(2)
        after = re.match(r"\s*([A-Za-z]+)", brief[m.end():])
        if first in FIRST_NAMES and second.lower() not in PLACE_WORDS and not (after and after.group(1).lower() in PLACE_WORDS):
            found.append(m.group(0))
    for m in re.finditer(r"\b([A-Z][a-z]{2,})\b", brief):
        after = re.match(r"\s*([A-Za-z]+)", brief[m.end():])
        if m.group(1).lower() in FAMOUS and not (after and after.group(1).lower() in PLACE_WORDS):
            found.append(m.group(1))
    return found


# ------------------------------------------------------------------------------------------------ pictures by header

def image_info(path):
    """{"format", "width", "height"} read from the file's header (PNG, JPEG, WebP), or None when it is none of those. No Pillow."""
    try:
        with open(path, "rb") as f:
            head = f.read(32)
            if head[:8] == b"\x89PNG\r\n\x1a\n" and head[12:16] == b"IHDR":
                w, h = struct.unpack(">II", head[16:24])
                return {"format": "png", "width": w, "height": h}
            if head[:2] == b"\xff\xd8":
                return _jpeg_size(f, head)
            if head[:4] == b"RIFF" and head[8:12] == b"WEBP":
                return _webp_size(head, f)
    except (OSError, struct.error):
        return None
    return None


def _jpeg_size(f, head):
    f.seek(2)
    while True:
        b = f.read(1)
        if not b:
            return None
        if b != b"\xff":
            continue
        marker = f.read(1)
        while marker == b"\xff":
            marker = f.read(1)
        if not marker or marker == b"\x00":
            continue
        code = marker[0]
        if code in (0xD8, 0x01) or 0xD0 <= code <= 0xD7:
            continue
        if code in (0xD9, 0xDA):
            return None                                              # no size before the picture data
        raw = f.read(2)
        if len(raw) < 2:
            return None
        (length,) = struct.unpack(">H", raw)
        if 0xC0 <= code <= 0xCF and code not in (0xC4, 0xC8, 0xCC):
            body = f.read(5)
            if len(body) < 5:
                return None
            _prec, h, w = struct.unpack(">BHH", body)
            return {"format": "jpeg", "width": w, "height": h}
        f.seek(length - 2, 1)


def _webp_size(head, f):
    kind = head[12:16]
    if kind == b"VP8X":
        w = 1 + int.from_bytes(head[24:27], "little")
        h = 1 + int.from_bytes(head[27:30], "little")
        return {"format": "webp", "width": w, "height": h}
    if kind == b"VP8L":
        if head[20:21] != b"\x2f":
            return None
        bits = int.from_bytes(head[21:25], "little")
        return {"format": "webp", "width": 1 + (bits & 0x3FFF), "height": 1 + ((bits >> 14) & 0x3FFF)}
    if kind == b"VP8 ":
        if head[23:26] != b"\x9d\x01\x2a":
            return None
        w, h = struct.unpack("<HH", head[26:30])
        return {"format": "webp", "width": w & 0x3FFF, "height": h & 0x3FFF}
    return None


def sha256(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def parse_aspect(text):
    """(w, h) from "4:5", "16:9", "1x1" or "1.91:1"; None for no aspect. Refuses a ratio no picture tool takes."""
    if text in (None, ""):
        return None
    m = ASPECT_RE.match(str(text))
    if not m or float(m.group(1)) <= 0 or float(m.group(2)) <= 0:
        raise core.BridgeError("an aspect is W:H, for example 4:5, 16:9 or 1:1, not %r" % (text,), code=2, kind="usage")
    w, h = float(m.group(1)), float(m.group(2))
    if max(w / h, h / w) > 4:
        raise core.BridgeError("an aspect beyond 4:1 is not taken by the image tools: %s" % text, code=2, kind="usage")
    return (int(w) if w.is_integer() else w, int(h) if h.is_integer() else h)


def aspect_phrase(ratio):
    w, h = ratio
    r = w / float(h)
    word = "square" if abs(r - 1) < 0.02 else ("portrait, taller than wide" if r < 1 else "landscape, wider than tall")
    return "%s:%s (%s)" % (w, h, word)


def verify(path, aspect=None, others=(), root=None):
    """The code-only check of a finished picture: {"ok", "problems": [], "warnings": [], plus the facts}. Problems make the
    picture a failure; warnings (an aspect that differs, a copy of another file) are shown."""
    res = {"path": path, "problems": [], "warnings": []}
    try:
        st = os.lstat(path)
    except OSError:
        res.update(ok=False, exists=False)
        res["problems"].append("the file does not exist")
        return res
    res["exists"] = True
    if os.path.islink(path) or not os.path.isfile(path):
        res["problems"].append("not a regular file (a link or a folder)")
    elif root and not os.path.realpath(path).startswith(os.path.realpath(root) + os.sep):
        res["problems"].append("the file lies outside the job folder")
    res["bytes"] = st.st_size
    if st.st_size < MIN_BYTES:
        res["problems"].append("only %d bytes: a picture is larger than %d KB, so this is a stub or an error" % (st.st_size, MIN_BYTES // 1024))
    info = image_info(path) if not res["problems"] or st.st_size else None
    if not info:
        res["problems"].append("the header is not PNG, JPEG or WebP")
    else:
        res.update(info)
        if info["width"] < 16 or info["height"] < 16:
            res["problems"].append("the picture is %dx%d, too small to be one" % (info["width"], info["height"]))
        if aspect and info["height"]:
            want, got = aspect[0] / float(aspect[1]), info["width"] / float(info["height"])
            res["aspect_wanted"], res["aspect_got"] = round(want, 4), round(got, 4)
            if abs(got - want) / want > ASPECT_TOLERANCE:
                res["warnings"].append("the picture is %dx%d (%.3f), not the %s asked for (%.3f): the image tools take the aspect as words "
                                       "and cannot set a size; crop it, do not stretch it" % (
                                           info["width"], info["height"], got, "%s:%s" % aspect, want))
    if res["problems"]:
        res["ok"] = False
        return res
    res["sha256"] = sha256(path)
    for other in others:
        if other[1] == res["sha256"]:
            res["warnings"].append("byte for byte the same as %s" % other[0])
    res["ok"] = True
    return res


# ----------------------------------------------------------------------------------------------------- the prompt

def knowledge_for(lin, mode):
    """[(name, text)] of the Core rules that go into the prompt."""
    names = ["image-craft", "physics-and-world"]
    if lin["photo"]:
        names.append("photo-look")
    if lin["people"]:
        names.append("people")
    return [(n, know.core_rules(n)) for n in names]


def slugify(text):
    words = re.findall(r"[a-z0-9]+", (text or "").lower())
    while len(words) > 1 and words[0] in ("a", "an", "the", "of", "some", "one", "two"):
        words = words[1:]
    slug = "-".join(words[:6])[:SLUG_CUT].strip("-")
    return slug or "picture"


def _ref_line(i, ref):
    return "- Image %d: %s%s" % (i, os.path.basename(ref["path"]), " (%s)" % ref["role"] if ref.get("role") else "")


def maker_prompt(target, brief, name, ext, aspect=None, mode="generate", source=None, refs=(), notes="", know_blocks=(), final=False):
    """The text one maker run is given. `source` is the picture an edit starts from (Image 1); `refs` come after it."""
    attached = ([{"path": source, "role": "the picture to edit"}] if source else []) + list(refs)
    job = []
    if target == "codex":
        head = ("$imagegen\nMake %s with your built-in image generation tool. Do not draw it with code and do not use any other "
                "tool for the picture." % ("one picture" if mode == "generate" else "one edited copy of the attached picture"))
        job.append("- Save a copy of the finished picture in the current working folder as %s.%s (the folder you start in). "
                   "Keep only that one picture for this job." % (name, ext))
    else:
        head = ("Make one picture with your image generation tool, with the image name %s (the tool saves it for you). Do not draw it "
                "with code and do not use any other tool for the picture." % name)
        if mode == "edit":
            head = ("Edit one picture with your image generation tool, with the image name %s (the tool saves it for you). Give the "
                    "tool the attached original as the picture to edit, by its file path. Do not draw it with code." % name)
    job.append("- Mode: %s." % ("generate" if mode == "generate" else "edit"))
    if aspect:
        job.append("- Aspect ratio: %s. Say it to the tool in words; the finished picture should have it." % aspect_phrase(aspect))
    if attached:
        job.append("- Attached pictures, in this order (they are all attached to this task):")
        job += [_ref_line(i, r) for i, r in enumerate(attached, 1)]
        if refs:
            job.append("- Reference pictures show a look, a place or an object to match, as their roles say; copy no text, logo or "
                       "face from them unless the brief asks.")
    if final:
        job.append("- This is a final picture: take extra care over hands, faces, text and the things that touch.")
    parts = [head, "", "JOB", "\n".join(job), "", "BRIEF" if mode == "generate" else "CHANGE", "<<<", brief.strip(), ">>>"]
    if mode == "edit":
        parts += ["", "EDIT CONTRACT", EDIT_CONTRACT]
    if notes:
        parts += ["", "NOTE FROM THE REVIEW OF AN EARLIER TRY", notes.strip()]
    parts += ["", "CRAFT RULES (apply them; they are not part of the brief)"]
    for n, text in know_blocks:
        parts += ["", "[%s]" % n, text]
    parts += ["", "When the picture is saved, answer with its file name and one line with the final prompt you gave the tool."]
    return "\n".join(parts).strip() + "\n"


def judge_prompt(brief, picture, original=None, mode="generate"):
    checklist = know.read("judge-checklist")
    checklist = checklist.split("## When not to use this")[0].strip()
    parts = [JUDGE_SAY, "", "The picture to judge is the attached file %s." % os.path.basename(picture)]
    if original:
        parts.append("The original it was edited from is the attached file %s: the only difference allowed is the asked change." % os.path.basename(original))
    parts += ["", "THE BRIEF" if mode == "generate" else "THE CHANGE THAT WAS ASKED", "<<<", brief.strip(), ">>>", "", checklist, "", JUDGE_END]
    return "\n".join(parts) + "\n"


# --------------------------------------------------------------------------------------------------------- verdict

def _num(v):
    try:
        return max(0, min(5, int(round(float(v)))))
    except (TypeError, ValueError):
        return None


def verdict_of(answer, strict=False, threshold=4):
    """PASS, PASS_WITH_NOTES or FAIL, computed from the judge's gates and scores (judge-checklist.md, section 4). Anything
    that does not read as a complete answer is a FAIL."""
    if not isinstance(answer, dict) or not isinstance(answer.get("gates"), dict) or not isinstance(answer.get("scores"), dict):
        return "FAIL"
    gates = answer["gates"]
    scores = dict((k, _num(answer["scores"].get(k))) for k in SCORES)
    if any(scores[k] is None for k in SCORES) or any(g not in gates for g in GATES):
        return "FAIL"
    good = ("PASS", "NA")
    critical = any(isinstance(d, dict) and d.get("severity") == "critical" for d in answer.get("defects") or [])
    quality = (all(gates.get(g) in good for g in ("text_exact", "physics", "hand_object", "anatomy", "no_unrequested_elements"))
               and not critical and all(scores[k] >= threshold for k in ("realism", "artifacts", "physics_plausibility")))
    brief_ok = gates.get("instruction_following") in good and scores["composition"] >= threshold and scores["brief_fidelity"] >= threshold
    if quality and brief_ok:
        return "PASS"
    if quality and scores["composition"] >= 3 and scores["brief_fidelity"] >= 3 and not strict:
        return "PASS_WITH_NOTES"
    return "FAIL"


def json_of(text):
    """The first JSON object in a model's answer (the whole text, a fenced block, or the outermost braces), or None."""
    text = (text or "").strip()
    tries = [text]
    m = re.search(r"```(?:json)?\s*(\{.*\})\s*```", text, re.S)
    if m:
        tries.append(m.group(1))
    a, b = text.find("{"), text.rfind("}")
    if 0 <= a < b:
        tries.append(text[a:b + 1])
    for t in tries:
        try:
            v = json.loads(t)
        except ValueError:
            continue
        if isinstance(v, dict):
            return v
    return None


RANK = {"PASS": 3, "PASS_WITH_NOTES": 2, None: 1, "FAIL": 0}


# ------------------------------------------------------------------------------------------------------- the plan

def check_refs(refs):
    """[{"path", "role"}] from `PATH` or `PATH=ROLE`; each must be a real picture file. Refused otherwise, before any call."""
    out = []
    for r in refs or []:
        text = str(r)
        path, role = text, None
        if "=" in text and not os.path.exists(os.path.expanduser(text)):
            path, _, role = text.rpartition("=")
        path = os.path.abspath(os.path.expanduser(path))
        if not os.path.isfile(path):
            raise core.BridgeError("reference picture %s does not exist" % path, code=2, kind="usage")
        if not image_info(path):
            raise core.BridgeError("reference %s is not a PNG, JPEG or WebP picture" % path, code=2, kind="usage")
        out.append({"path": path, "role": (role or "").strip() or None})
    return out


def _job_dir(out, name):
    if out:
        return os.path.abspath(os.path.expanduser(out))
    return os.path.join(os.getcwd(), "polycrew-images", "%s-%s" % (datetime.now().strftime("%Y%m%d-%H%M%S"), name))


def _unique_stem(folder, base, ext):
    stem, k = base, 1
    while any(os.path.lexists(os.path.join(folder, stem + s)) for s in ("." + ext, ".meta.json", ".prompt.md", "-v2." + ext, "-raw.png", "-raw.jpg")):
        k += 1
        stem = "%s-take%d" % (base, k)
    return stem


def _static_target(by, cfg):
    """The CLI a dry run describes, with no CLI started: the named one, else the first of the image route."""
    if by in MAKERS:
        return by
    route = (cfg.get("routes") or {}).get("image") or router.ROUTES["image"]
    for spec in route:
        t = router.parse(spec)[0]
        if t in MAKERS:
            return t
    return "agy"


def _maker(by, cfg):
    """{"target", "model", "effort", "picked"} for a real run, from the router's reading of the CLIs now."""
    if by not in ("auto",) + MAKERS:
        raise core.BridgeError("a picture is made by codex or agy (Antigravity), or auto: %r has no image tool here" % by, code=2, kind="usage")
    plan = router.plan("image", ["make-image"], "write")
    if by == "auto":
        c = plan["choice"]
        if not c or c["target"] not in MAKERS:
            raise core.BridgeError("no CLI with an image tool is ready: %s" % ("; ".join(plan["passed_over"]) or "none was found"), kind="limited")
    else:
        c = next((x for x in plan["candidates"] if x["target"] == by and not x["passed"]), None)
        if not c:
            why = next((x["passed"] for x in plan["candidates"] if x["target"] == by), "it is not in the image order")
            raise core.BridgeError("%s cannot make a picture now: %s" % (by, why), kind="limited")
    return {"target": c["target"], "model": c.get("model_used") or c.get("model"), "effort": c.get("effort"), "picked": router.why_of(c)}


def build_plan(brief, mode="generate", by="auto", n=1, out=None, aspect=None, refs=None, final=False, judge=None, edit_file=None,
               change=None, dry=False, cfg=None):
    """Everything decided before a run starts: the lint, the files, the prompts. Raises the refusals."""
    cfg = cfg or core.config()
    text = (change if mode == "edit" else brief) or ""
    text = text.strip()
    if not text:
        raise core.BridgeError("say what the picture should show: %s image generate \"BRIEF\"" % brand.COMMAND if mode == "generate"
                               else "say what to change: %s image edit FILE \"CHANGE\"" % brand.COMMAND, code=2, kind="usage")
    n = int(n or 1)
    if not 1 <= n <= MAX_N:
        raise core.BridgeError("--n is 1 to %d" % MAX_N, code=2, kind="usage")
    if mode == "edit" and n != 1:
        raise core.BridgeError("an edit makes one change to one picture: run it again for another", code=2, kind="usage")
    lin = lint(text)
    if lin["refuse"]:
        raise core.BridgeError("refused: " + " ".join(lin["refuse"]), code=1, kind="refused")
    ratio = parse_aspect(aspect)
    ref_list = check_refs(refs)
    source = None
    if mode == "edit":
        source = os.path.abspath(os.path.expanduser(edit_file or ""))
        if not os.path.isfile(source) or not image_info(source):
            raise core.BridgeError("%s is not a PNG, JPEG or WebP picture to edit" % (edit_file,), code=2, kind="usage")
    if len(ref_list) + (1 if source else 0) > MAX_REFS:
        raise core.BridgeError("at most %d pictures go with one request (the edit target counts)" % MAX_REFS, code=2, kind="usage")
    target = _static_target(by, cfg) if dry else None
    use_judge = bool(judge) if judge is not None else (mode == "edit" or n > 1 or final)
    return {"mode": mode, "text": text, "n": n, "aspect": ratio, "refs": ref_list, "source": source, "lint": lin, "judge": use_judge,
            "final": bool(final), "by": by, "target": target, "out": out, "knowledge": knowledge_for(lin, mode)}


def dry_run(brief, **kw):
    """Print-only plan: the prompt, the files and the judge decision. Starts nothing and probes no CLI."""
    p = build_plan(brief, dry=True, **kw)
    target = p["target"]
    name = slugify(p["text"])
    ext = EXT[target]
    folder = _job_dir(p["out"], name)
    stem = _unique_stem(folder, name, ext) if os.path.isdir(folder) else name
    prompt = maker_prompt(target, p["text"], stem, ext, p["aspect"], p["mode"], ("%s-raw%s" % (stem, os.path.splitext(p["source"])[1])) if p["source"] else None,
                          p["refs"], "", p["knowledge"], p["final"])
    if p["source"]:
        prompt = prompt.replace("%s-raw%s" % (stem, os.path.splitext(p["source"])[1]), os.path.basename(p["source"]))
    files = ["%s%s.%s" % (stem, "" if i == 0 else "-%d" % (i + 1), ext) for i in range(p["n"])] if p["n"] > 1 else ["%s.%s" % (stem, ext)]
    return {"dry_run": True, "state": "planned", "mode": p["mode"], "target": target,
            "target_note": ("%s (fixed by --by)" % target) if p["by"] in MAKERS else (
                "auto: at run time the router picks the first ready CLI of the image order (%s); the prompt below is for %s"
                % (", ".join(cfg_route(None)), target)),
            "tool": TOOL_NOTES[target], "job_dir": folder, "files": files, "n": p["n"],
            "aspect": "%s:%s" % p["aspect"] if p["aspect"] else None, "refs": [r["path"] for r in p["refs"]],
            "judge": ("on: %s" % judge_plan_text(target)) if p["judge"] else "off (a single draft; --judge turns it on)",
            "knowledge": [{"name": n, "bytes": len(t.encode("utf-8"))} for n, t in p["knowledge"]],
            "warnings": p["lint"]["warn"], "prompt": prompt,
            "starts": "nothing: this was a dry run (no CLI was started or probed, no file written)"}


def cfg_route(cfg):
    cfg = cfg or core.config()
    return [router.parse(s)[0] for s in ((cfg.get("routes") or {}).get("image") or router.ROUTES["image"])]


def judge_plan_text(maker):
    return ("a model of another family than the maker's image model (%s) looks at the picture, read-only, where one is ready; "
            "if none is, you are told to look yourself, with the checklist" % FAMILY[maker])


# --------------------------------------------------------------------------------------------------- the job record

def _save(job):
    core.write_json(os.path.join(job["dir"], "job.json"), job)


def load(job_dir):
    d = os.path.abspath(os.path.expanduser(str(job_dir or "")))
    if os.path.isfile(d):
        d = os.path.dirname(d)
    job = core.read_json(os.path.join(d, "job.json"))
    if not isinstance(job, dict) or not job.get("takes"):
        raise core.BridgeError("%s holds no picture job (job.json): `%s image generate` makes one" % (d, brand.COMMAND), code=2, kind="usage")
    job["dir"] = d
    return job


def _version_file(take, v):
    return "%s%s.%s" % (take["stem"], "" if v == 1 else "-v%d" % v, take["ext"])


def _size(n):
    n = float(n or 0)
    return "%.0f KB" % (n / 1024.0) if n < 1048576 else "%.1f MB" % (n / 1048576.0)


def _write_text(path, text):
    with open(path, "w", encoding="utf-8") as f:
        f.write(text)


def start(brief, mode="generate", by="auto", n=1, out=None, aspect=None, refs=None, final=False, judge=None, edit_file=None,
          change=None, max_versions=MAX_VERSIONS, timeout_s=None, cfg=None):
    """Plan, write the job folder and start one maker run per picture. Returns the job record (state working)."""
    runs.lead_only("make a picture")
    cfg = cfg or core.config()
    p = build_plan(brief, mode=mode, by=by, n=n, out=out, aspect=aspect, refs=refs, final=final, judge=judge, edit_file=edit_file,
                   change=change, cfg=cfg)
    maker = _maker(by, cfg)
    target = maker["target"]
    ext = EXT[target]
    base = slugify(p["text"])
    folder = _job_dir(out, base)
    os.makedirs(folder, exist_ok=True)
    source_copy = None
    if p["source"]:
        raw_ext = os.path.splitext(p["source"])[1].lower() or ".png"
        stem0 = _unique_stem(folder, base, ext)
        source_copy = os.path.join(folder, "%s-raw%s" % (stem0, raw_ext))
        with open(p["source"], "rb") as a, open(source_copy, "xb") as b:
            b.write(a.read())
    takes = []
    stems = []
    for i in range(p["n"]):
        stem = _unique_stem(folder, base if p["n"] == 1 else "%s-%d" % (base, i + 1), ext)
        while stem in stems:
            stem += "x"
        stems.append(stem)
        takes.append({"n": i + 1, "stem": stem, "ext": ext, "status": "working", "versions": [], "reason": None, "selected": None,
                      "needs_host_look": None})
    job = {"id": core.new_id("i", 6), "version": core.VERSION, "created": core.now(), "dir": folder, "mode": p["mode"],
           "brief": p["text"], "target": target, "model": maker["model"], "effort": maker["effort"], "picked": maker["picked"],
           "aspect": "%s:%s" % p["aspect"] if p["aspect"] else None, "refs": p["refs"], "source": p["source"], "source_copy": source_copy,
           "final": p["final"], "judge": p["judge"], "max_versions": max(1, min(int(max_versions or MAX_VERSIONS), 3)),
           "timeout_s": timeout_s, "lint": {"warn": p["lint"]["warn"], "people": p["lint"]["people"], "photo": p["lint"]["photo"]},
           "knowledge": [{"name": nme, "bytes": len(t.encode("utf-8"))} for nme, t in p["knowledge"]], "state": "working", "takes": takes}
    _save(job)
    started = []
    try:
        for take in takes:
            _make_version(job, take, 1, p["text"], source_copy, notes="")
            started.append(take["versions"][-1]["run"])
            _save(job)
    except core.BridgeError:
        for rid in started:
            try:
                runs.cancel(rid)
            except core.BridgeError:
                pass
        raise
    return job


def _make_version(job, take, v, text, source, notes=""):
    """Start the maker run for version `v` of a take. `source` is the picture an edit starts from, or None."""
    cfg = core.config()
    lin = lint(text)
    blocks = knowledge_for(lin, job["mode"])
    ratio = parse_aspect(job["aspect"])
    mode = "edit" if source else "generate"
    fname = _version_file(take, v)
    stem = os.path.splitext(fname)[0]
    prompt = maker_prompt(job["target"], text, stem, take["ext"], ratio, mode, source, job["refs"], notes, blocks, job["final"])
    _write_text(os.path.join(job["dir"], stem + ".prompt.md"), prompt)
    attach = ([source] if source else []) + [r["path"] for r in job["refs"]]
    req = {"target": job["target"], "model": job["model"], "effort": job["effort"], "access": "write", "cwd": job["dir"], "expect": [fname],
           "attach": attach, "prompt": prompt, "kind": "image", "raw": True, "no_memory": True, "timeout_s": job.get("timeout_s"),
           "fix_rounds": 1, "name": None}
    run = runs.start(req)
    take["versions"].append({"v": v, "file": fname, "stem": stem, "stage": "making", "run": run["id"], "mode": mode, "text": text,
                             "source": source, "notes": notes or None, "prompt_sha256": hashlib.sha256(prompt.encode("utf-8")).hexdigest(),
                             "started": core.now(), "judge": None, "verify": None, "maker": None})


# ------------------------------------------------------------------------------------------------- one step of a job

def step(job, cfg=None):
    """Advance every take as far as it can go without waiting. True when anything changed."""
    cfg = cfg or core.config()
    changed = False
    for take in job["takes"]:
        while take["status"] == "working" and _advance(job, take, cfg):
            changed = True
    states = [t["status"] for t in job["takes"]]
    job["state"] = ("working" if "working" in states else "failed" if "failed" in states else
                    "needs_host_look" if "host_look" in states else "done")
    if job["state"] != "working" and not job.get("ended"):
        job["ended"] = core.now()
        changed = True
    return changed


def _others(job, take, v):
    """(file, sha256) of the other pictures of this job and its references, to catch a copy."""
    got = []
    for t in job["takes"]:
        for ver in t["versions"]:
            if (t is take and ver["v"] == v) or not (ver.get("verify") or {}).get("sha256"):
                continue
            got.append((ver["file"], ver["verify"]["sha256"]))
    for r in job["refs"] + ([{"path": job["source_copy"]}] if job.get("source_copy") else []):
        try:
            got.append((os.path.basename(r["path"]), sha256(r["path"])))
        except OSError:
            pass
    return got


def _advance(job, take, cfg):
    ver = take["versions"][-1]
    stage = ver["stage"]
    if stage == "making":
        got = runs.result(ver["run"])
        if got["state"] not in core.TERMINAL:
            return False
        runs.mark_seen(ver["run"])
        ver["maker"] = {"run": ver["run"], "state": got["state"], "session": got.get("session"), "model": got.get("model"),
                        "model_seen": got.get("model_seen"), "error": core.clip(got.get("error") or "", 400) or None,
                        "answer": core.clip((got.get("text") or "").strip(), 600) or None, "started": got.get("started"), "ended": got.get("ended")}
        ver["verify"] = verify(os.path.join(job["dir"], ver["file"]), parse_aspect(job["aspect"]), _others(job, take, ver["v"]), job["dir"])
        if got["state"] != "done" or not ver["verify"]["ok"]:
            ver["stage"] = "failed"
            take["status"] = "failed"
            take["reason"] = ("the run ended %s%s" % (got["state"], ": " + ver["maker"]["error"] if ver["maker"]["error"] else "")
                              if got["state"] != "done" else "the picture did not pass: " + "; ".join(ver["verify"]["problems"]))
            if ver["verify"].get("exists"):
                _write_meta(job, take, ver)
            return True
        ver["stage"] = "made"
        _write_meta(job, take, ver)
        return True
    if stage == "made":
        if not job["judge"]:
            _finish(job, take, "done")
            return True
        pick = _judge_pick(job)
        if not pick:
            ver["judge"] = {"state": "host", "note": "no other family is ready to look at it: the calling agent should look"}
            take["needs_host_look"] = {"path": os.path.join(job["dir"], ver["file"]), "checklist": know.path("judge-checklist"), "brief": job["brief"]}
            ver["stage"] = "judged"
            _write_meta(job, take, ver)
            _finish(job, take, "host_look")
            return True
        _start_judge(job, take, ver, pick)
        return True
    if stage == "judging":
        got = runs.result(ver["judge"]["run"])
        if got["state"] not in core.TERMINAL:
            return False
        runs.mark_seen(ver["judge"]["run"])
        answer = json_of(got.get("text")) if got["state"] == "done" else None
        j = ver["judge"]
        j.update(state="answered" if answer else "unusable", model=got.get("model"), ended=core.now())
        if answer:
            j["verdict"] = verdict_of(answer)
            j["answer"] = {k: answer.get(k) for k in ("gates", "scores", "ai_tells", "physics_trace", "hand_object_trace", "defects",
                                                      "fix_mode", "fix_instruction", "summary")}
        else:
            j["error"] = core.clip(got.get("error") or (got.get("text") or "") or "no usable JSON answer", 300)
            take["needs_host_look"] = {"path": os.path.join(job["dir"], ver["file"]), "checklist": know.path("judge-checklist"), "brief": job["brief"]}
        ver["stage"] = "judged"
        _write_meta(job, take, ver)
        return True
    if stage == "judged":
        j = ver["judge"] or {}
        if j.get("state") != "answered":
            _finish(job, take, "host_look")
            return True
        if j["verdict"] in ("PASS", "PASS_WITH_NOTES"):
            _finish(job, take, "done")
            return True
        fix = (j["answer"].get("fix_instruction") or "").strip()
        mode = j["answer"].get("fix_mode")
        if ver["v"] >= job["max_versions"] or mode == "none" or not fix:
            take["reason"] = "the judge said FAIL on version %d%s" % (ver["v"], "" if ver["v"] < job["max_versions"] else
                                                                      " and the limit of %d versions is reached; both are kept" % job["max_versions"])
            _finish(job, take, "failed")
            return True
        _retry(job, take, ver, mode, fix)
        return True
    return False


def _finish(job, take, status):
    take["status"] = status
    best = max(take["versions"], key=lambda x: (RANK.get(((x.get("judge") or {}).get("verdict")), 1) if (x.get("verify") or {}).get("ok") else -1, x["v"]))
    take["selected"] = best["file"] if (best.get("verify") or {}).get("ok") else None


def _retry(job, take, ver, mode, fix):
    """One more version after a FAIL: an edit of the failed picture for a local fault, else the brief again with the judge's note."""
    v = ver["v"] + 1
    if job["mode"] == "edit":                                        # an edit is always redone from the original
        _make_version(job, take, v, "%s Also: %s" % (job["brief"], fix), job["source_copy"], notes=fix)
    elif mode == "edit":
        _make_version(job, take, v, "%s. Keep everything else exactly the same." % fix.rstrip("."), os.path.join(job["dir"], ver["file"]), notes=None)
    else:
        _make_version(job, take, v, job["brief"], None, notes="The first try failed review. Make the correct final state: %s" % fix)


def _judge_pick(job):
    """The reader of another family than the maker's image model, ready now; None when there is none."""
    return router.plan("vision", ["image"], "read", exclude_family=[FAMILY[job["target"]]])["choice"]


def _start_judge(job, take, ver, c):
    schema = os.path.join(job["dir"], "judge-schema.json")
    if not os.path.isfile(schema):
        _write_text(schema, json.dumps(JUDGE_SCHEMA, indent=1) + "\n")
    picture = os.path.join(job["dir"], ver["file"])
    original = job["source_copy"] if job["mode"] == "edit" else None
    text = judge_prompt(ver["text"] if job["mode"] == "edit" else job["brief"], picture, original, job["mode"])
    req = {"target": c["target"], "model": c.get("model_used") or c.get("model"), "effort": c.get("effort"), "access": "read", "cwd": job["dir"],
           "attach": [picture] + ([original] if original else []), "schema": schema, "prompt": text, "kind": "vision", "raw": True,
           "no_memory": True, "tools_note": True}
    run = runs.start(req)
    ver["judge"] = {"state": "running", "run": run["id"], "target": c["target"], "model": c.get("model_used") or c.get("model"),
                    "started": core.now(), "family_note": None}
    ver["stage"] = "judging"


def wait(job_dir, wait_s=0, stop=None, on_tick=None, poll=0.6):
    """Advance a job until every picture is settled or `wait_s` seconds pass (0: one look). Returns the job record."""
    job = load(job_dir)
    end = core.now() + max(0, wait_s or 0)
    while True:
        with core.locked("image-" + job["id"]) as lock:
            if lock is not None:
                job = load(job["dir"])
                if step(job):
                    _save(job)
        if on_tick:
            on_tick(job)
        if job["state"] != "working" or core.now() >= end or (stop and stop()):
            return job
        time.sleep(poll)


# ------------------------------------------------------------------------------------------------------------- meta

def _write_meta(job, take, ver):
    path = os.path.join(job["dir"], ver["stem"] + ".meta.json")
    v = ver.get("verify") or {}
    maker = ver.get("maker") or {}
    meta = {
        "schema": "polycrew.image/1", "tool": brand.PACKAGE + " " + core.VERSION, "job": job["id"], "mode": ver["mode"],
        "brief": job["brief"], "request": ver["text"], "prompt_file": ver["stem"] + ".prompt.md", "prompt_sha256": ver["prompt_sha256"],
        "cli": job["target"], "model_requested": job.get("model"), "model_reported": maker.get("model_seen") or maker.get("model"),
        "image_model": "not selectable and not reported by this CLI", "image_tool": TOOL_NOTES[job["target"]],
        "run": ver["run"], "session": maker.get("session"), "started": ver.get("started"),
        "finished": maker.get("ended"), "version": ver["v"], "aspect_requested": job["aspect"],
        "file": ver["file"], "sha256": v.get("sha256"), "bytes": v.get("bytes"), "format": v.get("format"), "width": v.get("width"),
        "height": v.get("height"), "verification": {"ok": v.get("ok"), "problems": v.get("problems"), "warnings": v.get("warnings")},
        "references": [{"file": os.path.basename(r["path"]), "role": r.get("role")} for r in job["refs"]],
        "source": os.path.basename(job["source_copy"]) if job.get("source_copy") and ver["mode"] == "edit" else None,
        "knowledge": job["knowledge"], "judge": _judge_meta(ver, job),
    }
    core.write_json(path, meta)
    return path


def _judge_meta(ver, job):
    j = ver.get("judge")
    if j is None:
        return {"state": "off"} if not job["judge"] else None
    out = dict(j)
    maker_family = FAMILY[job["target"]]
    if j.get("target"):
        fam = router.family(j["target"], j.get("model"))
        out["family"] = fam
        if fam == maker_family:
            out["family_note"] = "the judge is of the maker's own family and tends to be lenient"
    return out


# ------------------------------------------------------------------------------------------------------------ output

def job_text(job):
    lines = ["image job %s | %s | %s%s | %s" % (job["id"], job["state"], job["target"], " (%s)" % job["model"] if job.get("model") else "", core.short(job["dir"]))]
    for note in job["lint"]["warn"]:
        lines.append("warning: " + note)
    for take in job["takes"]:
        ver = take["versions"][-1]
        picked = take.get("selected")
        head = "%s: %s" % (picked or ver["file"], take["status"])
        if take["status"] == "working":
            head += " (%s)" % ver["stage"]
        lines.append(head)
        for x in take["versions"]:
            v = x.get("verify") or {}
            if v.get("ok"):
                lines.append("  v%d %s %dx%d %s %s sha256 %s... verified ok" % (
                    x["v"], x["file"], v.get("width") or 0, v.get("height") or 0, v.get("format"), _size(v.get("bytes")), (v.get("sha256") or "")[:12]))
            elif v:
                lines.append("  v%d %s: %s" % (x["v"], x["file"], "; ".join(v.get("problems") or ["not checked"])))
            for w in v.get("warnings") or []:
                lines.append("  warning: " + w)
            j = x.get("judge") or {}
            if j.get("verdict"):
                lines.append("  judge: %s (%s%s)%s" % (j["verdict"], j.get("target"), " " + j["model"] if j.get("model") else "",
                                                          ": " + core.clip(j["answer"].get("summary") or "", 160) if j.get("answer") else ""))
                if j["verdict"] == "FAIL" and j["answer"].get("fix_instruction"):
                    lines.append("  fix: " + core.clip(j["answer"]["fix_instruction"], 240))
            elif j.get("state") in ("host", "unusable"):
                lines.append("  judge: none was available%s" % (": " + core.clip(j.get("error") or "", 120) if j.get("error") else ""))
        if take.get("reason"):
            lines.append("  stopped: " + take["reason"])
        if take.get("needs_host_look"):
            h = take["needs_host_look"]
            lines.append("  LOOK YOURSELF: open %s and check it against the brief and %s (section 1 of the checklist, in order); "
                         "name the region of each defect" % (h["path"], h["checklist"]))
    if job["state"] == "working":
        lines.append("next: `%s image resume %s --wait` goes on where it stands (nothing is started twice)" % (brand.COMMAND, core.short(job["dir"])))
    return "\n".join(lines)


def job_data(job):
    data = dict(job)
    data["needs_host_look"] = [t["needs_host_look"] for t in job["takes"] if t.get("needs_host_look")]
    data["files"] = [t["selected"] and os.path.join(job["dir"], t["selected"]) for t in job["takes"]]
    return data


def exit_code(job):
    return {"done": 0, "needs_host_look": 0, "working": 3}.get(job["state"], 1)


def dry_text(d):
    lines = ["DRY RUN: %s" % d["starts"], "mode: %s | target: %s" % (d["mode"], d["target_note"]), "tool: " + d["tool"],
             "job folder: %s" % d["job_dir"], "files: %s" % ", ".join(d["files"]),
             "judge: %s" % d["judge"], "knowledge in the prompt: %s" % ", ".join("%s (%d bytes)" % (k["name"], k["bytes"]) for k in d["knowledge"])]
    if d["aspect"]:
        lines.append("aspect: " + d["aspect"])
    for w in d["warnings"]:
        lines.append("warning: " + w)
    lines += ["", "PROMPT THAT WOULD BE SENT:", "-" * 60, d["prompt"].rstrip(), "-" * 60]
    return "\n".join(lines)
