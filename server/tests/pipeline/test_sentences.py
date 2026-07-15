import pytest

from app.pipeline.sentences import _SENTENCE_ENDINGS, SentenceAccumulator


@pytest.mark.parametrize("ending", list(_SENTENCE_ENDINGS))
def test_closes_on_each_sentence_ending(ending):
    acc = SentenceAccumulator(min_chars=1)

    out = acc.push(f"A{ending}")

    # a frase fechada passa por .strip(); "\n" some, a pontuação visível fica.
    assert out == [f"A{ending}".strip()]


def test_does_not_slice_short_abbreviation_before_min_chars():
    acc = SentenceAccumulator(min_chars=5)

    out = acc.push("Hi. Bye.")

    # o primeiro "." (posição 3) fica abaixo de min_chars=5 e não fecha frase;
    # só o "." final (posição 8) fecha, levando o "Hi." junto.
    assert out == ["Hi. Bye."]


def test_default_min_chars_does_not_slice_real_abbreviation():
    acc = SentenceAccumulator()  # min_chars default = 12

    out = acc.push("Dr. Smith chegou.")

    assert out == ["Dr. Smith chegou."]


def test_multiple_complete_sentences_in_single_push():
    acc = SentenceAccumulator(min_chars=1)

    out = acc.push("A. B! C?")

    assert out == ["A.", "B!", "C?"]


def test_accumulates_across_partial_pushes_before_closing():
    acc = SentenceAccumulator(min_chars=5)

    assert acc.push("Hel") == []
    assert acc.push("lo") == []
    assert acc.push(".") == ["Hello."]


def test_flush_returns_leftover_text_not_terminated_by_punctuation():
    acc = SentenceAccumulator(min_chars=1)
    acc.push("resto sem pontuacao final")

    assert acc.flush() == "resto sem pontuacao final"


def test_flush_returns_none_when_buffer_is_empty():
    acc = SentenceAccumulator()

    assert acc.flush() is None


def test_flush_returns_none_when_buffer_is_only_whitespace():
    acc = SentenceAccumulator(min_chars=1)
    acc.push("   ")

    assert acc.flush() is None
