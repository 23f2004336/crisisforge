"""Locate a phrase on a page and return where it is, as highlight rectangles.

This is the primitive behind quote verification: an extracted assumption is only accepted if its quote
can be found on the page it cites (milestone 2, "Gate 2"). Matching is exact at the *token* level (case,
punctuation, curly quotes and line breaks are ignored) so it cannot be satisfied by a paraphrase.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

from crisisforge_core.ingest.pdf import Word

_TOKEN = re.compile(r"[^\W_]+")  # runs of letters/digits in any script; underscores and punctuation split


def tokens_of(text: str) -> list[str]:
    """Normalise to comparable tokens: case-folded, apostrophes removed (John's -> johns), punctuation split."""
    folded = text.casefold().replace("’", "'").replace("‘", "'").replace("'", "")
    return _TOKEN.findall(folded)


@dataclass(frozen=True)
class Rect:
    x0: float
    top: float
    x1: float
    bottom: float


@dataclass(frozen=True)
class Match:
    page_no: int
    start_word: int
    end_word: int  # inclusive
    text: str  # the page's own words, as printed
    rects: tuple[Rect, ...]  # one box per printed line the phrase touches


def line_rects(words: list[Word]) -> tuple[Rect, ...]:
    """Union the boxes of consecutive words that sit on the same printed line."""
    groups: list[list[Word]] = []
    for word in words:
        centre = (word.top + word.bottom) / 2
        if groups:
            first = groups[-1][0]
            if abs(centre - (first.top + first.bottom) / 2) <= 0.6 * (first.bottom - first.top):
                groups[-1].append(word)
                continue
        groups.append([word])
    return tuple(Rect(min(w.x0 for w in g), min(w.top for w in g), max(w.x1 for w in g), max(w.bottom for w in g))
                 for g in groups)


def find_phrase(words: list[Word], phrase: str, page_no: int = 0, limit: int = 50) -> list[Match]:
    """All non-overlapping occurrences of ``phrase`` among a page's words, in reading order."""
    query = tokens_of(phrase)
    if not query:
        raise ValueError("the phrase contains no letters or digits")
    flat: list[tuple[str, int]] = [(tok, w.idx) for w in words for tok in tokens_of(w.text)]
    by_idx = {w.idx: w for w in words}
    needed, matches, i = len(query), [], 0
    while i + needed <= len(flat) and len(matches) < limit:
        if [tok for tok, _ in flat[i:i + needed]] == query:
            first, last = flat[i][1], flat[i + needed - 1][1]
            span = [by_idx[k] for k in sorted(by_idx) if first <= k <= last]
            matches.append(Match(page_no, first, last, " ".join(w.text for w in span), line_rects(span)))
            i += needed
        else:
            i += 1
    return matches
