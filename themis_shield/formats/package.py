"""The clean package: one deterministic zip per run of `themis extract --package` or `themis vet --package`.

    manifest.json    what went in, what was held and why, hashes, versions (value-free for vet)
    surfaces.jsonl   one line per surface: document, address, kind, text
    clean.md         the text, one section per document

`themis vet --package`: the surfaces and clean.md are the DE-IDENTIFIED derived documents (only those released), cut
back into their surfaces; the manifest holds counts, reason codes and hashes, never a name or a value, and is checked
against every protected value like the vetting record. `themis extract --package`: the same shape for one file, but
NOT de-identified (it is what the gate reads; the manifest says so, and so does the first line of clean.md).

Deterministic: the same input gives the same bytes (for vet: the same input and the same codebook, since the
placeholders are keyed by the release's codebook). Members in a fixed order, a fixed timestamp (1980-01-01), fixed
permissions, JSON with sorted keys, LF line ends, no run time and no machine name inside. Member names are fixed
literals (never a file name from the input), so nothing in a package can point outside it.
"""

from __future__ import annotations

import hashlib
import io
import json
import platform
import zipfile
from typing import Any, Iterable, Mapping, Sequence

PACKAGE_FORMAT = "themis-clean-package"
PACKAGE_VERSION = 1
_EPOCH = (1980, 1, 1, 0, 0, 0)


def _json(value: Any) -> str:
    return json.dumps(value, sort_keys=True, ensure_ascii=False, separators=(",", ": "), indent=1) + "\n"


def write_zip(members: Mapping[str, str]) -> bytes:
    """A zip of text members with fixed metadata: identical input, identical bytes."""
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as archive:
        for name in ("manifest.json", "surfaces.jsonl", "clean.md"):
            info = zipfile.ZipInfo(name, date_time=_EPOCH)
            info.compress_type = zipfile.ZIP_DEFLATED
            info.external_attr = 0o100644 << 16
            info.create_system = 0
            archive.writestr(info, members[name].encode("utf-8"), compresslevel=9)
    return buffer.getvalue()


def versions() -> dict:
    """What produced the package. No machine name, no time: those would make two runs differ."""
    from .. import __version__
    from . import ocr
    found = {"themis_shield": __version__, "python": platform.python_version(), "package_format": PACKAGE_VERSION}
    if ocr.available() is None:
        found["ocr_models_sha256"] = ocr.model_manifest()
    return found


def split_derived(original: str, derived: str, replacements: Sequence, layout, kinds: Sequence[str]) -> list[dict] | None:
    """Cut a de-identified text back into the surfaces of the original's layout.

    The substitution replaced spans of ``original`` with tokens and escaped literal text in between; replaying that
    piece by piece over the layout gives each piece's de-identified text. If a replacement crosses a piece boundary,
    or the pieces do not join back into exactly ``derived``, the cut is unsafe: None (the caller keeps the document
    as one surface)."""
    from ..placeholders import escape_literals
    spans = sorted(((r.original_span.start, r.original_span.end, r.token) for r in replacements), key=lambda item: item[0])
    out, pieces, at = [], [], 0
    for index, role, start, end in layout:
        text, cursor = [], start
        while at < len(spans) and spans[at][0] < end:
            begin, finish, token = spans[at]
            if begin < start or finish > end:
                return None                     # a replacement across a boundary: cannot cut here
            text.extend((escape_literals(original[cursor:begin]), token))
            cursor = finish
            at += 1
        text.append(escape_literals(original[cursor:end]))
        piece = "".join(text)
        out.append(piece)
        pieces.append((index, role, piece))
    if at != len(spans) or "".join(out) != derived:
        return None
    surfaces: dict[int, dict] = {}
    for index, role, piece in pieces:
        if index is None:
            continue
        entry = surfaces.setdefault(index, {"kind": kinds[index]})
        if role == "address":
            # "[<address>]" or "[<address>] (<kind>)": the kind is known, so the address is what lies between.
            suffix = "]" if kinds[index] == "body" else f"] ({kinds[index]})"
            if not (piece.startswith("[") and piece.endswith(suffix)):
                return None
            entry["address"] = piece[1:len(piece) - len(suffix)]
        else:
            entry["text"] = piece
    return [surfaces[i] for i in sorted(surfaces)]


def build_vet_package(documents: Iterable[Mapping[str, Any]], release: Mapping[str, Any]) -> dict[str, str]:
    """Members for `themis vet --package`. ``documents``: one mapping per vetted document, in order: index, decision,
    reasons, input_sha256, derived_sha256 (None if not released), derived (text or None), surfaces (list or None)."""
    manifest_docs, lines, sections = [], [], []
    for doc in documents:
        name = f"doc-{doc['index']:04d}"
        released = doc.get("derived") is not None
        surfaces = doc.get("surfaces") if released else None
        manifest_docs.append({
            "document": name, "decision": doc["decision"], "reasons": list(doc["reasons"]),
            # No hash of the input (review 4, R4-02): with the de-identified text beside it, a hash of the original is
            # an offline oracle (hash a guessed name into the placeholder's place; brute-force a short held text).
            "derived_sha256": doc.get("derived_sha256"),
            "released": released,
            "surfaces": (len(surfaces) if surfaces is not None else (1 if released else 0)),
            "cut_into_surfaces": surfaces is not None,
        })
        if not released:
            continue
        for number, surface in enumerate(surfaces or [{"address": "document", "kind": "body",
                                                       "text": doc["derived"]}], start=1):
            lines.append(json.dumps({"document": name, "surface": number, "address": surface["address"],
                                     "kind": surface["kind"], "text": surface["text"]},
                                    sort_keys=True, ensure_ascii=False))
        sections.append(f"## {name}\n\n{doc['derived'].rstrip(chr(10))}\n")
    manifest = {
        "format": PACKAGE_FORMAT, "deidentified": True, "release": dict(release), "documents": manifest_docs,
        "released": sum(1 for d in manifest_docs if d["released"]), "versions": versions(),
        "note": "Derived, de-identified documents only; names never travel (documents are numbered). The codebook "
                "that restores the placeholders is not in this package.",
    }
    return {"manifest.json": _json(manifest), "surfaces.jsonl": "".join(line + "\n" for line in lines),
            "clean.md": "# De-identified release\n\n" + "\n".join(sections)}


def build_extract_package(file_bytes: bytes, extraction, rendered: str) -> dict[str, str]:
    """Members for `themis extract FILE --package`: what the gate reads from one file. NOT de-identified."""
    manifest = {
        "format": PACKAGE_FORMAT, "deidentified": False,
        "input": {"sha256": hashlib.sha256(file_bytes).hexdigest(), "bytes": len(file_bytes),
                  "format": extraction.format},
        "complete": extraction.complete,
        "held": [{"address": item.address, "reason": item.reason} for item in extraction.unreadable],
        "surfaces": len(extraction.surfaces), "versions": versions(),
        "note": "NOT de-identified: the text the gate reads from this file, before any detection. Treat it like the "
                "file itself.",
    }
    lines = [json.dumps({"surface": n, "address": s.address, "kind": s.kind, "text": s.text},
                        sort_keys=True, ensure_ascii=False) for n, s in enumerate(extraction.surfaces, start=1)]
    return {"manifest.json": _json(manifest), "surfaces.jsonl": "".join(line + "\n" for line in lines),
            "clean.md": "<!-- NOT de-identified: what the gate reads from this file. -->\n\n" + rendered}
