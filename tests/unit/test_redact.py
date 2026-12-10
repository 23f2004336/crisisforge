"""Redaction mode: which words are blacked out (made-up names and numbers only)."""

import io

from PIL import Image

from crisisforge_core.ingest.redact import pii_indices, redact_png


def hidden(text: str) -> list[str]:
    words = text.split()
    return [words[i] for i in sorted(pii_indices(words))]


def test_contacts_are_hidden():
    assert hidden("Fire Chief Jane Doe – chief@example.gov – 555-123- 4567") == \
        ["Jane", "Doe", "chief@example.gov", "555-123-", "4567"]
    assert hidden("Dispatcher 555-222-3333, Works 681-1232") == ["555-222-3333,", "681-1232"]
    assert hidden("through the County EOC 555-1234, (Sam Smith)") == ["555-1234,", "(Sam", "Smith)"]
    assert hidden("02/10/2016 J. Roe / K. Poe") == ["J.", "Roe", "K.", "Poe"]


def test_plan_wording_is_left_alone():
    for text in ("Flood Stage (Minor Flood) Event.", "A. Confirm adequate signs", "(Reverse E911) Director: The",
                 "Fire Station – 6300 El Verde Rd. Leon Valley TX 78238", "FERP Coordinator (Highest ranking officer)",
                 "St. John's Baptist Church", "Expected Time Delivery 10 minutes", "02/10/2016 to 10/30/2023"):
        assert hidden(text) == [], text


def test_boxes_are_drawn_at_the_right_scale():
    buf = io.BytesIO()
    Image.new("RGB", (200, 100), "white").save(buf, format="PNG")
    out = Image.open(io.BytesIO(redact_png(buf.getvalue(), [(10, 10, 20, 15)], scale=2, pad=0)))
    assert out.getpixel((30, 25)) == (20, 20, 20) and out.getpixel((60, 25)) == (255, 255, 255)
