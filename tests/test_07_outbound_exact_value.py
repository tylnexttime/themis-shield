"""DD-23, outbound part: the exact-value check holds when the text spells an original another way.

The check is the last one before bytes leave. It compared NFKC, case and whitespace only, so an original written with an
invisible character, escaped by ``escape_literals`` or escaped as JSON inside a text went past it. Every value here is
invented. The added comparisons may only refuse more: the present ones run unchanged, and placeholders are never the
reason of an added refusal.
"""

import json
import random
import unicodedata

import pytest

from themis_shield.cloud.openai_compat import canonical, verify_json
from themis_shield.normalise import DEFAULT_IGNORABLE_RANGES, canonical_form
from themis_shield.placeholders import TokenAllocator, escape_literals
from themis_shield.substitute import (
    KnownOriginals, OriginalLeakError, SpanFinding, _normalised, substitute, verify_no_originals,
)


NAME = "Mara Lindahl"
ACCENTED = "José Núñez"
ZWSP, SOFT_HYPHEN, JOINER, TAG, FILLER = "\u200b", "\u00ad", "\u034f", "\U000e0041", "\u3164"


def body(text):
    return canonical({"messages": [{"role": "tool", "content": text}]})


UNSEEN = {
    "zero-width space in the text": (NAME, f"Ma{ZWSP}ra Lindahl"),
    "soft hyphen in the text": (NAME, f"Mara Lin{SOFT_HYPHEN}dahl"),
    "tag character in the text": (NAME, f"Mara{TAG} Lindahl"),
    "zero-width space in the original": (f"Ma{ZWSP}ra Lindahl", NAME),
    "zero-width space instead of the space": (NAME, f"Mara{ZWSP}Lindahl"),
    "blank-looking filler instead of the space": (NAME, f"Mara{FILLER}Lindahl"),
    "decomposed, the mark held off by a joiner": (ACCENTED, f"Jose{JOINER}\u0301 Núñez"),
    "upper case that composes differently": ("Μα\u0390ου", "Μα\u0390ου".upper()),
    "class letter and colon, escaped": ("I:4455 7788", escape_literals("ref I:4455 7788 on file")),
    "IPv6 address, escaped": ("2001:db8::a:c001", escape_literals("host 2001:db8::a:c001 is hers")),
    "white brackets, escaped": ("Flat ⟦5⟧ Mill Lane", escape_literals("at Flat ⟦5⟧ Mill Lane, Exampleton")),
    "placeholder-shaped original, escaped": ("⟦P:7f3a1c⟧ Lindahl", escape_literals("dear ⟦P:7f3a1c⟧ Lindahl")),
    "backslash in JSON inside the text": ("DOMAIN\\mlindahl", json.dumps({"user": "DOMAIN\\mlindahl"})),
    "ASCII-only JSON inside the text": (ACCENTED, json.dumps({"name": ACCENTED})),
    "surrogate pair in JSON inside the text": ("𠮷田 太郎", json.dumps({"name": "𠮷田 太郎"})),
    "quotation marks in JSON inside the text": ('Mara "Mim" Lindahl', json.dumps({"name": 'Mara "Mim" Lindahl'})),
    "line break in JSON inside the text": ("12 Mill Lane\nExampleton", json.dumps("12 Mill Lane\nExampleton")),
    "JSON inside JSON": (ACCENTED, json.dumps(json.dumps({"name": ACCENTED}))),
    "original found in JSON, then plain": (json.dumps(ACCENTED)[1:-1], f"write to {ACCENTED} today"),
    "escaped apostrophe in code": ("Orla O'Example", "name = 'Orla O\\'Example'"),
}


@pytest.mark.parametrize("case", sorted(UNSEEN))
def test_an_original_spelled_another_way_is_refused(case):
    original, text = UNSEEN[case]
    with pytest.raises(OriginalLeakError):
        verify_no_originals(text, [original])
    with pytest.raises(OriginalLeakError):
        verify_json(body(text), (original,))


def test_every_default_ignorable_range_is_seen_through():
    for low, high in DEFAULT_IGNORABLE_RANGES:
        for point in {low, high}:
            with pytest.raises(OriginalLeakError):
                verify_no_originals(f"Dear Ma{chr(point)}ra Lindahl,", [NAME])


def test_a_fragment_of_tool_arguments_is_read_unescaped():
    # A reply's argument deltas are JSON cut anywhere, so they cannot be parsed; the check must still read them.
    fragment = '{"user":"DOMAIN\\\\mlinda'
    raw = canonical({"choices": [{"delta": {"tool_calls": [{"function": {"arguments": fragment}}]}}]})
    with pytest.raises(OriginalLeakError):
        verify_json(raw, ("DOMAIN\\mlinda",), decode_arguments=False)


def test_a_json_number_is_compared_with_the_canonical_original():
    raw = canonical({"arguments": '{"account":123456782}'})
    with pytest.raises(OriginalLeakError):
        verify_json(raw, (f"123{ZWSP}456{ZWSP}782",))


def test_a_value_at_the_end_of_one_text_is_not_joined_to_the_next():
    raw = canonical({"messages": [{"role": "user", "content": "Mara"}, {"role": "user", "content": "Lindahl"}]})
    assert verify_json(raw, (NAME, f"Ma{ZWSP}ra Lindahl")) is True


def test_composition_alone_was_already_seen_and_still_is():
    decomposed = unicodedata.normalize("NFD", ACCENTED)
    for original, text in ((ACCENTED, decomposed), (decomposed, ACCENTED)):
        with pytest.raises(OriginalLeakError):
            verify_no_originals(text, [original])


# ---------------------------------------------------------------------------------------------------------------------
# Only more, never less


ALPHABET = ["a", "B", "é", "e\u0301", " ", "\n", "\u00a0", ZWSP, "\\", '"', "/", "n", "u00e9", ":", ":::", "⟦", "⟧", "P",
            "7f3a1c", "ß", "ﬁ", "Ａ", "\0", "\u0390", "İ"]


def present(text, original):
    """The comparison of 0.6.1, kept here so that a later change of the check is measured against it."""
    wanted = _normalised(original)
    return bool(wanted) and wanted in _normalised(text)


def test_whatever_the_present_comparison_refuses_is_still_refused():
    rng = random.Random(2307)
    compared = 0
    for _ in range(6000):
        text = "".join(rng.choices(ALPHABET, k=rng.randint(1, 24)))
        start = rng.randrange(len(text))
        original = text[start:start + rng.randint(1, 8)]
        if rng.random() < 0.3:
            original = "".join(rng.choices(ALPHABET, k=rng.randint(1, 3)))
        if not present(text, original):
            continue
        compared += 1
        with pytest.raises(OriginalLeakError):
            verify_no_originals(text, [original])
        with pytest.raises(OriginalLeakError):
            verify_json(body(text), (original,))
    assert compared > 3000


def test_an_original_left_in_escaped_text_is_always_refused():
    rng = random.Random(2308)
    compared = 0
    for _ in range(8000):
        text = "".join(rng.choices(ALPHABET, k=rng.randint(3, 24)))
        start = rng.randrange(len(text))
        original = text[start:start + rng.randint(4, 12)]
        wanted = canonical_form(original)
        if wanted not in canonical_form(text) or sum(map(str.isalnum, wanted)) < 4:
            continue  # the cut took a letter from its combining mark, or it is too short for the added readings
        compared += 1
        with pytest.raises(OriginalLeakError):
            verify_no_originals(escape_literals(text), [original])
    assert compared > 3000


# ---------------------------------------------------------------------------------------------------------------------
# No added refusal


def allocator(*identifiers):
    values = iter(identifiers)
    return TokenAllocator("synthetic", id_factory=lambda: next(values))


def test_a_placeholder_is_never_the_reason_of_an_added_refusal():
    text = "Mara Lindahl met Ravi Example."
    result = substitute(
        text, [SpanFinding(0, 12, "PERSON"), SpanFinding(17, 29, "PERSON")], allocator("7f3a1c", "ab12cd"),
    )
    # Written with an invisible character, these are not in the text by the present comparison. Without it they are
    # inside the placeholders only: their class letter, their digits, or a delimiter.
    for piece in ("7f3a1c", "P:7f3", "ab12cd", "f3", "P", "⟦P", "1c⟧"):
        hidden = piece[:1] + ZWSP + piece[1:]
        assert verify_no_originals(result.tokenised_text, [hidden]) is True
        assert verify_json(body(result.tokenised_text), (hidden,)) is True


def test_an_original_that_holds_a_whole_placeholder_is_still_found():
    # A later pass of the hooks can cover text that already holds a placeholder.
    original = "⟦P:7f3a1c⟧ lives at 5 Mill Lane"
    with pytest.raises(OriginalLeakError):
        verify_no_originals(f"Note: ⟦P:7f3a1c⟧ li{ZWSP}ves at 5 Mill Lane.", [original])


@pytest.mark.parametrize("text", [
    "Team update \U0001f469\u200d\U0001f4bb: the build is green.\nThanks \u2764\ufe0f",
    "می\u200cخواهم این گزارش را بخوانم",
    'path = "C:\\\\new\\\\table"  # std::vector<P::Q>, ::1, ratio 3:4',
    json.dumps({"note": "Grüße aus Köln", "path": "C:\\temp\\x"}),
    escape_literals("semantics ⟦e⟧ and \\⟦x and D:12"),
])
def test_ordinary_text_with_the_same_devices_passes(text):
    known = (NAME, ACCENTED, "DOMAIN\\mlindahl", "2001:db8::a:c001", "0491 570 156", "12 Mill Lane\nExampleton")
    assert verify_no_originals(text, known) is True
    assert verify_json(body(text), known) is True


def test_empty_and_invisible_originals_refuse_nothing():
    assert verify_no_originals("any text", ["", " \n", ZWSP, ZWSP + SOFT_HYPHEN, "\\n"]) is True


# ---------------------------------------------------------------------------------------------------------------------
# The prepared form


def test_prepared_originals_give_the_same_answer_and_show_no_value():
    known = KnownOriginals([NAME, ACCENTED])
    assert "Mara" not in repr(known) and "Mara" not in str(known)
    with pytest.raises(OriginalLeakError) as caught:
        verify_json(body(f"Ma{ZWSP}ra Lindahl"), known)
    assert "Mara" not in str(caught.value)
    assert verify_json(body("nothing here"), known) is True


def test_a_value_that_is_not_text_is_refused_before_any_comparison():
    with pytest.raises(TypeError, match="original values must be text"):
        verify_no_originals("text", [NAME, 5])


@pytest.mark.parametrize("text", ["Straße", "ΜΑ\u0390ΟΥ", "\u1fb4\u03b4\u03b7\u03c2", ACCENTED, "ﬁnd Ａ１ ⅷ", "\u01f0 \u0149"])
def test_canonical_form_does_not_depend_on_composition_or_case(text):
    wanted = canonical_form(text)
    assert canonical_form(wanted) == wanted
    for form in ("NFC", "NFD", "NFKC", "NFKD"):
        assert canonical_form(unicodedata.normalize(form, text)) == wanted
    assert canonical_form(ZWSP.join(text)) == wanted
