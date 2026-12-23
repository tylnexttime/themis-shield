"""`themis vet` checks a JSON, XML or HTML file in its own spelling and as a person reads it: a value behind an escape
("\\u5f20", "&eacute;", "\\n" before a number) is found, replaced where it stands, and the file stays a file of its kind.
Every value is invented."""

from __future__ import annotations

import html
import json
import random
from dataclasses import replace
from xml.etree import ElementTree

import pytest

from themis_shield.formats.spelling import MAX_ESCAPES, MAX_PASSES, read_escapes, readings
from themis_shield.vault import InMemoryVault
from themis_shield.vetting import ReleaseInfo, read_release, vet_release

from router_fakes import NOW, Finders, harness

RELEASE = ReleaseInfo("DA-0042", "synthetic-roster", "R-2026-11-01", "Summarise roster coverage", "cloud-deidentified")
NAMES = ("Mara Lindahl", "张伟", "Łucja Wąsowska", "Renée Müller", "Siobhán O'Hara", "0491 570 156", "22/02/1978",
         "nguyễn.thảo", "tomáš.novák", 'Mereana "Merri" Tipene', "Tom & Mara Lindahl")


class Reads(Finders):
    """Finds every invented value that stands in the text in plain letters, as a word of its own."""

    def chat_json(self, model_role, messages, schema, max_tokens):
        text = "\n".join(message["content"] for message in messages).replace("\u00a0", " ")
        found = [name for name in NAMES for at in [text.find(name)]
                 if at >= 0 and not (at and text[at - 1].isalnum() and text[at - 1].isascii())]
        return {"entities": [{"label": "PHONE" if name[0].isdigit() else "PERSON", "value": name} for name in found]}


def _vet(tmp_path, files, out="out"):
    folder = tmp_path / f"in-{out}"
    folder.mkdir()
    for name, text in files.items():
        (folder / name).write_bytes(text if isinstance(text, bytes) else text.encode("utf-8"))
    (tmp_path / f"h-{out}").mkdir()
    h = harness(tmp_path / f"h-{out}")
    h.router.targets = replace(h.router.targets, llm_client=Reads())
    vault = InMemoryVault(clock=lambda: NOW)
    record = vet_release(h.router, read_release(folder), RELEASE, tmp_path / out, now=NOW, codebook_vault=vault)
    released = {path.stem[-4:]: path.read_text(encoding="utf-8") for path in (tmp_path / out / "release").glob("*")}
    return record["part3_run"]["documents"], released


def _json(value) -> str:
    return " | ".join(str(item) for item in json.loads(value).values())


def _page(value) -> str:
    return html.unescape(value).replace("\u00a0", " ")


CASES = {
    "json as Python writes it": ("a.json", json.dumps({"a": "Timetable", "name": "张伟", "b": "Łucja Wąsowska"}), _json),
    "json lines": ("a.jsonl", json.dumps({"name": "Renée Müller"}) + "\n", _json),
    "a page": ("a.html", "<p>Timetable</p><p>Ren&eacute;e M&uuml;ller</p>", _page),
    "a page, no semicolon": ("a.htm", "<p>Ren&eacutee M&uumlller</p>", _page),
    "xml character codes": ("a.xml", "<a><n>&#24352;&#x4F1F;</n></a>",
                            lambda text: "".join(ElementTree.fromstring(text).itertext())),
    "a number after a line break": ("a.json", json.dumps({"note": "Call\n0491 570 156"}), _json),
    "no-break spaces": ("a.html", "<p>Call 0491&nbsp;570&nbsp;156</p>", _page),
    "slashes as PHP writes them": ("a.json", '{"born": "22\\/02\\/1978"}', _json),
    "the apostrophe as .NET writes it": ("a.json", '{"name": "Siobh\\u00E1n O\\u0027Hara"}', _json),
    "json in json": ("a.json", json.dumps({"x": json.dumps({"name": "张伟"})}), lambda text: _json(json.loads(text)["x"])),
    "a page in json": ("a.json", json.dumps({"x": "<b>Ren&eacute;e M&uuml;ller</b>"}), lambda text: _page(_json(text))),
    "yaml": ("a.yaml", 'name: "Ren\\xE9e M\\xFCller"\nother: "\\u5F20\\u4F1F"\n', lambda text: text),
    "a path as git prints it": ("a.log", 'new file: "Ren\\303\\251e M\\303\\274ller.docx"', lambda text: text),
    "an address": ("a.md", "[page](people/Mara%20Lindahl.html)", lambda text: text.replace("%20", " ")),
    # the name is there after one layer; the next takes its first letter for a line break
    "a Windows folder": ("a.json", json.dumps({"path": "C:\\Users\\nguyễn.thảo\\Documents"}), _json),
    "a domain account": ("a.json", json.dumps({"by": "CORP\\tomáš.novák"}), _json),
    "a domain account on a page": ("a.html", "<p>CORP\\tom&aacute;&#353;.nov&aacute;k</p>", _page),
    # only the escapes of quotation marks and "&"
    "a name with quotation marks": ("a.json", json.dumps({"name": 'Mereana "Merri" Tipene'}), _json),
    "two names joined by &": ("a.html", "<p>Tom &amp; Mara Lindahl</p>", _page),
    "codes with zeros in front": ("a.html", "<p>&#0000024352;&#x00004F1F;</p>", _page),
}


@pytest.mark.parametrize("case", CASES)
def test_a_value_behind_an_escape_does_not_leave(tmp_path, case):
    name, text, read = CASES[case]
    documents, released = _vet(tmp_path, {name: text})
    assert documents[0]["decision"] == "RELEASE"
    left = released["0001"]
    assert not [value for value in NAMES if value in read(left) or any(value in item.text for item in readings(left))]
    assert "⟦" in read(left)                      # replaced where it stood, in a file that still opens


def test_the_same_file_in_plain_letters_and_one_without_values_are_as_before(tmp_path):
    documents, released = _vet(tmp_path, {
        "a.json": json.dumps({"name": "张伟"}, ensure_ascii=False),
        "b.json": json.dumps({"note": "The \"committee\" meets\nin the café & hall."}),
        "c.html": "<p>Tom &amp; the caf&eacute;, &copy; 2026&nbsp;&ndash; &euro;12</p>",
    })
    assert [item["decision"] for item in documents] == ["RELEASE"] * 3
    assert "张伟" not in released["0001"] and "caf\\u00e9" in released["0002"] and "caf&eacute;" in released["0003"]


def test_a_value_found_in_one_file_is_not_left_escaped_or_plain_in_another(tmp_path):
    class Once(Reads):
        def chat_json(self, model_role, messages, schema, max_tokens):
            plain = "roster" in "\n".join(message["content"] for message in messages)
            return super().chat_json(model_role, messages, schema, max_tokens) if plain else {"entities": []}

    for number, (first, second) in enumerate([("Ren&eacute;e M&uuml;ller", "Renée Müller"),
                                              ("Renée Müller", "Ren&eacute;e M&uuml;ller")]):
        folder = tmp_path / str(number)
        (folder / "h").mkdir(parents=True)
        h = harness(folder / "h")
        h.router.targets = replace(h.router.targets, llm_client=Once())
        documents = [("a.html", f"<p>roster: {first}</p>"), ("b.html", f"<p>{second}</p>")]
        record = vet_release(h.router, documents, RELEASE, folder / "out", now=NOW)
        assert [item["decision"] for item in record["part3_run"]["documents"]] == ["RELEASE", "BLOCK"]
        assert "BLOCK:original-in-output" in record["part3_run"]["documents"][1]["reasons"]


def test_a_marking_a_key_and_a_picture_behind_an_escape_count(tmp_path):
    documents, released = _vet(tmp_path, {
        "a.html": "<p>S&#69;CRET</p><p>The plan for the night desk.</p>",
        "b.json": '{"k": "api\\u005fkey \\u003d \'sk\\u002dproj\\u002d9f8e7d6c5b4a39281706f5e4d3c2b1a0\'"}',
        "c.json": '{"logo": "data:image\\/svg+xml,%3Csvg%3E"}',
    })
    assert documents[0]["marking"] == "SECRET" and documents[0]["decision"] == "BLOCK"
    assert documents[1]["decision"] == "BLOCK"
    assert "ASK:file-parts-not-read:embedded-picture" in documents[2]["reasons"]
    assert released == {}


@pytest.mark.parametrize("name, text", [
    ("a.json", json.dumps({"x": json.dumps({"password": "hunter2horse"})})),
    ("a.log", '04:12 INFO body={\\"password\\": \\"hunter2horse\\"}'),
    ("a.jsonl", json.dumps([json.dumps({"password": "hunter2horse"})]) + "\n"),
    ("a.html", '<div data-login="{&quot;password&quot;: &quot;hunter2horse&quot;}"></div>'),
])
def test_a_password_in_a_message_inside_a_message_blocks(tmp_path, name, text):
    documents, released = _vet(tmp_path, {name: text})
    assert documents[0]["decision"] == "BLOCK" and released == {}


def test_escapes_deeper_than_the_reader_follows_hold_the_file(tmp_path):
    text = "张伟"
    for _ in range(MAX_PASSES + 2):
        text = json.dumps({"x": text})
    documents, _ = _vet(tmp_path, {"a.json": text})
    assert documents[0]["decision"] == "ASK" and "ASK:file-parts-not-read:too-deep" in documents[0]["reasons"]


def test_a_file_with_more_escapes_than_the_reader_takes_is_held(tmp_path, monkeypatch):
    assert MAX_ESCAPES == 500_000                 # 8 MB of backslashes took more than 6 GB of memory without a limit
    monkeypatch.setattr("themis_shield.formats.spelling.MAX_ESCAPES", 1_000)
    documents, _ = _vet(tmp_path, {"a.log": "\\n " * 1_001, "b.log": "\\n " * 1_000})
    assert "ASK:file-parts-not-read:too-deep" in documents[0]["reasons"] and documents[0]["decision"] == "ASK"
    assert documents[1]["decision"] == "RELEASE"


_WAYS = (lambda c: c, lambda c: c, lambda c: f"&#{ord(c)};", lambda c: f"&#x{ord(c):x};", lambda c: f"\\U{ord(c):08x}",
         lambda c: "".join(f"\\u{int.from_bytes(c.encode('utf-16-be')[i:i + 2]):04x}"
                           for i in range(0, len(c.encode("utf-16-be")), 2)),
         lambda c: "".join(f"%{byte:02X}" for byte in c.encode("utf-8")) if not c.isascii() else c)


def test_every_character_is_read_back_and_found_where_it_stands():
    rng = random.Random(7)
    for _ in range(300):
        plain = "".join(rng.choice("ab Zé张Ł\U0001F600-.'") for _ in range(rng.randrange(1, 40)))
        spelled = [rng.choice(_WAYS)(character) for character in plain]
        if rng.random() < 0.4:                    # a second layer over the first
            spelled = [json.dumps(piece)[1:-1] if rng.random() < 0.5 else piece.replace("&", "&amp;") for piece in spelled]
        text = "".join(spelled)
        read = read_escapes(text)
        assert read.text == plain and not read.too_deep
        starts = [sum(map(len, spelled[:n])) for n in range(len(spelled) + 1)]
        for _ in range(8):
            start = rng.randrange(len(plain))
            end = rng.randrange(start + 1, len(plain) + 1)
            begins, ends = read.to_source(start, end)
            assert begins <= starts[start] and starts[end] <= ends        # never less than the whole escape
            assert plain[start:end] in read_escapes(text[begins:ends]).text


def test_half_a_character_pair_and_text_that_only_looks_escaped_are_left_alone():
    for text in ("50% of 100%", "R&D and AT&T", "a?b=1&copy=2", "%d of %02d", "\\ud800 x", "\\u12", "C:\\dev", "&nosuch;"):
        assert not read_escapes(text).changed, text
    assert read_escapes("Ma\\u200bra\\u0000").text == "Mara"
