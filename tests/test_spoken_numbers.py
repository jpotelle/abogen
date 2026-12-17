"""Check the actual text submitted to speech synthesis, before phonemization."""

import pytest

from abogen.domain.normalization import TTSContext
from abogen.kokoro_text_normalization import _normalize_dates
from abogen.word_substitution import apply_word_substitutions


@pytest.mark.parametrize("mode", ["off", "spacy"])
@pytest.mark.parametrize(
    ("source", "speech"),
    [
        ("123", "one hundred twenty-three"),
        ("123 and 456", "one hundred twenty-three and four hundred fifty-six"),
        ("1,123", "one thousand, one hundred twenty-three"),
        ("95.36", "ninety-five point thirty-six"),
        ("-95.05", "minus ninety-five point zero five"),
        ("0.50", "zero point fifty"),
        ("3.1415", "three point one four one five"),
        ("$5.25", "five dollars and twenty-five cents"),
        ("$123.36", "one hundred twenty-three dollars and thirty-six cents"),
        ("$1.01", "one dollar and one cent"),
        ("$0.05", "five cents"),
        ("$0.00", "zero dollars"),
        ("$1.00", "one dollar"),
        ("$1234.56", "one thousand, two hundred thirty-four dollars and fifty-six cents"),
        ("$1,234.56", "one thousand, two hundred thirty-four dollars and fifty-six cents"),
        ("£1.01", "one pound sterling and one penny"),
        ("€5.25", "five euros and twenty-five cents"),
        ("2023-01-01", "January first, twenty twenty-three"),
        ("2024/2/29", "February twenty-ninth, twenty twenty-four"),
        ("2024.12.31", "December thirty-first, twenty twenty-four"),
        ("12-31-2024", "December thirty-first, twenty twenty-four"),
        ("31/12/2024", "December thirty-first, twenty twenty-four"),
        ("31.12.1998", "December thirty-first, nineteen ninety-eight"),
        ("3/14/24", "March fourteenth, twenty twenty-four"),
        ("2023-02-29", "2023-02-29"),
        ("1/2 and 3-5", "one half and three to five"),
    ],
)
def test_spoken_numbers(source, speech, mode):
    context = TTSContext(normalization_overrides={"normalization_apostrophe_mode": mode})
    assert context.normalize(source) == speech + "."


@pytest.mark.parametrize("text", ["2024-04-31", "31/02/2024", "1.2.34", "127.0.0.1"])
def test_invalid_or_non_date(text):
    assert _normalize_dates(text, "en") == text


def test_substitution_option_preserves_compound_values_and_timestamps():
    text = "<<CHAPTER_MARKER:123>>At 12:34:56, 123 items cost $5.25 on 2023-01-01. Score 95.36."
    assert apply_word_substitutions(text, "", replace_numerals=True) == (
        "<<CHAPTER_MARKER:123>>At 12:34:56, one hundred twenty-three items cost "
        "five dollars and twenty-five cents on January first, twenty twenty-three. "
        "Score ninety-five point thirty-six."
    )


def test_number_and_currency_options_are_independent():
    context = TTSContext(normalization_overrides={"normalization_numbers": False})
    assert context.normalize("123 and 95.36 on 2023-01-01 cost $5.25.") == (
        "123 and 95.36 on 2023-01-01 cost five dollars and twenty-five cents."
    )


@pytest.mark.parametrize("level", ["sentence", "paragraph"])
def test_epub_display_and_speech_are_separate(level):
    from abogen.chunking import chunk_text

    source = "On 2023-01-01, 123 apples cost $5.25. I scored 95.36."
    chunks = chunk_text(chapter_index=0, chapter_title="", text=source, level=level)
    assert "".join(c["original_text"] for c in chunks) == source
    assert "".join(c["display_text"] for c in chunks) == source
    context = TTSContext()
    assert " ".join(context.normalize(c["normalized_text"]) for c in chunks) == (
        "On January first, twenty twenty-three, one hundred twenty-three apples "
        "cost five dollars and twenty-five cents. I scored ninety-five point thirty-six."
    )
