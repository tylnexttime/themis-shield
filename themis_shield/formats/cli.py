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


def _package(files: list[str], out: str) -> int:  # noqa: C901
    """Review 4, R4-15: the target is created exclusively before anything is read (an existing file, or one that
    appears while OCR runs, is never written over); the input is hashed once, before extraction, and the package is
    refused if the file changed by the time it is written; any OSError is a one-line message and 2; a failed run
    leaves no file behind."""
    import hashlib
    import os
    from pathlib import Path
    from . import FormatError, extract, render
    from .package import build_extract_package, write_zip
    if len(files) != 1:
        print("themis extract --package takes exactly one file", file=sys.stderr)
        return 2
    target, source = Path(out), Path(files[0])
    try:
        handle = open(target, "xb")
    except FileExistsError:
        print(f"{out}: already exists; the package is never written over an existing file", file=sys.stderr)
        return 2
    except OSError as error:
        print(f"{out}: cannot be created ({error.strerror or type(error).__name__})", file=sys.stderr)
        return 2
    written = False
    try:
        try:
            data = source.read_bytes()
        except OSError as error:
            print(f"{files[0]}: cannot be read ({error.strerror or type(error).__name__})", file=sys.stderr)
            return 2
        digest, size = hashlib.sha256(data).hexdigest(), len(data)
        try:
            extraction = extract(source)
        except FormatError as error:
            print(f"{files[0]}: not read ({error})", file=sys.stderr)
            return 2
        try:
            after = hashlib.sha256()
            with open(source, "rb") as reread:
                while chunk := reread.read(1 << 20):
                    after.update(chunk)
            changed = os.path.getsize(source) != size or after.hexdigest() != digest
        except OSError:
            changed = True
        if changed:
            print(f"{files[0]}: changed while it was read; no package written", file=sys.stderr)
            return 2
        try:
            handle.write(write_zip(build_extract_package(data, extraction, render(extraction))))
            handle.close()
        except OSError as error:
            print(f"{out}: cannot be written ({error.strerror or type(error).__name__})", file=sys.stderr)
            return 2
        written = True
    finally:
        if not written:
            try:
                handle.close()
            finally:
                try:
                    target.unlink()
                except OSError:
                    pass
    print(f"{out}: {len(extraction.surfaces)} surfaces" + ("" if extraction.complete else ", file held: parts not read"))
    return 0 if extraction.complete else 1
