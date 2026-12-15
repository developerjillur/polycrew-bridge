"""`polycrew check`: read a report or an answer and flag the claims that have no evidence beside them (knowledge/truth-rules.md).

What it looks for, by code alone (no model, standard library only):

- a path that does not exist under --root, or a `file:line` whose line lies beyond the end of the file;
- a version, a percentage or a count that the sentence gives next to a file it cites, when the file does not hold that number;
- a quoted line that a cited file does not hold;
- "tests pass", "all green", "build succeeds" with no test result beside it (`31 passed`, `Ran 31 tests`, `exit 0` ...);
- "done", "fixed", "works now", "pushed", "committed", "merged", "released" with no evidence beside it;
- certainty words and unnamed authorities with no source, placeholders (TODO, {{x}}, lorem ipsum), and, for a delivery
  report, a missing Status, Evidence, Not verified or Next line.

"Beside" means the same sentence, bullet (with its sub-bullets) or paragraph, plus a code block that follows. Code fences, blockquotes,
questions, conditions, plans, negations and hedged sentences are not read for claims, and a code fence still counts as evidence.
Limits (printed by the README too): a claim and its evidence are matched by place, not by meaning; a fluent false sentence with a
real-looking citation passes; it cannot know that a cited command really ran; the patterns read English only."""
import os
import re

MAX_FILE = 2 * 1024 * 1024
KNOWN_EXT = ("py", "js", "ts", "tsx", "jsx", "md", "txt", "json", "yaml", "yml", "toml", "cfg", "ini", "log", "csv", "html", "css", "sh",
             "c", "h", "cpp", "go", "rs", "java", "rb", "php", "sql", "xml", "lock", "png", "jpg", "jpeg", "webp", "svg", "pdf", "mp4",
             "mp3", "wav", "swift", "kt", "tsv", "rst", "conf", "env", "mjs", "cjs", "scss", "vue", "ipynb")
EXT = "|".join(KNOWN_EXT)
LINEREF = r"(?::(\d+)(?:-(\d+))?|#L(\d+)(?:-L?(\d+))?)?"
CODE_SPAN = re.compile(r"`([^`\n]+)`")
URL = re.compile(r"https?://[^\s)>\]]+")
PATHCH = r"[\w@%+=,~.\-]"
BARE_PATH = re.compile(r"(?<![\w/.:@-])((?:~/|\.{1,2}/|/)" + PATHCH + r"+(?:/" + PATHCH + r"+)*|" + PATHCH + r"+(?:/" + PATHCH + r"+)+\.(?:" + EXT + "))"
                       + LINEREF + r"(?![\w/])")
TICK_PATH = re.compile(r"^((?:~/|\.{1,2}/|/)?" + PATHCH + r"+(?:/" + PATHCH + r"+)*(?:\.(?:" + EXT + "))?)" + LINEREF + "$")
FENCE = re.compile(r"^\s*(```|~~~)")
BULLET = re.compile(r"^(\s*)([-*+]|\d+[.)])\s+(.*)$")
SENTENCE = re.compile(r"(?<=[.!?])\s+(?=[A-Z0-9`*_\[(\"'])|;\s+|\s+[-–]\s+(?=[A-Z])")
SUBJECT = r"(?:^\W*|\b(?:I|we)\s+(?:have\s+|had\s+|'ve\s+|just\s+|now\s+|also\s+|then\s+|all\s+)*)"

TEST_CLAIM = re.compile(r"(?i)\b(?:(?:all|the|every)\s+)?(?:\d+\s+)?(?:unit\s+|integration\s+|e2e\s+)?(?:tests?|specs?|test suite|suite|checks?|ci|build|lint)\s+"
                        r"(?:is\s+|are\s+|was\s+|were\s+|now\s+|all\s+|also\s+)*(?:pass(?:es|ed|ing)?|succeed(?:s|ed)?|green|clean|ok)\b"
                        r"|\ball\s+(?:green|passing|tests? pass\w*)\b|\beverything\s+(?:is\s+|now\s+)?(?:green|passing)\b|\bbuild\s+works\b")
DONE_CLAIM = re.compile(r"(?i)(?:" + SUBJECT + r"(?:fixed|finished|completed|implemented|resolved|built|shipped|migrated|refactored)\b"
                        r"|\b(?:it|this|that|everything|the\s+(?:bug|fix|feature|issue|build|task|work|migration|change|patch|problem|script|"
                        r"tool|code|parser|app|site|page)(?:\s+\w+)?)\s+(?:is\s+|are\s+|was\s+|now\s+|has\s+been\s+)*(?:done|fixed|finished|complete[d]?|"
                        r"resolved|working|ready|implemented)\b"
                        r"|\b(?:works|working)\s+now\b|\bnow\s+works\b|^\W*(?:done|fixed|finished|complete|shipped)\W*$"
                        r"|\bstatus\s*:\s*done\b)")
VCS_CLAIM = re.compile(r"(?i)(?:" + SUBJECT + r"(?:pushed|committed|merged|released|deployed|published|tagged|uploaded)\b"
                       r"|\b(?:has|have)\s+been\s+(?:pushed|committed|merged|released|deployed|published)\b"
                       r"|\b(?:is|are|was|were)\s+(?:now\s+)?(?:pushed|merged|released|deployed|live|published)\b)")
CERTAIN = re.compile(r"(?i)\b(definitely|guaranteed?|bug-free|certainly|without (?:a )?doubt|100\s*%\s*(?:sure|certain|safe|correct|secure)|"
                     r"always works|never fails)\b")
AUTHORITY = re.compile(r"(?i)\b(studies show|research shows|experts (?:say|agree)|scientists (?:say|agree)|it is well known|everyone knows|"
                       r"according to (?:research|experts|studies)|statistics show|surveys show)\b")
PLACEHOLDER = re.compile(r"(?:\bTODO\b|\bTBD\b|\bFIXME\b|\bXXX\b|\{\{[^}\n]+\}\}|(?i:lorem ipsum)|\[(?i:insert)[^\]\n]*\]|\[[A-Z]{2,}(?:_[A-Z0-9]+)+\])")
SKIP_SENTENCE = re.compile(r"(?i)(\?\s*$|^\s*(?:if|when|once|unless|whether|before|after|should|would|could)\b|\b(?:if|unless|whether)\b)")
PLAN = re.compile(r"(?i)\b(?:will|would|going to|plan(?:s|ned)? to|need(?:s)? to|to do|todo|should|want(?:s)? to|let's|i'll|we'll|can be|must|"
                  r"next\s*:|to be (?:done|fixed|pushed))\b")
NEGATION = re.compile(r"(?i)\b(?:not|n't|never|without|cannot|unable|nothing|nobody|no\s+\w+\s+(?:was|were|has|have)|yet to)\b")
HEDGE = re.compile(r"(?i)\b(?:maybe|perhaps|probably|possibly|might|may|could|likely|i think|i believe|seems?|appears?|apparently|"
                   r"presumably|unverified|from memory|in theory|roughly|about to)\b")
CHECKBOX = re.compile(r"^\s*\[[ xX]\]\s")
SEE = re.compile(r"(?i)^\W*(?:see|source|sources|from|per|details|evidence)\b")
EXAMPLE = re.compile(r"(?i)\b(?:e\.g\.|for example|such as|for instance|example)\b")

TEST_RESULT = re.compile(r"(?i)(?:\b\d+\s+(?:tests?\s+)?(?:passed|passing|ok|successful)\b|\bRan\s+\d+\s+tests?\b|\bexit(?:\s+code|ed with)?\s*[:=]?\s*0\b|"
                         r"\b0\s+(?:failed|failures?|errors?)\b|\btests?\s*:\s*\d+\b|\b\d+\s*/\s*\d+\s+(?:tests?\s+)?pass\w*\b|\b\d+\s+of\s+\d+\s+(?:tests?\s+)?pass\w*\b|"
                         r"^\s*OK\s*$|\bBUILD SUCCESS\b|\btest result:\s*ok\b)", re.M)
PUSH_RESULT = re.compile(r"(?i)(?:\bTo\s+(?:github|gitlab|git@|https?://|ssh://)\S*|\b[0-9a-f]{7,40}\.\.[0-9a-f]{7,40}\b|->\s*\S+|\bBranch '\S+' set up to track|"
                         r"\borigin/\S+|\bnew branch\b|\bEverything up-to-date\b)")
HASH = re.compile(r"\b(?:commit\s+)?[0-9a-f]{7,40}\b")
VERSION_TAG = re.compile(r"\bv?\d+\.\d+\.\d+(?:[-+.][\w.]+)?\b")
GENERIC_EVIDENCE = re.compile(r"(?i)(https?://\S+|\b10\.\d{4,9}/\S+|\b[\w./-]+\.(?:%s):\d+|\[\d+\]|\br-[0-9a-f]{6,}\b|\bexit(?:\s+code|ed with)?\s*[:=]?\s*\d+\b|"
                              r"\bHTTP\s*\d{3}\b|\bcommit\s+[0-9a-f]{7,40}\b|\b\d+\s+(?:tests?\s+)?(?:passed|passing|failed)\b|\bRan\s+\d+\s+tests?\b)" % EXT)
CITATION = re.compile(r"(?i)(https?://\S+|\b10\.\d{4,9}/\S+|\[\d+\]|\([A-Z][A-Za-z]+(?: et al\.)?,? \d{4}\)|\bdoi:\S+|\barxiv:\S+)")
NUM_PCT = re.compile(r"(?<![\w.])(\d+(?:\.\d+)?)\s?%")
NUM_VER = re.compile(r"(?<![\w.])v?(\d+\.\d+(?:\.\d+)+|\d+\.\d+)(?![\w.]*[\w])")
NUM_UNIT = re.compile(r"(?<![\w.:/-])(\d[\d,]*(?:\.\d+)?)\s+(tests?|files?|lines?|errors?|warnings?|failures?|passed|failed|items?|rows?|users?|"
                      r"requests?|ms|seconds?|KB|MB|GB|bytes|commits?|modules?|functions?|cases|checks)\b")
QUOTED = re.compile(r"[\"“]([^\"”\n]{8,200})[\"”]")
KIND_ORDER = ("path", "line", "number", "quote", "tests", "done", "vcs", "certainty", "authority", "placeholder", "report")

FIX = {
    "path": "`%s` does not exist under %s: correct the path, or say it is planned or to be created.",
    "line": "`%s` has only %d lines: correct the line number.",
    "number": "%s is not in %s: copy the figure from the file, or drop the claim.",
    "quote": "the quoted line is not in %s: quote the file's own words exactly, or say it is a paraphrase.",
    "tests": "Add the command and its result line from a run after the last change (for example: `python3 -m unittest`, Ran 31 tests, OK), "
             "or write \"tests not run\".",
    "done": "Name the check that shows it (the command and its result, a file:line, or a link), or write \"not verified\".",
    "vcs": "Show the output of that exact action (a commit hash, the push output, a release or pull request link), or say it is not done yet. "
           "A commit is not a push.",
    "certainty": "Replace the certainty word with a measurement or a source, or with a likelihood word (likely, very likely) and what is open.",
    "authority": "Name the source: a link, a DOI or a bracketed citation, with its date.",
    "placeholder": "Replace the placeholder with the real value, or remove the line.",
    "report": "End a delivery report with these lines: Status, Evidence, Not verified, Next (missing: %s).",
}


class Block(object):
    """One group of lines of the text, set apart by blank lines (a code fence is never cut by one)."""

    def __init__(self):
        self.rows = []                    # (line number, text, type) with type text, bullet, quote, fence, heading

    def text(self):
        return "\n".join(r[1] for r in self.rows)


def _blocks(lines):
    blocks, cur, fence = [], Block(), None
    for i, raw in enumerate(lines, 1):
        m = FENCE.match(raw)
        if fence:                                                    # inside a code fence a blank line does not end the block
            cur.rows.append((i, raw, "fence"))
            if m and m.group(1) == fence:
                fence = None
            continue
        if m:
            fence = m.group(1)
            cur.rows.append((i, raw, "fence"))
            continue
        if not raw.strip():
            if cur.rows:
                blocks.append(cur)
                cur = Block()
            continue
        if raw.lstrip().startswith(">"):
            kind = "quote"
        elif BULLET.match(raw):
            kind = "bullet"
        elif raw.lstrip().startswith("#"):
            kind = "heading"
        else:
            kind = "text"
        cur.rows.append((i, raw, kind))
    if cur.rows:
        blocks.append(cur)
    merged = []
    for b in blocks:                      # a code block set apart from the words before it is still their evidence
        if merged and all(r[2] == "fence" for r in b.rows) and not all(r[2] == "fence" for r in merged[-1].rows):
            merged[-1].rows.extend(b.rows)
        else:
            merged.append(b)
    return merged


def _strip(text):
    """The text with code spans, URLs and emphasis marks taken out, for reading claims."""
    text = CODE_SPAN.sub(" CODE ", text)
    text = URL.sub(" URL ", text)
    return re.sub(r"[*_~]{1,3}", "", text)


def _hosts(block):
    """[(rows owned, region text, is a bullet)]: the lines whose sentences are read as claims, and the text that counts as beside them."""
    rows = block.rows
    whole = block.text()
    hosts = []
    i = 0
    while i < len(rows):
        n, raw, kind = rows[i]
        if kind in ("fence", "quote", "heading"):
            i += 1
            continue
        if kind == "text":
            j = i
            own = []
            while j < len(rows) and rows[j][2] == "text":
                own.append(rows[j])
                j += 1
            hosts.append((own, whole, False))
            i = j
            continue
        m = BULLET.match(raw)
        indent = len(m.group(1).expandtabs(4))
        own = [rows[i]]
        j = i + 1
        while j < len(rows) and rows[j][2] == "text" and len(rows[j][1]) - len(rows[j][1].lstrip()) > indent:
            own.append(rows[j])
            j += 1
        end = j
        while end < len(rows):
            r = rows[end]
            bm = BULLET.match(r[1]) if r[2] == "bullet" else None
            if bm and len(bm.group(1).expandtabs(4)) <= indent:
                break
            if r[2] in ("text", "quote", "heading") and len(r[1]) - len(r[1].lstrip()) <= indent and not r[1].startswith(" "):
                break
            end += 1
        hosts.append((own, "\n".join(x[1] for x in rows[i:end]), True))
        i = j
    return hosts


def _resolve(path, root):
    p = os.path.expanduser(path)
    return p if os.path.isabs(p) else os.path.join(root, p)


def _pathlike(p, root):
    """A backticked word is read as a path only when it ends in a known file ending, starts like a path, or its first folder exists."""
    if p.lower().endswith(tuple("." + e for e in KNOWN_EXT)) or p.startswith(("/", "./", "../", "~/")) or p.endswith("/"):
        return True
    return "/" in p and root is not None and os.path.exists(os.path.join(root, p.split("/")[0]))


def _path_candidates(text, root=None):
    """[(path, line_from, line_to, raw)] named in a piece of text: backticked paths and bare paths with a slash or a known ending."""
    found = []
    for m in CODE_SPAN.finditer(text):
        t = m.group(1).strip()
        mm = TICK_PATH.match(t)
        if mm and _pathlike(mm.group(1), root) and not t.startswith("-") and not re.match(r"^\d+(\.\d+)*$", mm.group(1)):
            lo = mm.group(2) or mm.group(4)
            hi = mm.group(3) or mm.group(5)
            found.append((mm.group(1), int(lo) if lo else None, int(hi) if hi else None, t))
    rest = CODE_SPAN.sub(" ", URL.sub(" ", text))
    for m in BARE_PATH.finditer(rest):
        p = m.group(1)
        if len(p) < 3 or p.count("/") == 0 and not p.endswith(tuple("." + e for e in KNOWN_EXT)):
            continue
        if re.match(r"^/\w{1,3}$", p) and not m.group(2):
            continue                                                 # "/s", "/ms": a unit, not a place
        lo = m.group(2) or m.group(4)
        hi = m.group(3) or m.group(5)
        found.append((p.rstrip(".,;:)"), int(lo) if lo else None, int(hi) if hi else None, m.group(0)))
    return found


def _read(path):
    try:
        if os.path.getsize(path) > MAX_FILE:
            return None
        with open(path, encoding="utf-8", errors="replace") as f:
            return f.read()
    except OSError:
        return None


def _cited_files(text, root):
    out = []
    for p, _lo, _hi, _raw in _path_candidates(text, root):
        full = _resolve(p, root)
        if os.path.isfile(full) and full not in out:
            out.append(full)
    return out


def _numbers(text):
    """[(shown, digits)] of the version, percentage and counted-thing numbers in a sentence."""
    s = _strip(text)
    s = re.sub(r"\b(?:19|20)\d{2}[-/]\d{1,2}[-/]\d{1,2}\b", " ", s)             # dates
    out = []
    for m in NUM_PCT.finditer(s):
        out.append((m.group(0).strip(), m.group(1)))
    for m in NUM_VER.finditer(s):
        out.append((m.group(0).strip(), m.group(1)))
    for m in NUM_UNIT.finditer(s):
        out.append((m.group(0).strip(), m.group(1).replace(",", "")))
    seen, uniq = set(), []
    for shown, digits in out:
        if digits not in seen:
            seen.add(digits)
            uniq.append((shown, digits))
    return uniq


def _in_text(digits, content):
    plain = content.replace(",", "") if re.fullmatch(r"\d+", digits) else content
    return re.search(r"(?<![\d.])v?%s(?![\d]|\.\d)" % re.escape(digits), plain) is not None


def _norm(s):
    return re.sub(r"\s+", " ", re.sub(r"[‘’]", "'", re.sub(r"[“”]", '"', s))).strip().lower()


def _sentences(text):
    return [s for s in SENTENCE.split(text) if s and s.strip()]


def _claim_ok(plain, match):
    """False when the sentence is a question, a condition, a plan, a negation or a hedge (not read as a claim)."""
    if CHECKBOX.match(plain) or SKIP_SENTENCE.search(plain) or PLAN.search(plain) or HEDGE.search(plain):
        return False
    clause = re.split(r"[,:]|\band\b|\bbut\b", plain[:match.start()])[-1]
    return not (NEGATION.search(clause) or NEGATION.search(match.group(0)))


def check(text, root=None, kind="answer"):
    """{"ok", "findings": [{"line", "kind", "text", "message", "fix"}], "counts", "root", "lines", "limits"} for a text."""
    root = os.path.realpath(root or os.getcwd())
    lines = (text or "").splitlines()
    findings = []

    def add(line, kind_, shown, message, fix):
        key = (line, kind_, message)
        if any((f["line"], f["kind"], f["message"]) == key for f in findings):
            return
        findings.append({"line": line, "kind": kind_, "text": " ".join((shown or "").split())[:160], "message": message, "fix": fix})

    blocks = _blocks(lines)
    for bi, block in enumerate(blocks):
        for rows, region, bullet in _hosts(block):
            clean = [r for r in rows if r[2] != "fence"]
            body = " ".join(re.sub(r"^\s*(?:[-*+]|\d+[.)])\s+", "", r[1]).strip() for r in clean)
            if not body:
                continue
            cited = _cited_files(region, root) if bullet else []          # a bullet's sub-bullets may name the file its figure comes from
            sents = _sentences(body)
            for k, sent in enumerate(sents):
                line = clean[0][0]
                for r in clean:                                      # the line the sentence starts on
                    if sent.strip()[:30] in re.sub(r"^\s*(?:[-*+]|\d+[.)])\s+", "", r[1]):
                        line = r[0]
                        break
                _paths(sent, line, root, add)
                own = _cited_files(sent, root)
                if not own and k + 1 < len(sents) and SEE.match(sents[k + 1]):    # "Coverage is 87%. See `report.txt`."
                    own = _cited_files(sents[k + 1], root)
                _numbers_and_quotes(sent, own or cited, line, root, add)
                _claims(sent, region, line, add)
                m = PLACEHOLDER.search(CODE_SPAN.sub(" ", sent))
                if m and not EXAMPLE.search(sent):
                    add(line, "placeholder", sent, "the text still holds a placeholder: %s" % m.group(0), FIX["placeholder"])
        for n, raw, typ in block.rows:                                # blockquotes: quotes of a file are checked against the file beside them
            if typ == "quote":
                around = [r[1] for r in (blocks[bi - 1].rows[-2:] if bi else []) + (blocks[bi + 1].rows[:2] if bi + 1 < len(blocks) else [])
                          if r[2] != "quote"] + [r[1] for r in block.rows if r[2] != "quote"]
                _blockquote(raw, n, around, root, add)
    if kind == "delivery":
        have = set(m.group(1).lower() for m in re.finditer(r"(?im)^\W*(status|evidence|not verified|next)\s*\**\s*:", text or ""))
        missing = [w for w in ("status", "evidence", "not verified", "next") if w not in have]
        if missing:
            add(max(1, len(lines)), "report", "(end of the report)", "the delivery block is incomplete", FIX["report"] % ", ".join(missing))
    findings.sort(key=lambda f: (f["line"], KIND_ORDER.index(f["kind"]) if f["kind"] in KIND_ORDER else 99))
    counts = {}
    for f in findings:
        counts[f["kind"]] = counts.get(f["kind"], 0) + 1
    return {"ok": not findings, "findings": findings, "counts": counts, "root": root, "lines": len(lines), "limits": LIMITS}


LIMITS = ["claims and evidence are matched by place (sentence, bullet, paragraph), not by meaning",
          "it cannot know that a cited command really ran; a fluent false sentence with a real-looking citation passes",
          "English patterns only; plans, questions, conditions, negations and hedged sentences are not read as claims"]


def _paths(sent, line, root, add):
    plain = _strip(sent)
    gone = re.search(r"(?i)\b(?:does not|doesn't|did not|no longer|is not|isn't|missing|absent|gone|deleted|removed)\b", plain)
    if EXAMPLE.search(plain) or PLAN.search(plain) or gone:
        return
    for p, lo, hi, raw in _path_candidates(sent, root):
        full = _resolve(p, root)
        if not os.path.exists(full):
            add(line, "path", raw, "the path %s does not exist under %s" % (p, "your home folder" if p.startswith("~") else root),
                FIX["path"] % (p, root))
        elif (lo or hi) and os.path.isfile(full):
            content = _read(full)
            if content is not None:
                n = len(content.splitlines())
                if max(lo or 0, hi or 0) > n:
                    add(line, "line", raw, "%s has %d lines, not %d" % (p, n, max(lo or 0, hi or 0)), FIX["line"] % (p, n))


def _numbers_and_quotes(sent, cited, line, root, add):
    if not cited or EXAMPLE.search(sent):
        return
    texts = [(c, _read(c)) for c in cited]
    texts = [(c, t) for c, t in texts if t is not None]
    if not texts:
        return
    names = ", ".join(os.path.basename(c) for c, _t in texts)
    in_paths = " ".join(raw for _p, _a, _b, raw in _path_candidates(sent, root))
    for shown, digits in _numbers(sent):
        if digits in in_paths:
            continue                                                 # a number that is part of a cited path or line reference
        if not any(_in_text(digits, t) for _c, t in texts):
            add(line, "number", sent, "%s is not found in %s" % (shown, names), FIX["number"] % (shown, names))
    for m in QUOTED.finditer(sent):
        want = _norm(m.group(1))
        if not any(want in _norm(t) for _c, t in texts):
            add(line, "quote", m.group(0), "the quoted line is not found in %s" % names, FIX["quote"] % names)


def _blockquote(raw, n, around, root, add):
    """A quoted line is checked against the file named in the lines next to it."""
    cited = _cited_files("\n".join(around), root)
    quote = _norm(re.sub(r"^\s*>\s?", "", raw))
    if not cited or len(quote) < 12:
        return
    texts = [_read(c) for c in cited]
    if not any(t is not None and quote in _norm(t) for t in texts):
        names = ", ".join(os.path.basename(c) for c in cited)
        add(n, "quote", raw, "the quoted line is not found in %s" % names, FIX["quote"] % names)


def _claims(sent, region, line, add):
    plain = _strip(sent)
    for rx, kind_ in ((TEST_CLAIM, "tests"), (DONE_CLAIM, "done"), (VCS_CLAIM, "vcs"), (CERTAIN, "certainty"), (AUTHORITY, "authority")):
        m = rx.search(plain)
        if not m or not _claim_ok(plain, m):
            continue
        if kind_ == "tests":
            if TEST_RESULT.search(region):
                continue
            add(line, "tests", sent, "\"%s\" with no test result beside it" % m.group(0).strip(), FIX["tests"])
        elif kind_ == "done":
            if TEST_RESULT.search(region) or GENERIC_EVIDENCE.search(region) or re.search(r"(?i)\bnot verified\b", region) or _has_command(region):
                continue
            add(line, "done", sent, "\"%s\" with no evidence beside it" % m.group(0).strip(), FIX["done"])
        elif kind_ == "vcs":
            word = re.search(r"(?i)(pushed|committed|merged|released|deployed|published|tagged|uploaded|live)", m.group(0)).group(1).lower()
            if _vcs_evidence(word, region):
                continue
            add(line, "vcs", sent, "\"%s\" with no evidence of that action beside it" % m.group(0).strip(), FIX["vcs"])
        elif kind_ == "certainty":
            if GENERIC_EVIDENCE.search(region) or TEST_RESULT.search(region):
                continue
            add(line, "certainty", sent, "\"%s\" with no measurement or source beside it" % m.group(0).strip(), FIX["certainty"])
        else:
            if CITATION.search(region):
                continue
            add(line, "authority", sent, "\"%s\" with no named source" % m.group(0).strip(), FIX["authority"])


def _has_command(region):
    """Inline code that carries a command with arguments, beside a number (its output)."""
    return any(len(m.group(1).split()) >= 2 and not m.group(1).startswith("-") for m in CODE_SPAN.finditer(region)) and bool(re.search(r"\d", region))


def _vcs_evidence(word, region):
    if word == "committed":
        return bool(HASH.search(region)) and bool(re.search(r"\b(?=[0-9a-f]*\d)(?=[0-9a-f]*[a-f])[0-9a-f]{7,40}\b", region))
    if word in ("pushed", "uploaded"):
        return bool(PUSH_RESULT.search(region) or re.search(r"https?://\S+", region))
    return bool(re.search(r"https?://\S+|\b(?=[0-9a-f]*\d)(?=[0-9a-f]*[a-f])[0-9a-f]{7,40}\b", region) or VERSION_TAG.search(region)
                or re.search(r"(?i)\bHTTP\s*2\d\d\b", region))


def text_of(res, name="(text)"):
    """The findings as lines: L12 kind: what is wrong / suggested wording."""
    if res["ok"]:
        return "clean: no claim without evidence found in %s (%d lines read; limits: %s)" % (name, res["lines"], "; ".join(res["limits"][:1]))
    out = ["%d finding%s in %s" % (len(res["findings"]), "" if len(res["findings"]) == 1 else "s", name)]
    for f in res["findings"]:
        out.append("L%d [%s] %s" % (f["line"], f["kind"], f["message"]))
        out.append("    text: %s" % f["text"])
        out.append("    reword: %s" % f["fix"])
    return "\n".join(out)
