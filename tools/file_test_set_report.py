"""Measure the file test set (tools/make_file_test_set.py) through the reading path `themis extract` uses.

    python tools/file_test_set_report.py --out DIR      writes DIR/measurement.md and DIR/measurement.json

Readers only, no model: each file goes through ``themis_shield.formats.extract`` and ``render``, as `themis extract`
does, with OCR switched off (``ocr.available`` answers "ocr-unavailable", the reason a machine without the OCR extra
gives). A picture is held either way; only its reason code differs (``picture-not-checked`` with OCR). Per file it
records: read or blocked, every part held with its reason, and for the planted files whether each planted value is in
the extracted text and in which surfaces. The files are generated into a temporary folder and deleted afterwards.
"""

from __future__ import annotations

import argparse
import contextlib
import importlib.util
import json
import re
import sys
import tempfile
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

PICTURE_REASONS = frozenset({"image", "picture-not-checked", "ocr-unavailable", "ocr-low-confidence", "image-too-large",
                             "image-not-decodable", "picture-frames-not-read", "ocr-models-missing",
                             "ocr-models-changed", "picture-part-too-large"})
SWEEP_SUFFIX = "(text and names not read above)"


def load_generator():
    """tools/make_file_test_set.py as a module, loaded once (tools/ is not a package)."""
    if "make_file_test_set" in sys.modules:
        return sys.modules["make_file_test_set"]
    spec = importlib.util.spec_from_file_location("make_file_test_set", ROOT / "tools" / "make_file_test_set.py")
    module = importlib.util.module_from_spec(spec)
    sys.modules["make_file_test_set"] = module
    spec.loader.exec_module(module)
    return module


def category(reason: str) -> str:
    """Why a part was held, in the terms of DD-45: a picture (held by design until a person decides it), an embedded
    object or binary part held by the Office/ODF adapters, or a part the generic reader could not read."""
    if reason in PICTURE_REASONS:
        return "picture"
    if reason in ("embedded-object", "macro"):
        return "embedded-object"
    if reason == "unknown-part":
        return "generic-reader"
    return "other"


@contextlib.contextmanager
def ocr_off():
    """No model is loaded: OCR reports itself unavailable for the duration."""
    from themis_shield.formats import ocr
    saved = ocr.available
    ocr.available = lambda: "ocr-unavailable"
    try:
        yield
    finally:
        ocr.available = saved


def _generic(address: str) -> bool:
    return address.startswith("part ") and not address.endswith(SWEEP_SUFFIX)


def _part_name(address: str) -> str:
    """"part ppt/slideMasters/slideMaster1.xml drawing descr" -> "ppt/slideMasters/slideMaster1.xml"."""
    match = re.match(r"part (.+?\.(?:xml|vml|rels))(?: |$)", address)
    return match.group(1) if match else address[len("part "):]


def measure_file(path: Path, item) -> dict:
    from themis_shield.formats import FormatError, extract, render
    row = {"file": item.name, "kind": item.kind, "clean": item.clean, "title": item.title,
           "features": item.features, "office_like": item.office_like}
    try:
        extraction = extract(path)
    except FormatError as error:
        row.update(status="blocked", reason=str(error), holds=[], planted=[
            {"value": p.value, "placed": p.where, "found": False, "surfaces": []} for p in item.planted])
        return row
    except Exception as error:          # a reader crash: what the test must never see
        row.update(status="crashed", reason=type(error).__name__, holds=[], planted=[])
        return row
    package = render(extraction)
    row["status"] = "read"
    row["holds"] = [{"reason": u.reason, "part": u.address, "category": category(u.reason)}
                    for u in extraction.unreadable]
    planted = []
    for p in item.planted:
        where = [s.address for s in extraction.surfaces if p.value in s.text or p.value in s.address]
        planted.append({"value": p.value, "placed": p.where, "found": bool(where) and p.value in package,
                        "surfaces": where, "generic_reader_only": bool(where) and all(_generic(a) for a in where)})
    row["planted"] = planted
    generic = [s for s in extraction.surfaces if _generic(s.address)]
    sweep = [s for s in extraction.surfaces if s.address.endswith(SWEEP_SUFFIX)]
    row["surfaces"] = len(extraction.surfaces)
    row["chars"] = sum(len(s.text) for s in extraction.surfaces)
    row["generic_parts"] = sorted({_part_name(s.address) for s in generic})
    row["generic_chars"] = sum(len(s.text) for s in generic)
    row["sweep_surfaces"] = len(sweep)
    row["sweep_chars"] = sum(len(s.text) for s in sweep)
    row["pictures"] = len(extraction.pictures)
    return row


def measure_all(folder: Path | None = None) -> dict:
    """Generate the set (into ``folder``, or a temporary folder that is removed) and measure every file."""
    generator = load_generator()
    with contextlib.ExitStack() as stack:
        if folder is None:
            folder = Path(stack.enter_context(tempfile.TemporaryDirectory(prefix="themis-fileset-")))
        files = generator.write_all(Path(folder) / "set")
        with ocr_off():
            rows = [measure_file(Path(folder) / "set" / item.name, item) for item in files]
    return {"seed": generator.SEED, "libraries": generator.library_status(), "files": rows,
            "summary": summarise(rows)}


def summarise(rows: list[dict]) -> dict:
    clean = [r for r in rows if r["clean"]]
    planted = [p for r in rows if not r["clean"] for p in r["planted"]]
    clean_holds = [h for r in clean for h in r["holds"]]
    silently_absent = [(r["file"], p["value"]) for r in rows for p in r["planted"]
                       if not p["found"] and not r["holds"] and r["status"] == "read"]
    return {
        "files": len(rows), "clean_files": len(clean), "planted_files": len(rows) - len(clean),
        "read": sum(r["status"] == "read" for r in rows), "blocked": sum(r["status"] == "blocked" for r in rows),
        "crashed": sum(r["status"] == "crashed" for r in rows),
        "clean_files_held": sum(bool(r["holds"]) for r in clean),
        "clean_holds": len(clean_holds),
        "clean_holds_by_category": dict(sorted(Counter(h["category"] for h in clean_holds).items())),
        "clean_holds_by_reason": dict(sorted(Counter(h["reason"] for h in clean_holds).items())),
        "clean_files_held_by_category": {c: sum(any(h["category"] == c for h in r["holds"]) for r in clean)
                                         for c in ("picture", "embedded-object", "generic-reader", "other")},
        "clean_files_held_other_than_pictures": sum(any(h["category"] != "picture" for h in r["holds"])
                                                    for r in clean),
        "planted_values": len(planted), "planted_found": sum(p["found"] for p in planted),
        "planted_found_by_generic_reader_only": sum(p.get("generic_reader_only", False) for p in planted),
        "planted_files_held": sum(bool(r["holds"]) or r["status"] != "read" for r in rows if not r["clean"]),
        "silently_absent": silently_absent,
        "generic_chars_clean": sum(r.get("generic_chars", 0) for r in clean),
        "chars_clean": sum(r.get("chars", 0) for r in clean),
    }


def _cell(text) -> str:
    return str(text).replace("|", "\\|").replace("\n", " ")


def markdown(result: dict) -> str:
    s = result["summary"]
    lines = [
        f"RESULT: {s['files']} files; clean half: {s['clean_files_held']} of {s['clean_files']} held for friction; "
        f"planted values: {s['planted_found']} of {s['planted_values']} extracted, {s['planted_files_held']} files held",
        "",
        f"Seed {result['seed']}. Libraries named by the brief: "
        + ", ".join(f"{k} {v}" for k, v in result["libraries"].items())
        + " (none used: the set is written with the standard library).",
        "",
        f"Read {s['read']}, blocked {s['blocked']}, crashed {s['crashed']}. Clean half: {s['clean_holds']} held parts "
        f"in {s['clean_files_held']} files; by category {s['clean_holds_by_category']}; files held for a reason other "
        f"than a picture: {s['clean_files_held_other_than_pictures']}. Generic reader text on the clean half: "
        f"{s['generic_chars_clean']} of {s['chars_clean']} characters. Planted values found only in a generic-reader "
        f"surface: {s['planted_found_by_generic_reader_only']}. Planted values silently absent (not found, file not "
        f"held): {len(s['silently_absent'])}.",
        "",
        "| File | Clean | Status | Held parts (reason: part) | Planted found | Generic reader parts (chars) |",
        "|---|---|---|---|---|---|",
    ]
    for r in result["files"]:
        holds = "; ".join(f"{h['reason']}: `{h['part']}`" for h in r["holds"]) or "none"
        if r["status"] != "read":
            holds = f"{r['status']} ({r['reason']})"
        found = "" if r["clean"] else f"{sum(p['found'] for p in r['planted'])} of {len(r['planted'])}"
        generic = ", ".join(f"`{p}`" for p in r.get("generic_parts", [])) or "none"
        lines.append(f"| {r['file']} | {'yes' if r['clean'] else 'no'} | {r['status']} | {_cell(holds)} | {found} | "
                     f"{_cell(generic)} ({r.get('generic_chars', 0)}) |")
    lines += ["", "Planted values (invented), where they were put and the surfaces they were found in:", "",
              "| File | Value | Placed | Found | Surfaces |", "|---|---|---|---|---|"]
    for r in result["files"]:
        for p in r["planted"]:
            lines.append(f"| {r['file']} | {_cell(p['value'])} | {_cell(p['placed'])} | "
                         f"{'yes' if p['found'] else 'NO'} | {_cell('; '.join(p['surfaces'][:4]))} |")
    return "\n".join(lines) + "\n"


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--out", required=True, help="folder for measurement.md and measurement.json")
    args = parser.parse_args(argv)
    result = measure_all()
    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    (out / "measurement.json").write_text(json.dumps(result, indent=1, ensure_ascii=False), encoding="utf-8")
    (out / "measurement.md").write_text(markdown(result), encoding="utf-8")
    print(markdown(result).splitlines()[0])
    return 0


if __name__ == "__main__":
    sys.exit(main())
