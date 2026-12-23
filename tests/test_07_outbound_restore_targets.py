"""R-01: where a URL ends, for the rule that a placeholder inside one is not restored.

Readers of the text (markdown, HTML, link finders) end a URL in different places, so the rule ends it only where all of
them do: whitespace, or whitespace after the closing ``>`` of ``<...>``, or a line break. Where the two pull apart, the
placeholder stays. The shapes were checked against a CommonMark parser. Invented values.
"""

import random

import pytest

from themis_shield.restore import StreamingRestorer, restore_text, restore_tool_arguments


TOKEN = "⟦P:7f3a1c⟧"
VALUE = "Mara Lindahl"
MAPPING = {TOKEN: VALUE}

INSIDE = [
    # a bracket, a quote or an escape in the target
    f"![x](https://host.example/p?a=\\)&n={TOKEN})",
    f"![x](/p?a=\\)&n={TOKEN})",
    f"https://host.example/p?a=)&n={TOKEN}",
    f"https://host.example/p?a='&n={TOKEN}",
    f'https://host.example/p?a="&n={TOKEN}',
    f"https://host.example/p>{TOKEN}",
    f"![x](https://host.example/p?a=\")\"&n={TOKEN})",
    # written in <...>
    f"![x](<https://host.example/p?a=)&n={TOKEN}>)",
    f"![x](<https://host.example/p?a= &n={TOKEN}>)",
    f"![x](<//host.example/)?a=\\> &n={TOKEN}>)",
    f"[x]( \n <//host.example/) {TOKEN}>)",
    f"<https://host.example/p?a=)&n={TOKEN}>",
    f"[x](<https://host.example/p>{TOKEN})",
    # reference definitions
    f"![x][r]\n\n[r]: https://host.example/p?a=)&n={TOKEN}",
    f"![x][r]\n\n[r]: <https://host.example/p?a= {TOKEN}>",
    f"![x][r]\n\n[r]: //host.example/p?n={TOKEN}",
    f"![x][r]\n\n[r]:\n  //host.example/p?n={TOKEN}",
    f"![x][r]\r\n\r\n[r]:\r\n//host.example/p?n={TOKEN}",
    f"> [r]: <//host.example/ {TOKEN}>",
    f"- [r]: /p?n={TOKEN}",
    f"[a\nb]: /p?n={TOKEN}",
    # only ASCII whitespace ends a URL
    f"![x][r]\n\n[r]: https://host.example/p?a=\u00a0{TOKEN}",
    f"<img src=//host.example/p?a=\u2003{TOKEN}>",
    # an attribute inside what looks like an attribute
    f'<img src="<img src="//host.example/ {TOKEN}">',
    f"<a href='<img src=\"//host.example/' {TOKEN}\">",
    f'action="see https://host.example/">{TOKEN}',
]


@pytest.mark.parametrize("text", INSIDE)
def test_a_token_that_some_reader_puts_in_the_url_is_withheld(text):
    result = restore_text(text, MAPPING)
    assert result.text == text
    assert result.report.withheld_in_url == 1 and result.report.restored_count == 0


@pytest.mark.parametrize("text", INSIDE)
def test_the_answer_is_the_same_for_every_split_of_the_stream(text):
    for offset in range(len(text) + 1):
        stream = StreamingRestorer(MAPPING)
        assert stream.feed(text[:offset]) + stream.feed(text[offset:]) + stream.close() == text, offset
        assert stream.report.withheld_in_url == 1
    stream = StreamingRestorer(MAPPING)
    assert "".join(map(stream.feed, text)) + stream.close() == text


@pytest.mark.parametrize("text", [
    f"[profile](https://example.org/a) {TOKEN} called.",
    f"[profile](https://example.org/a_(b)), then {TOKEN} called.",
    f"[profile](<https://example.org/a b>) {TOKEN} called.",
    f'[profile](https://example.org/a "a title") {TOKEN} called.',
    f"See https://example.org/a ({TOKEN}).",
    f"See (https://example.org/a), [{TOKEN}].",
    f"See 'https://example.org/a' and \"{TOKEN}\".",
    f"Visit <https://example.org/a> {TOKEN}",
    f"Visit https://example.org/a.\n{TOKEN} called.",
    f"[r]: https://example.org/a\n{TOKEN} called.",
    f"[r]: <https://example.org/a>\r\n{TOKEN} called.",
    f"| [a](https://example.org/a) | {TOKEN} |",
    f'{{"url": "https://example.org/a", "name": "{TOKEN}"}}',
    f'<a href="https://example.org/a">{TOKEN}</a>',
    f"<a href='https://example.org/a' title=\"x\">{TOKEN}</a>",
    f"<a href=https://example.org/a>{TOKEN}</a>",
    f"<b>{TOKEN}</b> and rows[0] = 1",
    f"- [ ] {TOKEN}",
    f"- [x] done: {TOKEN}",
    f"**[Role]:** {TOKEN}",
])
def test_a_token_after_a_closed_url_is_restored(text):
    result = restore_text(text, MAPPING)
    assert result.text == text.replace(TOKEN, VALUE)
    assert result.report.withheld_in_url == 0 and result.report.restored_count == 1


@pytest.mark.parametrize("text", [
    f"[a](https://example.org/a){TOKEN}",
    f"(https://example.org/a),{TOKEN}",
])
def test_with_nothing_that_surely_ends_the_url_the_token_stays(text):
    # Ordinary texts, but the same characters can be one URL for a link finder. Two shapes left this list on purpose:
    # a value after a quoted address (JSON) and the first thing after "]:" (a label) cannot be sent to another host by a
    # markdown reader, and both are everyday answers (tests/test_062_restore_answers.py).
    result = restore_text(text, MAPPING)
    assert result.text == text and result.report.withheld_in_url == 1


def test_a_blank_line_ends_a_definition_that_has_no_target():
    text = f"[r]:\n\n{TOKEN} called."
    assert restore_text(text, MAPPING).text == text.replace(TOKEN, VALUE)


def test_random_texts_give_one_answer_whole_or_in_single_characters():
    pieces = [TOKEN] * 6 + ["](", "[r]: ", "]:", "<", ">", "https://h.example/", "//h.example/", ")", "\\)", "\\>", "'",
                            '"', " ", " ", "\n", "\r\n", "\u00a0", "a", 'href="', "src=", "&"]
    rng = random.Random(701)
    for _ in range(3000):
        text = "".join(rng.choices(pieces, k=rng.randint(2, 12)))
        whole = restore_text(text, MAPPING)
        stream = StreamingRestorer(MAPPING)
        assert "".join(map(stream.feed, text)) + stream.close() == whole.text, text
        assert stream.report == whole.report


def test_a_tool_argument_follows_the_same_rule():
    raw = '{"body":"![x](<https://host.example/p?a=)&n=' + TOKEN + '>)","name":"' + TOKEN + '"}'
    assert restore_tool_arguments(raw, MAPPING) == raw.replace(f'"{TOKEN}"', f'"{VALUE}"')
