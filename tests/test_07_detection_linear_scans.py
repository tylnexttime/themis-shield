"""Five text scans that took time quadratic in the text now take linear time and find exactly the same.

The patterns as they were in 0.6.1 are kept here as the reference. A text built to be slow stopped the whole gate for
minutes: the expression engine holds the interpreter lock, so neither the detection deadline nor another request ran.
"""

from __future__ import annotations

import json
from pathlib import Path
import random
import re
import time

import pytest

from themis_shield.detectors import markings, rules
from themis_shield.detectors.markings import detect_markings, load_marking_profile

OLD_EMAIL = re.compile(
    r"(?<![\w.+@-])[\w.!#$%&'*+/=?^`{|}~-]+@"
    r"(?:[A-Za-z0-9](?:[A-Za-z0-9-]*[A-Za-z0-9])?\.)+"
    r"[A-Za-z]{2,63}(?![\w@-])"
)
OLD_URL = re.compile(
    r"(?i)(?<![\w@])(?:https?://[^\s<>\"']+|"
    r"(?:www\.)?(?:linkedin\.com/in|facebook\.com|instagram\.com|"
    r"github\.com|tiktok\.com|youtube\.com)/[^\s<>\"']+|"
    r"[A-Za-z0-9-]+\.(?:wordpress|blogspot)\.com(?:/[^\s<>\"']*)?)"
)
OLD_ASSIGNMENT = re.compile(
    r"""(?ix)
    (?<!\w)["']?
    (?:[a-z0-9]+[_-])*
    (?:password|passwd|pwd|pin|secret|token|api[_-]?key|access[_-]?key)
    ["']?\s*[:=]\s*
    (?:"(?P<double>[^"\r\n]+)"|'(?P<single>[^'\r\n]+)'|
        (?P<bare>[^\s,;)\]}]+))
    """
)
OLD_QUOTES = re.compile(r'''"[^"\r\n\f]*"|'[^'\r\n\f]*'|“[^”\r\n\f]*”|‘[^’\r\n\f]*’''')
CASES = Path(__file__).resolve().parent.parent / "eval" / "cases"


def corpus():
    for path in sorted(CASES.glob("*.jsonl")):
        for line in path.read_text(encoding="utf-8").splitlines():
            if line.strip():
                yield json.loads(line)["text"]


def random_texts(pieces, count, seed):
    draw = random.Random(seed)
    for _ in range(count):
        yield "".join(draw.choice(pieces) for _ in range(draw.randint(1, 24)))


def values(pattern, text):
    """What the rule uses of each assignment: which kind of value, and where it stands."""
    return [next((name, match.span(name)) for name in ("double", "single", "bare") if match.group(name) is not None)
            for match in pattern.finditer(text)]


EMAIL_PIECES = ["a", "b1", "!", ".", "+", "-", "_", "@", "@", "x.org", "ex.com", " ", "|", "é", "a-", "-b.net", "'", "\n"]
URL_PIECES = ["a", "-", "b-", "_", "@", ".", ".wordpress.com", ".BLOGSPOT.com", "https://", "www.", "github.com/", "/", "x",
              " ", '"', "é", "\u017f", "linkedin.com/in/", ">", "\n"]
SECRET_PIECES = ["pin", "password", "token", "api_key", "api-key", "accesskey", "secret", "a", "Z9", "_", "-", "_", "-",
                 "=", ":", " ", '"', "'", "é", ")", ",", "\n", "ſ"]
MARK_PIECES = ['"', "'", "“", "”", "‘", "’", "a", " ", "SECRET", "\n", "\r\n", "\f", "[SEC=", "]", "[ SEC =", "Page 1 of 2"]


def test_email_matches_are_the_same():
    for text in [*corpus(), *random_texts(EMAIL_PIECES, 30_000, 1)]:
        assert [m.span() for m in rules.EMAIL.finditer(text)] == [m.span() for m in OLD_EMAIL.finditer(text)], text[:200]


def test_address_matches_are_the_same():
    for text in [*corpus(), *random_texts(URL_PIECES, 30_000, 5)]:
        assert [m.span() for m in rules.URL.finditer(text)] == [m.span() for m in OLD_URL.finditer(text)], text[:200]


def test_secret_assignment_values_are_the_same():
    for text in [*corpus(), *random_texts(SECRET_PIECES, 30_000, 2)]:
        assert values(rules.SECRET_ASSIGNMENT, text) == values(OLD_ASSIGNMENT, text), text[:200]


@pytest.mark.parametrize("name", ["generic", "au-pspf"])
def test_quoted_and_tagged_stretches_are_the_same(name):
    profile = load_marking_profile(name)
    for text in [*corpus(), *random_texts(MARK_PIECES, 15_000, 3)]:
        lines = markings._lines(text)
        inside = [(line.start, line.end) for line in lines]
        old = [m.span() for m in OLD_QUOTES.finditer(text) if any(a <= m.start() and m.end() <= b for a, b in inside)]
        assert list(markings._quoted_spans(text, lines)) == old, text[:200]
        for pattern in profile._metadata:
            if pattern.pattern.startswith(r"\["):
                assert [*markings._metadata_spans(pattern, text, lines)] == [m.span(1) for m in pattern.finditer(text)
                                                                             if any(a <= m.start() and m.end() <= b
                                                                                    for a, b in inside)], text[:200]


def test_span_cover_is_containment_in_one_span():
    draw = random.Random(4)
    for _ in range(3_000):
        cuts = sorted(draw.sample(range(60), 8))
        spans = tuple(zip(cuts[::2], cuts[1::2]))
        a = draw.randrange(60)
        b = a + draw.randrange(1, 12)
        assert markings._Spans(spans).cover(a, b) == any(x <= a and b <= y for x, y in spans)
    assert not markings._Spans(()).cover(0, 1)


HOSTILE = {
    "a-a-a": "a-" * 100_000, "a_a_a": "a_" * 100_000, "a!a!a": "a!" * 100_000, "|a|a": "|a" * 100_000,
    "@a@a": "@a" * 100_000, "opening quotes": "“" * 200_000, "apostrophes": "‘a " * 66_000, "[SEC=": "[SEC=" * 40_000,
    "quoted markings": "“SECRET” " * 22_000, "blog hosts": "a.wordpress.co " * 13_000,
    "blog runs": "a-" * 50_000 + ".wordpress.com", "tagged markings": "[SEC=SECRET] " * 15_000,
}


@pytest.mark.parametrize("shape", HOSTILE)
def test_a_text_at_the_request_limit_is_read_in_seconds(shape):
    """In 0.6.1 most of these took from half a minute to ten minutes. The bound is loose on purpose: a slow machine
    must not turn it red, and a return of the old cost misses it by far."""
    rules.set_rule_packs(["core", "au", "intl"])
    started = time.process_time()
    rules.RulesDetector().detect(HOSTILE[shape])
    for name in ("generic", "au-pspf"):
        detect_markings(HOSTILE[shape], load_marking_profile(name))
    assert time.process_time() - started < 20
