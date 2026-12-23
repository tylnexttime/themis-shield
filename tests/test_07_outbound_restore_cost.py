"""Restoring a complete text costs time in proportion to its length, and gives the answer streaming gives.

Each character used to copy and lower-case all the text after it: 100,000 characters took seconds, and a hook displays
up to a million. The length of the text is chosen by whoever writes the reply. Invented values.
"""

import random
import time

import pytest

from themis_shield.restore import StreamingRestorationError, StreamingRestorer, restore_text


TOKEN = "⟦P:7f3a1c⟧"
MAPPING = {TOKEN: "Mara Lindahl"}

LONG = {
    "plain text": lambda n: "a " * (n // 2),
    "with a bracket": lambda n: "⟦e⟧ " + "a " * (n // 2),
    "brackets that close far away": lambda n: ("⟦" + "x" * 90 + "⟧") * (n // 92),
    "a bracket that never closes": lambda n: "⟦" + "x" * n,
    "long digit runs": lambda n: ("P:" + "a" * 90 + " ") * (n // 93),
    "backslashes": lambda n: "\\" * n,
    "placeholders": lambda n: (TOKEN + " ") * (n // 11),
}


@pytest.mark.parametrize("shape", sorted(LONG))
def test_cost_grows_with_the_length_not_its_square(shape):
    def seconds(length):
        text, best = LONG[shape](length), float("inf")
        for _ in range(3):
            began = time.perf_counter()
            restore_text(text, MAPPING)
            best = min(best, time.perf_counter() - began)
        return best

    # Ten times the text: ten times the time, with room for a busy machine; the square would be a hundred times.
    assert seconds(200_000) < 40 * max(seconds(20_000), 0.002)


PIECES = [TOKEN, "⟦", "⟧", "⟦⟦", "⟧⟧", "\\", "\\\\", "\\⟦", "\\⟧", "\\u27e6", "\\U27E7", "P:7f3a1c", "p:", "P:::", "P",
          ":", "7f3a1c", "ab" * 40, "x" * 70, " " * 5, " ", "\n", "a", "é", "https://h.example/", ")", "]("]


def test_a_complete_text_and_a_stream_give_one_answer():
    rng = random.Random(77)
    compared = 0
    for _ in range(4000):
        text = "".join(rng.choices(PIECES, k=rng.randint(1, 10)))
        stream = StreamingRestorer(MAPPING)
        try:
            streamed = "".join(map(stream.feed, text)) + stream.close()
        except StreamingRestorationError:
            continue  # a bracket longer than the stream holds back, or one never closed
        compared += 1
        whole = restore_text(text, MAPPING)
        assert whole.text == streamed and whole.report == stream.report, text
    assert compared > 1500


@pytest.mark.parametrize("filler", ["x" * 58, "x" * 59, "x" * 60, "x" * 61, "x" * 62, "x" * 63, "x" * 64, "x" * 200])
def test_a_bracket_that_closes_far_away_stays_as_written_and_the_next_token_is_restored(filler):
    text = f"⟦{filler}⟧ {TOKEN} ⟦{filler}\\u27e7{TOKEN}"
    result = restore_text(text, MAPPING)
    assert result.text == text.replace(TOKEN, "Mara Lindahl") and result.report.restored_count == 2


def test_a_letter_that_grows_in_lower_case_does_not_move_the_end_of_a_bracket():
    result = restore_text(f"⟦{'İ' * 9}⟧{TOKEN}", MAPPING)
    assert result.text == f"⟦{'İ' * 9}⟧Mara Lindahl"
