"""DEV-DEBT DD-62 (review 4, R4-02): no hash of original, held, withheld or checked content in the vetting record.

Beside a de-identified copy, a hash of the original is an offline oracle: hash a guessed name into a placeholder's
place, or every four-digit door code, and compare. The record people sign (and may send with the release), the
derived documents and the clean package hold hashes of derived text only. The input hashes a resolutions file names
go to the operator-only record, written only with --operator-record, only under local-only/. Every value is invented.
"""

from __future__ import annotations

import hashlib
import json
import zipfile
from dataclasses import replace
from pathlib import Path

from themis_shield import vetting
from themis_shield.vault import InMemoryVault
from themis_shield.vetting import (
    assert_value_free, load_picture_decisions, load_resolutions, release_sha256, render_markdown, sha256_text,
    vet_release,
)

from router_fakes import NOW, harness
from test_review4_vetting import RELEASE, SHA_P, _item, _picture_docx
from test_vetting import CLEAN, UnsureFinders

PICTURE_BYTES = b"synthetic picture P"            # SHA_P is the sha256 of these bytes (test_review4_vetting)
NAMED = "Ravi Example chairs the synthetic timetable committee.\n"
DOOR = "SECRET\nThe synthetic door code is 4821.\n"
UNSURE = "Ravi Example leads the synthetic night desk."
PICTURE_BODY = "Ravi Example signed the synthetic minutes."
PICTURE_TEXT = "Signed by Quill Harrowgate"
VALUES = ("Ravi Example", "Quill Harrowgate", "4821")


def _documents():
    layouts: dict = {}
    picture = _item("minutes.docx", _picture_docx(PICTURE_BODY, PICTURE_TEXT), layouts)
    docs = [("a.txt", NAMED), ("b.txt", DOOR), ("c.txt", UNSURE), ("d.txt", CLEAN), picture]
    return docs, layouts


def _vet(tmp_path: Path, out: str, *, decisions=None, resolutions=None, **options):
    docs, layouts = _documents()
    h = harness(tmp_path / f"h-{out}")
    h.router.targets = replace(h.router.targets, llm_client=UnsureFinders())
    target = tmp_path / out
    record = vet_release(h.router, docs, RELEASE, target, resolutions=resolutions, now=NOW, picture_decisions=decisions,
                         layouts=layouts, package=True, codebook_vault=InMemoryVault(clock=lambda: NOW), **options)
    return record, target


def _secret_hashes(decisions_sets) -> set[str]:
    """Every hash of content that must not travel: each input as read, each text checked after any set of picture
    decisions, every picture's bytes, and the old release identity over the input hashes."""
    docs, _ = _documents()
    inputs = [item[1] for item in docs]
    hashes = {sha256_text(text) for text in inputs}
    hashes.add(hashlib.sha256(PICTURE_BYTES).hexdigest())
    assert SHA_P in hashes
    extraction = docs[-1].extraction
    for decisions in decisions_sets:
        checked = vetting._picture_units(extraction, "review", decisions or {})[0]
        hashes.add(sha256_text(checked))
    hashes.add(release_sha256([sha256_text(text) for text in inputs]))
    return hashes


def _travelling_files(target: Path) -> dict[str, str]:
    """Everything that may leave the operator's hands: the record (both copies), release/ and the package."""
    files = {name: (target / name).read_text(encoding="utf-8") for name in ("vetting-record.json", "vetting-record.md")}
    for path in sorted((target / "release").iterdir()):
        files[f"release/{path.name}"] = path.read_text(encoding="utf-8")
    package = target / "clean-package.zip"
    files["clean-package.zip (raw)"] = package.read_bytes().decode("latin-1")
    with zipfile.ZipFile(package) as archive:
        for name in archive.namelist():
            files[f"clean-package.zip/{name}"] = archive.read(name).decode("utf-8")
    return files


def _released_hashes(target: Path) -> set[str]:
    return {sha256_text(path.read_text(encoding="utf-8")) for path in (target / "release").iterdir()}


def _assert_no_secret_hash(target: Path, decisions_sets) -> None:
    secrets = _secret_hashes(decisions_sets)
    # A document released unchanged travels as itself: its hash is a derived hash (of text that travels anyway).
    unchanged = secrets & _released_hashes(target)
    assert unchanged == {sha256_text(CLEAN)}
    for name, content in _travelling_files(target).items():
        for digest in secrets - unchanged:
            # Whole, and as the 12-character prefix the Markdown table used to print.
            assert digest not in content and digest[:12] not in content, (name, digest)


def _withhold():
    return {SHA_P: {"decision": "withhold", "by_role": "data custodian", "note": ""}}


# --------------------------------------------------------------------------------------- the record holds no oracle
def test_no_hash_of_held_original_picture_or_checked_content_travels(tmp_path):
    held, held_target = _vet(tmp_path, "held")                          # the picture undecided, the ASK open
    assert held["status"] == "incomplete"
    _assert_no_secret_hash(held_target, [None])
    decided, decided_target = _vet(tmp_path, "decided", decisions=_withhold())
    assert decided["part3_run"]["derived"]["documents"] >= 2
    _assert_no_secret_hash(decided_target, [None, _withhold()])


def test_no_hash_travels_when_the_operator_record_is_written_too(tmp_path):
    _, target = _vet(tmp_path, "op", decisions=_withhold(), operator_record=True)
    _assert_no_secret_hash(target, [None, _withhold()])
    assert not any("operator" in name for name in _travelling_files(target))


# ------------------------------------------------------------------------------------------ the operator-only record
def test_the_operator_record_exists_only_with_the_option_and_only_under_local_only(tmp_path):
    _, default = _vet(tmp_path, "default")
    assert not [path for path in default.rglob("*") if "operator" in path.name.casefold()]
    _, target = _vet(tmp_path, "op", operator_record=True)
    found = [path.relative_to(target).as_posix() for path in target.rglob("*") if "operator" in path.name.casefold()]
    assert found == [f"local-only/{vetting.OPERATOR_RECORD}"]
    assert "vetting-record" not in vetting.OPERATOR_RECORD                # nobody takes it for the signable record
    with zipfile.ZipFile(target / "clean-package.zip") as archive:
        assert not any("operator" in name for name in archive.namelist())


def test_the_operator_record_holds_the_hashes_and_no_value(tmp_path):
    _, target = _vet(tmp_path, "op", operator_record=True)
    text = (target / "local-only" / vetting.OPERATOR_RECORD).read_text(encoding="utf-8")
    data = json.loads(text)
    assert data["schema"] == "themis-shield/operator-only-record" and data["note"].startswith("OPERATOR ONLY")
    docs, _ = _documents()
    by_index = {item["index"]: item for item in data["documents"]}
    assert [by_index[i]["sha256"] for i in range(1, 6)] == [sha256_text(item[1]) for item in docs]
    picture_doc = by_index[5]
    checked = vetting._picture_units(docs[-1].extraction, "review", {})[0]
    assert picture_doc["checked_sha256"] == sha256_text(checked)
    assert picture_doc["pictures"] == [{"number": 1, "sha256": SHA_P, "bytes": 1234, "decision": None}]
    assert data["release_sha256"] == release_sha256([sha256_text(item[1]) for item in docs])
    for value in VALUES + ("minutes.docx", "a.txt"):
        assert value not in text
    assert_value_free(text, VALUES)


# ----------------------------------------------------------------------------------------- a full resolution round
def test_a_full_resolution_round_from_the_operator_record(tmp_path):
    first, first_target = _vet(tmp_path, "one", operator_record=True)
    assert first["status"] == "incomplete" and first["part3_run"]["unresolved_asks"] == [3, 5]
    template = json.loads((first_target / "local-only" / vetting.OPERATOR_RECORD).read_text(encoding="utf-8"))[
        "resolutions_template"]
    assert set(template["documents"]) == {"3", "5"} and set(template["pictures"]) == {SHA_P}
    # An unfilled template is refused: it can never release anything.
    unfilled = tmp_path / "unfilled.json"
    unfilled.write_text(json.dumps(template), encoding="utf-8")
    try:
        load_resolutions(unfilled)
    except vetting.VettingError:
        pass
    else:
        raise AssertionError("an unfilled resolutions template was accepted")
    for entry in template["documents"].values():
        entry.update(resolution="release", by_role="data custodian", note="names are synthetic")
    template["pictures"][SHA_P].update(decision="withhold", by_role="data custodian")
    path = tmp_path / "resolutions.json"
    path.write_text(json.dumps(template), encoding="utf-8")
    resolutions = load_resolutions(path)
    decisions = load_picture_decisions(path, RELEASE.release_id)
    second, target = _vet(tmp_path, "two", resolutions=resolutions, decisions=decisions)
    assert second["status"] == "ready-for-review" and second["part3_run"]["unresolved_asks"] == []
    rows = {item["index"]: item for item in second["part3_run"]["documents"]}
    assert rows[3]["resolution"]["resolution"] == "release" and rows[3]["derived"]
    assert rows[5]["derived"] and rows[5]["pictures"][0]["decision"] == "withhold"
    released = (target / "release" / "doc-0005.txt").read_text(encoding="utf-8")
    assert "⟦IMG:1⟧ picture withheld" in released and "Quill" not in released
    _assert_no_secret_hash(target, [None, _withhold()])


def test_the_cli_says_where_the_hashes_are(tmp_path, monkeypatch, capsys):
    import themis_shield.integration as integration
    import themis_shield.startup as startup

    h = harness(tmp_path)
    h.router.targets = replace(h.router.targets, llm_client=UnsureFinders())
    config = tmp_path / "local.toml"
    config.write_text("[gate]\nsynthetic_only = true\n", encoding="utf-8")
    monkeypatch.setattr(integration, "build_router", lambda path: h.router)
    monkeypatch.setattr(startup, "check_models", lambda router: None)
    monkeypatch.setattr(vetting, "_codebook_vault", lambda path, config: InMemoryVault(clock=lambda: NOW))
    folder = tmp_path / "rel"
    folder.mkdir()
    for name, text in (("a.txt", NAMED), ("c.txt", UNSURE)):
        (folder / name).write_text(text, encoding="utf-8")

    def argv(out, *extra):
        return [str(folder), "--out", str(tmp_path / out), "--codebook", str(tmp_path / f"{out}.db"),
                "--asset", "DA-0042", "--object", "synthetic-roster", "--release", "R-1", "--purpose", "Coverage",
                "--route", "cloud-deidentified", "--config", str(config), *extra]

    assert vetting.main(argv("one")) == 3
    said = capsys.readouterr().out
    assert "--operator-record" in said and vetting.OPERATOR_RECORD in said
    assert not (tmp_path / "one" / "local-only" / vetting.OPERATOR_RECORD).exists()
    assert vetting.main(argv("two", "--operator-record")) == 3
    said = capsys.readouterr().out
    operator = tmp_path / "two" / "local-only" / vetting.OPERATOR_RECORD
    assert str(operator) in said and "never sign" in said
    template = json.loads(operator.read_text(encoding="utf-8"))["resolutions_template"]
    template["documents"]["2"].update(resolution="release", by_role="data custodian")
    resolutions = tmp_path / "resolutions.json"
    resolutions.write_text(json.dumps(template), encoding="utf-8")
    assert vetting.main(argv("three", "--resolutions", str(resolutions))) == 0
    assert (tmp_path / "three" / "release" / "doc-0002.txt").exists()


# ---------------------------------------------------------------------------------- the default record still holds
def test_the_default_record_still_validates(tmp_path):
    record, target = _vet(tmp_path, "out", decisions=_withhold())
    assert record["schema"] == "themis-shield/vetting-record" and record["schema_version"] == vetting.SCHEMA_VERSION
    assert [key for key in record if key.startswith("part")] == [
        "part1_identity", "part2_classification", "part3_run", "part4_effectiveness", "part5_codebook",
        "part6_inspection", "part7_signoffs"]
    assert "release_sha256" not in record["part1_identity"] and record["part1_identity"]["documents"] == 5
    for row in record["part3_run"]["documents"]:
        assert "sha256" not in row and "checked_sha256" not in row
        assert all("sha256" not in picture for picture in row["pictures"])
        assert (row["derived_sha256"] is not None) is row["derived"]
    derived = record["part3_run"]["derived"]
    assert derived["release_sha256"] and derived["documents"] == len(list((target / "release").iterdir()))
    assert record["part5_codebook"]["handle"].startswith("vet-")
    saved = json.loads((target / "vetting-record.json").read_text(encoding="utf-8"))
    assert saved == record
    assert (target / "vetting-record.md").read_text(encoding="utf-8") == render_markdown(record)
    assert_value_free(json.dumps(record) + render_markdown(record), VALUES)
