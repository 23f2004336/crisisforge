"""Gate 3: the citation linter for anything Claude writes about findings.

A narrative is plain text that cites findings as F-03 (with or without brackets). The rules, sentence by sentence:

1. Every number in a sentence (digits like 4,200 or 9.7, and the words two to twelve) must appear in a finding
   cited in that same sentence. Ratio words (twice, double, half, ...) are rejected outright: they are computations
   no finding states; quote the finding's figures instead.
2. Every place name in a sentence must appear in a finding cited in that same sentence. A place name is a known
   name (a road in the network, a mapped feature, a place the plan names) or a capitalised phrase ending in a
   place word (Road, Rd, School, Station, Creek, ...).
3. Cited findings must exist in the run, and the narrative must cite at least one.
4. If a cited finding depends on a SYNTHETIC scenario, the narrative must say "synthetic".
5. "forecast" and "certified" may only be used negated ("not a forecast").

What a cited finding "contains" is its headline, verdict, measurements, pages, source quotes and statements,
method, confidence and robustness notes and limitations (not hashes or ids).

What it cannot check: whether the reasoning that links cited facts is sound, or which unit a matching number had.
That is why an accepted narrative is still labelled as AI-written, with the findings it cites.
"""

from __future__ import annotations

import re
from collections.abc import Iterable
from dataclasses import dataclass, field
from decimal import Decimal, InvalidOperation

LINT_VERSION = "lint-1"
MAX_CHARS = 8000

CITE = re.compile(r"\[?\bF-(\d{1,3})\b\]?")
NUMBER = re.compile(r"(?<![\w-])(\d{1,3}(?:,\d{3})+|\d+)(\.\d+)?(?![\w])")
WORDS = {"two": "2", "three": "3", "four": "4", "five": "5", "six": "6", "seven": "7", "eight": "8", "nine": "9",
         "ten": "10", "eleven": "11", "twelve": "12"}
NUMBER_WORD = re.compile(r"\b(" + "|".join(WORDS) + r")\b", re.IGNORECASE)
RATIO = re.compile(r"\b(twice|double[sd]?|doubling|triple[sd]?|tripling|quadruple[sd]?|half|halved|halving)\b",
                   re.IGNORECASE)
PLACE_WORDS = ("Road|Rd|Street|St|Avenue|Ave|Lane|Ln|Drive|Dr|Loop|Boulevard|Blvd|Parkway|Pkwy|Highway|Hwy|Way|"
               "Trail|Creek|School|Station|Hall|Church|Center|Centre|Office|Park|Hospital|Complex|Bridge|Shelter")
CAP_PLACE = re.compile(r"\b((?:[A-Z][\w'.&-]*\s+){0,5}(?:" + PLACE_WORDS + r"))\b\.?")
LEAD_STOP = {"The", "A", "An", "At", "To", "From", "In", "On", "Of", "And", "Or", "Both", "Its", "Their", "Each",
             "Every", "This", "That", "These", "Those", "Near", "Via", "Only", "No", "Neither", "Nor", "But", "If",
             "When", "While", "For", "With", "Without", "By", "As", "Is", "Are", "Was", "Were", "Plan", "Plan's"}
GENERIC = {"Fire Station", "Police Station", "City Hall", "Station", "School", "Hall", "Office", "Park", "Center",
           "Shelter", "Road", "Street", "Creek", "Bridge", "Church"}
ABBREV = {"rd", "st", "dr", "ave", "ln", "blvd", "pkwy", "hwy", "p", "pp", "approx", "no", "mr", "ms", "mrs", "dept",
          "e.g", "i.e", "vs", "etc", "u.s"}
SUFFIX = {"rd": "road", "st": "street", "ave": "avenue", "ln": "lane", "dr": "drive", "blvd": "boulevard",
          "pkwy": "parkway", "hwy": "highway"}
NEGATED_ONLY = re.compile(r"\b(forecasts?|forecasted|certified|certification)\b", re.IGNORECASE)
NEGATORS = {"not", "no", "never", "nor", "isn't", "aren't", "without"}


@dataclass
class Problem:
    sentence: int            # 1-based; 0 = the whole narrative
    excerpt: str
    token: str
    rule: str                # number | ratio | place | citation | synthetic | wording | length
    reason: str

    def as_dict(self) -> dict:
        return {"sentence": self.sentence, "excerpt": self.excerpt, "token": self.token, "rule": self.rule,
                "reason": self.reason}


@dataclass
class Result:
    accepted: bool
    cited: list[str]
    problems: list[Problem] = field(default_factory=list)
    lint_version: str = LINT_VERSION

    def as_dict(self) -> dict:
        return {"accepted": self.accepted, "cited": self.cited, "problems": [p.as_dict() for p in self.problems],
                "lint_version": self.lint_version}


# ---- text helpers ------------------------------------------------------------------------------------------------

def norm_number(digits: str, frac: str | None = None) -> str:
    try:
        d = Decimal(digits.replace(",", "") + (frac or ""))
    except InvalidOperation:
        return digits
    d = d.normalize()
    return format(d, "f") if d == d.to_integral() or d.as_tuple().exponent >= -12 else str(d)


def numbers_in(text: str) -> set[str]:
    text = CITE.sub(" ", text)
    out = {norm_number(m.group(1), m.group(2)) for m in NUMBER.finditer(text)}
    out |= {WORDS[m.group(1).lower()] for m in NUMBER_WORD.finditer(text)}
    return out


def norm_place(text: str) -> str:
    words = re.sub(r"[^\w'& ]+", " ", text).lower().split()
    return " ".join(SUFFIX.get(w, w) for w in words)


def sentences(text: str) -> list[str]:
    """Split on . ! ? followed by space and a capital/bracket/digit, except after abbreviations like "St."."""
    out, start = [], 0
    for m in re.finditer(r"[.!?]+\s+(?=[\[A-Z0-9\"'(])", text):
        before = text[start:m.start()].split()
        last = before[-1].lower().rstrip(".") if before else ""
        if m.group(0).startswith(".") and (last in ABBREV or (len(last) == 1 and last.isalpha())):
            continue
        out.append(text[start:m.end()].strip())
        start = m.end()
    if text[start:].strip():
        out.append(text[start:].strip())
    return out


def _clip(s: str, n: int = 140) -> str:
    return s if len(s) <= n else s[:n - 1] + "…"


def finding_text(f: dict) -> str:
    """Every field of a finding a narrative may draw on (no ids or hashes)."""
    parts = [f.get("headline", ""), str(f.get("verdict", "")).replace("_", " "), f.get("check_title", "")]
    ev = f.get("evidence", {})
    for m in ev.get("measurements", []):
        parts += [m.get("name", ""), str(m.get("value", "")), m.get("unit", "")]
    parts += [f"page {p}" for p in ev.get("pages", [])]
    for s in f.get("source_assumptions", []):
        parts += [s.get("quote", ""), s.get("statement", ""), f"page {s.get('page')}"]
    meth = f.get("method", {})
    parts += [meth.get("summary", ""), meth.get("formula", "")]
    parts += [f"{k} {v}" for k, v in (meth.get("parameters") or {}).items()]
    conf = f.get("confidence", {})
    parts += [conf.get("level", ""), *conf.get("reasons", [])]
    rob = f.get("robustness", {})
    parts += [rob.get("status", ""), rob.get("baseline_verdict", "")]
    for t in rob.get("trials", []) or []:
        parts += [t.get("perturbation", ""), t.get("verdict", "")]
    parts += list(f.get("limitations", []))
    return "\n".join(p for p in parts if p)


def places_in(sentence: str, gazetteer: Iterable[str]) -> list[str]:
    found: dict[str, str] = {}
    plain = CITE.sub(" ", sentence)
    for name in gazetteer:
        if re.search(r"(?<![\w])" + re.escape(name) + r"(?![\w])", plain):
            found[norm_place(name)] = name
    for m in CAP_PLACE.finditer(plain):
        words = m.group(1).split()
        while words and (words[0] in LEAD_STOP or not words[0][:1].isupper()):
            words = words[1:]
        if len(words) < 2 and " ".join(words) in GENERIC | {""}:
            continue
        name = " ".join(words)
        key = norm_place(name)
        if key and not any(key in k or k in key for k in found):
            found[key] = name
    return sorted(found.values())


def _negated(text: str, start: int) -> bool:
    before = re.findall(r"[\w']+", text[max(0, start - 40):start].lower())[-4:]
    return any(w in NEGATORS for w in before)


# ---- the linter ----------------------------------------------------------------------------------------------------

def lint(text: str, findings: dict[str, dict], *, gazetteer: Iterable[str] = (), implicit: Iterable[str] = (),
         extra_text: str = "") -> Result:
    """findings: "F-03" -> finding dict, for the run being described.
    implicit: finding ids every sentence counts as citing (an amendment rationale cites its finding).
    extra_text: further text every sentence may draw on (an amendment's own proposed wording and place)."""
    text = (text or "").strip()
    problems: list[Problem] = []
    gaz = sorted({g.strip() for g in gazetteer if len(g.strip().split()) >= 2}, key=len, reverse=True)
    if not text:
        return Result(False, [], [Problem(0, "", "", "length", "the text is empty")])
    if len(text) > MAX_CHARS:
        problems.append(Problem(0, "", "", "length", f"the text is longer than {MAX_CHARS} characters"))
    implicit = [i for i in implicit]
    cited_all = sorted({f"F-{int(n):02d}" for n in CITE.findall(text)} | set(implicit),
                       key=lambda c: int(c[2:]))
    for c in cited_all:
        if c not in findings:
            problems.append(Problem(0, "", c, "citation", f"{c} is not a finding of this run"))
    if not cited_all:
        problems.append(Problem(0, "", "", "citation", "cite at least one finding, e.g. [F-03]"))
    texts = {k: finding_text(f) for k, f in findings.items()}
    for i, sent in enumerate(sentences(text), start=1):
        cited = sorted({f"F-{int(n):02d}" for n in CITE.findall(sent)} | set(implicit))
        source = "\n".join([texts[c] for c in cited if c in texts] + [extra_text])
        allowed_numbers = numbers_in(source)
        allowed_places = norm_place(source)
        hint = f" cited in this sentence ({', '.join(cited)})" if cited else " (this sentence cites none)"
        for m in RATIO.finditer(sent):
            problems.append(Problem(i, _clip(sent), m.group(0), "ratio",
                                    f"'{m.group(0)}' is a computed ratio that no finding states; quote the "
                                    "finding's figures instead"))
        for n in sorted(numbers_in(sent), key=lambda x: (len(x), x)):
            if n not in allowed_numbers:
                problems.append(Problem(i, _clip(sent), n, "number",
                                        f"the number {n} is not in any finding{hint}"))
        for p in places_in(sent, gaz):
            if norm_place(p) not in allowed_places:
                problems.append(Problem(i, _clip(sent), p, "place", f"'{p}' is not named in any finding{hint}"))
    for m in NEGATED_ONLY.finditer(text):
        if not _negated(text, m.start()):
            problems.append(Problem(0, _clip(text[max(0, m.start() - 60):m.end() + 40]), m.group(0), "wording",
                                    f"'{m.group(0)}' may only be used negated: these are screening checks, not a "
                                    "forecast or a certification"))
    synthetic = [c for c in cited_all if c in findings and "SYNTHETIC" in findings[c].get("headline", "")]
    if synthetic and "synthetic" not in text.lower():
        problems.append(Problem(0, "", ", ".join(synthetic), "synthetic",
                                f"{', '.join(synthetic)} come from a SYNTHETIC scenario: say so in the text"))
    return Result(not problems, cited_all, problems)


def run_findings(run: dict) -> dict[str, dict]:
    return {f"F-{f['number']:02d}": f for f in run["findings"]}
