"""Review 4 (07/12/2026; the clean package and picture modes): the fixes in vetting.py, base.py and package.py.

One test per finding (R4-NN in the name), each failing on b2b11ed. Pictures are built by hand as Extractions (the
adapters' side is tested in test_review4_adapters.py); every value is invented."""

from __future__ import annotations

import base64
import hashlib
import json
import zipfile
from dataclasses import replace

import pytest

from themis_shield import vetting
from themis_shield.formats.base import Extraction, embedded_picture, render_with_layout
from themis_shield.vetting import (
    ReleaseInfo, ReleaseItem, VettingError, load_picture_decisions, load_resolutions, read_release, sha256_text,
    vet_release,
)

from router_fakes import NOW, Finders, harness

RELEASE = ReleaseInfo("DA-0099", "synthetic-review4", "R-2026-12-07", "Review 4 fixes", "cloud-deidentified")
CLEAN = "The committee meets on the first Tuesday of each month to review the timetable."
SHA_P = hashlib.sha256(b"synthetic picture P").hexdigest()


def _item(name, extraction, layouts):
    text, layout = render_with_layout(extraction)
    layouts[name] = (layout, [s.kind for s in extraction.surfaces])
    item = ReleaseItem((name, text, tuple(sorted({u.reason for u in extraction.unreadable}))))
    item.extraction = extraction
    return item


def _picture_docx(body, picture_text=None, *, hold=True, address="word/media/image1.png"):
    ext = Extraction("docx")
    ext.add("document body, paragraph 1", body)
    ext.add_picture(SHA_P, 1234, address)
    if picture_text is not None:
        ext.add(f"{address} (OCR)", picture_text, "ocr", SHA_P)
    if hold:
        ext.hold(address, "picture-not-checked", SHA_P)
    return ext


def _vet(tmp_path, docs, *, mode="review", decisions=None, resolutions=None, out="out", finders=None, layouts=None):
    h = harness(tmp_path / f"h-{out}")
    h.router.targets = replace(h.router.targets, llm_client=finders or Finders())
    target = tmp_path / out
    record = vet_release(h.router, docs, RELEASE, target, resolutions=resolutions, now=NOW, pictures_mode=mode,
                         picture_decisions=decisions, layouts=layouts, package=True, operator_record=True)
    members = {}
    if (target / "clean-package.zip").exists():
        with zipfile.ZipFile(target / "clean-package.zip") as archive:
            members = {n: archive.read(n).decode("utf-8") for n in archive.namelist()}
    return record, target, members


def _decide(**by_sha):
    return {sha: {"decision": d, "by_role": "data custodian", "note": ""} for sha, d in by_sha.items()}


def _doc(record, index=1):
    return {d["index"]: d for d in record["part3_run"]["documents"]}[index]


def _op(target, index=None):
    """The input hashes, which only the operator-only record holds (DD-62): one document, or all."""
    data = json.loads((target / "local-only" / vetting.OPERATOR_RECORD).read_text(encoding="utf-8"))
    return data["documents"] if index is None else {d["index"]: d for d in data["documents"]}[index]


# -------------------------------------------------------------------------------------------------------- R4-01
@pytest.mark.parametrize("mode, decision", [("block", None), ("review", "withhold"), ("review", "clear")])
def test_r4_01_a_marking_only_in_a_withheld_picture_still_decides_the_route(tmp_path, mode, decision):
    layouts: dict = {}
    item = _item("plan.docx", _picture_docx(CLEAN, "SECRET"), layouts)
    record, target, members = _vet(tmp_path, [item], mode=mode, layouts=layouts,
                                   decisions=_decide(**{SHA_P: decision}) if decision else None)
    doc = _doc(record)
    assert doc["marking"] == "SECRET" and doc["reasons"] == ["ROUTE_LOCAL_MARKING"] and not doc["derived"]
    assert not list((target / "release").iterdir())


# -------------------------------------------------------------------------------------------------------- R4-02
def test_r4_02_the_manifest_holds_no_hash_of_any_input(tmp_path):
    docs = [("a.txt", "Ravi Example chairs the synthetic timetable committee.\n"),
            ("b.txt", "SECRET\nThe synthetic door code is 4821.\n")]
    record, target, members = _vet(tmp_path, docs)
    manifest = members["manifest.json"]
    for doc in _op(target):
        assert doc["sha256"] not in manifest
    assert "input_sha256" not in manifest
    for text in (t for _, t in docs):
        assert sha256_text(text) not in manifest


# -------------------------------------------------------------------------------------------------------- R4-03
def _png_bytes() -> bytes:
    return b"\x89PNG\r\n\x1a\n" + b"\x00\x00\x00\rIHDR" + bytes(range(256)) * 2


@pytest.mark.parametrize("shape", ["wrapped-uri", "json-list", "upper-case", "hex-dump"])
def test_r4_03_a_picture_carried_as_text_is_found(shape):
    flat = base64.b64encode(_png_bytes()).decode()
    wrapped = "\n".join(flat[i:i + 28] for i in range(0, len(flat), 28))
    text = {
        "wrapped-uri": f"<img src=\"data:image/png;base64,{wrapped}\">",
        "json-list": json.dumps({"photo": wrapped.split("\n")}),
        "upper-case": f"badge: |\n  DATA:IMAGE/PNG;base64,\n  {wrapped}",
        "hex-dump": " ".join(f"{b:02x}" for b in _png_bytes()),
    }[shape]
    assert embedded_picture(text)
    assert not embedded_picture(CLEAN + " The base64 alphabet and 89504e47 are mentioned here in prose.")


@pytest.mark.parametrize("mode, decision", [("block", "BLOCK"), ("review", "ASK")])
def test_r4_03_vet_holds_or_blocks_a_text_file_carrying_a_picture(tmp_path, mode, decision):
    flat = base64.b64encode(_png_bytes()).decode()
    wrapped = "\n".join(flat[i:i + 28] for i in range(0, len(flat), 28))
    folder = tmp_path / "rel"
    folder.mkdir()
    (folder / "page.html").write_text(f"<p>{CLEAN}</p><img src=\"data:image/png;base64,{wrapped}\">",
                                      encoding="utf-8")
    record, target, members = _vet(tmp_path, read_release(folder), mode=mode)
    doc = _doc(record)
    assert doc["decision"] == decision and not doc["derived"]
    assert any("embedded-picture" in reason for reason in doc["reasons"])


# -------------------------------------------------------------------------------------------------------- R4-05
class LeaFinders(Finders):
    def chat_json(self, model_role, messages, schema, max_tokens):
        result = super().chat_json(model_role, messages, schema, max_tokens)
        if "Lea will attend" in "\n".join(m["content"] for m in messages):
            result["entities"].append({"label": "PERSON", "value": "Lea"})
        return result


def test_r4_05_a_short_protected_name_does_not_refuse_the_package(tmp_path):
    record, target, members = _vet(tmp_path, [("a.txt", "Lea will attend the synthetic meeting on Tuesday.\n")],
                                   finders=LeaFinders())
    assert members and "Lea will" not in members["clean.md"]
    assert (target / "clean-package.zip").exists() and (target / "vetting-record.json").exists()


# -------------------------------------------------------------------------------------------------------- R4-06
def test_r4_06_a_resolution_does_not_survive_a_change_of_picture_decisions(tmp_path):
    layouts: dict = {}
    item = _item("desk.docx", _picture_docx("Ravi Example leads the synthetic night desk.", "Personal privacy"),
                 layouts)
    from test_vetting import UnsureFinders
    first, first_target, _ = _vet(tmp_path, [item], decisions=_decide(**{SHA_P: "withhold"}), layouts=layouts,
                                  out="one", finders=UnsureFinders())
    doc = _op(first_target, 1)
    resolution = {1: {"sha256": doc["sha256"], "checked_sha256": doc["checked_sha256"], "resolution": "release",
                      "by_role": "data custodian", "note": ""}}
    again, _, _ = _vet(tmp_path, [item], decisions=_decide(**{SHA_P: "withhold"}), resolutions=resolution,
                       layouts=layouts, out="two", finders=UnsureFinders())
    assert _doc(again)["derived"]                              # the same decisions: the resolution applies
    changed, _, members = _vet(tmp_path, [item], decisions=_decide(**{SHA_P: "clear"}), resolutions=resolution,
                               layouts=layouts, out="three", finders=UnsureFinders())
    assert not _doc(changed)["derived"] and _doc(changed)["resolution"] is None
    assert changed["part3_run"]["unresolved_asks"] == [1]


# -------------------------------------------------------------------------------------------------------- R4-08
def test_r4_08_a_picture_unit_with_no_hold_still_needs_a_decision(tmp_path):
    layouts: dict = {}
    item = _item("scan.docx", _picture_docx(CLEAN, "Signed by Quill Harrowgate", hold=False), layouts)
    record, target, members = _vet(tmp_path, [item], layouts=layouts)
    doc = _doc(record)
    assert doc["decision"] == "ASK" and "ASK:picture-held:undecided" in doc["reasons"] and not doc["derived"]
    assert "Quill" not in json.dumps(members)


# -------------------------------------------------------------------------------------------------------- R4-09
def test_r4_09_only_a_numbered_marker_travels_for_a_withheld_picture(tmp_path):
    layouts: dict = {}
    address = "word/media/Quill-Harrowgate-passport.png"
    item = _item("letter.docx", _picture_docx(CLEAN, "Badge 7731", address=address), layouts)
    record, target, members = _vet(tmp_path, [item], mode="block", layouts=layouts)
    assert _doc(record)["decision"] == "RELEASE"
    assert "⟦IMG:1⟧ picture withheld" in members["clean.md"]
    assert "Quill" not in members["clean.md"] and "passport" not in members["clean.md"]
    assert SHA_P[:4] not in members["clean.md"].split("⟦IMG:")[1][:8]


# -------------------------------------------------------------------------------------------------------- R4-10
class NameEveryWordFinders(Finders):
    """A finder that flags every capitalised word near the placeholder, as an over-eager model might."""
    def chat_json(self, model_role, messages, schema, max_tokens):
        result = super().chat_json(model_role, messages, schema, max_tokens)
        if "Picture" in "\n".join(m["content"] for m in messages) or "themis" in "\n".join(m["content"] for m in messages):
            result["entities"].append({"label": "PERSON", "value": "themis"})
        return result


def test_r4_10_the_sentinel_has_no_words_for_a_finder_to_take(tmp_path):
    assert not any(ch.isalnum() for ch in vetting.WITHHELD_SENTINEL)
    layouts: dict = {}
    item = _item("minutes.docx", _picture_docx(CLEAN, "Room 4"), layouts)
    record, target, members = _vet(tmp_path, [item, ("clean.txt", "Another synthetic note.\n")], mode="block",
                                   layouts=layouts, finders=NameEveryWordFinders())
    assert _doc(record, 1)["derived"] and _doc(record, 2)["derived"]


# ------------------------------------------------------------------------------------------------- R4-11 to R4-13
def test_r4_11_picture_decisions_must_name_this_release(tmp_path):
    path = tmp_path / "resolutions.json"
    path.write_text(json.dumps({"release_id": "R-2026-11-01", "pictures": {
        SHA_P: {"decision": "clear", "by_role": "data custodian"}}}), encoding="utf-8")
    with pytest.raises(VettingError, match="name this release"):
        load_picture_decisions(path, RELEASE.release_id)
    path.write_text(json.dumps({"release_id": RELEASE.release_id, "pictures": {
        SHA_P: {"decision": "clear", "by_role": "data custodian"}}}), encoding="utf-8")
    assert load_picture_decisions(path, RELEASE.release_id)[SHA_P]["decision"] == "clear"


def test_r4_12_two_decisions_for_one_picture_are_refused(tmp_path):
    path = tmp_path / "resolutions.json"
    entry = {"by_role": "data custodian"}
    path.write_text('{"pictures": {"%s": %s, "%s": %s}}' % (
        SHA_P, json.dumps({**entry, "decision": "withhold"}), SHA_P.upper(), json.dumps({**entry, "decision": "clear"})),
        encoding="utf-8")
    with pytest.raises(VettingError, match="same picture"):
        load_picture_decisions(path)
    path.write_text('{"pictures": {"%s": %s, "%s": %s}}' % (
        SHA_P, json.dumps({**entry, "decision": "withhold"}), SHA_P, json.dumps({**entry, "decision": "clear"})),
        encoding="utf-8")
    with pytest.raises(VettingError, match="same key twice"):
        load_picture_decisions(path)


@pytest.mark.parametrize("content", ["[]", '"text"', '{"documents": []}'])
def test_r4_13_a_resolutions_file_that_is_not_an_object_is_refused(tmp_path, content):
    path = tmp_path / "resolutions.json"
    path.write_text(content, encoding="utf-8")
    with pytest.raises(VettingError):
        load_resolutions(path)
        load_picture_decisions(path)


# -------------------------------------------------------------------------------------------------------- R4-14
def test_r4_14_a_known_miss_failure_is_a_refusal_not_a_traceback(tmp_path, monkeypatch, capsys):
    from themis_shield import integration, startup
    from themis_shield.router import GateFailure
    folder = tmp_path / "rel"
    folder.mkdir()
    (folder / "a.txt").write_text(CLEAN, encoding="utf-8")
    config = tmp_path / "local.toml"
    config.write_text("[gate]\nsynthetic_only = true\n", encoding="utf-8")
    h = harness(tmp_path / "h")
    monkeypatch.setattr(integration, "build_router", lambda path: h.router)
    monkeypatch.setattr(startup, "check_models", lambda router: None)
    monkeypatch.setattr(startup, "check_canary", lambda router: None)

    def failing(*args, **kwargs):
        raise GateFailure("BLOCK:known-miss-unreadable")
    monkeypatch.setattr(vetting, "vet_release", failing)
    argv = [str(folder), "--out", str(tmp_path / "out"), "--codebook", str(tmp_path / "codebook.db"),
            "--asset", "DA-0042", "--object", "synthetic", "--release", "R-1", "--purpose", "Coverage",
            "--route", "cloud-deidentified", "--config", str(config)]
    assert vetting.main(argv) == 2
    assert "refused" in capsys.readouterr().err
