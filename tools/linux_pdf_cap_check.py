"""Check the POSIX memory cap of the PDF child (DEV-DEBT DD-53) on a Linux machine. One command, from the repository
root, with the dependencies installed (pypdfium2 at least):

    python tools/linux_pdf_cap_check.py

It builds two PDFs in a temporary folder: a flate bomb (a few MB on disk whose page content inflates to 2.5 GB, as
tests/test_formats_pdf_hostile.py builds one) and a small good PDF, and runs themis_shield.formats.extract() on both
under the shipped cap (Limits.max_pdf_child_bytes, 1.5 GB: RLIMIT_AS set in the child before Python starts). The
bomb must be refused "pdf-too-costly" before the time limit (so by the memory cap, not by the clock), and the good PDF
must be read. The last line printed is exactly one of

    PASS: POSIX PDF cap holds (bomb refused pdf-too-costly, good PDF read)
    FAIL: <what happened>

and the exit code is 0 or 1. Options: --cap-mb (default the shipped cap), --bomb-mb (default 2560), --seconds (the
child's time limit, default 120). If the cap does NOT hold, the child may take memory up to the bomb's size.

--scanned adds a third PDF (review 5, R5-14): one image-only page, a scanned letter, which loads OCR in the child under
the same cap. RLIMIT_AS counts every reservation (malloc arenas per thread, thread stacks, mapped libraries and
models), so a legitimate scanned page could be refused far below 1.5 GB resident; the child runs with
MALLOC_ARENA_MAX=2 for that reason. The scanned PDF must be read AND OCR must find the page's text: since 0.6.1 (DD-65)
a page held as page-not-rendered with no text found is a FAIL (before, the step passed whenever the page was not
refused, and printed PASS on a Linux machine where OCR had not run). It needs Pillow and the OCR extras.

--child-threads N (with --scanned, for measuring DD-65) runs the child's thread pools at N instead of the shipped
pdf_child.POSIX_CHILD_THREADS; it changes this run only.
"""

from __future__ import annotations

import argparse
import os
import sys
import tempfile
import time
import zlib
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))       # this repository's themis_shield

PASS_LINE = "PASS: POSIX PDF cap holds (bomb refused pdf-too-costly, good PDF read)"
GOOD_TEXT = "Quarterly report for the regional office, all figures final."
_LONG_TEXT = b"BT /F1 12 Tf 72 720 Td (" + GOOD_TEXT.encode() + b") Tj ET"
_FONT = b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>"


# ------------------------------------------------------------------------------------- the two PDFs (as the tests do)
def _write(path: Path, objs: dict[int, bytes]) -> Path:
    out, offsets = bytearray(b"%PDF-1.7\n%\xe2\xe3\xcf\xd3\n"), {}
    for num in sorted(objs):
        offsets[num] = len(out)
        out += f"{num} 0 obj\n".encode() + objs[num] + b"\nendobj\n"
    size = max(objs) + 1
    xref = len(out)
    out += f"xref\n0 {size}\n0000000000 65535 f \n".encode()
    for num in range(1, size):
        out += f"{offsets[num]:010d} 00000 n \n".encode()
    out += f"trailer\n<< /Size {size} /Root 1 0 R >>\nstartxref\n{xref}\n%%EOF\n".encode()
    path.write_bytes(bytes(out))
    return path


def _page_pdf(path: Path, content_object: bytes) -> Path:
    return _write(path, {1: b"<< /Type /Catalog /Pages 2 0 R >>", 2: b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
                         3: b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] /Resources << /Font << /F1 4 0 R "
                            b">> >> /Contents 5 0 R >>",
                         4: _FONT, 5: content_object})


def build_pdfs(folder: Path, bomb_mb: int = 2560) -> tuple[Path, Path]:
    """(bomb, good): the bomb's page content inflates to ``bomb_mb`` MB of spaces after the text."""
    good = _page_pdf(folder / "good.pdf", f"<< /Length {len(_LONG_TEXT)} >>\nstream\n".encode() + _LONG_TEXT
                     + b"\nendstream")
    comp = zlib.compressobj(9)
    body = bytearray(comp.compress(_LONG_TEXT + b"\n"))
    chunk = b" " * (1 << 20)
    for _ in range(bomb_mb):
        body += comp.compress(chunk)
    body += comp.flush()
    bomb = _page_pdf(folder / "bomb.pdf", f"<< /Filter /FlateDecode /Length {len(body)} >>\nstream\n".encode()
                     + bytes(body) + b"\nendstream")
    return bomb, good


def build_scanned(folder: Path) -> Path:
    """An image-only page (R5-14): GOOD_TEXT drawn large on a grey A4 scan at 150 dpi, embedded as a JPEG."""
    import io
    from PIL import Image, ImageDraw, ImageFont
    image = Image.new("L", (1240, 1754), 255)
    try:
        font = ImageFont.load_default(size=36)
    except TypeError:                                # Pillow before 10.1: a fixed small font
        font = ImageFont.load_default()
    ImageDraw.Draw(image).text((90, 200), GOOD_TEXT, fill=0, font=font)
    jpeg = io.BytesIO()
    image.save(jpeg, "JPEG", quality=90)
    data = jpeg.getvalue()
    content = b"q 612 0 0 792 0 0 cm /Im1 Do Q"
    return _write(folder / "scanned.pdf", {
        1: b"<< /Type /Catalog /Pages 2 0 R >>", 2: b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
        3: b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] /Resources << /XObject << /Im1 4 0 R >> >> "
           b"/Contents 5 0 R >>",
        4: (b"<< /Type /XObject /Subtype /Image /Width 1240 /Height 1754 /ColorSpace /DeviceGray /BitsPerComponent 8 "
            b"/Filter /DCTDecode /Length %d >>\nstream\n" % len(data)) + data + b"\nendstream",
        5: b"<< /Length %d >>\nstream\n" % len(content) + content + b"\nendstream"})


SCANNED_RULE = ("scanned rule (since 0.6.1, DD-65): read under the cap AND OCR finds the page's text. This page is "
                "drawn by the check with known text on it, so it is never blank: an empty read is a fault here, "
                "not a fact about the page")


def check_scanned(extract, render, limits, scanned: Path, clock=time.monotonic) -> tuple[bool, str, list[str]]:
    """R5-14: the scanned PDF is read under the cap (OCR loaded in the child), not refused, and (DD-65) OCR finds its
    text: a page that was read but not rendered or not OCR'd is a FAIL, not a quiet PASS."""
    started = clock()
    try:
        result = extract(scanned, limits)
    except Exception as error:
        reason = str(error) if type(error).__name__ == "FormatError" else f"{type(error).__name__}: {error}"
        return False, f"FAIL: scanned PDF refused with {reason!r} under the cap", [
            f"scanned: refused {reason!r} after {clock() - started:.1f} s"]
    held = sorted({u.reason for u in getattr(result, "unreadable", [])})
    found = "Quarterly report" in render(result)
    details = [f"scanned: read after {clock() - started:.1f} s, held: {held}, OCR found the text: {found}", SCANNED_RULE]
    if not found:
        # Review, 15/12/2026: an empty page and an unseen page are different silences. Both fail here (the page is
        # known to carry text), but the line says which one it was.
        how = ("the page could not be read (page-not-rendered)" if "page-not-rendered" in held
               else "the page was read and OCR returned no text")
        return False, (f"FAIL: scanned PDF read under the cap, but OCR did not find its text: {how} "
                       f"(held: {', '.join(held) or 'nothing'})"), details
    return True, "scanned: read under the cap, text found", details


# ------------------------------------------------------------------------------------------------------- the check
def check(extract, render, limits, bomb: Path, good: Path, clock=time.monotonic) -> tuple[bool, str, list[str]]:
    """Run ``extract`` on both PDFs. Returns (passed, final line, detail lines). ``extract`` raises
    themis_shield.formats.FormatError with a reason, or returns an Extraction; ``render`` turns that into text."""
    details: list[str] = []
    started = clock()
    try:
        result = extract(bomb, limits)
    except Exception as error:                     # FormatError carries a fixed reason, never file content
        took = clock() - started
        reason = str(error) if type(error).__name__ == "FormatError" else f"{type(error).__name__}: {error}"
        details.append(f"bomb: refused {reason!r} after {took:.1f} s")
        if reason != "pdf-too-costly":
            return False, f"FAIL: bomb refused with {reason!r}, not 'pdf-too-costly'", details
        if took >= limits.max_pdf_seconds:
            return False, (f"FAIL: bomb refused only by the time limit ({took:.0f} s), not by the memory cap"), details
    else:
        held = sorted({u.reason for u in getattr(result, "unreadable", [])})
        details.append(f"bomb: read after {clock() - started:.1f} s, held: {held}")
        return False, f"FAIL: bomb was read, not refused (held: {', '.join(held) or 'nothing'})", details
    started = clock()
    try:
        result = extract(good, limits)
    except Exception as error:
        reason = str(error) if type(error).__name__ == "FormatError" else f"{type(error).__name__}: {error}"
        details.append(f"good: refused {reason!r} after {clock() - started:.1f} s")
        return False, f"FAIL: good PDF refused with {reason!r} under the cap", details
    details.append(f"good: read after {clock() - started:.1f} s")
    if GOOD_TEXT not in render(result):
        return False, "FAIL: good PDF read, but its text is missing", details
    return True, PASS_LINE, details


def _visible_cores() -> int | str:
    try:
        return len(os.sched_getaffinity(0))
    except (AttributeError, OSError):
        return os.cpu_count() or "?"


def main(argv: list[str] | None = None, platform: str = os.name) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--cap-mb", type=int, default=None, help="RLIMIT_AS for the child (default: the shipped cap)")
    parser.add_argument("--bomb-mb", type=int, default=2560, help="what the bomb inflates to, in MB")
    parser.add_argument("--seconds", type=float, default=120, help="the child's time limit")
    parser.add_argument("--scanned", action="store_true", help="also read a scanned (image-only) page under the cap")
    parser.add_argument("--child-threads", type=int, default=None,
                        help="thread pools in the child for this run (default: the shipped POSIX_CHILD_THREADS)")
    args = parser.parse_args(argv)
    if args.child_threads is not None and args.child_threads < 1:
        parser.error("--child-threads must be 1 or more")
    if platform != "posix":
        print("FAIL: not a POSIX machine (this checks the RLIMIT_AS path; Windows uses a Job Object)")
        return 1
    try:
        from themis_shield.formats import Limits, extract, render
    except Exception as error:
        print(f"FAIL: themis_shield cannot be imported from this checkout ({type(error).__name__})")
        return 1
    try:
        import pypdfium2  # noqa: F401
    except ImportError:
        print("FAIL: pypdfium2 is not installed (pip install the repository's dependencies first)")
        return 1
    from themis_shield.formats import pdf_child
    if args.child_threads is not None:
        pdf_child.POSIX_CHILD_THREADS = args.child_threads
    cap = Limits().max_pdf_child_bytes if args.cap_mb is None else args.cap_mb * 1024 * 1024
    limits = Limits(max_pdf_child_bytes=cap, max_pdf_seconds=args.seconds, max_seconds=args.seconds + 60)
    version = getattr(pypdfium2, "V_PYPDFIUM2", "?")
    print(f"platform {sys.platform}, Python {sys.version.split()[0]}, pypdfium2 {version}")
    print(f"cap {cap // 2**20} MB (RLIMIT_AS), time limit {args.seconds:.0f} s, bomb inflates to {args.bomb_mb} MB")
    shipped = "shipped" if args.child_threads is None else "set by --child-threads"
    print(f"child thread pools {pdf_child.POSIX_CHILD_THREADS} ({shipped}), visible cores {_visible_cores()}")
    with tempfile.TemporaryDirectory(prefix="themis-pdf-cap-") as folder:
        bomb, good = build_pdfs(Path(folder), args.bomb_mb)
        print(f"bomb {bomb.stat().st_size // 1024} KB on disk, good {good.stat().st_size} bytes")
        passed, line, details = check(extract, render, limits, bomb, good)
        if passed and args.scanned:
            scanned_ok, scanned_line, scanned_details = check_scanned(extract, render, limits,
                                                                      build_scanned(Path(folder)))
            details += scanned_details
            if not scanned_ok:
                passed, line = False, scanned_line
    for detail in details:
        print(detail)
    print(line)
    return 0 if passed else 1


if __name__ == "__main__":
    sys.exit(main())
