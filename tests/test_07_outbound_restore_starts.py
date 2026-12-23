"""R-01: two more ways a URL starts without a scheme: ``//host`` and ``www.``.

A browser completes ``//host`` with the page's scheme wherever a URL is read (``srcset``, ``poster``, CSS ``url(...)``),
and link finders make a link of both in plain text. Invented values.
"""

import pytest

from themis_shield.restore import StreamingRestorer, restore_text


TOKEN = "⟦P:7f3a1c⟧"
MAPPING = {TOKEN: "Mara Lindahl"}

INSIDE = [
    f"see //host.example/?n={TOKEN}",
    f"//{TOKEN}.host.example/",
    f'<img srcset="//host.example/?n={TOKEN} 1x">',
    f'<video poster="//host.example/?n={TOKEN}">',
    f"<p style=\"background:url(//host.example/?n={TOKEN})\">",
    f'<button formaction="//host.example/{TOKEN}">',
    f"see www.host.example/?n={TOKEN}",
    f"WWW.host.example/{TOKEN}",
    f"(www.{TOKEN}.example)",
    f"<//host.example/ {TOKEN}>",
]


@pytest.mark.parametrize("text", INSIDE)
def test_a_token_after_the_start_is_withheld_for_every_split(text):
    assert restore_text(text, MAPPING).text == text
    for offset in range(len(text) + 1):
        stream = StreamingRestorer(MAPPING)
        assert stream.feed(text[:offset]) + stream.feed(text[offset:]) + stream.close() == text
        assert stream.report.withheld_in_url == 1


@pytest.mark.parametrize("text", [
    f"x = 1  // {TOKEN} wrote this",
    f"//note: {TOKEN}",
    f"a and/or {TOKEN}",
    f"www. {TOKEN}",
    f"see www.host.example {TOKEN}",
    f"awww.{TOKEN}",
    f"docs/{TOKEN}.txt",
    f'<a href="//host.example/a">{TOKEN}</a>',
])
def test_ordinary_text_with_the_same_characters_is_restored(text):
    assert restore_text(text, MAPPING).text == text.replace(TOKEN, "Mara Lindahl")
