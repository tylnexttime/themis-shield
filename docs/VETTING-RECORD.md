# Vetting records

When a data release (a folder of documents) is de-identified for use with a cloud model, someone has to be able to
show later what was done to it, how well the method is known to work, and who accepted the risk that remains.
`themis vet` produces that evidence: one **vetting record** per release, in JSON for machines and Markdown for
people, written by the same pipeline that guards a chat request.

The record is evidence for a decision, never the decision. themis-shield fills in what a machine can know and leaves
the judgement, and every sign-off, to people.

## Run it

From the repository folder with the venv activated (`.\.venv\Scripts\Activate.ps1`), or write
`.\.venv\Scripts\themis.exe` for `themis`:

```powershell
themis vet .\release-folder --out .\vetted\R-2026-11-01 --codebook .\codebooks\R-2026-11-01.db `
  --asset DA-0042 --object synthetic-roster --release R-2026-11-01 `
  --purpose "Summarise roster coverage by month" --route cloud-deidentified `
  --reference UC-0007 --config config\local.toml
```

- **Exit 0:** the record is ready for review. **Exit 3:** some documents are held for ASK; resolve them (below) and
  run again into a new folder. **Exit 2:** refused (bad arguments, missing models, a failing detector canary, an
  existing codebook file, or a record that would have contained a protected value).
- `--asset`, `--object`, `--release` and `--reference` take your own register's identifiers; themis-shield checks only
  their shape. Use `--reference` for each related record (a use case, a change request).
- Like everything else here, it runs only with `[gate] synthetic_only = true`.

## What it writes

```
<out>/release/doc-0001.csv ...        de-identified documents (RELEASE, or ASK resolved "release"); names never travel
<out>/vetting-record.json             the record (schema "themis-shield/vetting-record", version 2)
<out>/vetting-record.md               the same record for people
<out>/local-only/document-index.json  document positions -> original file names; keep it with the codebook
<out>/local-only/operator-only-record.json   only with --operator-record: the hashes a resolutions file names
<out>/clean-package.zip               only with --package: the released documents as one package
<codebook>                            the placeholder map, an encrypted vault file for this release only
```

**Who reads what.** The vetting record (both copies) is the document people sign, and it may travel with the
release; `release/` and the clean package are what travels. None of them holds a hash of original, held or withheld
content: no hash of a document as read, of the text checked after the picture decisions, or of a picture's bytes, and
no release identity computed from them (DEV-DEBT DD-62). The reason: beside a de-identified copy, a hash of the
original is an offline oracle. Anyone holding both can put a guessed name in a placeholder's place, hash, and
compare; a short held text (a door code, a staff number) can simply be enumerated. The record keeps hashes of the
derived documents only, which are of text that travels anyway, and the codebook handle is derived from the
release's identifiers (asset, object, release id), never from content.

The hashes a person needs to resolve an ASK or decide a picture are written only to the **operator-only record**,
`local-only/operator-only-record.json`, and only when `themis vet` runs with `--operator-record`. It is never
written into `release/` or the package, it is checked for protected values like the record, and its name and its
first line say what it is: operator only, not the vetting record, never to be signed, released, packaged or sent.
Keep it with the codebook and `document-index.json`, and destroy it with them. It lists each document by position
with its `sha256` (as read), its `checked_sha256` (a document with pictures) and each picture by number with its
`sha256`, and a `resolutions_template` for everything still held.

Every document goes through the chat path's own steps, in the same order:
1. the marking check: a local-only marking keeps the document out of the derived release;
2. tiered detection;
3. the policy decision;
4. the reviewed false-positive catalogue, if enabled;
5. substitution;
6. the known-miss final sweep, if enabled.

Then every derived document is checked against every value protected anywhere in the release. A name found in one
document and missed in another holds the second one (`BLOCK:original-in-output`), and the record counts it as a
detection miss for a person to look at.

The codebook is a separate vault file, not the chat vault, because the chat vault forgets an idle conversation after
four hours. The file is protected by the deployment's key protector. Where it lives, who may restore from it, and
when it is destroyed are the custodian's decisions, recorded in part 5.

## The seven parts

| # | Part | Who fills it | What themis-shield writes |
|---|---|---|---|
| 1 | Identity | generated | asset, object, release id, document count, references, purpose, requested route. No content hash of the input (DD-62): that is in the operator-only record |
| 2 | Classification and personal information | a person | the markings the gate read, by class, and how many documents it kept local; the marking decision, the personal-information determination and the ceiling check are left to the person |
| 3 | De-identification run | generated, checked by a person | version, configuration sha256, detection and policy versions, which optional tiers were on, RELEASE / ASK / BLOCK counts, findings by type (counts only), each ASK and how it was resolved, the derived release's hash, and one row per document (position, marking class, decision, reasons, the derived document's hash if one was written; pictures by number and size). No hash of the document as read, of the checked text or of a picture (DD-62) |
| 4 | Does it work? | a person, peer-checked | the **method baseline**: the published result of the latest frozen evaluation at or below this version that the code knows, including its verdict. For 0.3.0 that is split D: **FAIL**, 28 released spans out of 5,841. A version not yet evaluated says which result it inherits. **Today the code knows only 0.3.0**, so every later version (0.4.0, 0.5.x, the 0.6 candidate) inherits split D, although the README publishes later results (split F and G for 0.4.0, split H for 0.5.0); and the record does not name the finder pair (`[runtime] catalogue`) or the finder prompt, so a run on the opt-in Qwen4 pair with prompt v3 is shown a Gemma, prompt v2 baseline, which no frozen evaluation covers (DEV-DEBT DD-58). Whoever completes this part should check the README's Evaluation section and the configuration before relying on it. Everything about *this* release (spot check, quasi-identifiers, small groups, linkage, residual risk and the criterion it was judged against) is left to people |
| 5 | Codebook custody | the custodian | a store handle (from the release's identifiers, never from content), the number of entries, an integrity hash over the placeholders (never the values), and the key protector; restoration roles, key rotation, retention and disposal are left to the custodian |
| 6 | Inspection checklist | generated, then a person | the automated checks (every file read as text, no protected value in any derived document, resolutions matched to the right content), then the person's own checks and what was not checked |
| 7 | Sign-offs | people | two empty rows: data custodian, and information security. Your organisation decides who signs, on what criteria |

## Rules the record keeps

- **Counts, never values.** No document text, finding value, file name or codebook entry is written into it. Before
  anything is saved, the serialised record is searched for every value the run protected, and a match refuses the
  whole run (this is how a purpose such as "check what <a name> wrote" is caught).
- **One record per release.** Changed content is a new release and needs a new record and a new codebook. The
  content identity of the input (its hashes) is kept in the operator-only record, not in the record (DD-62).
- **No hash of original, held or withheld content** in the record, `release/` or the package (see "Who reads what").
- **Nothing says "approved".** A record with unresolved ASKs is `incomplete`; otherwise it is `ready-for-review`.

## Resolving an ASK

A person reviews each held document and writes a resolutions file. Each entry names the document by its position
*and* its content hash, so a resolution can never apply to different content. The hashes are not in the vetting
record (DD-62): run with `--operator-record` (the CLI says so when ASKs are left open) and take them, or the
ready-made `resolutions_template`, from `local-only/operator-only-record.json`:

```json
{"documents": {"6": {"sha256": "<the document's sha256 from the operator-only record>", "resolution": "release",
                     "by_role": "data custodian", "note": "names are fictional characters"}}}
```

`resolution` is `release` (the document is de-identified and included) or `exclude`. An exclusion keeps its
document out, also when nothing else holds it any more. If the excluded content is not at the number the entry names (the
file was edited or taken out, or files before it were added or removed), every document that no person released is held
(`ASK:exclusion-not-applied`) until the entry is corrected. Run `themis vet` again with
`--resolutions` into a new output folder and a new codebook file. The note is checked like the rest of the record, so
it must not contain the values it is about.

## Using it from your own tools

`themis_shield.vetting` exposes the pieces: `vet_release(router, documents, release, out_dir, ...)` runs a release
through an existing router; `build_record(...)` and `render_markdown(...)` turn per-document outcomes from any
pipeline into the same record; `build_operator_record(...)` builds the operator-only record (`vet_release(...,
operator_record=True)` writes it); `method_baseline(version)` returns the published baseline. The JSON keys are stable
within a schema version; version 2 dropped every hash of input, checked and picture content from version 1 (DD-62).
