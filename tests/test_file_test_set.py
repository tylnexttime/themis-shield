"""The file test set (DEV-DEBT DD-45; release checklist item 6): what must never regress.

24 real-looking Office and OpenDocument files are generated at test time (tools/make_file_test_set.py: standard
library only, fixed seed, invented data; no binary file is in the repository) and read through the path
`themis extract` uses (tools/file_test_set_report.py: readers only, OCR switched off, no model loaded). Pinned:

(i)   every planted value in every file is in the extraction, or its file is held (never silently absent); and, as
      measured on 11/12/2026, every one of the 68 is in fact extracted;
(ii)  no file crashes a reader, and none is refused;
(iii) friction on the CLEAN half (files with no personal data at all) is at most what was measured on 11/12/2026:
      9 of 12 clean files held, 19 held parts (12 embedded objects or binary parts, 3 parts the generic reader
      could not read, 4 pictures). If a change lowers these, lower the figures here in the same commit, so the
      gain is kept. If one rises, the change made harmless files harder to release: decide that on purpose.

No library is needed (the generator uses zipfile and hand-written XML), so nothing is skipped; see docs/FORMATS.md,
"How it is checked", for why the set is not built with python-docx, openpyxl, python-pptx or odfpy.
"""

from __future__ import annotations

import importlib.util
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]

# Measured 11/12/2026 on feat/file-test-set (from 7cfe209): tools/file_test_set_report.py.
MEASURED_FILES = 24
MEASURED_CLEAN_FILES = 12
MEASURED_PLANTED_VALUES = 68
MEASURED_CLEAN_FILES_HELD = 9
MEASURED_CLEAN_HOLDS = 19
MEASURED_CLEAN_HOLDS_BY_CATEGORY = {"embedded-object": 12, "generic-reader": 3, "picture": 4}


def _load(name: str):
    if name in sys.modules:
        return sys.modules[name]
    spec = importlib.util.spec_from_file_location(name, ROOT / "tools" / f"{name}.py")
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


REPORT = _load("file_test_set_report")
GENERATOR = REPORT.load_generator()


@pytest.fixture(scope="module")
def measured(tmp_path_factory):
    folder = tmp_path_factory.mktemp("fileset")
    result = REPORT.measure_all(folder)
    result["folder"] = folder / "set"
    return result


def test_the_set_has_a_clean_half_and_a_planted_half(measured):
    rows = measured["files"]
    assert len(rows) == MEASURED_FILES
    clean = [r for r in rows if r["clean"]]
    assert len(clean) == MEASURED_CLEAN_FILES == len(rows) - len(clean)
    assert all(not r["planted"] for r in clean)
    assert all(r["planted"] for r in rows if not r["clean"])
    assert measured["summary"]["planted_values"] == MEASURED_PLANTED_VALUES
    assert {r["kind"] for r in rows} == {"docx", "xlsx", "pptx", "odt", "ods", "odp"}


def test_no_file_crashes_a_reader(measured):
    trouble = [(r["file"], r["status"], r.get("reason")) for r in measured["files"] if r["status"] != "read"]
    assert not trouble, f"files not read (a crash is 'crashed'; adapter-error is a crash turned into a refusal): {trouble}"


def test_every_planted_value_is_extracted_or_its_file_is_held(measured):
    absent = [(r["file"], p["value"], p["placed"]) for r in measured["files"] for p in r["planted"]
              if not p["found"] and not r["holds"]]
    assert not absent, f"planted values silently absent (not extracted, file not held): {absent}"


def test_every_planted_value_is_extracted(measured):
    """Stricter than (i), as measured: a hold elsewhere in the file must not be what covers a value."""
    missing = [(r["file"], p["value"], p["placed"]) for r in measured["files"] for p in r["planted"] if not p["found"]]
    assert not missing, f"planted values not in the extraction: {missing}"


def test_clean_half_friction_does_not_grow(measured):
    summary = measured["summary"]
    detail = {r["file"]: [(h["reason"], h["part"]) for h in r["holds"]] for r in measured["files"] if r["clean"]}
    assert summary["clean_files_held"] <= MEASURED_CLEAN_FILES_HELD, detail
    assert summary["clean_holds"] <= MEASURED_CLEAN_HOLDS, detail
    for category, count in summary["clean_holds_by_category"].items():
        assert count <= MEASURED_CLEAN_HOLDS_BY_CATEGORY.get(category, 0), (category, detail)


def test_no_planted_value_leaks_into_the_clean_half(measured):
    """The clean half is clean: none of the set's invented personal values is in any clean file's extraction."""
    from themis_shield.formats import extract, render
    values = {p["value"] for r in measured["files"] for p in r["planted"]}
    with REPORT.ocr_off():
        for row in (r for r in measured["files"] if r["clean"]):
            text = render(extract(measured["folder"] / row["file"]))
            assert not [v for v in values if v in text], row["file"]


def test_generation_is_deterministic():
    first, second = GENERATOR.build_all(), GENERATOR.build_all()
    assert [f.name for f in first] == [f.name for f in second]
    assert all(a.data == b.data for a, b in zip(first, second))
