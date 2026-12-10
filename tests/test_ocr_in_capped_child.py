"""OCR inside the capped PDF child (finding of 10/12/2026). With DirectML the child's job commit reached the 1,536 MB
cap and every scanned PDF was refused "pdf-too-costly"; the child now runs OCR on the CPU unless THEMIS_OCR_DEVICE
forces the GPU (dml or gpu). The variable is read from a closed list (pre-release review of 0.6, finding 2): any other
value means the CPU in both places. Every picture is drawn here; values are invented."""

from __future__ import annotations

import importlib.util
import os

import pytest

from themis_shield.formats import extract, ocr, pdf_child
from themis_shield.formats.base import DEFAULT_LIMITS


# --------------------------------------------------------------------------------- the child's device (no extras needed)
def test_the_child_ocrs_on_the_cpu_when_the_device_is_not_set():
    env = pdf_child.child_env({"PATH": "x", "PYTHONPATH": "elsewhere"})
    assert env[ocr.OCR_DEVICE_ENV] == "cpu"
    assert "PYTHONPATH" not in env and env["PATH"] == "x"
    assert pdf_child.child_env({ocr.OCR_DEVICE_ENV: "  "})[ocr.OCR_DEVICE_ENV] == "cpu"   # blank is unset


GPU_OFFERED = ["DmlExecutionProvider", "CPUExecutionProvider"]
SILENT = "silent"            # the value is one of the accepted words: no warning
WARNED = "warned"            # any other value: the CPU in both places, and one warning


@pytest.mark.parametrize("value, device, child, warning", [
    # unset, blank or auto: the default (the GPU if offered in the gate's own process, the CPU in the capped child)
    (None, "auto", "cpu", SILENT), ("", "auto", "cpu", SILENT), ("   ", "auto", "cpu", SILENT),
    ("auto", "auto", "cpu", SILENT), (" AUTO ", "auto", "cpu", SILENT), ('"auto"', "auto", "cpu", SILENT),
    ('""', "auto", "cpu", SILENT),
    # cpu: the CPU everywhere
    ("cpu", "cpu", "cpu", SILENT), (" CPU ", "cpu", "cpu", SILENT), ('"cpu"', "cpu", "cpu", SILENT),
    ("'cpu'", "cpu", "cpu", SILENT), (' "Cpu" ', "cpu", "cpu", SILENT), ('" cpu "', "cpu", "cpu", SILENT),
    # dml or gpu: the GPU forced, in the child too
    ("dml", "gpu", "dml", SILENT), ("DML", "gpu", "dml", SILENT), ("gpu", "gpu", "dml", SILENT),
    ('"dml"', "gpu", "dml", SILENT), ("'gpu'", "gpu", "dml", SILENT), (" Gpu ", "gpu", "dml", SILENT),
    # anything else: the CPU in both places (the reviewer's list, and near misses of the quoted form)
    ("cpuu", "cpu", "cpu", WARNED), ("cpu;", "cpu", "cpu", WARNED), ("none", "cpu", "cpu", WARNED),
    ("off", "cpu", "cpu", WARNED), ("0", "cpu", "cpu", WARNED), ("false", "cpu", "cpu", WARNED),
    ('"cpu', "cpu", "cpu", WARNED), ("\"cpu'", "cpu", "cpu", WARNED), ('""cpu""', "cpu", "cpu", WARNED),
    ("directml", "cpu", "cpu", WARNED), ("cuda", "cpu", "cpu", WARNED), ("dml,cpu", "cpu", "cpu", WARNED),
    ('""dml""', "cpu", "cpu", WARNED), ("gpu0", "cpu", "cpu", WARNED), ("true", "cpu", "cpu", WARNED),
])
def test_the_device_is_read_from_a_closed_list_in_both_places(monkeypatch, capsys, value, device, child, warning):
    """Pre-release review of 0.6, finding 2. One reading (ocr.ocr_device) for the gate's own process (ocr.use_gpu) and
    for the capped child (pdf_child.child_env); a value that is not an accepted word never selects the GPU."""
    monkeypatch.setattr(ocr, "_device_warned", False, raising=False)
    given = {} if value is None else {ocr.OCR_DEVICE_ENV: value}
    # The capped child: handed one of two fixed words, never the text the user wrote.
    env = pdf_child.child_env(given)
    assert env[ocr.OCR_DEVICE_ENV] == child
    # The gate's own process.
    if value is None:
        monkeypatch.delenv(ocr.OCR_DEVICE_ENV, raising=False)
    else:
        monkeypatch.setenv(ocr.OCR_DEVICE_ENV, value)
    assert ocr.use_gpu(GPU_OFFERED) is (device != "cpu")
    assert ocr.use_gpu(["CPUExecutionProvider"]) is False
    assert ocr.ocr_device(given) == device
    # The child's own decision, in the environment it was handed: the GPU only when it was forced.
    monkeypatch.setenv(ocr.OCR_DEVICE_ENV, env[ocr.OCR_DEVICE_ENV])
    assert ocr.use_gpu(GPU_OFFERED) is (child == "dml")
    stderr = capsys.readouterr().err
    if warning == SILENT:
        assert stderr == ""
    else:
        # One warning for the process, however many times the value was read (four times above).
        assert stderr.count(ocr.OCR_DEVICE_ENV) == 1 and stderr.count("\n") == 1
        assert all(f"`{word}`" in stderr for word in ("cpu", "auto", "dml", "gpu"))
        assert "on the CPU" in stderr


@pytest.mark.parametrize("value", ["zz-not-a-device", '"zz-secret"', "C:\\zz\\path", "zz cpu"])
def test_the_warning_never_prints_the_value(monkeypatch, capsys, value):
    monkeypatch.setattr(ocr, "_device_warned", False, raising=False)
    monkeypatch.setenv(ocr.OCR_DEVICE_ENV, value)
    assert ocr.use_gpu(GPU_OFFERED) is False
    assert pdf_child.child_env()[ocr.OCR_DEVICE_ENV] == "cpu"
    assert ocr.use_gpu(GPU_OFFERED) is False
    captured = capsys.readouterr()
    assert captured.out == "" and captured.err.count("\n") == 1
    assert "zz" not in captured.err and value not in captured.err
    assert captured.err == ocr.DEVICE_WARNING + "\n" and ocr.OCR_DEVICE_ENV in ocr.DEVICE_WARNING


def test_the_parent_keeps_its_own_device_choice(monkeypatch):
    """Only the child's environment changes: OCR in the gate's own process (pictures as files, pictures inside Office
    files) keeps "auto", and the gate's own environment is never rewritten."""
    monkeypatch.delenv(ocr.OCR_DEVICE_ENV, raising=False)
    pdf_child.child_env()
    assert ocr.OCR_DEVICE_ENV not in os.environ
    assert ocr.use_gpu(GPU_OFFERED) is True
    monkeypatch.setattr(ocr, "_device_warned", True, raising=False)
    monkeypatch.setenv(ocr.OCR_DEVICE_ENV, "not-a-device")
    assert pdf_child.child_env()[ocr.OCR_DEVICE_ENV] == "cpu"
    assert os.environ[ocr.OCR_DEVICE_ENV] == "not-a-device"


def test_the_forced_gpu_helper_agrees_with_the_product(monkeypatch):
    """tests/forced_gpu_ocr.forced_device decides which configuration of the suite is running: it must read the
    variable as the product does (the word the capped child is handed, or None when no GPU is forced)."""
    from forced_gpu_ocr import forced_device
    monkeypatch.setattr(ocr, "_device_warned", True, raising=False)
    for value, expected in ((None, None), ("", None), ("auto", None), ("cpu", None), ('"cpu"', None), ("off", None),
                            ("cpuu", None), ("dml", "dml"), ("gpu", "dml"), (' "DML" ', "dml")):
        if value is None:
            monkeypatch.delenv(ocr.OCR_DEVICE_ENV, raising=False)
        else:
            monkeypatch.setenv(ocr.OCR_DEVICE_ENV, value)
        assert forced_device() == expected, repr(value)
        assert (pdf_child.child_env()[ocr.OCR_DEVICE_ENV] == "dml") is (expected is not None)


@pytest.mark.parametrize("value, expected", [(None, "cpu"), ("auto", "cpu"), ("dml", "dml"), ("gpu", "dml"),
                                             ('"cpu"', "cpu"), ("off", "cpu")])
def test_run_hands_the_child_that_environment(tmp_path, monkeypatch, value, expected):
    """What pdf_child.run passes to the capped launcher (and so to the child's Popen) carries the device."""
    monkeypatch.setattr(ocr, "_device_warned", True, raising=False)
    if value is None:
        monkeypatch.delenv(ocr.OCR_DEVICE_ENV, raising=False)
    else:
        monkeypatch.setenv(ocr.OCR_DEVICE_ENV, value)
    seen = {}

    def launcher(command, env, request, limits):
        seen.update(env)
        return b'{"format": "pdf", "surfaces": [], "unreadable": []}', 0, False
    monkeypatch.setattr(pdf_child, "_run_windows" if os.name == "nt" else "_run_posix", launcher)
    pdf_child.run(tmp_path / "any.pdf", DEFAULT_LIMITS)
    assert seen[ocr.OCR_DEVICE_ENV] == expected


# ----------------------------------------------------------------------------- the real child, the default device
needs_pdf_ocr = pytest.mark.skipif(ocr.available() is not None or importlib.util.find_spec("pypdfium2") is None,
                                   reason="OCR or PDF extras not installed")


@needs_pdf_ocr
def test_the_default_device_ocrs_a_scanned_page_inside_the_cap(tmp_path, monkeypatch):
    """Fails if the default configuration cannot OCR a scanned page inside the capped child: the suite run with
    THEMIS_OCR_DEVICE=cpu would not have shown it, so the variable is removed here."""
    from PIL import Image, ImageDraw, ImageFont
    monkeypatch.delenv(ocr.OCR_DEVICE_ENV, raising=False)
    try:
        font = ImageFont.truetype("arial.ttf", 44)
    except OSError:
        font = ImageFont.load_default(size=44)
    image = Image.new("RGB", (1400, 260), "white")
    draw = ImageDraw.Draw(image)
    draw.text((40, 30), "Referral for Mereana Tipene", fill="black", font=font)
    draw.text((40, 100), "Diagnosis: type 2 diabetes", fill="black", font=font)
    path = tmp_path / "scan.pdf"
    image.save(path, "PDF", resolution=150)
    pdf_child.last_peak_bytes = 0
    e = extract(path)                          # pdf-too-costly here is the failure this test exists for
    text = "\n".join(s.text for s in e.surfaces if s.kind == "ocr")
    assert "Tipene" in text and "diabetes" in text
    _assert_headroom()


# Pre-release review of 0.6, finding 6. The old bound (the cap less 16 MB) could not fail on its own: a peak that high
# already makes extract() raise pdf-too-costly on the line before. This one is well under the cap, so a child that
# still reads the page but has lost its headroom fails here first. Measured by the review on the CPU: 626 MB for the
# strip, 672 MB for one A4 page, about 800 MB for 6 and for 24 A4 pages.
HEADROOM_PEAK_BYTES = 1100 * 1024 * 1024


def _assert_headroom():
    if os.name != "nt":                        # the job's peak commit is read by the parent on Windows only
        return
    cap, peak = DEFAULT_LIMITS.max_pdf_child_bytes, pdf_child.last_peak_bytes
    assert HEADROOM_PEAK_BYTES < cap - 256 * 1024 * 1024       # the bound itself stays clear of the cap
    assert 0 < peak < HEADROOM_PEAK_BYTES, (
        f"child peak {peak / 2**20:.0f} MB: the page was read, but the headroom under the {cap / 2**20:.0f} MB cap "
        f"is gone (bound {HEADROOM_PEAK_BYTES / 2**20:.0f} MB)")


A4_AT_200_DPI = (1654, 2339)
A4_PAGES = (       # three different pages, every line invented; the last word of each line is checked
    ("Intake summary for Mereana Tipene", "Seen by the duty nurse on Tuesday", "Asked about a parking permit",
     "Follow up booked for the ninth", "Page one ends with the word harbour"),
    ("Second page of the same referral", "The carer is Tavita Leota", "Prefers a call after four",
     "Interpreter requested for the visit", "Page two ends with the word lantern"),
    ("Third page with the discharge notes", "Reviewed by the ward clerk", "Transport arranged for Friday",
     "No changes to the care plan", "Page three ends with the word orchard"),
)


@needs_pdf_ocr
def test_the_default_device_ocrs_three_a4_pages_with_headroom_under_the_cap(tmp_path, monkeypatch):
    """A full page, and more than one: every other OCR test draws the same 1400 x 260 strip. Three scanned A4 pages
    at 200 dpi, all different, are read in one capped child on the default device, each as its own scanned page, and
    the child's peak commit keeps its headroom."""
    from PIL import Image, ImageDraw, ImageFont
    monkeypatch.delenv(ocr.OCR_DEVICE_ENV, raising=False)
    try:
        font = ImageFont.truetype("arial.ttf", 56)
    except OSError:
        font = ImageFont.load_default(size=56)
    pages = []
    for lines in A4_PAGES:
        image = Image.new("RGB", A4_AT_200_DPI, "white")
        draw = ImageDraw.Draw(image)
        for i, line in enumerate(lines):
            draw.text((120, 200 + i * 400), line, fill="black", font=font)      # spread down the whole page
        pages.append(image)
    path = tmp_path / "three-pages.pdf"
    pages[0].save(path, "PDF", resolution=200, save_all=True, append_images=pages[1:])
    pdf_child.last_peak_bytes = 0
    e = extract(path)                          # pdf-too-costly here means three pages no longer fit
    scanned = [s for s in e.surfaces if s.kind == "ocr"]
    assert len(scanned) == 3, [s.address for s in e.surfaces]
    for surface, lines in zip(scanned, A4_PAGES):          # each page's own words, on its own page, in page order
        squashed = "".join(surface.text.split()).lower()
        for line in lines:
            assert line.split()[-1].lower() in squashed, (surface.address, line)
    for other, word in ((0, "lantern"), (0, "orchard"), (1, "harbour"), (2, "harbour")):
        assert word not in scanned[other].text.lower()
    # Each page that was read is still a picture: held for a person.
    assert sum(u.reason == "picture-not-checked" for u in e.unreadable) >= 3
    _assert_headroom()


# ------------------------------------------------- the leak check of the forced-GPU test can fail (review finding 5)
def _vetting_outputs(root):
    """A folder shaped like themis vet's output for a refused PDF: records, an empty release, nothing of the file."""
    (root / "release").mkdir(parents=True)
    (root / "local-only").mkdir()
    (root / "vetting-record.json").write_text('{"reasons": ["BLOCK:file-not-read:pdf-too-costly"]}', encoding="utf-8")
    (root / "vetting-record.md").write_text("file-not-read:pdf-too-costly\n", encoding="utf-8")
    return root


@pytest.mark.parametrize("planted, expected", [
    (None, []),
    # The failure that matters and that the old check (the page's words, as text) could not see: the file copied out.
    (("release/scan.pdf", "same"), ["release/scan.pdf: the refused PDF itself", "release/scan.pdf: a PDF file"]),
    (("local-only/held.bin", "same"), ["local-only/held.bin: the refused PDF itself", "local-only/held.bin: a PDF file"]),
    (("release/other.txt", b"%PDF-1.7 another file"), ["release/other.txt: a PDF file"]),
    # A metadata surface (the Author property) released as text, in either encoding a PDF string may have.
    (("release/scan.pdf.txt", "Author: mereana tipene".encode("utf-8")),
     ["release/scan.pdf.txt: the word 'Mereana'", "release/scan.pdf.txt: the word 'Tipene'"]),
    (("vetting-record-extra.json", "Tipene".encode("utf-16-be")), ["vetting-record-extra.json: the word 'Tipene'"]),
])
def test_the_refused_pdf_leak_check_sees_the_file_itself_and_its_metadata(tmp_path, planted, expected):
    from forced_gpu_ocr import WORDS, leaks_in
    pdf = b"%PDF-1.4\n" + bytes(range(256)) * 8 + b"\n%%EOF\n"          # stands for the scanned PDF: no word as text
    out = _vetting_outputs(tmp_path / "out")
    assert not any(word.lower().encode() in pdf.lower() for word in WORDS)
    if planted is not None:
        name, data = planted
        (out / name).write_bytes(pdf if data == "same" else data)
    assert leaks_in(out, pdf) == expected
    # What the test asserted before: the words as text in every output file. It misses the copied file.
    everything = "\n".join(p.read_text(encoding="utf-8", errors="replace") for p in out.rglob("*") if p.is_file())
    old_check_saw_it = any(word.lower() in everything.lower() for word in WORDS)
    if planted is not None and planted[1] == "same":
        assert not old_check_saw_it and expected


@needs_pdf_ocr
def test_the_forced_gpu_pdf_carries_an_author_property_the_child_reads_without_ocr(tmp_path):
    """So that a refusal which let a metadata surface through would put a word of the page in the outputs."""
    import pypdfium2
    from forced_gpu_ocr import AUTHOR, WORDS, scanned_page
    path = scanned_page(tmp_path / "scan.pdf", author=AUTHOR)
    document = pypdfium2.PdfDocument(str(path))
    try:
        assert document.get_metadata_value("Author") == AUTHOR
    finally:
        document.close()
    assert sum(word in AUTHOR for word in WORDS) == 2
    plain = pypdfium2.PdfDocument(str(scanned_page(tmp_path / "plain.pdf")))
    try:
        assert plain.get_metadata_value("Author") == ""
    finally:
        plain.close()
