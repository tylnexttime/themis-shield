# File formats: adapters from files to addressed text surfaces

Status: design and first implementation, 06/12/2026 (branch `feat/file-adapters`). Until now themis-shield took text
only (pasted text and text attachments). This note says how files become text the gate can check, which formats are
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

1. **Read everything a person could leave personal data in, not only the body.** Comments, tracked changes, headers
   and footers, speaker notes, alt text, hidden sheets and rows, cell comments, defined names, formulas, document
   properties (author, last modified by, company, title), custom properties, table and column names. A body-only
   extractor would release a document whose only personal data is its author.
2. **Fail closed on what cannot be read.** An embedded object, an image, an encrypted part, a Power BI data model, a
   part over a size limit or a part in an unknown format is reported as **unreadable** with its address and reason.
   The gate must hold a file with any unreadable part (never release it as if the part were empty). Images are
   unreadable until the picture work is done (see "Not yet").
3. **Untrusted input.** Files come from anywhere. Limits on file size, zip entry count, total uncompressed size and
   compression ratio (zip bombs); XML parts with a DOCTYPE or ENTITY declaration are refused (entity expansion,
   external entities), so no XML library feature can reach the network or the disk; SQLite is opened read-only and
   immutable (`mode=ro&immutable=1`), never written, never `ATTACH`ed; no macro, formula or query is executed.
4. **Standard library only.** `zipfile`, `xml.etree`, `csv`, `json`, `sqlite3`. No new dependency, no licence
   question (a well-known PDF library is AGPL, which does not fit Apache-2.0).
5. **The format is decided from the bytes, not the name.** The extension must agree with the file's signature (a zip
   with the right content types, an SQLite header); a mismatch is refused, not guessed.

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
| SQLite | `.db` `.sqlite` `.sqlite3` and any file with the SQLite header | schema (table and column names), every text and number cell with table, row and column; full-text-search shadow tables flagged as copies; BLOB columns reported (an embedding vector can be partly inverted to text) | Free pages, `-wal` and `-journal` files can hold deleted rows: reported as a residue risk, never read as content |
| Power BI | `.pbix` `.pbit` | report layout (page and visual titles, text boxes, filters with their literal values), the Power Query (M) code, the model schema (`.pbit`), the report's metadata | The compressed data model (`DataModel`) is **unreadable**: a `.pbix` with data is held. A project folder (`.pbip`, TMDL) is plain text and reads as text files |
| Google shortcuts | `.gdoc` `.gsheet` `.gslides` | nothing: these are pointers to a cloud file | Refused with "export the file first" (to docx, xlsx, pptx, ODF, PDF or CSV) |

## Not yet (another day)

- **PDF.** A text layer needs a PDF parser (pypdf, BSD, is the licence-safe choice); scanned pages need OCR, which
  brings OCR errors into detection. Until then a PDF is refused.
- **Pictures** (and pictures inside documents). Photos of documents, screenshots, scanned IDs. OCR plus face and
  signature questions; reported as unreadable parts until designed.
- **Write-back.** v1 produces the de-identified text package; returning a de-identified file of the same type uses
  the addresses and is the next step.
- **Very large files.** v1 has hard limits; streaming and column-level decisions (decide once per CSV column) are the
  way past them.

## How it is checked

Each family gets tests that build the file from scratch in the test (no binary fixtures in the repository), including
**the documents a body-only reader would release**: personal data only in a comment, only in the author property, only
on a hidden sheet, only in speaker notes, only in a deleted SQLite row, only in a Power BI filter value. Before any
format is claimed in a release it gets its own evaluation set, as every split has.
