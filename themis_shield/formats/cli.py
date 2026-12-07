"""themis extract: show what the gate will read from a file, before anything else runs.

    themis extract FILE [FILE ...]            the text package, as the gate checks it
    themis extract FILE --summary             surfaces per kind and the parts not read (no content)
    themis extract FILE --json                surfaces and unread parts as JSON
    themis extract --ocr-status               whether OCR can run here, and the model files' sha256
    themis extract FILE --package OUT.zip     one zip: manifest.json, surfaces.jsonl, clean.md (NOT de-identified)

Local only: nothing is sent anywhere. The output contains the file's content; treat it like the file.
"""

from __future__ import annotations

import argparse
import json
import sys
from collections import Counter


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="themis extract", description=__doc__.split("\n\n")[0])
    parser.add_argument("files", nargs="*")
    parser.add_argument("--summary", action="store_true")
    parser.add_argument("--json", action="store_true")
    parser.add_argument("--ocr-status", action="store_true")
    parser.add_argument("--package", default=None, metavar="OUT.zip",
                        help="write the clean package of ONE file (not de-identified; a new file, never overwritten)")
    args = parser.parse_args(argv)
    sys.stdout.reconfigure(encoding="utf-8")
    from . import FormatError, extract, render
    if args.ocr_status:
        from . import ocr
        reason = ocr.available()
        print("OCR: ready" if reason is None else f"OCR: not available ({reason})")
        if reason is None:
            for name, digest in ocr.model_manifest().items():
                print(f"  {name}: {digest}")
        return 0 if reason is None else 1
    if args.package is not None:
        return _package(args.files, args.package)
    status = 0
    for name in args.files:
        try:
            extraction = extract(name)
        except FormatError as error:
            print(f"{name}: not read ({error})", file=sys.stderr)
            status = 2
            continue
        if args.json:
            print(json.dumps({"file": name, "format": extraction.format,
                              "surfaces": [vars(s) for s in extraction.surfaces],
                              "not_read": [vars(u) for u in extraction.unreadable]}, ensure_ascii=False, indent=1))
        elif args.summary:
            kinds = Counter(s.kind for s in extraction.surfaces)
            reasons = Counter(u.reason for u in extraction.unreadable)
            print(f"{name}: {extraction.format}, {len(extraction.surfaces)} surfaces "
                  f"({', '.join(f'{k} {v}' for k, v in sorted(kinds.items()))}); "
                  + ("every part read" if not reasons else
                     "held: " + ", ".join(f"{k} x{v}" for k, v in sorted(reasons.items()))))
        else:
            print(render(extraction))
        if extraction.unreadable:
            status = max(status, 1)
    return status


def _package(files: list[str], out: str) -> int:
    from pathlib import Path
    from . import FormatError, extract, render
    from .package import build_extract_package, write_zip
    if len(files) != 1:
        print("themis extract --package takes exactly one file", file=sys.stderr)
        return 2
    target = Path(out)
    if target.exists():
        print(f"{out}: already exists; the package is never written over an existing file", file=sys.stderr)
        return 2
    source = Path(files[0])
    try:
        extraction = extract(source)
    except FormatError as error:
        print(f"{files[0]}: not read ({error})", file=sys.stderr)
        return 2
    target.write_bytes(write_zip(build_extract_package(source.read_bytes(), extraction, render(extraction))))
    print(f"{out}: {len(extraction.surfaces)} surfaces" + ("" if extraction.complete else ", file held: parts not read"))
    return 0 if extraction.complete else 1
