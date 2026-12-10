"""Picture modes in themis vet (docs/FORMATS.md, "Pictures"): review, block, and assist falling back to review.

Every file is built here from scratch; every value is invented. Tests that need text read from a picture are skipped
where the optional OCR extras are not installed (the rest use pictures OCR cannot decode, which are units all the same).
"""

from __future__ import annotations

from dataclasses import replace
import hashlib
import io
import json
import zipfile
from pathlib import Path

import pytest

from themis_shield import vetting
from themis_shield.formats import extract, ocr
from themis_shield.vault import InMemoryVault
from themis_shield.vetting import (
    ASSIST_FALLBACK, ReleaseInfo, VettingError, load_picture_decisions, load_resolutions, read_release, vet_release,
)

from router_fakes import NOW, Finders, harness

needs_ocr = pytest.mark.skipif(ocr.available() is not None, reason="OCR extras not installed")

RELEASE = ReleaseInfo("DA-0077", "synthetic-minutes", "R-2026-12-07", "Summarise committee minutes",
                      "cloud-deidentified")
CLEAN = "The committee meets on the first Tuesday of each month to review the timetable."
# Two pictures OCR cannot decode: each is still a unit with its own sha256 (and held as image-not-decodable).
PIC_A = b"\x89PNG synthetic picture one, not decodable"
PIC_B = b"\x89PNG synthetic picture two, also not decodable"
SHA_A, SHA_B = hashlib.sha256(PIC_A).hexdigest(), hashlib.sha256(PIC_B).hexdigest()
DRAWN_NAME = "Ravi Example"          # the fake finders find this name; here it is drawn into a picture


def _docx(paragraph: str, pictures: dict[str, bytes]) -> bytes:
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w") as z:
        z.writestr("[Content_Types].xml", "<Types/>")
        z.writestr("word/document.xml", '<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/'
                                        f'2006/main"><w:body><w:p><w:r><w:t>{paragraph}</w:t></w:r></w:p></w:body>'
                                        "</w:document>")
        for name, data in pictures.items():
            z.writestr(f"word/media/{name}", data)
    return out.getvalue()


def _png_with_text(text: str) -> bytes:
    from PIL import Image, ImageDraw, ImageFont
    try:
        font = ImageFont.truetype("arial.ttf", 44)
    except OSError:
        font = ImageFont.load_default(size=44)
    image = Image.new("RGB", (900, 140), "white")
    ImageDraw.Draw(image).text((40, 40), text, fill="black", font=font)
    out = io.BytesIO()
    image.save(out, "PNG")
    return out.getvalue()


def _release(tmp_path: Path, files: dict[str, bytes]):
    folder = tmp_path / "rel"
    folder.mkdir()
    for name, data in files.items():
        (folder / name).write_bytes(data)
    return read_release(folder)


def _vet(tmp_path: Path, docs, *, mode="review", decisions=None, resolutions=None, out="out"):
    h = harness(tmp_path / f"h-{out}")
    h.router.targets = replace(h.router.targets, llm_client=Finders())
    target = tmp_path / out
    record = vet_release(h.router, docs, RELEASE, target, resolutions=resolutions, now=NOW, pictures_mode=mode,
                         picture_decisions=decisions, operator_record=True)
    return record, target


def _doc(record, index=1):
    return {item["index"]: item for item in record["part3_run"]["documents"]}[index]


def _op(target: Path, index=1):
    """A document's hashes, which only the operator-only record holds (DD-62)."""
    data = json.loads((target / "local-only" / vetting.OPERATOR_RECORD).read_text(encoding="utf-8"))
    return {item["index"]: item for item in data["documents"]}[index]


def _derived(target: Path, index=1) -> str | None:
    path = target / "release" / f"doc-{index:04d}.txt"
    return path.read_text(encoding="utf-8") if path.exists() else None


def _record_text(target: Path) -> str:
    return ((target / "vetting-record.json").read_text(encoding="utf-8")
            + (target / "vetting-record.md").read_text(encoding="utf-8"))


def _decide(**by_sha):
    return {sha: {"decision": decision, "by_role": "data custodian", "note": ""} for sha, decision in by_sha.items()}


# ---------------------------------------------------------------------------------------------------- the adapters
def test_adapters_report_each_picture_as_a_unit_by_sha256_and_size(tmp_path):
    path = tmp_path / "minutes.docx"
    path.write_bytes(_docx(CLEAN, {"image1.png": PIC_A, "image2.png": PIC_B, "image3.png": PIC_A}))
    extraction = extract(path)
    assert [(p.sha256, p.size) for p in extraction.pictures] == [(SHA_A, len(PIC_A)), (SHA_B, len(PIC_B))]
    held = {u.address: u.picture for u in extraction.unreadable}
    assert held["word/media/image1.png"] == SHA_A and held["word/media/image3.png"] == SHA_A
    assert held["word/media/image2.png"] == SHA_B
    standalone = tmp_path / "scan.png"
    standalone.write_bytes(PIC_B)
    assert [(p.sha256, p.size) for p in extract(standalone).pictures] == [(SHA_B, len(PIC_B))]


# ------------------------------------------------------------------------------------------------------ review mode
@needs_ocr
def test_review_lists_each_picture_value_free_and_holds_the_document(tmp_path):
    docs = _release(tmp_path, {"minutes.docx": _docx(CLEAN, {"image1.png": PIC_A, "image2.png": PIC_B})})
    record, target = _vet(tmp_path, docs)
    doc = _doc(record)
    assert doc["decision"] == "ASK" and "ASK:picture-held:image-not-decodable" in doc["reasons"]
    assert not any(reason.startswith("ASK:file-parts-not-read") for reason in doc["reasons"])
    assert [(p["number"], p["bytes"], p["reasons"], p["decision"]) for p in doc["pictures"]] == [
        (1, len(PIC_A), ["image-not-decodable"], None), (2, len(PIC_B), ["image-not-decodable"], None)]
    assert set(doc["pictures"][0]) == {"number", "bytes", "reasons", "decision", "by_role", "note"}
    assert [(p["number"], p["sha256"]) for p in _op(target)["pictures"]] == [(1, SHA_A), (2, SHA_B)]
    assert record["status"] == "incomplete" and record["part3_run"]["unresolved_asks"] == [1]
    assert _derived(target) is None


def test_a_document_resolution_alone_does_not_release_undecided_pictures(tmp_path):
    docs = _release(tmp_path, {"minutes.docx": _docx(CLEAN, {"image1.png": PIC_A})})
    first, first_target = _vet(tmp_path, docs, out="first")
    resolution = {1: {"sha256": _op(first_target)["sha256"], "checked_sha256": _op(first_target)["checked_sha256"],
                      "resolution": "release", "by_role": "data custodian", "note": ""}}
    record, target = _vet(tmp_path, docs, resolutions=resolution, out="second")
    assert _doc(record)["resolution"]["resolution"] == "release"
    assert record["part3_run"]["unresolved_asks"] == [1] and _derived(target) is None


def test_clear_and_withhold_by_sha256_release_the_document(tmp_path):
    docs = _release(tmp_path, {"minutes.docx": _docx(CLEAN, {"image1.png": PIC_A, "image2.png": PIC_B})})
    record, target = _vet(tmp_path, docs, decisions=_decide(**{SHA_A: "clear", SHA_B: "withhold"}))
    doc = _doc(record)
    assert doc["decision"] == "RELEASE" and record["status"] == "ready-for-review"
    assert [(p["number"], p["decision"], p["by_role"]) for p in doc["pictures"]] == [
        (1, "clear", "data custodian"), (2, "withhold", "data custodian")]
    assert [p["sha256"] for p in _op(target)["pictures"]] == [SHA_A, SHA_B]
    derived = _derived(target)
    assert CLEAN in derived
    assert "⟦IMG:2⟧ picture withheld" in derived            # markers are numbered as the record lists the pictures
    assert "IMG:1" not in derived                           # a cleared picture is not marked as withheld
    assert "parts not read" not in derived                   # both holds are settled by the decisions
    assert vetting.WITHHELD_SENTINEL not in derived
    # The document's identity is the file as read, not the decisions: it does not change between runs.
    _, again = _vet(tmp_path, docs, out="again")
    assert _op(again)["sha256"] == _op(target)["sha256"]


@pytest.mark.parametrize("decisions", [
    {},                                                       # no decision at all
    _decide(**{SHA_A: "clear"}),                              # one of two pictures decided
    _decide(**{hashlib.sha256(b"another picture").hexdigest(): "clear"}),    # a decision for a picture not here
])
def test_a_missing_or_wrong_sha256_keeps_the_document_held(tmp_path, decisions):
    docs = _release(tmp_path, {"minutes.docx": _docx(CLEAN, {"image1.png": PIC_A, "image2.png": PIC_B})})
    record, target = _vet(tmp_path, docs, decisions=decisions)
    assert _doc(record)["decision"] == "ASK" and _derived(target) is None
    check = {c["check"]: c for c in record["part6_inspection"]["automated"]}[
        "picture decisions match pictures in this release"]
    assert check["passed"] == all(sha in (SHA_A, SHA_B) for sha in decisions)


def test_the_same_picture_in_two_documents_takes_one_decision(tmp_path):
    docs = _release(tmp_path, {"a.docx": _docx(CLEAN, {"image1.png": PIC_A}),
                               "b.docx": _docx("The timetable is agreed.", {"logo.png": PIC_A})})
    record, target = _vet(tmp_path, docs, decisions=_decide(**{SHA_A: "clear"}))
    assert [_doc(record, i)["decision"] for i in (1, 2)] == ["RELEASE", "RELEASE"]


# ------------------------------------------------------------------------------------------------------- block mode
def test_block_withholds_every_picture_and_releases_the_text_without_a_person(tmp_path):
    docs = _release(tmp_path, {"minutes.docx": _docx(CLEAN, {"image1.png": PIC_A, "image2.png": PIC_B}),
                               "photo.png": PIC_B})
    # A person's "clear" is not used in block mode: every picture is withheld.
    record, target = _vet(tmp_path, docs, mode="block", decisions=_decide(**{SHA_A: "clear"}))
    doc = _doc(record)
    assert doc["decision"] == "RELEASE" and doc["resolution"] is None
    assert [(p["decision"], p["by_role"]) for p in doc["pictures"]] == [("withhold", "mode:block")] * 2
    derived = _derived(target)
    assert CLEAN in derived and derived.count("picture withheld") == 2
    assert "⟦IMG:1⟧" in derived and "⟦IMG:2⟧" in derived
    # A standalone picture: nothing but the marker is released.
    assert _doc(record, 2)["decision"] == "RELEASE"
    assert "⟦IMG:1⟧ picture withheld" in _derived(target, 2)
    assert record["status"] == "ready-for-review" and record["part3_run"]["gate"]["pictures"]["applied"] == "block"


def test_block_still_sends_the_text_through_its_own_decision(tmp_path):
    docs = _release(tmp_path, {"minutes.docx": _docx("Mara Lindahl chairs the committee.", {"image1.png": PIC_A})})
    record, target = _vet(tmp_path, docs, mode="block")
    assert _doc(record)["decision"] == "RELEASE"
    derived = _derived(target)
    assert "Mara Lindahl" not in derived and "⟦P:" in derived


# ------------------------------------------------------------------------------------------------------ assist mode
def test_assist_falls_back_to_review_and_the_record_says_so(tmp_path):
    docs = _release(tmp_path, {"minutes.docx": _docx(CLEAN, {"image1.png": PIC_A})})
    record, target = _vet(tmp_path, docs, mode="assist")
    assert record["part3_run"]["gate"]["pictures"] == {"configured": "assist", "applied": "review",
                                                      "fallback": ASSIST_FALLBACK}
    assert _doc(record)["decision"] == "ASK" and _derived(target) is None
    assert "applied as `review`" in (target / "vetting-record.md").read_text(encoding="utf-8")
    h = harness(tmp_path / "default")                         # the default is assist, as designed
    h.router.targets = replace(h.router.targets, llm_client=Finders())
    default = vet_release(h.router, docs, RELEASE, tmp_path / "default-out", now=NOW)
    assert default["part3_run"]["gate"]["pictures"]["configured"] == "assist"


def test_an_unknown_mode_is_refused():
    with pytest.raises(VettingError):
        vetting.picture_mode("trust")


# --------------------------------------------------------------------------------------------------- the record
def test_the_record_never_holds_a_pictures_path_name_or_text(tmp_path):
    docs = _release(tmp_path, {"Mereana-Tipene-minutes.docx": _docx(CLEAN, {"Mereana-Tipene-photo.png": PIC_A})})
    _, target = _vet(tmp_path, docs, decisions=_decide(**{SHA_A: "withhold"}))
    text = _record_text(target)
    assert "Mereana" not in text and "Tipene" not in text and "word/media" not in text and ".png" not in text
    # DD-62: the picture's sha256 is in the operator-only record, never in the record people sign.
    assert SHA_A not in text and _op(target)["pictures"][0]["sha256"] == SHA_A


@needs_ocr
def test_a_withheld_pictures_text_is_not_released_and_not_in_the_record(tmp_path):
    picture = _png_with_text(DRAWN_NAME)
    sha = hashlib.sha256(picture).hexdigest()
    docs = _release(tmp_path, {"minutes.docx": _docx(CLEAN, {"image1.png": picture})})
    assert "Example" in docs[0][1]                            # the name was read from the picture (OCR)
    for mode, decisions, out in (("review", _decide(**{sha: "withhold"}), "review"), ("block", None, "block")):
        record, target = _vet(tmp_path, docs, mode=mode, decisions=decisions, out=out)
        assert _doc(record)["decision"] == "RELEASE"
        derived = _derived(target)
        assert "Ravi" not in derived and "Example" not in derived
        assert "⟦IMG:1⟧ picture withheld" in derived
        text = _record_text(target)
        assert "Ravi" not in text and "Example" not in text and "image1" not in text


@needs_ocr
def test_a_cleared_pictures_text_stays_and_is_de_identified(tmp_path):
    picture = _png_with_text(DRAWN_NAME)
    sha = hashlib.sha256(picture).hexdigest()
    docs = _release(tmp_path, {"minutes.docx": _docx(CLEAN, {"image1.png": picture})})
    record, target = _vet(tmp_path, docs, decisions=_decide(**{sha: "clear"}))
    doc = _doc(record)
    if "ASK:picture-held:ocr-low-confidence" in doc["reasons"]:
        pytest.skip("OCR read the drawn line with low confidence on this machine")
    derived = _derived(target)
    assert doc["decision"] == "RELEASE" and "(OCR)" in derived and "IMG:" not in derived
    assert "Ravi Example" not in derived                     # found by the finders and replaced like any text


@needs_ocr
@pytest.mark.capped_child_ocr
def test_a_scanned_pdf_page_is_a_unit_and_block_withholds_its_text(tmp_path):
    from PIL import Image, ImageDraw, ImageFont
    try:
        font = ImageFont.truetype("arial.ttf", 44)
    except OSError:
        font = ImageFont.load_default(size=44)
    image = Image.new("RGB", (1400, 260), "white")
    ImageDraw.Draw(image).text((40, 60), f"Referral for {DRAWN_NAME}", fill="black", font=font)
    path = tmp_path / "scan.pdf"
    image.save(path, "PDF", resolution=150)
    extraction = extract(path)
    assert len(extraction.pictures) == 1 and extraction.pictures[0].size > 0
    assert any(s.picture == extraction.pictures[0].sha256 for s in extraction.surfaces if s.kind == "ocr")
    folder = tmp_path / "rel"
    folder.mkdir()
    (folder / "scan.pdf").write_bytes(path.read_bytes())
    record, target = _vet(tmp_path, read_release(folder), mode="block")
    assert _doc(record)["decision"] == "RELEASE"
    derived = _derived(target)
    assert "Ravi" not in derived and "picture withheld" in derived


# --------------------------------------------------------------------------------------------- the resolutions file
def test_picture_decisions_are_read_from_the_resolutions_file(tmp_path):
    path = tmp_path / "resolutions.json"
    path.write_text(json.dumps({"documents": {"1": {"sha256": "ab", "resolution": "exclude",
                                                    "by_role": "data custodian"}},
                                "pictures": {SHA_A.upper(): {"decision": "withhold", "by_role": "data custodian"}}}),
                    encoding="utf-8")
    assert load_picture_decisions(path) == {SHA_A: {"decision": "withhold", "by_role": "data custodian",
                                                    "note": ""}}
    assert set(load_resolutions(path)) == {1}                 # the document resolutions are read as before
    for bad in ({"not-a-sha": {"decision": "clear", "by_role": "data custodian"}},
                {SHA_A: {"decision": "release", "by_role": "data custodian"}},
                {SHA_A: {"decision": "clear"}},
                {SHA_A: {"decision": "redact", "by_role": "data custodian"}},
                {SHA_A: {"decision": "replace-with-text", "by_role": "data custodian"}}):
        path.write_text(json.dumps({"pictures": bad}), encoding="utf-8")
        with pytest.raises(VettingError):
            load_picture_decisions(path)


def test_the_cli_reads_the_mode_from_the_configuration(tmp_path, monkeypatch):
    import themis_shield.integration as integration
    import themis_shield.startup as startup

    h = harness(tmp_path)
    h.router.targets = replace(h.router.targets, llm_client=Finders())
    monkeypatch.setattr(integration, "build_router", lambda path: h.router)
    monkeypatch.setattr(startup, "check_models", lambda router: None)
    monkeypatch.setattr(vetting, "_codebook_vault", lambda path, config: InMemoryVault(clock=lambda: NOW))
    folder = tmp_path / "rel"
    folder.mkdir()
    (folder / "minutes.docx").write_bytes(_docx(CLEAN, {"image1.png": PIC_A}))
    config = tmp_path / "local.toml"

    def run(mode: str, out: str) -> int:
        config.write_text(f"[gate]\nsynthetic_only = true\n\n[pictures]\nmode = \"{mode}\"\n", encoding="utf-8")
        return vetting.main([str(folder), "--out", str(tmp_path / out), "--codebook", str(tmp_path / f"{out}.db"),
                             "--asset", "DA-0077", "--object", "synthetic-minutes", "--release", "R-1",
                             "--purpose", "Minutes", "--route", "cloud-deidentified", "--config", str(config)])

    assert run("block", "out-block") == 0
    assert run("review", "out-review") == 3                   # the picture waits for a person
    assert run("trust", "out-bad") == 2                       # an unknown mode is refused
