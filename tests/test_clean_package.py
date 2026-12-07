"""The clean package (docs/FORMATS.md): `themis vet --package` and `themis extract --package` write one deterministic
zip of manifest.json, surfaces.jsonl and clean.md. Every file is built here with invented values. Hostile-input tests:
run them inside the memory cap (themis-work/candidate-0.6/tools/jobcap.py)."""

from __future__ import annotations

import io
import json
import zipfile
from dataclasses import replace
from pathlib import Path

import pytest

from themis_shield.formats import Extraction, extract
from themis_shield.formats.base import Surface, render_with_layout
from themis_shield.formats.cli import main as extract_main
from themis_shield.formats.package import split_derived, write_zip
from themis_shield.vault import InMemoryVault
from themis_shield.vetting import read_release, vet_release

from router_fakes import NOW, harness
from test_vetting import CLEAN, CONTACTS, RELEASE, UnsureFinders, _docx_bytes

NAME = "Mara Lindahl"


def _release(tmp_path: Path) -> Path:
    folder = tmp_path / "rel"
    folder.mkdir()
    (folder / "memo.docx").write_bytes(_docx_bytes("Ask Mara Lindahl about the roster.", creator=NAME))
    (folder / "contacts.csv").write_text(CONTACTS, encoding="utf-8")
    (folder / "clean.txt").write_text(CLEAN, encoding="utf-8")
    return folder


def _vet(tmp_path: Path, run: str, folder: Path, codebook=None) -> tuple[Path, dict]:
    h = harness(tmp_path / run)
    h.router.targets = replace(h.router.targets, llm_client=UnsureFinders())
    layouts: dict = {}
    documents = read_release(folder, layouts)
    out = tmp_path / run / "out"
    codebook = codebook if codebook is not None else InMemoryVault(clock=lambda: NOW)
    record = vet_release(h.router, documents, RELEASE, out, codebook_vault=codebook,
                         now=NOW, layouts=layouts, package=True)
    return out / "clean-package.zip", record


def _members(path: Path) -> dict[str, str]:
    with zipfile.ZipFile(path) as archive:
        return {info.filename: archive.read(info).decode("utf-8") for info in archive.infolist()}


def test_render_with_layout_is_render_and_covers_every_character():
    extraction = Extraction("docx", [Surface("file name", "a.docx", "name"), Surface("document paragraph 1", "Hi")])
    extraction.hold("word/media/image1.png", "picture-not-checked")
    text, layout = render_with_layout(extraction)
    assert text.startswith("=== file (docx) ===\n[file name] (name)\na.docx\n[document paragraph 1]\nHi\n")
    assert [start for _, _, start, _ in layout][1:] == [end for _, _, _, end in layout][:-1]
    assert layout[0][2] == 0 and layout[-1][3] == len(text)


def test_vet_package_holds_only_de_identified_released_documents(tmp_path):
    path, record = _vet(tmp_path, "a", _release(tmp_path))
    members = _members(path)
    assert list(members) == ["manifest.json", "surfaces.jsonl", "clean.md"]
    for text in members.values():
        for value in (NAME, "mara.lindahl@example.org", "0412 345 678", "memo.docx", "contacts.csv"):
            assert value not in text, value
    manifest = json.loads(members["manifest.json"])
    assert manifest["deidentified"] is True and manifest["released"] == record["part3_run"]["derived"]["documents"]
    released = {d["document"]: d for d in manifest["documents"] if d["released"]}
    surfaces = [json.loads(line) for line in members["surfaces.jsonl"].splitlines()]
    # The Word file (an adapted file) is cut back into its surfaces; its author is a placeholder there.
    docx = [d for d in manifest["documents"] if d["cut_into_surfaces"]]
    assert docx and docx[0]["surfaces"] > 1
    creator = [s for s in surfaces if s["address"] == "document properties: creator"]
    assert creator and creator[0]["kind"] == "metadata" and creator[0]["text"].startswith("⟦P:")
    for name in released:
        assert f"## {name}" in members["clean.md"]


def test_vet_package_is_deterministic_for_the_same_codebook(tmp_path):
    # Placeholders are keyed by the release's codebook, so "the same bytes" means the same input AND the same codebook.
    folder = _release(tmp_path)
    codebook = InMemoryVault(clock=lambda: NOW)
    first, _ = _vet(tmp_path, "a", folder, codebook)
    second, _ = _vet(tmp_path, "b", folder, codebook)
    assert first.read_bytes() == second.read_bytes()


def test_split_derived_refuses_an_unsafe_cut():
    from themis_shield.placeholders import token_class_for
    from themis_shield.substitute import Replacement
    from themis_shield.types import Label, Span
    person = token_class_for(Label.PERSON)
    extraction = Extraction("csv", [Surface("row 1", "Mara"), Surface("row 2", "Lindahl")])
    text, layout = render_with_layout(extraction)
    start = text.index("Mara")
    across = Replacement("⟦P:1⟧", Label.PERSON, person, Span(start, text.index("Lindahl") + 7), frozenset({Label.PERSON}))
    derived = text[:start] + "⟦P:1⟧" + text[text.index("Lindahl") + 7:]
    assert split_derived(text, derived, [across], layout, ["body", "body"]) is None
    inside = Replacement("⟦P:2⟧", Label.PERSON, person, Span(start, start + 4), frozenset({Label.PERSON}))
    cut = split_derived(text, text.replace("Mara", "⟦P:2⟧"), [inside], layout, ["body", "body"])
    assert cut == [{"kind": "body", "address": "row 1", "text": "⟦P:2⟧"},
                   {"kind": "body", "address": "row 2", "text": "Lindahl"}]
    assert split_derived(text, text + "tampered", [], layout, ["body", "body"]) is None


def test_an_address_that_looks_like_a_header_cannot_misplace_text():
    extraction = Extraction("xlsx", [Surface('sheet "x] (metadata" name', "Data", "schema")])
    text, layout = render_with_layout(extraction)
    cut = split_derived(text, text, [], layout, ["schema"])
    assert cut == [{"kind": "schema", "address": 'sheet "x] (metadata" name', "text": "Data"}]


def test_extract_package_is_deterministic_marked_not_de_identified_and_never_overwrites(tmp_path, capsys):
    source = tmp_path / "memo.docx"
    source.write_bytes(_docx_bytes("Ask Mara Lindahl.", creator=NAME))
    first, second = tmp_path / "a.zip", tmp_path / "b.zip"
    assert extract_main([str(source), "--package", str(first)]) == 0
    assert extract_main([str(source), "--package", str(second)]) == 0
    assert first.read_bytes() == second.read_bytes()
    members = _members(first)
    manifest = json.loads(members["manifest.json"])
    assert manifest["deidentified"] is False and manifest["input"]["format"] == "docx"
    assert members["clean.md"].startswith("<!-- NOT de-identified")
    assert NAME in members["surfaces.jsonl"]          # extract shows what the gate reads: nothing is replaced
    assert extract_main([str(source), "--package", str(first)]) == 2
    assert extract_main([str(source), str(source), "--package", str(tmp_path / "c.zip")]) == 2


def test_package_members_are_fixed_names_with_fixed_metadata():
    data = write_zip({"manifest.json": "{}\n", "surfaces.jsonl": "", "clean.md": "x\n"})
    with zipfile.ZipFile(io.BytesIO(data)) as archive:
        infos = archive.infolist()
    assert [i.filename for i in infos] == ["manifest.json", "surfaces.jsonl", "clean.md"]
    assert {i.date_time for i in infos} == {(1980, 1, 1, 0, 0, 0)}
    assert all(not i.filename.startswith(("/", "..")) for i in infos)


def test_a_hostile_file_in_the_release_does_not_reach_the_package(tmp_path):
    folder = _release(tmp_path)
    (folder / "../../evil.docx".replace("/", "_")).write_bytes(b"PK\x03\x04 not a zip")
    path, record = _vet(tmp_path, "a", folder)
    manifest = json.loads(_members(path)["manifest.json"])
    blocked = [d for d in manifest["documents"] if not d["released"]]
    assert any(d["decision"] == "BLOCK" for d in blocked)
    assert all("evil" not in json.dumps(d) for d in manifest["documents"])


def test_an_adapted_files_own_name_never_travels_in_a_vetted_release(tmp_path):
    folder = tmp_path / "rel"
    folder.mkdir()
    (folder / "budget-review-2026.docx").write_bytes(_docx_bytes(CLEAN))
    h = harness(tmp_path / "v")
    out = tmp_path / "v" / "out"
    vet_release(h.router, read_release(folder), RELEASE, out, codebook_vault=InMemoryVault(clock=lambda: NOW), now=NOW)
    released = [p.read_text(encoding="utf-8") for p in (out / "release").iterdir()]
    assert released and all("budget-review-2026" not in text for text in released)
    assert "budget-review-2026.docx" in (out / "local-only" / "document-index.json").read_text(encoding="utf-8")
