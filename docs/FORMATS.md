# File formats: adapters from files to addressed text surfaces

Status: released in 0.6.0 (11/12/2026; built 06/12/2026, reviewed
for hostile files 07/12/2026), wired into `themis vet` and `themis extract`; not yet in the chat path; not evaluated
on any test split. Until now themis-shield took text only (pasted text and text attachments). This note says how files become text the gate can check, which formats are
covered, and what is deliberately not.

## The idea in one paragraph

The gate already runs every stage per textual surface. A file adapter therefore does one thing: it turns a file into
an ordered list of **surfaces**, each a piece of text with an **address** (`sheet "Staff"!B7`, `slide 3 notes`,
`table people, row 12, column email`, `document comments, comment 2`), plus a list of **parts it could not read**.
The surfaces are rendered into one text package, each under its address header, and that package goes through the
existing pipeline unchanged: markings, rules, PII-Tracer, both finders, policy, substitution, vault, approval. Detection
is not duplicated per format. The address is kept so a later version can write placeholders back into the same
cell, slide or paragraph and return a de-identified file of the same type.

## Rules every adapter keeps

These are the rules the adapters are built to. An independent review on 23/12/2026 found places where rules 1, 2 and 5 are
not kept yet; [SECURITY.md](../SECURITY.md#known-limits) says what to watch for.

1. **Read everything a person could leave personal data in, not only the body.** Comments, tracked changes, headers
   and footers, speaker notes, alt text, hidden sheets and rows, cell comments, defined names, formulas, document
   properties (author, last modified by, company, title), custom properties, table and column names. A body-only
   extractor would release a document whose only personal data is its author.
2. **Fail closed on what cannot be read.** An embedded object, an image, an encrypted part, a Power BI data model, a
   part over a size limit or a part in an unknown format is reported as **unreadable** with its address and reason.
   The gate must hold a file with any unreadable part (never release it as if the part were empty). Pictures are
   OCR'd for their text and the picture itself is still held (`picture-not-checked`; see "Stage zero: OCR").
3. **Untrusted input.** Files come from anywhere. The limits (`formats.Limits`, defaults in brackets):

   | What | Limit | When it is exceeded |
   |---|---|---|
   | File size | 512 MB | refused (`file-too-large`) |
   | Zip members, total uncompressed, one member, ratio (members over 1 MB) | 20,000; 1 GB; 256 MB; 200 to 1 | refused (`zip-*`); inside a Power BI query package: that part held |
   | A zip member longer than its header says | CPython never reads past the declared size; the CRC check fails | refused (`adapter-error`) |
   | XML DOCTYPE or ENTITY declaration, in any encoding | checked by expat itself, not only the bytes (UTF-16 spells the bytes differently) | refused (`xml-declarations`) |
   | Excel sheets, the shared string table and every package part no adapter reads itself | **streamed** (DD-44): each cell or element is freed as soon as it is read, after a streaming DOCTYPE/ENTITY check; bounded by the member size and the text totals below (a 64 MB sheet: 181 MB peak commit) | as the totals below |
   | Anything else parsed or decoded whole: other XML or JSON parts, a text, CSV, JSON or XML file, a Power Query file | 64 MB, a backstop (a 64 MB Word body peaks at 1,086 MB; CSV, JSON and text stop on the totals below first) (ElementTree costs about 18 times the XML size) | refused (`part-too-large`, `text-too-large`) before it is read |
   | JSON or XML nesting | 64 levels walked; deeper than Python's parser can go | held (`too-deep`) / refused |
   | Cells (spreadsheets, databases) | 5,000,000 | the rest held (`over-limit`), once per sheet or table |
   | One picture, or a PDF page rendered for OCR | 50,000,000 pixels, checked from the header before decoding; a page that would render under 72 dpi | held (`image-too-large`, `page-too-large`) |
   | PDF pages | 2,000 | the rest held (`over-limit`) |
   | One SQLite value | 64 MB (`SQLITE_LIMIT_LENGTH`) | that table held (`unreadable-table`) |
   | Text in one package | 64,000,000 characters, 1,000,000 surfaces, checked on every surface added | refused as soon as crossed (`too-much-text`, `too-many-surfaces`) |

   No archive member is ever written to disk, so a member name with `../` reaches nothing: names are only looked up
   inside the zip. SQLite is opened read-only and immutable (`mode=ro&immutable=1`), `query_only`, `trusted_schema`
   off, never written, never `ATTACH`ed; views and triggers are read as SQL text, never run. No macro, formula, query
   or PDF script is executed. **Any error an adapter did not expect is a refusal** with the fixed reason
   `adapter-error` (never a crash that stops a `themis vet` run, never a pass); reason codes never carry file content.
4. **Standard library only for every non-picture format.** `zipfile`, `xml.etree`, `csv`, `json`, `sqlite3`. PDFs and
   pictures need the optional `ocr` extra (Apache-2.0, MIT and BSD licences, no AGPL: a well-known PDF library is AGPL,
   which does not fit Apache-2.0).
5. **No part of a package is skipped silently.** Office and OpenDocument parts that the adapter does not read itself
   are read as plain text (a pivot cache keeps a full copy of its source rows even after the source sheet is
   deleted; chart and external-link caches, Word document variables, custom XML, the glossary, slide layouts, legacy
   VML drawings, data connections), and every relationship file's external targets (`mailto:`, `file:`) are surfaces.
   Only parts whose schema holds no free text are skipped (styles, themes, fonts, calculation order, view settings,
   content types, manifests). A part that is neither XML nor one of those is held (`unknown-part`).
6. **The format is decided from the bytes, not the name.** The extension must agree with the file's signature (a zip
   with the right content types, an SQLite header); a mismatch is refused, not guessed.
7. **Characters that render as nothing are removed before anything reads a surface** (review 5, R5-02): NUL, the
   other C0 controls except tab, newline and carriage return, and the zero-width characters U+200B to U+200D,
   U+2060 and U+FEFF, from every surface's text and address, in every format (`Extraction.add`, the PDF child's
   answer, the file name). A value that is readable only once they are dropped (a UTF-16 value read byte by byte,
   a name split by zero-width spaces) is checked as the reader will see it. Offsets, character counts and the clean
   package are all taken from the cleaned text. Form feed, vertical tab and the four C0 separators (U+001C to
   U+001F) divide words, so they become a space instead: two words are never joined into one a detector does not see.

## Second review (07/12/2026)

An independent reviewer that had not seen the first review found 30 problems (5 High) in this package; the fixes and
the open rest are listed in the CHANGELOG and DEV-DEBT (DD-49 to DD-53). Two rules came out of it:

7. **Every XML part an adapter reads gets a second, coarse surface** (`part <name> (text and names not read above)`,
   kind `other`): its text that the adapter did not take, and the values of attributes that carry names, addresses
   or free text (`author`, `userId`, `href`, `value`, `formula`, `prompt`, `tooltip`, ...). An element or attribute
   no adapter knows about is then still checked. The cost is more text per document.
8. **PDFs are read in a child process** with a hard memory cap (`Limits.max_pdf_child_bytes`, 1.5 GB) and a time
   limit (`max_pdf_seconds`, 300 s): PDFium decodes a content stream whole and has no limit of its own.
   About one second per PDF for the child to start.

## Formats

| Family | Extensions | Read from | Notes |
|---|---|---|---|
| Text | `.txt` `.md` `.log` `.ini` `.cfg` `.conf` `.env` | the text | UTF-8, UTF-16 with BOM, then cp1252; a NUL byte means binary: refused |
| Delimited | `.csv` `.tsv` | rows as `column: value` under the header | Each cell keeps its column name, which the column-aware detectors use |
| Structured text | `.json` `.jsonl` `.ndjson` `.geojson` | every string and number with its JSON path | Keys are surfaces too (`{"jane.doe@x": ...}`) |
| | `.yaml` `.yml` `.toml` `.xml` | the text (YAML/TOML); XML element text and attributes with their path | No YAML/TOML parser in the standard library: read as text, which the detectors already handle (config genre) |
| Word | `.docx` `.docm` `.dotx` | body, tables, headers, footers, footnotes, endnotes, comments, tracked insertions and deletions, text boxes, alt text, core and app and custom properties | Macros (`vbaProject.bin`) reported unreadable |
| Excel | `.xlsx` `.xlsm` `.xltx` | every sheet including hidden and very hidden, cell values (shared and inline strings), formulas, cell comments and threaded comments, sheet names, defined names, properties | Hidden state is part of the address |
| PowerPoint | `.pptx` `.pptm` `.potx` | slide text, tables, speaker notes, comments, alt text, slide titles, properties | Media reported unreadable |
| OpenDocument | `.odt` `.ods` `.odp` | content, annotations, meta | Google Docs, Sheets and Slides export to these and to the Office formats |
| SQLite | `.db` `.sqlite` `.sqlite3` and any file with the SQLite header | schema (table and column names), every text and number cell with table, row and column; full-text-search shadow tables flagged as copies; BLOB columns reported (an embedding vector can be partly inverted to text) | Free pages, `-wal` and `-journal` files can hold deleted rows: reported as a residue risk, never read as content. Deleted data inside pages in use is held (DD-50; only a freed record's text and BLOB values are compared, so an integer update is not held, R5-06). A page reached by nothing (no b-tree, no overflow chain of a live cell, not on the freelist, not a pointer-map or the lock-byte page) holds the file: `pages reached by nothing (N)` (R5-08) |
| Power BI | `.pbix` `.pbit` | report layout (page and visual titles, text boxes, filters with their literal values), the Power Query (M) code, the model schema (`.pbit`), the report's metadata | The compressed data model (`DataModel`) is **unreadable**: a `.pbix` with data is held. A project folder (`.pbip`, TMDL) is plain text and reads as text files |
| Google shortcuts | `.gdoc` `.gsheet` `.gslides` | nothing: these are pointers to a cloud file | Refused with "export the file first" (to docx, xlsx, pptx, ODF, PDF or CSV) |

## Stage zero: OCR, before any check (`formats/ocr.py`)

Scanned PDFs and pictures are read **before** markings, rules or finders run, so their text is checked like any other.

- **Engine:** RapidOCR 3.9.2 with the PP-OCRv6 small models shipped inside its wheel (Apache-2.0), on ONNX Runtime
  (MIT), DirectML on Windows when present (any DirectX 12 GPU; CPU otherwise; `THEMIS_OCR_DEVICE=cpu` forces the CPU).
  The OCR engine is created once per process and keeps its GPU memory until the process ends, so **with an 8 GB GPU
  set `THEMIS_OCR_DEVICE=cpu` for `themis serve` and `themis vet`**, which load finder models on the same GPU; leave
  it on the GPU only for `themis extract`. PDF pages are OCR'd in the capped PDF child, which uses the CPU unless
  `THEMIS_OCR_DEVICE` forces the GPU (with DirectML its commit reached the 1,536 MB cap on one scanned page). The
  variable takes one of four words, case, spaces and one pair of quotes aside: `cpu` (the CPU everywhere); `auto`,
  the same as not set or blank (the GPU if DirectML is there in the gate's own process, the CPU in the capped child);
  `dml` or `gpu` (the GPU forced, in the capped child too, where a breach of the cap refuses the PDF,
  `pdf-too-costly`). Any other value is treated as `cpu` in both places, with one warning per process on stderr that
  names the variable and the four words and never the value. Scanned pages take a few seconds each on the CPU
  (about 2 to 3 seconds per A4 page, measured over 1 to 24 pages on a loaded laptop) and the whole file has 300
  seconds, so a scanned PDF of roughly 100 pages or more would be refused: that figure is extrapolated from 24
  pages, not measured (DEV-DEBT DD-73). PDFs through pypdfium2
  (Apache-2.0/BSD), not PyMuPDF (AGPL). Installed with the optional `ocr` extra; **no download at run time**: the
  three model files are pinned by sha256 and OCR refuses to run if they differ (`themis extract --ocr-status`).
- **PDF:** document properties; each page's own text layer; annotations (comments, notes, form values) and their
  authors; a page with under 40 characters of text, or with pictures, is rendered at 200 dpi (less for a very large
  page, within the pixel limit) and OCR'd; embedded files are held. An encrypted PDF is refused. An XFA form is held
  (`xfa-form`): its fields and data live in an XML stream that PDFium does not lay out, so the pages show only a
  placeholder. **Not read:** earlier revisions of an incrementally saved PDF (text deleted by a later save can still
  be in the file); see DEV-DEBT.
- **Pictures:** standalone (png, jpg, gif, bmp, tiff, webp) and inside Word, Excel, PowerPoint, OpenDocument and Power
  BI files: OCR'd, and their text becomes surfaces.
- **The picture itself stays held** (`picture-not-checked`): OCR reads text, not faces, signatures or photographs.
  In `themis vet` each picture is then decided by its sha256 or withheld, by `[pictures] mode` (see "Pictures").
  Lines read with confidence under 0.75 are kept AND hold the file (`ocr-low-confidence`): a mis-read value cannot be
  trusted to have been found. Without the extras, scanned pages and pictures are held as `ocr-unavailable`; nothing
  is ever treated as empty. A picture that cannot be decoded is held (`image-not-decodable`), never a crash.

## The clean package (`--package`; branch `feat/clean-package`, 07/12/2026)

One zip, written on request, with three members in a fixed order:

| Member | `themis vet DIR ... --package` (`<out>/clean-package.zip`) | `themis extract FILE --package OUT.zip` |
|---|---|---|
| `manifest.json` | per document: number (`doc-0001`), decision, reason codes, the derived sha256 (never a hash of the input: beside the de-identified text it would let anyone confirm a guessed name or brute-force a short held text; review 4, R4-02), how many surfaces; the release id and hash; the versions (themis, Python, package format, OCR model hashes). Value-free: checked against every protected value, like the vetting record | the input's sha256, size and format, whether every part was read, the parts held and why, the versions |
| `surfaces.jsonl` | one line per surface of every **released** document, **de-identified**: document, surface number, address, kind, text | one line per surface, **not de-identified** |
| `clean.md` | the released documents, one section each, de-identified | the text package, with a first line saying it is NOT de-identified |

- **Only released documents** go in; a held or blocked document is listed in the manifest (decision and reasons) and
  nothing else.
- **Cut back into surfaces exactly or not at all:** the de-identified text is cut by replaying the substitution's own
  replacements over the rendered layout; if a replacement crosses a surface boundary, or the pieces do not join back
  into exactly the released document, that document stays one surface (`cut_into_surfaces: false`).
- **Deterministic** (through the API with the same codebook; `themis vet` refuses an existing codebook file, so two CLI
  runs never share one and their packages differ in the placeholders): fixed member names (never a name from the input), a fixed timestamp, fixed permissions, sorted
  JSON keys, no run time or machine name. The same input gives the same bytes; for vet, the same input **and the same
  codebook** (placeholders are keyed by the release's codebook).
- `themis extract --package` takes one file and never writes over an existing file.
- **Names never travel:** an adapted file's own name (its `file name` surface) is dropped before vetting, so it is in
  neither the derived documents nor the package (it stays in `local-only/document-index.json`). Before this branch it
  was released inside every adapted document's text package (found while building the package; candidate/0.6 needs
  the same fix).

## How a held part is handled (`themis vet`)

Detection runs on everything that was read. Parts that were not read do not block the document outright, because
nearly every real document has a logo: they are added as `ASK:file-parts-not-read:<reason>` so an Operator decides
(for example a database's residue). Pictures are decided one by one instead (`ASK:picture-held:<reason>`, or withheld
in `block` mode; see "Pictures"). A file that cannot be read at all is `BLOCK:file-not-read:<reason>`. Reason
codes are fixed literals; sheet names, paths and other addresses stay out of the record. An adapted file is
released as its de-identified **text package** (`doc-NNNN.txt`), never under its original extension.

## Pictures: the design (06/12/2026; modes decided by Chris; `review` and `block` built 07/12/2026)

**A deployment chooses one picture policy** (`[pictures] mode`); an Operator can always be stricter for one job.
Decided by Chris, 06/12/2026, in this order:

| Mode | What happens to every picture | Operator |
|---|---|---|
| `assist` (**default**) | Quarantined locally; OCR plus a local vision model pre-vet each picture: sort it (no text and no person / text found / face, signature or ID-like) and pre-fill the redaction boxes | **goes through every picture**; the model only sorts and suggests, it never clears anything |
| `review` | Quarantined locally and shown to the Operator, with no model pre-vetting | goes through every picture |
| `block` | The picture never leaves the machine. The package marks where it was (`⟦IMG:1⟧ picture withheld`, numbered as the record lists the document's pictures), and the document's text still goes | none needed for the pictures |

If the local vision model is not available, `assist` falls back to `review` (a person still clears every picture),
never to releasing anything. With no Operator available (an unattended batch), pictures stay held.

**What the Operator can decide for one picture** (in `assist` and `review`):
1. **Clear:** it travels as it is (a logo, a chart with no people). Metadata is still stripped (below).
2. **Redact:** it travels as a **new image** with boxes burnt into the pixels over each sensitive region. Each box
   carries its placeholder token printed inside it (`⟦P:151df9⟧`), so the cloud model can still refer to "the name in
   the box" and the answer restores like text. Boxes come from OCR's own line positions for text, and from the vision
   model (or the Operator's mouse) for faces, signatures and photo IDs.
3. **Replace with text:** the picture is replaced by its OCR text (de-identified like any text) and/or a short
   description written by the local vision model ("a bar chart of monthly enrolments, 12 bars, no names"). For
   screenshots of text, this is the most useful form.
4. **Withhold:** as `block`, for this picture only.

**Rules that hold in every mode:**
- **Redaction is destructive, never an overlay.** A box drawn as a layer on top of the original can be removed; the
  released image is re-rendered from pixels with the region replaced, then re-encoded.
- **Metadata is always stripped** (EXIF, XMP, IPTC: GPS position, camera serial, author, thumbnails that still show
  the unredacted picture). Before stripping, it is to be read as metadata surfaces, so detection sees it (not built:
  no EXIF, XMP or PNG text chunk is read from a picture today; only PDF XMP streams are).
- **The original never travels and is never left in plain files.** Quarantined originals are kept in the encrypted
  local vault (the codebook's own SQLite, AES-GCM, as for text values), keyed by the picture's placeholder. A plain
  "inputs" folder of sensitive pictures would be the biggest leak on the machine. Restoration on the way back swaps
  tokens for values in text, and (once write-back exists) puts the original picture back into a returned file.
- **The record stays value-free:** a picture appears in the vetting record by its number and size and decision, never
  its content or its sha256 (the sha256 is in the operator-only record only: DD-62).
- **Nothing is learned automatically.** "This logo was cleared before" can only come from the reviewed false-positive
  catalogue (by the picture's hash, with review and expiry), never from an earlier job's decision.

**Codebook:** one codebook, the existing encrypted SQLite vault. Text values and picture originals share it; a redacted
picture's printed tokens resolve exactly like a text placeholder.

### What is built (07/12/2026, branch `feat/picture-modes`), and what is not

**Built, in `themis vet`:**
- **Pictures as units.** The adapters report every picture with its sha256 and size in bytes (`Extraction.pictures`),
  and mark the OCR text and the holds that came from it (`Surface.picture`, `Unreadable.picture`). Standalone
  pictures, pictures inside Word, Excel, PowerPoint, OpenDocument and Power BI files (also EMF, WMF and SVG, which are
  not OCR'd, and also when OCR is not installed), and PDF pages. **For a PDF the unit is the page as rendered for
  OCR** (a scanned page, or a page with pictures): sha256 over the rendered pixels, size = the rendered bytes. The same
  bytes twice in one file are one unit.
- **`[pictures] mode`** in the gate configuration (`config/themis.example.toml`): `assist`, `review`, `block`.
  - `assist` (**the default, as designed**) needs the local vision model, **which is not built**: it applies `review`
    and the vetting record says so (`part3_run.gate.pictures`: configured `assist`, applied `review`, and the reason).
    So today the default behaves exactly as `review`.
  - `review`: every picture is held (`ASK:picture-held:<reason>`, one per reason: `picture-not-checked`,
    `ocr-low-confidence`, `image-too-large`, `image-not-decodable`, `ocr-unavailable`, `picture-frames-not-read`,
    `image` for an EMF/WMF/SVG). A person decides each one in the resolutions file, by the sha256 the operator-only record
    lists (`themis vet --operator-record` writes `local-only/operator-only-record.json`; DD-62):
    `"pictures": {"<sha256>": {"decision": "clear" | "withhold", "by_role": "...", "note": "..."}}` (beside
    `"documents"`), with `"release_id"` naming this release (a file for another release is refused; review 4, R4-11).
    The same picture anywhere in the release takes the same decision; two entries for one picture, any key given
    twice, or a file that is not a JSON object are refused. Every picture unit needs a decision, also one with no hold
    of its own (`ASK:picture-held:undecided`). A document is released only when every picture in it has a decision
    **and** its text is resolved as before. For a document with pictures, the resolution must also name the
    `checked_sha256` the operator-only record lists (the text actually checked after the picture decisions): a resolution given
    under other picture decisions is stale and ignored (R4-06). A decision for a sha256 not in the release is
    ignored, and a check in part 6 says how many.
  - `block`: every picture is withheld with no person needed (`by_role` `mode:block`); a decision file's picture
    decisions are not used. The document's text still goes through the normal decision (it can still be ASK or
    BLOCK for its own reasons).
- **Withheld** (by a person, or by `block`): the picture's OCR text is left out of what is checked and released, and
  `⟦IMG:n⟧ picture withheld` stands where it was (n = the picture's number in the record's list for the document; no
  address and no hash bits travel: R4-09). For a PDF page that is a unit, everything drawn on the page goes with it:
  its text layer (visible or invisible), annotations and links (R4-04). **Markings are read before any picture
  decision**, from the package as read: a SECRET stamped only in a withheld picture still keeps the document local
  (R4-01). **Cleared**: its OCR text stays in the package and is de-identified like any text.
  Pictures themselves never travel in vet: it releases the text package only. The marker is put in after
  substitution (a sentinel of three private-use characters, no word, stands in while the text is checked); if the
  sentinels did not come through intact, the document is BLOCKed (`BLOCK:substitution-failed`).
- **A picture in text form is no unit** (a data: URI, a base64 or hex image in a text, a JSON value or an XML part):
  nobody can clear or withhold it alone, so it holds the document for a person (`ASK:file-parts-not-read:
  embedded-picture`), or blocks it in `block` mode (`BLOCK:embedded-picture`), whatever its case or line breaks.
- **The record stays value-free.** Each picture is listed under its document (index) by number, size, reasons and
  decision (and the deciding role and note, as for document resolutions); never its sha256, name, part path, address
  or text. Its alt text is tagged to it and held or released with it in every mode (DD-63): Office and ODF drawings, VML, Excel in-cell pictures (rich values), and a picture's hyperlink tooltip; references are matched percent-decoded, with backslashes and ignoring case. **Fallback (review 5):** text carried by an element or part that references a picture which cannot be resolved follows the strictest decision among all the file's picture units, never untagged; a picture-linked part too large to parse is held (`picture-part-too-large`). The document's own sha256 is the package as read, so it does not change when picture decisions change.

**Not built:** the local vision model (`assist` proper); the Operator's **redact** and **replace with text**
decisions (they need the vision model or a review screen: the resolutions file refuses them with that reason);
quarantining originals in the codebook vault (the originals simply stay where they are, and vet never copies them);
releasing a picture file itself; stripping metadata from a released picture (no picture is released) and reading a
picture's own metadata (EXIF, XMP, PNG text chunks) as text; tagging the alt text of a drawing that shows more
than one picture (DEV-DEBT DD-64; a drawing with one picture is tagged since 08/12, DD-63). **Not identified:** a PDF page that was not rendered (OCR not installed, or
`page-too-large`) has no sha256, so it stays a plain held part (`ASK:file-parts-not-read:<reason>`) needing a
document resolution, in every mode.

## Not yet (another day)

- **Thumbnails** (`docProps/thumbnail.*`, ODF `Thumbnails/thumbnail.png`): a small picture of the first page, which
  every LibreOffice file carries. Skipped today as a rendering of text that is read; holding them would hold every
  OpenDocument file. A decision for the picture work (DEV-DEBT).
- **Earlier PDF revisions** and **XFA form data** (held today, not read).

- **Pictures as pictures:** faces, signatures, photographs of ID cards. Until then every picture is held for a person
  (`review`, and `assist` falling back to it) or withheld (`block`); see "What is built" above.
- **Write-back:** returning a de-identified file of the same type (a clean .docx), from the addresses.
- **A layout-faithful OCR tier** for tables and multi-column pages (a vision model; Qwen4 itself has a vision
  projector).
- **Very large files:** streaming, and column-level decisions (decide once per CSV or database column).
- **Legacy binary Office** (.doc, .xls, .ppt, .xlsb): refused with a reason; convert to the XML formats first.

## How it is checked

Each family gets tests that build the file from scratch in the test (no binary fixtures in the repository), including
**the documents a body-only reader would release**: personal data only in a comment, only in the author property, only
on a hidden sheet, only in speaker notes, only in a deleted SQLite row, only in a Power BI filter value. Before any
format is claimed in a release it gets its own evaluation set, as every split has.

**The file test set (11/12/2026; DD-45, release checklist item 6).** `tools/make_file_test_set.py` writes 24
real-looking files with a fixed seed (5 Word, 5 Excel, 4 PowerPoint, 4 ODT, 3 ODS, 3 ODP: headings, tables of
contents, tables, headers and footers, footnotes, comments, tracked changes, charts, pictures, hidden sheets, defined
names, pivot tables, conditional formats, validation, slide masters, grouped shapes, speaker notes). 12 are clean (no
personal data at all; authors are roles) and 12 carry 68 invented personal values, some in less obvious parts (a
comment author, a hidden sheet or column, speaker notes, a pivot cache whose source sheet was deleted, a chart series
name, a SharePoint people field, a custom property). `tools/file_test_set_report.py` reads each file through
`formats.extract` and `render`, as `themis extract` does, with OCR off; `tests/test_file_test_set.py` pins the result.
**What it showed:** every file read, none refused, none crashed; all 68 planted values extracted, 7 of them only
through the generic part reader (pivot cache, chart cache, SharePoint item). 9 of the 12 clean files are held, by 19
parts: 12 embedded objects or binary parts (the workbook Office embeds with every Word or PowerPoint chart;
`printerSettings1.bin`, which Office writes once a sheet or deck has been set up to print; the four parts of a
LibreOffice chart object), 4 pictures (held by design), and 3 `unknown-part` holds from the generic reader
(LibreOffice Writer's `layout-cache`, twice; an Excel `docProps/thumbnail.wmf`, which the thumbnail rule names but
`is_image` does not recognise). Leaving pictures aside, 6 of the 12 clean files are still held. The generic reader
held no XML part; its cost on the clean half is text: 6,457 of the 24,852 characters extracted (settings, chart styles,
slide masters and layouts) go to the detectors. **What it does not show:** the files are written by the generator with
the standard library, not by Microsoft Office or LibreOffice, and not by python-docx, openpyxl, python-pptx or odfpy
(none is installed in the project's environment); the parts modelled on Office and LibreOffice output (printer
settings, layout cache, thumbnails, chart parts) follow the specifications and those programs' known habits and were
not checked against files those programs saved. There are no real documents in it, so it cannot say how often real
files carry these parts, and no detection ran, so the friction that the added text causes in detection is not
measured.
