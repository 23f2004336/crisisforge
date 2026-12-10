"""Redaction mode: black out personal contact details on rendered plan pages (for screenshots, demos and videos).

What is redacted, word by word (positions come from the PDF's own text layer):
* phone numbers, including ones split across a line break ("210-684-" / "3219") and 7-digit local numbers;
* email addresses;
* person names in the forms emergency plans use: after a job title ("Fire Chief Jane Doe"), in parentheses
  ("(Jane Doe)"), and initial-plus-surname pairs in sign-off lists ("J. Doe / R. Roe").

It is a pattern match, not a guarantee: a name written another way is not caught, so check the pages you show.
The stored plan, its text and the checks are unchanged; only the displayed image is masked.
"""

from __future__ import annotations

import io
import re
from collections.abc import Sequence

from PIL import Image, ImageDraw

PHONE = re.compile(r"\(?\d{3}\)?[-.]?\d{3}[-.]\d{4}|\d{3}-\d{4}")
PHONE_HEAD = re.compile(r"\(?\d{3}\)?[-.]\d{3}[-.]?")
FOUR = re.compile(r"\d{4}")
TITLES = {"Chief", "Manager", "Director", "Coordinator", "Administrator", "Officer", "Commander", "Mayor", "Sheriff",
          "Captain", "Lieutenant", "Sergeant", "Superintendent", "Supervisor"}
NOT_NAMES = {"The", "And", "Or", "Of", "For", "To", "In", "On", "At", "Is", "Are", "Will", "Shall", "May", "Has",
             "FERP", "City", "Fire", "Police", "Public", "Department", "Office", "Center", "County",
             # plan vocabulary that appears in parentheses or after titles but is never a person
             "Minor", "Moderate", "Major", "Alert", "Flood", "Stage", "Event", "Map", "Plan", "Water", "Creek",
             "Road", "Highest", "Incident", "Emergency", "Red", "Cross", "Transit", "Dispatch", "Section"}


def _core(text: str) -> str:
    return text.strip(" ,;:()[]")


def _name_word(text: str) -> bool:
    core = _core(text).rstrip(".")
    return bool(core) and core[0].isupper() and core.replace("'", "").replace("-", "").isalpha() \
        and core not in NOT_NAMES and not core.isupper()


def pii_indices(words: Sequence[str]) -> set[int]:
    """Positions (in reading order) of the words to black out."""
    out: set[int] = set()
    n = len(words)
    for i, w in enumerate(words):
        core = _core(w)
        if "@" in core and "." in core.split("@")[-1]:
            out.add(i)
        if PHONE.fullmatch(core):
            out.add(i)
        if PHONE_HEAD.fullmatch(core) and i + 1 < n and FOUR.fullmatch(_core(words[i + 1])):
            out.update((i, i + 1))
        # "Fire Chief Jane Doe": two name-shaped words right after a job title
        if core in TITLES and i + 2 < n and _name_word(words[i + 1]) and _name_word(words[i + 2]):
            out.update((i + 1, i + 2))
        # "(Jane Doe)"
        if w.startswith("(") and i + 1 < n and words[i + 1].rstrip(",;.").endswith(")") \
                and _name_word(w) and _name_word(words[i + 1]):
            out.update((i, i + 1))
        # "J. Doe / R. Roe": initial + surname next to a slash
        if re.fullmatch(r"[A-Z]\.", w) and i + 1 < n and _name_word(words[i + 1]):
            near = words[i - 1] if i > 0 else ""
            after = words[i + 2] if i + 2 < n else ""
            if "/" in (near, after) or near.endswith("/") or after.startswith("/"):
                out.update((i, i + 1))
    return out


def redact_png(png: bytes, boxes: Sequence[tuple[float, float, float, float]], scale: float, pad: float = 1.5) -> bytes:
    """Draw opaque boxes (PDF points, top-left origin) onto a page image rendered at `scale` pixels per point."""
    if not boxes:
        return png
    image = Image.open(io.BytesIO(png)).convert("RGB")
    draw = ImageDraw.Draw(image)
    for x0, top, x1, bottom in boxes:
        draw.rectangle([(x0 - pad) * scale, (top - pad) * scale, (x1 + pad) * scale, (bottom + pad) * scale],
                       fill=(20, 20, 20))
    buffer = io.BytesIO()
    image.save(buffer, format="PNG")
    return buffer.getvalue()
