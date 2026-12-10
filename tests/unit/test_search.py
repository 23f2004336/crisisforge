"""Phrase location on synthetic word boxes (no PDF needed)."""

import pytest

from crisisforge_core.ingest.pdf import Word
from crisisforge_core.ingest.search import find_phrase, line_rects, tokens_of


def layout(*lines: str, line_height=12.0, char_w=6.0) -> list[Word]:
    """Words laid out left-to-right on successive lines, so geometry is predictable."""
    words, idx = [], 0
    for row, line in enumerate(lines):
        x = 72.0
        for text in line.split():
            width = char_w * len(text)
            words.append(Word(idx, text, x, 100 + row * 20, x + width, 100 + row * 20 + line_height))
            x += width + char_w
            idx += 1
    return words


def test_single_line_match_gives_one_box_around_exactly_those_words():
    words = layout("Close roads; Poss Road and Evers Road.")
    [m] = find_phrase(words, "Poss Road and Evers")
    assert m.text == "Poss Road and Evers"
    assert len(m.rects) == 1
    first, last = words[2], words[5]
    assert (m.rects[0].x0, m.rects[0].x1) == (first.x0, last.x1)
    assert (m.rects[0].top, m.rects[0].bottom) == (first.top, first.bottom)


def test_phrase_wrapping_onto_next_line_gives_two_boxes():
    words = layout("stage at DPS office and NISD", "business office on Evers")
    [m] = find_phrase(words, "NISD business office on Evers")
    assert len(m.rects) == 2
    assert m.rects[0].top < m.rects[1].top


def test_case_punctuation_and_curly_apostrophes_are_ignored():
    words = layout("St. John’s Baptist Church are the shelters")
    assert find_phrase(words, "st john's BAPTIST church")
    assert find_phrase(words, "st johns baptist church")


def test_a_paraphrase_is_not_a_match():
    words = layout("Close roads; Poss Road and Evers Road.")
    assert find_phrase(words, "Evers Road and Poss Road") == []
    assert find_phrase(words, "Close the roads") == []


def test_a_partial_word_is_not_a_match():
    assert find_phrase(layout("stage at DPS office"), "stag at") == []


def test_repeated_phrase_is_found_each_time_without_overlap():
    words = layout("Poss Road Poss Road Poss Road")
    assert len(find_phrase(words, "Poss Road")) == 3
    assert len(find_phrase(words, "Poss Road", limit=2)) == 2


def test_hyphenated_words_match_with_or_without_the_hyphen():
    words = layout("Church of Latter-Day Saints")
    assert find_phrase(words, "Latter Day Saints")
    assert find_phrase(words, "latter-day")


@pytest.mark.parametrize("phrase", ["", "   ", "!!! ... ;;;"])
def test_phrase_without_letters_or_digits_is_rejected(phrase):
    with pytest.raises(ValueError):
        find_phrase(layout("anything"), phrase)


def test_unicode_letters_are_tokens_not_dropped():
    assert tokens_of("Évers Road, 78238") == ["évers", "road", "78238"]
    assert find_phrase(layout("Calle Évers"), "calle évers")


def test_line_rects_groups_by_vertical_position():
    rects = line_rects(layout("a b", "c d"))
    assert len(rects) == 2
