"""C6 Contacts and roles.

Questions: does every role the plan gives duties to have a phone number or email listed under its title? Are the
contact lists the plan refers to actually in the document?
Method (text only, deterministic):
  * Roles are the headings of the plan's own roles section ("1.1 Roles, Responsibilities, and Authorities"): lines
    of the form "Title: ...". A role is tested only if a verified assumption mentions it.
  * A contact entry is a line holding a phone number or email address, together with the line before it. A role
    "has a contact" if its title appears in an entry. Numbers and addresses are never copied into a finding.
  * A referenced list ("... Notification List") is "included" if some line of the plan starts with its name, as a
    heading would.
"""

from __future__ import annotations

import re

from crisisforge_core.assumptions.schema import EMAIL, PHONE
from crisisforge_core.checks import common, robustness
from crisisforge_core.checks.common import Draft, m
from crisisforge_core.checks.context import Context
from crisisforge_core.checks.schema import Method, Severity

CHECK_ID = "C6"
VERSION = "c6-1"
TITLE = "Roles without contacts, and missing contact lists"
ROLE_SECTION = re.compile(r"roles,? responsibilities", re.I)
NUMBERED_HEADING = re.compile(r"^\d+(\.\d+)+\s+[A-Z]")
ROLE_LINE = re.compile(r"^([A-Z][A-Za-z0-9’'()/&,. -]{2,90}?):\s")
LIST_REF = re.compile(r"((?:[A-Z][\w’'-]*\s+){1,5}List)\b")


def roles(ctx: Context) -> list[tuple[str, int]]:
    """(title, page) for each role heading in the roles section."""
    out, inside = [], False
    for page, _, line in common.page_lines(ctx):
        if ROLE_SECTION.search(line) and NUMBERED_HEADING.match(line):
            inside = True
            continue
        if inside and NUMBERED_HEADING.match(line):
            break
        if inside:
            hit = ROLE_LINE.match(line)
            if hit and len(hit.group(1).split()) <= 10:
                out.append((hit.group(1).strip(), page))
    return out


def role_key(title: str) -> str:
    """The last two significant words, singular: 'Planning Department Floodplain Administrator' ->
    'floodplain administrator'. One-word titles are too generic to match and return ''."""
    words = [w for w in common.norm(re.sub(r"\([^)]*\)", " ", title)).split() if w not in common.STOP]
    words = [w[:-1] if w.endswith("s") and len(w) > 4 else w for w in words]
    return " ".join(words[-2:]) if len(words) >= 2 else ""


def _singular(text: str) -> str:
    return " ".join(w[:-1] if w.endswith("s") and len(w) > 4 else w for w in common.norm(text).split())


def contact_entries(ctx: Context) -> list[tuple[int, str]]:
    lines = common.page_lines(ctx)
    out = []
    for k, (page, _, line) in enumerate(lines):
        if PHONE.search(line) or EMAIL.search(line):
            prev = lines[k - 1][2] if k and lines[k - 1][0] == page else ""
            out.append((page, f"{prev} {line}"))
    return out


def run(ctx: Context) -> list[Draft]:
    drafts: list[Draft] = []
    entries = contact_entries(ctx)
    entry_pages = sorted({p for p, _ in entries})
    plan = ctx.plan_input()
    imgs = common.image_pages(ctx)

    for title, page in roles(ctx):
        key = role_key(title)
        if not key:
            continue
        users = [a for a in ctx.assumptions if key in _singular(a.text)]
        if not users:
            continue
        listed = [p for p, text in entries if key in _singular(text)]
        if listed:
            continue                     # only gaps are findings; a listed contact is the expected case
        inputs = [ctx.assumptions_input(users), plan]
        drafts.append(Draft(
            key=f"C6:role:{key}", severity=Severity.MEDIUM, verdict="no_contact_under_title",
            headline=f"No phone number or email in the plan is listed under '{title}', a role with duties on "
                     f"p.{', '.join(str(x) for x in sorted({a.page for a in users}))}",
            sources=users,
            measurements=[m("role (from the roles section)", title), m("role defined on page", page),
                          m("contact entries in the plan", len(entries)),
                          m("pages with contact entries", ", ".join(map(str, entry_pages)) or "none"),
                          m("contact entries naming this role", 0)],
            method=Method(summary="Role titles from the plan's roles section are looked up in every line that holds a "
                                  "phone number or email (and the line before it).",
                          formula="has_contact(role) = any(key(role) ⊂ entry) over entries; key = last two "
                                  "significant words of the title, singular",
                          parameters={"key": key}),
            inputs=inputs, decisive=inputs,
            downgrades=["matched by title text: a contact listed under another title held by the same person is "
                        "not recognised"],
            robustness=robustness.not_applicable("no_contact_under_title", "a text finding"),
            pages=sorted({page, *(a.page for a in users)}),
            limitations=["Checks only that a contact is present in this document, not that it is current or "
                         "answered after hours.",
                         "The plan may keep contacts in a separate notification list (see the related finding).",
                         *([f"Pages {', '.join(map(str, imgs))} have no text layer; a contact shown only as an image "
                            "there is not seen."] if imgs else [])]))

    seen: set[str] = set()
    for a in ctx.assumptions:
        for ref in LIST_REF.findall(a.plan_text):
            name = re.sub(r"^(?:The|A|An|On|In|See|Go To)\s+", "", ref.strip(), flags=re.I)
            low = common.norm(name)
            if low in seen:
                continue
            seen.add(low)
            heading = re.compile(rf"^(?:\d+(?: \d+)*\s+)?(?:section\s+\d+\s+)?{re.escape(low)}s?\b")
            if any(heading.match(common.norm(line)) for _, _, line in common.page_lines(ctx)):
                continue
            users = [b for b in ctx.assumptions if low in common.norm(b.plan_text)]
            inputs = [ctx.assumptions_input(users), plan]
            drafts.append(Draft(
                key=f"C6:list:{low}", severity=Severity.HIGH, verdict="referenced_list_not_included",
                headline=f"The plan relies on the '{name}' (p.{', '.join(str(b.page) for b in users)}) but the "
                         f"list is not included in the document",
                sources=users,
                measurements=[m("referenced list", name), m("lines of the plan starting with this name", 0),
                              m("pages without a text layer", ", ".join(map(str, imgs)) or "none")],
                method=Method(summary="A list named in a verified quote counts as included if any line of the plan "
                                      "starts with its name, as a heading would.",
                              formula="included = any(line starts with [number] name)", parameters={"name": name}),
                inputs=inputs, decisive=inputs,
                downgrades=([f"pages {', '.join(map(str, imgs))} are images without text; the list could be there"]
                            if imgs else []),
                robustness=robustness.not_applicable("referenced_list_not_included", "a text finding"),
                pages=sorted({b.page for b in users}),
                limitations=["The list may exist as a separate document; the finding is that this plan does not "
                             "contain it, so a reader of the plan alone cannot reach those contacts."]))
    return drafts
