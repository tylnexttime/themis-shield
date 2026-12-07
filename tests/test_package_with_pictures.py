"""candidate/0.6-next: the clean package and the picture modes together. A packaged vet run whose release holds a
Word file with pictures, in each mode: what was withheld or held never reaches any member of the package, the
surfaces are still cut exactly, and the placeholder for the withheld picture never shows. Invented values only."""

from __future__ import annotations

import json
import zipfile
from dataclasses import replace

import pytest

from themis_shield import vetting
from themis_shield.formats import ocr
from themis_shield.vetting import read_release, vet_release

from router_fakes import NOW, Finders, harness
from test_picture_modes import (
    CLEAN, DRAWN_NAME, PIC_A, PIC_B, RELEASE, SHA_A, SHA_B, _decide, _docx, _png_with_text,
)

needs_ocr = pytest.mark.skipif(ocr.available() is not None, reason="OCR extras not installed")


def _run(tmp_path, files, *, mode, decisions=None, out="out"):
    folder = tmp_path / f"rel-{out}"
    folder.mkdir()
    for name, data in files.items():
        (folder / name).write_bytes(data)
    layouts: dict = {}
    docs = read_release(folder, layouts)
    h = harness(tmp_path / f"h-{out}")
    h.router.targets = replace(h.router.targets, llm_client=Finders())
    target = tmp_path / out
    record = vet_release(h.router, docs, RELEASE, target, now=NOW, pictures_mode=mode, picture_decisions=decisions,
                         layouts=layouts, package=True)
    with zipfile.ZipFile(target / "clean-package.zip") as archive:
        members = {name: archive.read(name).decode("utf-8") for name in archive.namelist()}
    return record, members


def _everything(members) -> str:
    return "\n".join(members.values())


@pytest.mark.parametrize("mode, decisions, released", [
    ("review", None, False),                                            # nobody decided: held, not packaged
    ("review", {SHA_A: "clear", SHA_B: "withhold"}, True),
    ("assist", {SHA_A: "withhold", SHA_B: "withhold"}, True),          # assist applies review
    ("block", None, True),                                              # no person needed for pictures
])
def test_a_packaged_run_with_pictures_in_each_mode(tmp_path, mode, decisions, released):
    files = {"minutes.docx": _docx(CLEAN, {"image1.png": PIC_A, "image2.png": PIC_B})}
    record, members = _run(tmp_path, files, mode=mode, decisions=_decide(**decisions) if decisions else None)
    manifest = json.loads(members["manifest.json"])
    doc = manifest["documents"][0]
    assert doc["released"] is released
    everything = _everything(members)
    assert vetting.WITHHELD_SENTINEL not in everything
    assert "minutes.docx" not in everything and "word/media" not in everything.replace("[word/media", "")
    if not released:
        assert members["surfaces.jsonl"] == "" and doc["decision"] == "ASK"
        return
    assert doc["cut_into_surfaces"] is True
    surfaces = [json.loads(line) for line in members["surfaces.jsonl"].splitlines()]
    assert any(s["text"] == CLEAN for s in surfaces)
    withheld = [sha for sha, d in (decisions or {}).items() if d == "withhold"] if mode != "block" else [SHA_A, SHA_B]
    for sha in withheld:
        number = 1 if sha == SHA_A else 2                    # numbered as the record lists the pictures
        assert f"⟦IMG:{number}⟧ picture withheld" in members["clean.md"]
        assert not any(f"IMG:{number}" in s["text"] for s in surfaces)   # a marker is no surface of the file
    # Nothing about a picture but its marker: no sha256, no size, no reason in the package.
    for sha in (SHA_A, SHA_B):
        assert sha not in everything


@needs_ocr
@pytest.mark.parametrize("mode, decisions", [("review", "withhold"), ("block", None)])
def test_a_withheld_pictures_text_is_in_no_member_of_the_package(tmp_path, mode, decisions):
    picture = _png_with_text(f"Signed by {DRAWN_NAME}")
    import hashlib
    sha = hashlib.sha256(picture).hexdigest()
    files = {"minutes.docx": _docx(CLEAN, {"image1.png": picture})}
    record, members = _run(tmp_path, files, mode=mode,
                           decisions=_decide(**{sha: decisions}) if decisions else None)
    assert json.loads(members["manifest.json"])["documents"][0]["released"] is True
    everything = _everything(members)
    assert DRAWN_NAME not in everything and "Signed by" not in everything
    assert "⟦IMG:1⟧ picture withheld" in members["clean.md"]


@needs_ocr
def test_a_cleared_pictures_text_is_packaged_de_identified(tmp_path):
    picture = _png_with_text(f"Signed by {DRAWN_NAME}")
    import hashlib
    sha = hashlib.sha256(picture).hexdigest()
    files = {"minutes.docx": _docx(CLEAN, {"image1.png": picture})}
    record, members = _run(tmp_path, files, mode="review", decisions=_decide(**{sha: "clear"}))
    everything = _everything(members)
    assert DRAWN_NAME not in everything                       # found and replaced like any text
    assert "⟦P:" in members["surfaces.jsonl"]


def test_ocr_boxes_on_one_row_are_one_line():
    from themis_shield.formats.ocr import join_rows
    boxes = [(40, 80, 300, "Example", 0.9), (42, 79, 40, "Signed by", 0.95), (41, 81, 180, "Ravi", 0.8),
             (120, 160, 40, "Second line", 0.99)]
    assert join_rows(boxes) == [("Signed by Ravi Example", 0.8), ("Second line", 0.99)]
