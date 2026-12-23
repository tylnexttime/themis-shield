"""0.6.2: a person's "exclude" always keeps the document out of the release.

In 0.6.1 an exclusion was looked at only for a document still held in the new run. Whenever the gate would release it by
itself (its pictures were decided, a detector found less, the file or its number had changed), the exclusion was ignored
and the document was released, in most cases with every check passing. Pictures are built by hand as Extractions, as in
test_review4_vetting; every value is invented."""

from __future__ import annotations

from dataclasses import replace
import json
import zipfile

import pytest

from themis_shield import vetting
from themis_shield.vault import InMemoryVault
from themis_shield.vetting import VettingError, load_picture_decisions, load_resolutions, sha256_text, vet_release

from router_fakes import NOW, Finders, harness
from test_review4_vetting import CLEAN, RELEASE, SHA_P, _item, _picture_docx
from test_vetting import UnsureFinders

HELD = "Ravi Example leads the synthetic night desk."         # held while UnsureFinders looks, released by Finders
OTHER = "The room list was read out and nothing was added."
REASON = "ASK:exclusion-not-applied"


def _vet(tmp_path, docs, resolutions=None, *, pictures=None, out="out", finders=UnsureFinders, **options):
    h = harness(tmp_path / f"h-{out}")
    h.router.targets = replace(h.router.targets, llm_client=finders())
    target = tmp_path / out
    record = vet_release(h.router, docs, RELEASE, target, resolutions=resolutions, picture_decisions=pictures, now=NOW,
                         codebook_vault=InMemoryVault(clock=lambda: NOW), package=True, operator_record=True, **options)
    rows = {row["index"]: row for row in record["part3_run"]["documents"]}
    return record, rows, sorted(path.name for path in (target / "release").iterdir()), target


def _entry(text, resolution="exclude", **extra):
    return {"sha256": sha256_text(text), "resolution": resolution, "by_role": "data custodian", "note": "", **extra}


def _pictures(decision):
    return {SHA_P: {"decision": decision, "by_role": "data custodian", "note": ""}}


def _word_file():
    layouts: dict = {}
    return _item("minutes.docx", _picture_docx(CLEAN, "Room 4"), layouts), layouts


def _check(record):
    return next(c for c in record["part6_inspection"]["automated"] if c["check"].startswith("ASK resolutions"))


# ------------------------------------------------------------------------------- the exclusion matches: it is applied
@pytest.mark.parametrize("decision, mode, checked", [
    ("clear", "review", "current"), ("clear", "review", "older"), ("withhold", "review", "older"),
    (None, "block", "older")])
def test_an_excluded_document_stays_out_when_its_pictures_no_longer_hold_it(tmp_path, decision, mode, checked):
    item, layouts = _word_file()
    pictures = _pictures(decision) if decision else None
    text = vetting._picture_units(item.extraction, mode, pictures or {} if checked == "current" else {})[0]
    entry = _entry(item[1], checked_sha256=sha256_text(text))
    record, rows, released, target = _vet(tmp_path, [item], {1: entry}, pictures=pictures, pictures_mode=mode,
                                          layouts=layouts)
    assert released == [] and not rows[1]["derived"] and rows[1]["derived_sha256"] is None
    assert rows[1]["resolution"] == {"resolution": "exclude", "by_role": "data custodian", "note": ""}
    assert record["part3_run"]["unresolved_asks"] == [] and record["status"] == "ready-for-review"
    with zipfile.ZipFile(target / "clean-package.zip") as archive:
        manifest = json.loads(archive.read("manifest.json"))
        assert manifest["released"] == 0 and "committee" not in archive.read("clean.md").decode("utf-8")


def test_an_excluded_document_stays_out_when_the_detectors_find_less_than_before(tmp_path):
    _, rows, released, _ = _vet(tmp_path, [("a.txt", HELD)], {1: _entry(HELD)}, finders=Finders)
    assert rows[1]["reasons"] == [] and rows[1]["decision"] == "RELEASE"       # nothing holds it: the gate would release
    assert released == [] and rows[1]["resolution"]["resolution"] == "exclude"


# --------------------------------------------------------------------- it does not match exactly: the document is held
@pytest.mark.parametrize("docs, entries, held, released", [
    ([("a.txt", OTHER)], {1: _entry(CLEAN)}, [1], []),                                        # edited since
    ([("0.txt", OTHER), ("a.txt", CLEAN + " Edited.")], {1: _entry(CLEAN)}, [1, 2], []),      # edited and moved
    ([("a.txt", OTHER)], {7: _entry(CLEAN)}, [1], []),                                        # no such number any more
    ([("0.txt", OTHER), ("a.txt", CLEAN)], {1: _entry(CLEAN)}, [1, 2], []),                   # a file added before it
    ([("b.txt", CLEAN), ("c.txt", OTHER)], {3: _entry(CLEAN)}, [1, 2], []),                   # files before it removed
    ([("0.txt", OTHER), ("a-old.txt", CLEAN), ("a.txt", CLEAN + " Edited.")], {1: _entry(CLEAN)}, [1, 2, 3], []),
    ([("a.txt", CLEAN), ("b.txt", CLEAN)], {1: _entry(CLEAN)}, [2], []),                      # an identical copy
    ([("a.txt", CLEAN)], {1: {**_entry(CLEAN), "sha256": sha256_text(CLEAN).upper()}}, [1], []),
], ids=["edited", "edited-and-moved", "no-such-number", "moved-down", "moved-up", "old-copy-left", "copy", "capitals"])
def test_an_exclusion_that_does_not_match_exactly_holds_the_document(tmp_path, docs, entries, held, released):
    record, rows, written, _ = _vet(tmp_path, docs, entries)
    assert record["part3_run"]["unresolved_asks"] == held and record["status"] == "incomplete"
    assert all(rows[n]["decision"] == "ASK" and rows[n]["reasons"] == [REASON] and rows[n]["resolution"] is None
               for n in held)
    assert written == released


def test_a_held_document_is_settled_by_an_entry_of_its_own(tmp_path):
    """Released or excluded for what it is now, whatever the old exclusion said; a copy a person released is released."""
    docs = [("0.txt", OTHER), ("a.txt", CLEAN)]
    _, rows, released, _ = _vet(tmp_path, docs, {1: _entry(OTHER, "release"), 2: _entry(CLEAN)}, out="one")
    assert released == ["doc-0001.txt"] and rows[2]["resolution"]["resolution"] == "exclude"
    copies = [("a.txt", CLEAN), ("b.txt", CLEAN)]
    record, _, released, _ = _vet(tmp_path, copies, {1: _entry(CLEAN), 2: _entry(CLEAN, "release")}, out="two")
    assert released == ["doc-0002.txt"] and record["status"] == "ready-for-review"


def test_while_an_excluded_document_cannot_be_found_nothing_is_released_by_itself(tmp_path):
    """Its content is nowhere in the release: it was changed, and may stand at any number, or was taken out. What a person
    released by its own hash still goes; so does everything once the one stale entry is corrected."""
    docs = [("0.txt", OTHER), ("a.txt", CLEAN + " Edited."), ("b.txt", HELD)]
    stale, mine = {1: _entry(CLEAN)}, {3: _entry(HELD, "release")}
    record, rows, released, _ = _vet(tmp_path, docs, {**stale, **mine})
    assert record["part3_run"]["unresolved_asks"] == [1, 2] and released == ["doc-0003.txt"]
    corrected = {2: _entry(CLEAN + " Edited."), **mine}
    record, _, released, _ = _vet(tmp_path, docs, corrected, out="corrected")
    assert released == ["doc-0001.txt", "doc-0003.txt"] and record["status"] == "ready-for-review"
    record, _, released, _ = _vet(tmp_path, [("a.txt", CLEAN)], {7: _entry(OTHER, "release")}, out="release-entry")
    assert released == ["doc-0001.txt"] and not _check(record)["passed"]       # a stale "release" holds nothing: a check


def test_an_exclusion_of_an_unreadable_file_is_not_met_by_another_unreadable_file(tmp_path):
    """Files that could not be read all have the same hash. The excluded one can be read now and stands at another number."""
    unreadable = "e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855:unreadable"
    docs = [("0.txt", OTHER), ("a.pdf", CLEAN), ("z.pdf", None, ("ocr-unavailable",))]
    record, _, released, target = _vet(tmp_path, docs, {1: {**_entry(CLEAN), "sha256": unreadable}})
    assert released == [] and record["status"] == "incomplete"
    with zipfile.ZipFile(target / "clean-package.zip") as archive:
        assert "committee" not in archive.read("clean.md").decode("utf-8")


def test_a_release_entry_never_applies_to_another_document(tmp_path):
    changed = "Ravi Example leaves the synthetic night desk."
    for name, docs in (("other-content", [("a.txt", changed)]), ("other-number", [("0.txt", changed), ("a.txt", HELD)])):
        record, _, released, _ = _vet(tmp_path, docs, {1: _entry(HELD, "release")}, out=name)
        assert released == [] and not _check(record)["passed"], name


def test_a_withheld_picture_that_changed_leaves_the_new_one_undecided(tmp_path):
    item, layouts = _word_file()
    stale = {"0" * 64: _pictures("withhold")[SHA_P]}
    record, rows, released, _ = _vet(tmp_path, [item], pictures=stale, layouts=layouts)
    assert released == [] and rows[1]["decision"] == "ASK" and record["status"] == "incomplete"


# ------------------------------------------------------------------------------------- what the person is told
def test_the_reason_has_a_text_and_a_next_step_and_no_value(tmp_path):
    record, _, _, target = _vet(tmp_path, [("contacts-of-mara.txt", OTHER)], {1: _entry(CLEAN)})
    markdown = (target / "vetting-record.md").read_text(encoding="utf-8")
    assert REASON == vetting.EXCLUSION_NOT_APPLIED and REASON in markdown
    assert vetting.EXCLUSION_NOT_APPLIED_TEXT in markdown and vetting.EXCLUSION_NOT_APPLIED_STEP in markdown
    assert vetting.EXCLUSION_NOT_APPLIED_STEP.startswith("What to do:") and "--operator-record" in markdown
    for value in ("contacts-of-mara", "room list", sha256_text(CLEAN), sha256_text(OTHER)):
        assert value not in markdown + json.dumps(record)
    clean = _vet(tmp_path, [("a.txt", CLEAN)], out="clean")[3]
    assert vetting.EXCLUSION_NOT_APPLIED_TEXT not in (clean / "vetting-record.md").read_text(encoding="utf-8")


def test_the_command_line_says_it_and_ends_incomplete(tmp_path, monkeypatch, capsys):
    from themis_shield import integration, startup
    h = harness(tmp_path)
    h.router.targets = replace(h.router.targets, llm_client=UnsureFinders())
    config = tmp_path / "local.toml"
    config.write_text("[gate]\nsynthetic_only = true\n", encoding="utf-8")
    monkeypatch.setattr(integration, "build_router", lambda path: h.router)
    monkeypatch.setattr(startup, "check_models", lambda router: None)
    monkeypatch.setattr(vetting, "_codebook_vault", lambda path, config: InMemoryVault(clock=lambda: NOW))
    folder = tmp_path / "rel"
    folder.mkdir()
    (folder / "a.txt").write_text(OTHER, encoding="utf-8")
    path = tmp_path / "resolutions.json"

    def run(out, documents):
        path.write_text(json.dumps({"documents": documents}), encoding="utf-8")
        code = vetting.main([str(folder), "--out", str(tmp_path / out), "--codebook", str(tmp_path / f"{out}.db"),
                             "--asset", "DA-0042", "--object", "synthetic-roster", "--release", "R-1", "--purpose",
                             "Coverage", "--route", "cloud-deidentified", "--config", str(config), "--resolutions",
                             str(path)])
        said = capsys.readouterr()
        return code, said.out + said.err
    code, said = run("one", {"1": _entry(CLEAN)})
    assert code == 3 and vetting.EXCLUSION_NOT_APPLIED_TEXT in said and "documents 1" in said
    assert not list((tmp_path / "one" / "release").iterdir())
    code, said = run("two", {"1": _entry(OTHER)})
    assert code == 0 and vetting.EXCLUSION_NOT_APPLIED not in said and not list((tmp_path / "two" / "release").iterdir())


# ----------------------------------------------------------------------------------- a file that says two things at once
def _load(tmp_path, text):
    path = tmp_path / "resolutions.json"
    path.write_text(text if isinstance(text, str) else json.dumps(text), encoding="utf-8")
    return load_resolutions(path), load_picture_decisions(path, RELEASE.release_id)


@pytest.mark.parametrize("second", ["01", "001", "\u0661"])
def test_two_entries_for_one_document_are_refused(tmp_path, second):
    """The later one used to replace the earlier without a word: "exclude" became "release"."""
    with pytest.raises(VettingError, match="same document"):
        _load(tmp_path, {"documents": {"1": _entry(HELD), second: _entry(HELD, "release")}})
    assert set(_load(tmp_path, {"documents": {"1": _entry(HELD), "2": _entry(OTHER, "release")}})[0]) == {1, 2}


def test_a_file_nested_beyond_reading_is_refused(tmp_path):
    with pytest.raises(VettingError, match="not valid JSON"):
        _load(tmp_path, "[" * 100_000)


def test_entries_under_a_misspelt_name_are_refused_and_a_comment_is_not(tmp_path):
    """"document" for "documents": the exclusion was never read, while the picture decisions beside it were."""
    for name in ("document", "Documents", "picture", "resolutions"):
        with pytest.raises(VettingError, match="documents or pictures") as refusal:
            _load(tmp_path, {"release_id": RELEASE.release_id, name: {"1": _entry(HELD)}, "pictures": _pictures("clear")})
        assert f'"{name}"' not in str(refusal.value)
    resolutions, pictures = _load(tmp_path, {"release_id": RELEASE.release_id, "note": "a comment", "reviewed": 2,
                                             "documents": {"1": _entry(HELD)}, "pictures": _pictures("clear")})
    assert set(resolutions) == {1} and set(pictures) == {SHA_P}


def test_a_number_that_is_not_one_is_refused_without_repeating_it(tmp_path):
    with pytest.raises(VettingError, match="keyed by document index") as refusal:
        _load(tmp_path, {"documents": {"\u00b2": _entry(HELD)}})
    assert "\u00b2" not in str(refusal.value)
