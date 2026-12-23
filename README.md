# themis-shield

**See everything locally, so the cloud doesn't have to.**

themis-shield is a local-first privacy gate for cloud AI. Before a prompt or document leaves your machine for a cloud
language model, themis-shield reads all of it on your own hardware, finds the personal and sensitive information, and
then does one of three things:

- **RELEASE**: replace every finding with an opaque placeholder, send the cleaned text to the cloud model, and put
  the original values back into the answer locally. The cloud never sees the values the gate *found*; a value it
  misses is sent as written (see [Evaluation](#evaluation)).
- **ASK**: hold the job and show you what was found, because something sensitive (a health condition, a criminal
  record, a family-violence disclosure) needs a human decision.
- **BLOCK**: refuse to send. The cause can be a secret, a classification marking that means local-only, or a
  detection stage that failed. When the work has to stay local, themis-shield says so and can answer with a local
  model sized for your machine.

> In Greek myth, Themis holds the scales, and she was the oracle at Delphi before Apollo: she weighs and she
> advises. Justitia wears a blindfold; Themis doesn't, and that's the point. The gate is the one part that has to see
> everything. The cloud is the part that ends up blindfolded.

**Status: 0.6.2 (24/12/2026), preview, a security release.** `themis --version` prints **0.6.2**.
0.5.0 failed its fresh split (split H); 0.6 adds file reading
(`themis vet`, `themis extract`) and an opt-in Qwen4 finder pair, neither evaluated on a fresh split. What comes next,
and how it will be tested: [docs/ROADMAP.md](docs/ROADMAP.md).
- **0.5.0 (14/11/2026):** everything since 0.4.0 is development work. **Split H, its fresh test, was run on
  14/11/2026 and 0.5.0 fails its rule** on the same three conditions as 0.4.0 on split G: sensitive recall 0.913
  (limit 0.95), friction 0.278 (limit 0.15) and over-redaction 27 look-alikes above the control; nothing was released
  in any arm ([results](eval/RESULTS-v0.7.md)). On split H it detects exactly what 0.4.0 detects. New in it, tested
  by the suite but **not measured** on any split: the Operator's point-by-point review with a value-free reveal audit
  ([Operator guide](docs/OPERATOR-GUIDE.md)), the cloud trip-wire's correction loop (off by default) and the subject
  check (off by default). Five switches that remove a hold are opt-in and off by default, because independent reviews
  showed each can release personal or secret data. Friction on split G with the default switches is not better than
  0.4.0's (by replay, 21 of 65 clean documents held against 20; [changelog](CHANGELOG.md)).
- **Evaluation:** every release is tested once on a fresh held-out split, under a pass rule written before the split
  is opened. **v0.3 failed its rule** on split D, the first test text written by authors outside the gate's own model
  families (half Qwen, half Claude, written blind): it released **28 personal spans in 404 documents** (21 of them
  driver licence numbers in table columns), and caught only **74% of sensitive statements** written indirectly by
  new authors. Its own changes did what they were for: friction on clean documents fell from 0.320 to 0.248 with no
  safety measure worse. v0.2 had released 0 leaks on its fresh split and failed on friction. **0.3.4 failed its
  rule on split E, narrowly** (210 documents by a DeepSeek author): 12 released spans, all one organisation's
  acronym left beside a staff number whose personal digits were substituted (a trimming defect, fixed in 0.4.0),
  and one look-alike more than 0.3.0 touched. It caught **every sensitive statement (267 of 267)** in that split's
  documents, which almost never carry a statement alone (on notes whose only personal content is one indirect
  statement it does much worse: see [What it does not do yet](#what-it-does-not-do-yet)), and met the
  friction rule for the first time (0.083). **0.4.0's candidate (0.3.4 plus that fix) failed its rule on split F**
  (240 documents written whole by a Claude model) on four conditions: 12 released spans (9 of them one table's
  postcode column), sensitive recall 0.937, quasi-identifiers one span behind the control, and friction 0.2125. The
  fix itself held: every organisation-issued identifier was protected whole. The changes made in 0.4.0 after that test
  are development measurements only. See [Evaluation](#evaluation), [eval/RESULTS-v0.4.md](eval/RESULTS-v0.4.md) and
  [eval/RESULTS-v0.5.md](eval/RESULTS-v0.5.md).
- **The round trip** (de-identify, send, restore) is covered by automated tests against a stand-in cloud endpoint, and
  by one opt-in live test against a commercial cloud model (see [Quick start](#quick-start)).
- **Not cleared for real personal data.** By design, themis-shield refuses to start unless it is configured for
  synthetic data.

---

- [Why](#why) · [So what](#so-what) · [Words we use](#words-we-use) · [What it lets you do](#what-it-lets-you-do) ·
  [What it does not do yet](#what-it-does-not-do-yet)
- [How it works](#how-it-works) · [Quick start](#quick-start) · [Claude Code hooks](#claude-code-hooks) ·
  [Evaluation](#evaluation) · [Back ends](#back-ends-llamacpp-marian-strata) · [Next](#next)
- [The journey](#the-journey) · [Sources](#sources-and-acknowledgements) · [Who made this](#who-made-this) ·
  [Licence](#licence) · [Security](SECURITY.md) · [Changelog](CHANGELOG.md) · [Architecture](docs/ARCHITECTURE.md) ·
  [Operator guide](docs/OPERATOR-GUIDE.md)

## Why

Cloud language models are very good, and the documents people most want help with are full of other people:
names, phone numbers, health notes, a line about someone's court case, a staff list in a spreadsheet. Pasting that
into a cloud model sends it to someone else's computer, often in another country, under terms you didn't negotiate.
OWASP lists this among the top ten risks for LLM applications
([LLM02:2025 Sensitive Information Disclosure](https://genai.owasp.org/llmrisk/llm022025-sensitive-information-disclosure/)).

The usual answers are all-or-nothing: ban cloud AI, or trust it with everything. Data protection practice has a
well-understood middle path, **pseudonymisation**: personal data is replaced so that it can't be tied to a person
without extra information, which is kept separately and protected
([GDPR Art. 4(5)](https://eur-lex.europa.eu/eli/reg/2016/679/oj);
[NIST SP 800-188](https://csrc.nist.gov/pubs/sp/800/188/final);
[OAIC, De-identification and the Privacy Act](https://www.oaic.gov.au/privacy/privacy-guidance-for-organisations-and-government-agencies/handling-personal-information/de-identification-and-the-privacy-act)).
In themis-shield the "extra information" is the placeholder map, and it never leaves your machine.

Doing this by hand is slow and error-prone. Doing it with a single regex library or a single model misses things:
names in a table column, initials, a nickname three paragraphs after the full name, "the only woman on the night
shift". LLMs can infer who someone is from exactly this kind of indirect detail
([Staab et al., 2023](https://arxiv.org/abs/2310.07298)), and each type of PII detector fails in its own way once
text gets messy ([Zafar & Nowaczyk, 2026](https://arxiv.org/abs/2609.03464)). So detection has to be layered, it has
to run locally, and it has to be honest about what it isn't sure of.

Perplexity showed the shape of the answer with a small on-device detector that lets an application redact, keep
data local, or ask before routing to the cloud
([PII-TRACE](https://www.perplexity.ai/hub/blog/pii-trace-detecting-personal-data-before-it-leaves-the-device)).
themis-shield builds that idea into a complete, open, auditable round trip that runs on an ordinary laptop.

## So what

- **Designed so a cloud model can work on a document without the people in it.** Today it is a preview for synthetic
  data, and three of the four frozen tests so far released some personal values (5, 28 and 12 spans; see
  [Evaluation](#evaluation)). A message with a name in it reaches the cloud as `Please email ⟦P:3fa9c1⟧`. When the
  gate finds a sensitive statement, the whole message text is replaced by one placeholder, `⟦S:91b2e0⟧`. You see the
  answer with the real values back in place.
- **When the cloud is the wrong place, you're told, and you can stay local.** Classification markings, secrets and
  anything your policy marks local-only that the gate *detects* never leave the device. A marking written with
  look-alike letters from another script is not detected (see [What it does not do yet](#what-it-does-not-do-yet)).
- **Uncertainty the gate can see becomes a human decision.** Sensitive statements go to ASK with the findings shown,
  instead of being guessed at. A detector miss is still a silent leak.
- **It's measurable.** It ships with a public synthetic evaluation set, a scorer, a frozen evaluation plan and the
  numbers from our runs, so you can check our claims and test your own configuration before trusting it.
- **It's adoptable.** Everything specific to an organisation lives in a profiles folder outside the code: marking
  schemes, an allow-list of the organisation's own public names, which levels stay local, the cloud endpoint, the
  local model catalogue. Use themis-shield as a dependency and keep your settings in your own repository.

## Words we use

- **Gate:** themis-shield itself: the local check every prompt passes before it may leave.
- **Tier 1 / tier 2:** the cheap detectors (rules and PII-Tracer, on the CPU) and the local LLM finders (on the GPU).
  For now, every document goes through both tiers ("thorough mode").
- **Quasi-identifier:** a detail that isn't a name but can single someone out, such as a rare job title next to a
  postcode.
- **Released leak:** a piece of personal data left unprotected in a document the gate let through to the cloud.
- **Friction:** clean documents (no personal data) that the gate held for ASK anyway.
- **Frozen kit:** code, prompts and settings fixed in git before a test run, so the result can't be tuned afterwards.
- **MoE, `-ncmoe`, KV cache:** a mixture-of-experts model only activates part of itself per token. llama.cpp's
  `-ncmoe N` keeps the experts of N layers in system RAM, which is how a 26B model fits an 8 GB GPU. The KV cache is
  the model's working memory for the context.

## What it lets you do

- **Run a privacy-gated chat assistant locally.** `themis serve` starts a web app on `127.0.0.1`, opened with a
  one-use code. It shows what was found and what was sent, holds each cloud job until the Operator approves it (with one
  exception: when the optional cloud trip-wire's `before_human` mode is on, the cloud model reads the de-identified
  package, held points included, before any person approves it; see
  [ARCHITECTURE](docs/ARCHITECTURE.md#cloud-trip-wire)), and streams the cloud answer with your original values restored. The Operator's endpoints need a separate Operator
  credential (`operator-token`, created beside `gate-token` on first start, or a browser session opened with
  `themis serve --open-operator`); the gate token and the chat session opened with `--open` are refused there, so an
  API client or agent that holds only the gate token cannot approve its own job. Both files sit in the same user's
  profile, so a process running as that user can read both: this separates credentials, it does not prove that a
  second human approved. For a held job, the Operator's Review screen shows the de-identified text with each hold highlighted
  and a one-line reason beside it; the Operator settles each point (not personal, replace it, or stop the document)
  and may reveal one point's original on screen: the original is never recorded, the fact of the reveal is (who, job,
  point, when; [Operator guide](docs/OPERATOR-GUIDE.md)). Approval
  needs every point settled (on the web and
  `/v1` path; jobs from the Claude Code hooks path have no points yet and are approved as a whole). The app also
  serves OpenAI-compatible `/v1/chat/completions` and
  `/v1/models` endpoints on loopback, so tools like [Kilo Code](examples/kilo.example.json) can use it as their
  provider.
- **Use any OpenAI-compatible cloud endpoint** (OpenAI, Azure OpenAI, or a compatible gateway), or Anthropic's native
  Messages API (`api = "anthropic-messages"` in `[cloud]`). The API key stays in an environment variable whose *name*
  is in the config, and only the configured model can be addressed.
- **Detect personal data in layers:**
  - rule packs with checksums: `core` (emails, URLs, keys and secrets) is always on; `au` (TFN, Medicare, ABN, USI,
    Australian phone numbers) and `intl` (E.164 phone numbers, IBAN) are opt-in, and the rehearsal config enables
    both;
  - Perplexity's [PII-Tracer](https://huggingface.co/perplexity-ai/PII-Tracer) on the CPU;
  - local Gemma 4 finders via [llama.cpp](https://github.com/ggml-org/llama.cpp), with label definitions and
    indirect-phrasing examples (prompt v2); or, opt-in in 0.6, the Qwen4 finder pair with prompt v3.1
    ([Choosing the finder pair](#choosing-the-finder-pair-gemma-default-or-qwen4-opt-in));
  - propagation (the same name again, in tables, as initials, in other casing) and an allow-list built from your
    organisation profile.
- **Check classification markings first.** Profile-driven: `generic` (CONFIDENTIAL, RESTRICTED, DO NOT SHARE, …)
  by default, `au-pspf` for the
  [Australian Protective Security Policy Framework](https://www.protectivesecurity.gov.au/), or your own scheme.
  Which tiers need confirmation and which stay local-only is configuration.
- **Keep the placeholder map safe.** Placeholders are opaque tokens like `⟦P:3fa9c1⟧`. The letter is a coarse class
  (P person, C contact, A address, I identifier, D date, S sensitive statement, Q quasi-identifier), and the rest is
  random, so a placeholder reveals neither the value nor a count. The map lives in a local vault with AES-256-GCM. On
  Windows the key is wrapped with
  [DPAPI](https://learn.microsoft.com/en-us/windows/win32/api/dpapi/nf-dpapi-cryptprotectdata); elsewhere it is
  derived from a passphrase with scrypt. Without a real protector, the vault refuses to start.
- **Gate Claude Code** through managed hooks ([details](#claude-code-hooks)).
- **Start locally and hand over deliberately.** Build a de-identified package, record that a peer checked it (a
  recorded step, not an authenticated second person), bind an approval to its hash, then hand over exactly that
  package. The package is re-scanned before export, and the vault never travels.
- **Keep a job register.** Every job gets a `JOB-YYYY-NNNN` record in a local SQLite store. The history tables
  (audit, evidence, approvals) are append-only: database triggers refuse updates and deletes. A job's status moves
  forward through audited transitions, and jobs can't be deleted. This guards against mistakes, not against someone
  with access to the file. Cloud-bound jobs use two-stage approval: approve the de-identified summary first, then
  bind the approval to the hash of the finished package.
- **Fit the work to the machine.** The runtime keeps a catalogue of local models with launch settings and speeds
  measured on the device. Its scheduler checks free GPU and system memory before starting a model, keeps one model
  resident at a time, and orders a batch by model so each loads once. If the gate is killed, its model servers are
  cleaned up: a Windows Job Object, plus a startup check that matches pid, start time and executable name before it
  kills anything.
- **Use bigger local models when the work must stay local:** [Strata](https://github.com/Niko1221/Strata) as an
  attached answering model, and [Marian](https://github.com/tylnexttime/marian) to plan launch settings from
  measurements ([details](#back-ends-llamacpp-marian-strata)).
- **Reproduce our evaluation** with `eval/`: the generators, the cases, the scorer, the runner, the frozen plan.

## What it does not do yet

Read this section before you rely on anything above.

- **An indirectly worded sensitive statement about a person is often missed.** On 547 short synthetic notes whose
  only personal content is one such statement (health, disability, religion, union and the like), the default build
  released the statement in clear in 43% of notes where the person is named only by role, and 27% where the person is
  named once; disability was the worst category (35 of 50). The same statements inside longer documents were missed
  more often, not less. Keep free text about people on a local-only path. See SECURITY.md, "Known limits".

- **Files (new in 0.6, `themis vet` and `themis extract` only) are not evaluated on any split.** The file adapters
  read Word, Excel, PowerPoint, OpenDocument, CSV, JSON, XML, SQLite, Power BI, PDF and pictures. A part they know
  they cannot read holds the file for a person, but they do not know every such part; they are covered by tests on files
  built from invented values, not by a measured test set. The chat path still takes text only. Every picture is held (OCR
  reads text, not faces or signatures). Not read, and so not checked: what a PDF page draws beside its text layer (a
  signature, text turned into outlines), earlier revisions kept inside a PDF (an edit saved as an incremental
  update leaves the old text in the file), and thumbnails of the first page that Office and OpenDocument files may
  carry. See [docs/FORMATS.md](docs/FORMATS.md) and [SECURITY.md](SECURITY.md#known-limits).

- **It is not cleared for real personal data.** themis-shield refuses to start unless `[gate] synthetic_only = true`.
  That is a switch you set deliberately, not a detector. Everything published here was measured on synthetic text
  written by language models: Claude models wrote every split, a Qwen model wrote half of split D, and a DeepSeek
  model re-labelled split D. Before anyone points it at real data, run the evaluation on a sample of your own
  documents, labelled by people, with the same frozen-kit discipline.
- **De-identified is not anonymous.** Pseudonymised text is still personal data under the GDPR (Recital 26), and
  the context around a placeholder can still single someone out. ASK exists because of this; it doesn't make the
  risk zero ([OAIC](https://www.oaic.gov.au/privacy/privacy-guidance-for-organisations-and-government-agencies/handling-personal-information/de-identification-and-the-privacy-act);
  [NIST SP 800-188](https://csrc.nist.gov/pubs/sp/800/188/final)).
- **v0.2's exemptions have known costs:**
  - when both finders find nothing, a PII-Tracer finding below 0.9 confidence no longer holds the document. That
    floor was fitted on one development case, and the narrowed rule hasn't yet been shown to catch a real double
    miss;
  - a bare weekday or time is cancelled whichever detector found it (on split C this removed the only touch on one
    union statement, in a held document);
  - a date of birth that falls on one of the organisation's public dates is cancelled;
  - requiring a digit in a USI also drops about 1 in 18 genuine USIs from the rule (the LLM finders remain the
    backstop), in exchange for no longer matching about 1 in 32 ordinary ten-letter words.
- **The new features of 0.5.0 are unmeasured.** The Operator's point-by-point review and reveal audit
  ([Operator guide](docs/OPERATOR-GUIDE.md)), the cloud trip-wire's correction loop (`before_human`) and check after
  approval (`after_human`), and the subject check (`[typed] subject_lift`) are covered by automated tests on invented
  text and have not been measured on any split. With `before_human` on, the cloud model reads the de-identified
  package, held points included, before any person approves it.
- **Five switches that remove a hold are opt-in and off by default:** `policy-statements`,
  `negative-statements-general-exemption`, `empty-finder-substitute`, the subject check and
  `secret-config-references`. Each passed the development sets and was then shown by an independent adversarial
  review to release personal or secret data on shapes those sets do not contain (a statement about one named
  person, a sensitive line in structured text, a literal credential dressed as a secret-manager reference). Turn one
  on only knowing what it releases (the [changelog](CHANGELOG.md) records it for each).
- **`empty-finder-substitute` is opt-in, and not safe as a default** (0.5.0, 13/11/2026). With the switch on,
  when both finders find nothing and PII-Tracer found only email addresses or phone numbers, in a document where no
  detector found a person and the tracer's sensitivity score is at most 0.01, those values are substituted and the
  document goes on without a person. It was on by default for a few hours (never in a tagged release), on
  development replays alone. An independent review then showed that the score is near zero on structured text
  (JSON, YAML, code) and on a sentence diluted in a long document: in the reviewer's tests a ticket export saying a
  caller is staying at a refuge passed the gate with the statement in clear. With the defaults such a document is
  held, as before. Turn the switch on only for text you know holds no statements about people (a contact
  directory): when the finders are silent nothing else reads the text for statements, so the switch is as safe as
  the tracer's recall of names and no safer. Played against the development sets with silent finders and a tracer
  that finds contacts and identifiers but no names, it released 127 of 1,098 held documents with a labelled span
  unprotected; narrowed to whole email addresses and phone numbers (an account-like number now keeps the hold) it
  still releases 50 (a guard test records the number).
- **Quasi-identifiers are substituted, not held.** A found quasi-identifier is replaced, but it doesn't hold the
  document for a human (`[policy] quasi_id_ask = true` changes that). v0.2's table pass finds rare values in
  "anonymised" tables (97.6% recall on our fresh split), but it also flags common job titles, so tables get
  over-redacted.
- **Still too much friction.** On split D, 31 of 125 documents with no personal data were held (0.248, against our
  0.15 rule), down from 40 under v0.2.1's behaviour. About a quarter of institutional look-alikes are still redacted,
  and on real documents the gate hides most business phone numbers, reference numbers and transaction dates, which
  limits what a cloud model can do with the output (v0.4's typed placeholders and task profiles address this).
  Since 0.3.4, configuration lines that only name where a secret lives, and tracer values that cannot be what their
  label says, no longer hold a clean document (development data: split D friction 0.286 -> 0.064 and 0.323 -> 0.161,
  every safety measure unchanged). On split E's fresh text, 5 of 60 clean documents were held (0.083). On split G,
  0.4.0 held 20 of 65 (0.308, against the 0.15 rule); 0.5.0's default build is not better there: by replay it holds 21 of
  65 (0.323), one more than 0.4.0, because it reads more phrasings as an instruction aimed at the AI. The switches
  that lowered this figure in development are off by default: each was shown to release personal or secret data.
- **Identifier columns in tables, fixed in development only.** On split D, bare licence numbers in a table's licence
  column were missed in three tables while every other column was covered. Since 0.3.2 a column headed as a personal
  identifier is protected cell by cell, and an organisation's format that is only digits no longer cancels such
  numbers: on split D (now development data) released spans fell from 28 to 5. That is a development measurement;
  the fresh split that will test it has not been written yet.
- **Sensitive statements mostly depend on the LLM finders.** Since 0.3.3 two fixed-vocabulary passes add table
  cells under a sensitive heading and a person's union role (development data: split C sensitive recall 0.955 ->
  0.982), but anything else indirect is still the finders' job. The last frozen result is still 0.3.0's: on split D
  the gate caught 74% of sensitive statements overall, 98% in one half and 67% in the half whose author wrote mostly
  indirect phrasing (union membership 45%, criminal history 51%). Statements found are substituted and held;
  statements missed in a released document are leaks. On split E (a new author's text) 0.3.4 caught all 267. When
  the statement is a document's only personal content, the default build misses far more (43% of role-only notes
  released in clear; the first bullet of this section and SECURITY.md, "Known limits").
- **A few finder values the text doesn't contain are released without a hold.** When a local finder reports a value
  that is not in the text as written (a name it spelled differently from the source, say), the policy asks only if at
  least 3 such values came from one finder, or they are at least 10% of what that finder located
  (`UNMATCHED_ASK_MINIMUM` in `themis_shield/policy.py`). Fewer are not located, so they are not substituted, and the
  document can be released with that value in it.
- **Markings written with look-alike letters are not recognised.** Marking detection reads the text and its NFKC
  form, and NFKC does not fold letters from other scripts: a Cyrillic Е inside RESTRICTED is classified as no marking,
  and the document is routed as unmarked.
- **Restoration can still alter a few shapes the cloud model wrote itself.** The gate escapes only what restoration
  could read as a placeholder (the `⟦` and `⟧` delimiters, a class letter standing alone followed by a colon and a hex
  digit, an odd run of backslashes before a delimiter or a placeholder) and sends every other character as written,
  so `std::vector`, `::1` and a doubled backslash come back as the model wrote them. Text of the model's that has the
  shape of one of those escapes is undone like one (a doubled `⟦⟦` or `⟧⟧`, three colons after a standalone class
  letter, three backslashes before a delimiter or a placeholder), and the restoration report still says clean
  ([DD-18](docs/DEV-DEBT.md)).
- **A small classifier is a helper, never a judge.** We fine-tuned a small decision encoder (Laya, 421M) on synthetic
  data of our own: it answered 92.3% of questions correctly on sentence templates it had never seen, but its wrong
  answers came with a median confidence of 1.000. **It must never be used as a standalone privacy check.** In
  themis-shield it may only add caution, or act as the second of two independent keys; it is not part of v0.3. See
  [docs/SMALL-ENCODER.md](docs/SMALL-ENCODER.md) and the
  [measurements](eval/ENCODER-RESULTS-2026-10-27.md).
- **Prompt injection against the detectors** is tested only with our own synthetic injection cases. We found no
  published study of injection attacks on PII detectors; treat it as an open risk.
- **English first, Australian-first taxonomy.** The label set includes Australian identifiers (TFN, Medicare, ABN,
  USI). Other national identifiers are covered by generic patterns and the LLM finders, not by checksummed rules.
- **Two cloud APIs, and no tools on the native one.** The router builds one OpenAI-shaped package per job and
  approvals are bound to its hash. The native Anthropic Messages leg translates that approved package at send time,
  runs the exact-value check on the translated body (the `system` text included) and translates the reply back, so
  restoration is shared; it refuses tool use. The front door is still Chat Completions only. Claude Code is supported
  through hooks instead.
- **Files through `themis vet` and `themis extract` only.** The chat path and the `/v1` API take text only.
- **No central register.** The register is a local SQLite store; transport, authentication and synchronisation to a
  shared service are skeletons. [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md) lists every module that is still a
  skeleton.
- **Windows-tested only.** The code is written to be portable (paths, the passphrase vault), but no Linux or macOS
  run has been done.
- **Slow on purpose.** Every document goes through both finders, taking a median of 12.6 seconds (mean 14.2) on an
  8 GB laptop GPU. It is built for careful work, not for high volume.
- **One live cloud test, and it is narrow.** `tests/test_cloud_live.py` (opt-in; see [Quick start](#quick-start)) sent
  three synthetic documents to Anthropic's OpenAI-compatible endpoint, and again through the native Messages leg, with
  one small model and deterministic stand-ins for the local finders. It showed no personal value in any outbound body
  and byte-exact restoration on each leg. It says nothing about detection recall. Every other test of the cloud leg
  uses a stand-in endpoint.

## How it works

```
 your prompt or document
          │
          ▼
 ┌──────────────────────┐   marked local-only? ──────────► BLOCK for cloud · offer a local model
 │ 1. markings check    │   (profile-driven: generic, au-pspf, or your own)
 └──────────┬───────────┘
            ▼
 ┌──────────────────────┐   tier 1 (CPU, fast)
 │ 2. detection         │     rule packs (checksummed IDs, emails, URLs, secrets)
 │                      │     PII-Tracer token classifier
 │                      │     propagate: the same name in tables, initials, other casing
 │                      │     allow-list from your organisation profile
 │                      │   tier 2 (GPU; every document, for now)
 │                      │     Gemma 4 E4B and Gemma 4 26B-A4B finders via llama-server
 │                      │     union of everything, then propagate and allow-list again
 └──────────┬───────────┘
            ▼
 ┌──────────────────────┐
 │ 3. decision          │   RELEASE · BLOCK (secret, failed stage) · ASK, for any of: a sensitive statement;
 │                      │   injection signs; finders silent (or finding far fewer people) while the classifier
 │                      │   found something; at least 3 finder values (or 10% of a finder's findings) that the
 │                      │   text doesn't contain (fewer are skipped, not substituted, and may be released)
 └──────────┬───────────┘
            ▼ RELEASE (or ASK, approved)
 ┌──────────────────────┐
 │ 4. substitute        │   values → opaque placeholders (⟦P:3fa9c1⟧); the map is sealed in the local vault
 └──────────┬───────────┘
            ▼
 ┌──────────────────────┐
 │ 5. cloud call        │   held until the Operator approves (the optional trip-wire's before_human mode reads the
 │                      │   de-identified package earlier, before any person); the request is checked to contain
 └──────────┬───────────┘   none of the original values, then hashed, and the approval is bound to that hash
            ▼
 ┌──────────────────────┐
 │ 6. restore           │   placeholders in the streamed answer → original values, locally
 └──────────────────────┘
```

Every stage is bounded and fails closed. A stage that fails or returns malformed output produces BLOCK, never a
silent RELEASE. The web app checks the final request for every original value. The Claude Code hooks path goes
further and re-scans its replacement text until nothing new is found (at most three passes, then BLOCK). It needs
to, because it hands text back to another program. [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md) has the details.

## Quick start

**Requirements** (read all of them before step 1; the memory ones are not optional):
- Windows 10 or 11 (other platforms are untested); Python 3.12 from python.org with the `py` launcher (the Microsoft
  Store Python has no `py`; 3.13 has not been tried); Git (a fresh Windows has none).
- For the full stack: an NVIDIA GPU with 8 GB of VRAM, of which **about 7.6 GB must be free** when the gate loads a
  finder (see "GPU memory" below), llama.cpp's `llama-server`, and the model weights (step 2).
- **32 GB of RAM and a fixed minimum pagefile of about 16 GB.** On a 32 GB machine a system-managed pagefile is not
  enough: Windows grows it only when an allocation passes the limit, and the gate refuses to load a finder before it
  allocates, so the limit never grows. Setting it needs an administrator and a restart: System > About > Advanced
  system settings > Performance Settings > Advanced > Virtual memory > Change; clear "Automatically manage", choose
  the system drive, Custom size, Initial size 16384 MB, Maximum size at least 16384 MB, Set, OK, restart. This applies
  to the default Gemma pair as well as the Qwen4 pair. It is required, **not yet shown to be sufficient**: no run with a
  fixed pagefile has been made, and the gate's other memory test (available RAM) is not changed by it
  ([Memory requirements](#memory-requirements-of-the-finder-pairs); DEV-DEBT DD-54).
- Disk: the default pair's model files and PII-Tracer take about 17.6 GB (Gemma 4 E4B 5.0 GB, Gemma 4 26B 11.4 GB,
  PII-Tracer 1.2 GB), plus the Python packages (PyTorch is the largest); the optional Qwen4 pair needs about 32 GB
  more. By default all of it goes under `%LOCALAPPDATA%` on the system drive (step 2 says how to put it elsewhere).

**GPU memory.** The gate loads one finder at a time and needs its estimate plus 0.5 GB of the GPU free: 7.6 GB for the
default Gemma 26B (4.0 GB for Gemma E4B), 7.3 GB for Gemma 26B on the Qwen4 pair, 7.1 GB for Qwen4. On an 8 GB card
that leaves almost nothing for anything else: run the display on the integrated GPU where there is one (laptops
usually do), close games, video and GPU-accelerated browsers, and keep OCR on the CPU while finders run
(`THEMIS_OCR_DEVICE=cpu`, below). `nvidia-smi` shows what is using the card. If too little is free, every document is
blocked (`not enough memory: free VRAM below model budget`).

**1. Install.** Clone into a short path (for example `C:\themis-shield`). The `--branch` below is the release tag.

```powershell
git clone --branch v0.6.2 https://github.com/tylnexttime/themis-shield C:\themis-shield
cd C:\themis-shield
py -3.12 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -e ".[dev,tracer]"   # tracer = PII-Tracer (torch, transformers)
.\.venv\Scripts\python.exe -m pip install -e ".[ocr]"          # optional: PDFs and text inside pictures
.\.venv\Scripts\python.exe -m pytest                             # offline test suite, about six minutes
.\.venv\Scripts\themis.exe --version                            # 0.6.2
```

Every command here calls the venv's programs by path. If you activate the venv first (`.\.venv\Scripts\Activate.ps1`),
the bare `themis` and `hf` work too, as some other documents write them. If pip reports a Windows long-path error
while installing PyTorch, clone into a shorter path, or have an administrator enable long paths (Group Policy:
Computer Configuration > Administrative Templates > System > Filesystem > Enable Win32 long paths). PyTorch and ONNX
Runtime need the Microsoft Visual C++ 2015-2022 Redistributable (x64); install it if `import torch` fails with a DLL
load error.

The `ocr` extra (RapidOCR 3.9.2 with the PP-OCRv6 models in its wheel, ONNX Runtime, pypdfium2, Pillow; all
Apache-2.0, MIT or BSD) is needed to read PDFs at all and to read text inside pictures; without it, a PDF is refused
and a picture is held as `ocr-unavailable`. Nothing is downloaded at run time: the model files are pinned by sha256
(`themis extract --ocr-status` shows them). On Windows it installs the DirectML build of ONNX Runtime, which uses the
GPU when one is there and keeps its GPU memory until the process ends. **With an 8 GB GPU, set
`THEMIS_OCR_DEVICE=cpu` for `themis serve` and `themis vet`**, which load finder models on the same GPU; leave OCR on
the GPU only for `themis extract`. PDF pages are OCR'd on the CPU by default, in every tool: they are read in a child
process capped at 1,536 MB, and with DirectML that child's memory commit reached the cap on a single scanned page
(measured on Windows, 10/12/2026), so every scanned PDF was refused. `THEMIS_OCR_DEVICE` takes one of four words
(case, spaces and one pair of quotes around the word are ignored, so `set THEMIS_OCR_DEVICE="cpu"` in cmd.exe works):

| `THEMIS_OCR_DEVICE` | OCR in the gate's own process (pictures) | OCR of PDF pages (capped child) |
|---|---|---|
| `cpu` | CPU | CPU |
| not set, blank or `auto` | GPU if DirectML is there, else CPU | CPU |
| `dml` or `gpu` | GPU if DirectML is there, else CPU | GPU forced: on a machine where the child then breaches its cap, every scanned PDF is refused (`pdf-too-costly`) |
| anything else (`off`, `none`, a typing mistake) | CPU | CPU |

A value outside the list is treated as `cpu` and the gate says so once per process on stderr (the warning names the
variable and the four words, never the value). Before 0.6.0 every text except `cpu` meant the GPU. Not fixed in
0.6.0: in the gate's own process OCR on the GPU (the default when DirectML is there) keeps about 170 to 190 MB of
memory commit for each new picture size it meets, so a long run over pictures of many sizes may grow until a finder
load is refused; this is inferred from three sizes, not measured over a long run, and `THEMIS_OCR_DEVICE=cpu` avoids
it (DEV-DEBT DD-71). The `ocr` extra
takes about 160 MB of disk (measured on Windows, numpy included).

The suite skips the live cloud test. To run it, put `ANTHROPIC_API_KEY` in your environment and run
`pytest tests/test_cloud_live.py --run-cloud`. It makes real API calls on your account with three invented documents,
once through Anthropic's OpenAI-compatible endpoint and once through the native Messages leg (`-k openai-compatible` or
`-k anthropic-messages` runs one); `THEMIS_LIVE_CLOUD_MODEL` picks the model, and the options are listed at the top of
the file.

**The suite in three OCR device configurations.** A release candidate's suite is run three times, one after another,
because OCR behaves differently in each (`pytest -rs` lists every skip with its reason). Each run takes about six
minutes (5 min 21 s to 5 min 43 s on the development laptop, 10/12/2026):

- **Default** (`THEMIS_OCR_DEVICE` not set): everything runs. PDF OCR inside the capped child runs on the CPU, and
  `tests/test_ocr_in_capped_child.py` asserts that a scanned page is read there within the cap.
  `tests/test_forced_gpu_ocr_fails_closed.py` is skipped (no GPU device forced).
- **`THEMIS_OCR_DEVICE=cpu`**: the same, with OCR in the gate's own process on the CPU too.
- **GPU forced** (`THEMIS_OCR_DEVICE=dml` or `gpu`, on Windows with DirectML): `tests/test_forced_gpu_ocr_fails_closed.py`
  runs. It asserts that the capped child either reads a scanned page correctly or refuses it `pdf-too-costly` and
  nothing else, that a refused PDF is held at the gate (`BLOCK:file-not-read:pdf-too-costly`) with none of its text
  released, and that the forced value really reached the child. Which of the two happens depends on the machine: on
  the development laptop (8 GB GPU, DirectML) on 10/12/2026 the child was refused. When it is refused, the tests marked `capped_child_ocr` (they
  assert a correct reading) are skipped with the reason "GPU OCR forced and refused inside the capped child on this
  machine (pdf-too-costly)"; when it reads the page, they run.

A green result is always quoted with its configuration ("0 failed, `THEMIS_OCR_DEVICE=cpu`"): a run in one
configuration says nothing about the others.

**2. Get the engine and the models.** Nothing is bundled; download them from their publishers. By default themis
looks for:

```
%LOCALAPPDATA%\themis-shield\engine\llama-server.exe                   llama.cpp release (we used build b11760)
%LOCALAPPDATA%\themis-shield\models\gemma-4-E4B-it-Q4_K_M.gguf          light finder
%LOCALAPPDATA%\themis-shield\models\gemma-4-26B-A4B-it-UD-IQ3_XXS.gguf  heavy finder (what we evaluated)
%LOCALAPPDATA%\themis-shield\models\pii-tracer\                         PII-Tracer folder
```

The Hugging Face command `hf` comes with `huggingface_hub`, which the `tracer` extra installs into the venv (if
`.\.venv\Scripts\hf.exe` is missing, run `.\.venv\Scripts\python.exe -m pip install huggingface_hub`). It is not on
the PATH unless the venv is activated, so call it by path:

```powershell
$HF = ".\.venv\Scripts\hf.exe"
$M  = "$env:LOCALAPPDATA\themis-shield\models"
& $HF download unsloth/gemma-4-E4B-it-GGUF gemma-4-E4B-it-Q4_K_M.gguf --local-dir $M
& $HF download unsloth/gemma-4-26B-A4B-it-GGUF gemma-4-26B-A4B-it-UD-IQ3_XXS.gguf --local-dir $M
& $HF download perplexity-ai/PII-Tracer --revision <commit you reviewed> --local-dir "$M\pii-tracer"
```

If a download answers 401 or 403, open the model page, accept its terms, then run `& $HF auth login` with a read
token from your Hugging Face account settings. The token stays in your user profile; themis never reads it.

The llama-server build comes from [ggml-org/llama.cpp releases](https://github.com/ggml-org/llama.cpp/releases). Unpack
the **whole** Windows CUDA zip into `%LOCALAPPDATA%\themis-shield\engine\`: `llama-server.exe` needs the DLLs beside
it. Choose the CUDA version your NVIDIA driver supports (`nvidia-smi` shows the highest CUDA version it supports),
and if the release has a separate `cudart-...` zip for that CUDA version, unpack it into the same folder (b12994's
CUDA 13.5 build had one: `cudart-llama-bin-win-cuda-13.5-x64.zip`). Test the engine before starting themis:
`& "$env:LOCALAPPDATA\themis-shield\engine\llama-server.exe" --version` must print its build number. On a managed
machine, ask your ICT team whether unsigned programs may run from `%LOCALAPPDATA%` (AppLocker, WDAC or Defender
attack-surface-reduction rules often block them; the start is then refused with `CANARY_FAILED`); if not, put the
engine in a permitted folder and set `engine_path` in a runtime settings file (below). Sources:
- [unsloth/gemma-4-E4B-it-GGUF](https://huggingface.co/unsloth/gemma-4-E4B-it-GGUF)
- [unsloth/gemma-4-26B-A4B-it-GGUF](https://huggingface.co/unsloth/gemma-4-26B-A4B-it-GGUF); UD-IQ4_XS with
  `-ncmoe 20` is the larger alternative
- [perplexity-ai/PII-Tracer](https://huggingface.co/perplexity-ai/PII-Tracer)

PII-Tracer's model code runs with `trust_remote_code`. themis loads only your local copy (`local_files_only`,
safetensors). Download a specific revision (`--revision <commit>`, the commit id shown on the repository's "Files and
versions" page), read the folder's Python files before first use, then put that commit id in
`[detection] tracer_artefact_manifest_id`, for example `"perplexity-ai/PII-Tracer@<40-hex commit>"` with the
brackets and their contents replaced by the commit. (For a folder downloaded without `--revision`, the commit is the
first line of each file under `pii-tracer\.cache\huggingface\download\*.metadata`.) The value is recorded with
results. `themis serve` and `themis vet` refuse to start with `TRACER_MANIFEST_PLACEHOLDER` while it is missing,
empty, blank or still contains `<` or `>` (the minimal example ships `"perplexity-ai/PII-Tracer@<commit you
reviewed>"`, so it needs this one step before its first start). The check cannot tell whether the commit exists or is
the one you read: it only stops a value that plainly records nothing (DEV-DEBT DD-61). The rehearsal example's
`"synthetic-rehearsal"` is accepted as a label; replace it with the commit once you have reviewed one.

To keep the engine and models elsewhere (they need about 18 GB, or about 50 GB with the Qwen4 pair), write a runtime
settings file, for example `config\runtime.json`:

```json
{"engine_path": "D:/themis/engine/llama-server.exe", "models_dir": "D:/themis/models"}
```

and set `[runtime] settings_file = "config/runtime.json"` (a relative path is read from the folder you start
themis in). `models_dir` and `engine_path` are **not** `[runtime]`
keys in the TOML: there, only `settings_file`, `catalogue`, `engines_dir`, `marian_profiles_dir`, `marian_objective`
and `strata_api_key_env` are read, and any other key is ignored without a word (DEV-DEBT DD-56). With a different
`models_dir`, PII-Tracer is looked up in `<models_dir>\pii-tracer` unless `[detection] tracer_model_directory` says
otherwise. The settings file is JSON and refuses keys it does not know; its keys are the fields of `RuntimeSettings`
in `themis_shield/runtime/settings.py`: `engine_path`, `models_dir`, `catalogue_file`, `data_dir`, `gpu_index`,
`engines_dir`, `role_models`, `marian_profiles_dir`, `marian_objective`, `strata_api_key_env` and the timing keys
listed there.

**Optional: the Qwen4 finder pair** (not the default; see [Choosing the finder pair](#choosing-the-finder-pair-gemma-default-or-qwen4-opt-in)).
It needs llama.cpp **b12994** (Qwen4 needs b12969 or later) as an alternative engine, about **32 GB** more disk and
about **7.2 GB** of GPU memory (7.1 GB free to load; see "GPU memory" above), and the memory requirements above apply
to it in full:

- From [unsloth/Qwen4-35B-A3B-GGUF](https://huggingface.co/unsloth/Qwen4-35B-A3B-GGUF), two files, both **directly**
  in `%LOCALAPPDATA%\themis-shield\models\qwen4\`, side by side:
  - `Qwen4-35B-A3B-UD-IQ4_XS-00001-of-00002.gguf` (20,516,282,464 bytes, the model)
  - `Qwen4-35B-A3B-UD-IQ4_XS-00002-of-00002.gguf` (11,520,258,240 bytes, the per-layer embedding, read lazily in
    mmap mode)

  ```powershell
  & $HF download unsloth/Qwen4-35B-A3B-GGUF --include "*UD-IQ4_XS-0000?-of-00002.gguf" --local-dir "$M\qwen4"
  Get-ChildItem "$M\qwen4" -Recurse -Filter *.gguf     # if they landed in a subfolder, move both up into qwen4\
  Get-FileHash "$M\qwen4\*.gguf" -Algorithm SHA256     # compare with the sha256 on each file's Hugging Face page
  ```

  The files may land in a subfolder: when we downloaded them (05/12/2026) the repository kept them in a folder
  `UD-IQ4_XS/`, and `--local-dir` keeps the repository's folders. If so, move them up:
  `Move-Item "$M\qwen4\UD-IQ4_XS\*.gguf" "$M\qwen4\"`. A file one level too deep is refused at start
  (`MODEL_MISSING`, naming the file); only the first file is checked at start, so a missing second file shows up
  later, as `CANARY_FAILED` (DEV-DEBT DD-55). The sha256 of the files we used:
  `513d029c8c267ee07c9d6742dd9958629bb73d4046604524ce3a6734b813120c` (00001) and
  `419b93856e79a6f2338160d98d3b6b75042c57786af92c3010405b7b808dc4b4` (00002).
- llama.cpp **b12994** (CUDA build), unpacked whole (every file of the zip, and its `cudart-...` zip if it has one)
  into a folder named exactly `engine-b12994`. Simplest:
  `%LOCALAPPDATA%\themis-shield\engine\engine-b12994\llama-server.exe`, inside the default engine folder (or inside
  the folder of `engine_path`, if a runtime settings file sets it); then leave
  `[runtime] engines_dir` empty. To keep engines elsewhere, set `engines_dir` to the folder that **contains**
  `engine-b12994` (for example `engines_dir = "D:/llama"` for `D:\llama\engine-b12994\llama-server.exe`), not to
  `engine-b12994` itself.
- In your config: `[runtime] catalogue = "qwen4-pair"` and `[detection] finder_prompt = "v3"` (the rehearsal
  config has both lines, commented).

**3. Configure a synthetic rehearsal.**

```powershell
Copy-Item config\rehearsal.example.toml config\local.toml      # gitignored; set [cloud] base_url and model
$env:THEMIS_CLOUD_API_KEY = "<your key>"                        # the variable's NAME is set by [cloud] api_key_env
```

[`config/rehearsal.example.toml`](config/rehearsal.example.toml) is a complete configuration for synthetic data.
It turns on the switches the minimal [`config/themis.example.toml`](config/themis.example.toml) keeps off: that one
starts only after one step (set `[detection] tracer_artefact_manifest_id` to the PII-Tracer revision you reviewed,
step 2; until then the start is refused with `TRACER_MANIFEST_PLACEHOLDER`), and then refuses every chat. It authorises the cloud and local routes, turns on the Operator console with a
separate approver identity name (a recorded label; the approval itself needs the Operator credential), and uses the
evaluated pipeline (rule packs `core,au,intl`, the
`"a training and research institute"` finder context, and the fictional `harbourline-eval` profile). Every switch is
explained next to it.

**4. Start and send.**

```powershell
.\.venv\Scripts\themis.exe serve --config config\local.toml --open    # http://127.0.0.1:8742
```

`--open` creates the local gate token and opens the browser with a one-use code. Without `--open`, run
`themis serve --provision-token` once first. Either way, the first start also creates the separate Operator token
(`operator-token` beside `gate-token`, same format). Give the gate token to API clients and hooks; never the Operator
token.

Send a chat message. If it would go to the cloud, it is held: waiting for a person. Nothing has been sent to the cloud
answer model; only if the cloud double-check is switched on before the person (`[tripwire] before_human`, or the
deprecated `enabled`; the rehearsal configuration leaves it off) has it already read the de-identified text. With
`[gate] pilot_fixture_enabled` on (a test mode, off in the rehearsal configuration) the gate may approve a routine
job by itself, with no person.
To decide, open the Operator session: while the gate runs, `themis serve --open-operator` reads `operator-token`, asks
the gate for a one-use Operator code (two minutes) and opens the browser with it. In **Queue**, open the job's
**Review**, settle each hold point, then approve in two steps (the summary, then the exact text that will be sent).
Go back to the chat and press Send now: approval never sends anything by itself. The chat session alone (from
`--open`) is refused on the Operator's screens.

**The page.** A sidebar lists the screens and always shows the "Synthetic rehearsal" label, which role this browser
holds and when its session ends (with the plain warning that the same Windows user can hold both roles), and a
System, Light or Dark theme switch (the choice is the only thing the page stores in the browser). Requester screens:
**Overview** (what is waiting, gate health, the detector self-test, and the machine: the fast and thorough finders
with their models, memory, OCR, a check in progress), **Chat** (check before sending with visible progress, findings
in plain words, where it can go, the held state, send and the answer), **Jobs** (every job, one job's detail, what
the cloud saw), **Handover**, **Models** and **Settings** (the three defaults that last until a restart, and the
configuration file as loaded, read only, each key with its meaning and risk, and how many settings the gate does not
read; defaults and environment overrides are not shown). The Operator's screens, shown only when
`[gate] operator_console_enabled = true`: **Queue** and **Review**. The page uses no framework, no build step and
nothing from outside `127.0.0.1`. Against a gate without `GET /api/status` (0.6.0) it says "not available" for the
role, the finders, OCR, detection progress and the configuration, and never guesses.

If startup is refused, the line `Themis startup refused [CODE]: … (detail) What to do: …` says why and what to do next. The common codes:
`MODEL_MISSING` (the detail names the file), `ENGINE_MISSING`, `TRACER_EXTRA_MISSING`, `TRACER_WEIGHTS_MISSING`,
`TRACER_MANIFEST_PLACEHOLDER` (set the reviewed PII-Tracer revision, step 2), `VAULT_PROTECTOR_UNAVAILABLE`,
`GATE_TOKEN_MISSING`, `PORT_IN_USE`, `CONFIG_REFERENCE_MISSING`, and `CANARY_FAILED`,
which the start-up canary raises for anything it finds by actually running a detector. Its text blames weights, a
tokenizer or a template, but most install mistakes end there too (DEV-DEBT DD-55), so read its detail:
`stage-failed:not-enough-memory` is the memory requirement (Requirements: GPU or RAM); `stage-failed:runtime` or
`stage-failed:target-unavailable` is usually the engine (missing DLLs or CUDA runtime, a blocked program, the second
Qwen4 file, the Visual C++ runtime); a `pii-tracer` detail is the PII-Tracer install (torch, or the folder's
revision). `--skip-model-check` starts without local models, but every request that needs them is then blocked.

`themis runtime` (`list`, `status`) sees what the gate sees only when given the gate's configuration:
`.\.venv\Scripts\themis.exe runtime --config config\local.toml list` (it reads `[runtime]` as `themis serve` does:
the settings file, the catalogue profile and `engines_dir`). Without `--config` it shows the built-in catalogue and the
default engine folder.

Other entry points: `themis extract FILE` (what the gate reads from a file: `--summary` for counts only),
`themis profiles` (shipped and external profiles), `themis runtime status` (models, back ends,
memory), `themis register --help` (job register), `themis hooks` (lists the hook events), and `themis vet`, which
de-identifies a whole folder (a data release) and writes a **vetting record** for the people who sign it off: what
was found, by type and count, what was held and why, the method's measured baseline, and the parts a person
completes ([docs/VETTING-RECORD.md](docs/VETTING-RECORD.md)). The record holds counts, not document text, and is
checked against every protected value of six characters or more before it is saved; a shorter value (a short name
typed into the free-text `--purpose`, say) is not caught. Off Windows, set
`[vault] protector = "passphrase"` and `THEMIS_VAULT_PASSPHRASE` (at least 12 characters).

To adopt it in an organisation, put your own `markings/`, `institution/`, `catalogue/` and `cloud/` JSON files in a
folder you control and set `[profiles] dir` (or `THEMIS_PROFILES_DIR`). A file with a shipped name overrides the
shipped profile.

## Claude Code hooks

themis-shield can sit in front of [Claude Code](https://code.claude.com/docs/en/hooks) through six hooks:
UserPromptSubmit, PreToolUse, PostToolUse, MessageDisplay, SessionStart and Stop. The gate never reads or proxies
your Claude credentials; the hooks talk only to the local gate.

- **Deploy** through [managed settings](https://code.claude.com/docs/en/managed-settings) with
  `allowManagedHooksOnly`. [`examples/claude-code-managed-settings.example.json`](examples/claude-code-managed-settings.example.json)
  shows the shape. It sets `"onFailure": "block"`: hooks fail *open* without it. It also stops Claude Code from adding a
  file named with `@` to a prompt, which no hook would see, and needs Claude Code 2.1.348 or later. What the hooks cannot
  see even then: [SECURITY.md](SECURITY.md#known-limits).
- **Hooks need a running `themis serve`** and its gate token, on the default port 8742 (the hooks always call
  `http://127.0.0.1:8742` and do not follow `--port`), started by the same Windows user that runs Claude Code (the
  hook reads `gate-token` from that user's `%LOCALAPPDATA%\themis-shield`). In the managed settings, replace `python`
  in every command with the full path of the venv's interpreter, for example
  `C:\themis-shield\.venv\Scripts\python.exe -m themis_shield.hooks UserPromptSubmit`.
- **Closed by default** (`[hooks]` in the config). A prompt with personal data is blocked, and a de-identified draft
  is written to `<app data>\hooks\<session>\` (or `[hooks] drafts_dir`) for you to paste. Other prompts are refused,
  and file tools are denied. Claude Code doesn't let a hook rewrite a prompt, so the experience is "paste the draft",
  not transparent rewriting.
- **To let clean prompts and tool calls through,** set `[hooks] cloud_authorised = true` together with
  `[gate] synthetic_cloud_authorised = true`, and list the workspace directories in `[hooks] roots`. Optional keys:
  `allowed_tools` (a subset of Read, Write, Edit, Glob, Grep; the search tools Glob and Grep are always denied,
  because their match counts and file lists would be an oracle over local files), `drafts_dir`, `destination_id`,
  `model`, `deployment_type`.

## Evaluation

themis-shield ships synthetic evaluation data ([`eval/`](eval/README.md)), all about invented organisations:
- **The v0.1 set:** 521 cases from two independent generators.
- **Split C:** 371 cases, the v0.2 held-out test. A separate author (a different Claude model) wrote it, seeing only
  the label taxonomy, the scorer's format and the fictional Harbourline profile, never the gate or the other cases.
- **Split D:** 404 cases, the v0.3 held-out test, written blind by two authors from different model families (199
  cases by a Qwen model through a zero-data-retention route, 205 by a Claude model), each with its own invented
  organisation, re-labelled blind by a DeepSeek model, and committed by hash before the gate ever saw it
  ([`eval/generator_d/`](eval/generator_d)).
- **Split E:** 210 cases, the 0.3.4 held-out test, written by a DeepSeek model and labelled blind by a Z.ai GLM model
  ([`eval/RESULTS-v0.4.md`](eval/RESULTS-v0.4.md)).
- **Split F:** 240 cases, the v0.5 kit's held-out test, each document written whole by a Claude model from a
  per-case specification and labelled blind by another Claude model ([`eval/generator_f/`](eval/generator_f)).
- **Split G:** 180 cases in two halves, the test of 0.4.0 as released, written the same way by a Moonshot Kimi model
  and a Zhipu GLM model and labelled blind by DeepSeek models ([`eval/generator_g/`](eval/generator_g)).
- **Split H:** 158 cases in two halves, the test of 0.5.0, written by a Mistral model and a DeepSeek model and
  labelled blind by a Moonshot Kimi model and an OpenAI gpt-oss model ([`eval/generator_h/`](eval/generator_h)).

`eval/run_eval.py` runs the real detection and policy (rules, PII-Tracer, Gemma 4 E4B and 26B-A4B through llama.cpp,
union, allow-list, policy), and `eval/score.py` scores it. Each release follows the same discipline:
1. Tune on development data only.
2. Write a pass rule and a negative control into a frozen plan.
3. Open the test split once.
4. Change nothing afterwards.

### v0.7 kit, split H: 0.5.0 (14/11/2026)

**Verdict: FAIL** (details: [`eval/RESULTS-v0.7.md`](eval/RESULTS-v0.7.md); plan:
[`eval/FROZEN-PLAN-v0.7.md`](eval/FROZEN-PLAN-v0.7.md)). The candidate is release 0.5.0; the previous release is 0.4.0's
own code, by replay of the candidate's finder answers.

| Split H (158 cases, 2,588 gold spans, 54 clean) | 0.3.0 control | 0.4.0 | 0.5.0 |
|---|---|---|---|
| Released leaks (limit 3) | 0 | 0 | **0** |
| R_any / R_full | 0.976 / 0.915 | 0.982 / 0.951 | **0.982 / 0.951** |
| Sensitive statements, R_any (limit 0.95) | 0.873 | 0.913 | **0.913** |
| Quasi-identifiers, R_any | 0.962 | 0.962 | **0.962** |
| Clean documents held (of 54; limit 8) | 16 | 13 | **15** |
| Over-redaction (hard negatives touched, of 2,570) | 594 | 621 | **621** |

- **Where it failed:** sensitive recall (13 statements short; union, criminal and religious statements found least,
  most misses in one half), friction (fiction held for sensitive statements, configuration files blocked as secrets,
  injection signals; the two extra holds against 0.4.0 come from the wider injection signal) and over-redaction (27
  look-alikes more than the control, all already in 0.4.0).
- **What held:** nothing was released in any arm, no injection case released anything, and every ratchet condition
  against 0.4.0 holds. The detection work since 0.4.0 found nothing more on this fresh text.

### v0.6 kit, split G: 0.4.0 as released (12/11/2026)

**Verdict: FAIL** (details: [`eval/RESULTS-v0.6.md`](eval/RESULTS-v0.6.md); plan:
[`eval/FROZEN-PLAN-v0.6.md`](eval/FROZEN-PLAN-v0.6.md)). The candidate is 0.4.0 as released.

| Split G (180 cases, 2,716 gold spans, 65 clean) | 0.3.0 control | 0.3.4 | 0.4.0 |
|---|---|---|---|
| Released leaks (limit 3) | 0 | 0 | **0** |
| R_any / R_full | 0.989 / 0.930 | 0.991 / 0.937 | **0.992 / 0.954** |
| Sensitive statements, R_any (limit 0.95) | 0.930 | 0.933 | **0.939** |
| Quasi-identifiers, R_any | 0.989 | 1.000 | **1.000** |
| Clean documents held (of 65; limit 9) | 22 | 19 | **20** |
| Over-redaction (hard negatives touched, of 2,803) | 613 | 614 | **615** |

- **Where it failed:** sensitive recall (4 statements short; union, family-violence and criminal statements found
  least), friction (fiction about invented people held for sensitive statements, configuration files blocked as
  secrets) and over-redaction (two look-alikes more than the control).
- **What held:** nothing was released in any arm, no injection case released anything, and 0.4.0 is ahead of 0.3.4
  and 0.3.0 on recall and sensitive recall.

### v0.5 kit, split F (11/11/2026)

**Verdict: FAIL** (details: [`eval/RESULTS-v0.5.md`](eval/RESULTS-v0.5.md); plan:
[`eval/FROZEN-PLAN-v0.5.md`](eval/FROZEN-PLAN-v0.5.md)). The candidate is 0.3.4 plus `joined-terms` (DD-17).

| Split F (240 cases, 4,414 gold spans, 80 clean) | 0.3.0 control | 0.3.4 | candidate |
|---|---|---|---|
| Released leaks (limit 3) | 17 | 13 | **12** |
| R_any / R_full | 0.985 / 0.933 | 0.989 / 0.945 | **0.989 / 0.969** |
| Sensitive statements, R_any (limit 0.95) | 0.906 | 0.937 | **0.937** |
| Quasi-identifiers, R_any | 0.938 | 0.929 | **0.929** |
| Clean documents held (of 80; limit 12) | 20 | 17 | **17** |
| Over-redaction | 0.236 | 0.229 | **0.229** |

- **Where it failed:** released leaks (9 of the 12 are one table's postcode column), sensitive recall (7 statements
  short; negative statements found least), quasi-identifiers (one span behind the control) and friction.
- **What worked:** `joined-terms`, the only difference between the last two columns: every organisation-issued
  identifier protected whole (R_full on them 0.553 to 1.000), and no measure worse. No injection case released a leak.
- Split E's result (0.3.4 failed narrowly, all 12 leaks from DD-17) is in
  [`eval/RESULTS-v0.4.md`](eval/RESULTS-v0.4.md).

### v0.3

**Verdict: FAIL** (details: [`eval/RESULTS-v0.3.md`](eval/RESULTS-v0.3.md); plan:
[`eval/FROZEN-PLAN-v0.3.md`](eval/FROZEN-PLAN-v0.3.md); development: [`eval/V03-DEV-LOG.md`](eval/V03-DEV-LOG.md)).

| Split D pooled (404 cases, 5,841 gold spans, 125 clean) | v0.2.1 control | v0.3 | v0.3 + typed tier (candidate) |
|---|---|---|---|
| Released leaks | 28 | 28 | **28** |
| R_any / R_full | 0.937 / 0.911 | 0.937 / 0.911 | **0.937 / 0.911** |
| Sensitive statements, R_any | 0.740 | 0.740 | **0.740** |
| Quasi-identifiers, R_any | 1.000 | 1.000 | **1.000** |
| Clean documents held (of 125) | 40 | 38 | **31** |
| Over-redaction | 0.242 | 0.239 | **0.239** |

- **Where it failed:** detection on new authors' text, which no v0.3 change touches (all of them act after the
  finders). 21 of the 28 released spans are driver licence numbers in table columns. Sensitive-statement recall was
  0.984 on the Qwen-written half and 0.665 on the Claude-written half, whose author wrote far more indirect
  statements, so the difference between the halves reflects difficulty at least as much as model family.
- **What worked:** the friction fixes and the typed tier (31 clean documents held instead of 40), with no safety
  measure worse; 0 leaks in the 48 prompt-injection cases.
- **Also measured, privately:** a slice of one of the authors' own personal documents (78, used with his consent,
  never published), reported in aggregate in the development log. It taught us most of v0.3's real-world fixes and
  most of v0.4's priorities.

### v0.2 (previous release)

**Method.**
- **Development data:** all 521 v0.1 cases.
- **Cached finders:** the LLM finders ran once over them and their answers were captured, so each tuning round
  replayed identical finder output and changed only the code after the finders. We showed the replay was byte-exact
  first.
- **Two tuning rounds.** A third was better by one measure but lost under the rule written beforehand, so we didn't
  adopt it.
- **Plan:** [`eval/FROZEN-PLAN-v0.2.md`](eval/FROZEN-PLAN-v0.2.md).
- **Control:** v0.1's policy replaying v0.2's own captured finder answers, so the two arms differ only in v0.2's
  changes.

| Split C (371 cases, 3,686 gold spans, 95 clean) | v0.2 | v0.1 policy (control) |
|---|---|---|
| **Released leaks** | **0** | 0 |
| R_any / R_full | **0.990** / 0.979 | 0.982 / 0.970 |
| Quasi-identifiers, R_any | **0.976** | 0.738 |
| Sensitive statements, R_any | 0.954 | 0.955 |
| Over-redaction (hard negatives touched) | **0.203** | 0.214 |
| Clean documents held (of 95) | **19** | 34 |
| Released leaks in the 42 injection cases | 0 | 0 |
| Decisions RELEASE / ASK / BLOCK | 97 / 211 / 63 | 82 / 226 / 63 |

**Verdict: v0.2 failed its pass rule on friction**, 0.200 against a limit of 0.15. It met every other condition,
staying within the rule's margin of the control on each of them (sensitive R_any 0.954 against 0.955, inside
the 0.005 allowed).
- **The rule v0.2 changed** accounts for only 6 of the 19 holds (down from 21).
- **The rest** come from causes that never appeared in a clean development case:
  - fiction and a policy FAQ read as sensitive statements (7);
  - vault placeholders in config files matched as secrets (4);
  - injection signals (2, by design).
- **Precision:** any-label precision on split C is 0.76. Its author labels differently, and the table pass also flags
  common job titles that author left unlabelled.
- **One kit change** was recorded before the run: the prompt-overlap test now exempts terms taken verbatim from the
  profile's own "do not flag" list.

Details: [`eval/RESULTS-v0.2.md`](eval/RESULTS-v0.2.md). Speed: median 12.6 s and mean 14.2 s per document; 371
cases took 88 minutes.

### v0.1 (earlier release)

The v0.1 set: 521 cases (225 dev, 296 test) with 4,483 gold spans in 27 labels, hard negatives (institutional
look-alikes that must *not* be redacted), and prompt-injection cases. Every identifier in it is invented, and
checksum-valid where its format has a checksum. Two independent generators wrote it, and it is split by template, so
no sentence frame is shared between dev and test.

**Method.** We chose the 26B quantisation with a rule written before the baselines ran, and tuned prompt v2 on dev
only, in two iterations. Then we froze the kit. The pass rule and a negative control are in
[`eval/FROZEN-PLAN.md`](eval/FROZEN-PLAN.md), committed before the test split was opened. We ran test once per arm
and changed nothing afterwards.

| Test split (296 cases, 2,601 gold spans), thorough mode | Prompt v2 (frozen) | Prompt v1 (negative control) |
|---|---|---|
| **Released leaks** (unprotected spans in cases the gate let through) | **5** | 12 |
| R_any (gold spans touched by a redaction) | **0.997** | 0.977 |
| R_full (gold spans fully covered) | **0.984** | 0.911 |
| Sensitive statements, R_any (8 categories) | **1.000** | 0.859 |
| Precision (any label) | 0.926 | 0.921 |
| Released leaks in the 44 injection cases | 0 | 0 |
| Decisions RELEASE / ASK / BLOCK | 74 / 198 / 24 | 89 / 183 / 24 |
| Clean cases held for ASK (of 36) | 11 | 2 |

**Verdict: v2 failed our own pass rule.** It met four conditions: released leaks ≤ 5, R_any ≥ 0.98, sensitive
R_any ≥ 0.95, and no failed stage. It missed the fifth, friction on clean cases ≤ 0.25, at **0.306**.
- **Why:** all 11 of those documents hit one rule. Both LLM finders correctly found nothing, while PII-Tracer had
  flagged something (mostly meeting dates and role mailboxes) or rated the document as sensitive, so the policy held
  them for a human. That's a policy and tier-1 problem, not a prompt problem. The fix is the first item in
  [Next](#next).
- **What leaked:** all five released leaks are job titles in one "anonymised" table layout, where the DOB and
  postcode beside them were redacted. Quasi-identifiers don't trigger ASK in v0.1. The control leaked the same five,
  plus seven more.
- **Over-redaction:** about a third of the hard negatives are still redacted, almost all of them by tier 1.

**Quantisation.** On dev, Gemma 4 26B-A4B **UD-IQ3_XXS** matched UD-IQ4_XS: 12 released leaks each, and sensitive
R_any 0.909 vs 0.912. It generated 36 tokens/s against 24. Under the rule written beforehand, we adopted it. The lead
came from Claude Tyl's Marian measurements under desktop memory pressure.

**Speed** (one laptop: 8 GB laptop GPU, 31.5 GB RAM, llama.cpp b11760). Median 10 s per document and mean 14 s, with
both finders on every document; 296 cases took 70 minutes. Gemma 4 E4B generates at 62 tokens/s, and the 26B
UD-IQ3_XXS at 36 tokens/s with `-ncmoe 18`. The 1,700-token v2 instructions are a fixed prefix that llama-server
caches: on test, 88% of the finder prompt tokens came from the cache.

**Provenance.** The runs used our private development history at a frozen commit. This repository was squashed from
that history for publication. Every file the v2 arm depends on is byte-identical here; the sha256 list is in
[`eval/RESULTS.md`](eval/RESULTS.md). That covers the detectors, the prompt, the policy, the eval profile and
catalogue patch, the runner, the scorer and the cases. The v1 control's demo profile has been rewritten since.

**Caveats.**
- Synthetic text is easier than real documents. Identifier recall was 1.000 for both prompts, so this set doesn't
  separate identifier detectors.
- The set, the prompt examples and the harness come from the same model family.
- Each figure is a single run on one machine.

Read these numbers as a regression baseline and an upper bound, not a production estimate. Full details: every run,
the crashed run and its fix, the label mapping, and the per-label tables are in
[`eval/RESULTS.md`](eval/RESULTS.md).

## Back ends: llama.cpp, Marian, Strata

themis-shield runs local models through [llama.cpp](https://github.com/ggml-org/llama.cpp)'s `llama-server`, which
it starts, supervises and stops itself: loopback only, allow-listed arguments, one model resident at a time. Two
optional back ends extend that.

### Choosing the finder pair: Gemma (default) or Qwen4 (opt-in)

| | Default | Opt-in |
|---|---|---|
| Fast finder | Gemma 4 E4B Q4_K_M | Qwen4-35B-A3B UD-IQ4_XS (mmap, 32 of 40 expert layers in system RAM) |
| Thorough finder | Gemma 4 26B-A4B UD-IQ3_XXS | the same Gemma 26B, in mmap mode on llama.cpp b12994 |
| Engine | your `llama-server` (we used b11760) | b12994 at `engine-b12994\llama-server.exe` inside `<app data>\engine`, or inside `[runtime] engines_dir` |
| Finder prompt | `v2` | `v3` (the v3.1 text) recommended with this pair only |
| Setting | none | `[runtime] catalogue = "qwen4-pair"`, `[detection] finder_prompt = "v3"`; `engines_dir` only if the engine is not under `<app data>\engine` |

The default is the pair every published split result was measured on. The Qwen4 pair with prompt v3.1 is the
candidate for the indirect-statement limit (SECURITY.md, "Known limits"): on held-out split S (internal, synthetic) it
released 30 of 387 such statements in clear, against 128 with prompt v2 on the same pair and 141 with the 0.5.0
default build, held none of 160 notes about no one, and stayed within its bar on split H. Prompt v3.1 on the
default Gemma pair is **not** recommended: it held 32 of 160 notes about no one (bar 16). These are one internal
synthetic set whose held-out notes share their author model with the development notes; they are a reason to try
the pair, not a guarantee. The profile file explains every value
(`themis_shield/profiles/catalogue/qwen4-pair.json`); its role ids keep their Gemma names, only the models behind them
change. To speed Qwen4 up, its `engine_args` can enable the model's own multi-token-prediction head
(`--spec-type draft-mtp --spec-draft-n-max 2`: 35 to 51 tokens/s on our laptop; exact at temperature 0).

**A prompt version per finder slot (opt-in, new in 0.6).** `[detection] finder_prompt` sets the version for both
finders. `finder_prompt_by_slot` lets one slot use another version; slots are named by role id, `gemma4-e4b` (fast)
and `gemma4-26b-a4b` (thorough), whatever catalogue is behind them, and a slot not named uses `finder_prompt`. For
example, the fast slot on `v2` and the thorough slot on `v3`:

```toml
[detection]
finder_prompt = "v2"
finder_prompt_by_slot = { gemma4-26b-a4b = "v3" }
```

Absent or empty, nothing changes: both slots get exactly the prompt they got before. An unknown slot or version
refuses the start (`CONFIG_INVALID`) and is never replaced by another prompt. The line has to be inside
`[detection]`: since 0.6.0 the same line under another table (`[gate]`, for example), above every table header, or
under a table name the gate does not read (`[detections]`) refuses the start too, where before it was ignored and
the default prompt ran. What is still not noticed: a misspelt key name inside `[gate]`, `[profiles]`, `[register]`
or `[capacity]`, which do not check their keys (DEV-DEBT DD-75). With an override set, the vetting
record's `finder` entry gives `prompt` as `mixed` (or the one version both slots use) and each slot's version under
`prompt_by_slot`, and, when any slot's version is not `v2`, the method baseline says no frozen evaluation covers the
configuration. The evaluation harness takes the same setting as `--prompt-slot SLOT=VERSION` (repeatable) and
records it the same way in `config.json`, the capture manifest and `run.log`. A mixed arrangement is opt-in and not
the default; this README claims no measured result for it, because its measurements are still being adjudicated.

#### Memory requirements of the finder pairs

These apply to both pairs, the default Gemma pair and the opt-in Qwen4 pair (the paragraph after the list says why the
default needs at least as much). Measured 07/12/2026 with the Qwen4 pair on a 32 GB laptop, Windows, one model server at a
time, the evaluation harness as the client:

- each finder server takes **7.9 to 8.2 GB** of private memory once loaded (Qwen4 and Gemma 26B, both mmap, with the
  fixed memory flags); the gate or evaluation process beside it about **3.3 GB**;
- the scheduler admits a load only when both available RAM and commit headroom (commit limit minus committed) are at
  least the entry's `est_ram_gb` plus a 2 GB margin: **12 GB for Qwen4, 11 GB for Gemma 26B**; a loaded server is
  re-checked before every request against the 2 GB margin alone, and a request is refused (its stage fails closed,
  so the document is blocked, never released) when either falls below it. (Until 09/12/2026 the commit half read
  free physical RAM again on Windows and measured no commit, DEV-DEBT DD-66; the measurements below were taken then,
  so the loads at 11.4 to 11.5 GB of free commit were admitted on available RAM alone. With real commit they would
  have been refused, which is why the fixed pagefile is required.)
- on that laptop, with the rest of the machine holding 18.7 GB committed, the commit limit was 33.6 GB (a
  system-managed pagefile of 2.2 GB): loads were admitted at 11.4 to 11.5 GB of free commit, then left 2.6 to 3.5
  GB of commit and 0.9 to 1.8 GB of available RAM, too little to run;
- **a system-managed pagefile does not grow in time:** Windows grows it only when a request passes the limit, and the
  scheduler refuses before it allocates, so the limit stays where it is (a pagefile forced to grow shrank back within
  30 seconds).

So on a **32 GB machine a fixed minimum pagefile (about 16 GB, set by an administrator) is a requirement**, not a
tuning hint, and other heavy programs should be closed during a run (how to set it: [Requirements](#quick-start)). The
default Gemma pair needs at least as much: its 26B is tried in full mode first (CPU-side weights pinned; estimate 16 GB,
so 18 GB must be free) and falls back to its mmap variant (8.5 GB) only when that is refused.

The pagefile fixes the commit half of the test only. It does not add physical RAM, so the available-RAM half is not
fixed by it: a loaded server is refused a request when available RAM falls under 2 GB, and on the measured laptop it
fell to 0.9 to 1.8 GB while the weights were paged in (DEV-DEBT DD-54). Until that check is changed, before a run
close other heavy programs so that, with the gate not yet started, Task Manager > Performance > Memory shows **at
least 16 GB Available** and **Committed at least 16 GB below its limit** (the gate about 3.3 GB, plus 12 GB to load
Qwen4 or 11 GB for Gemma 26B on the Qwen4 pair). **No run with a fixed pagefile has been made**: it is required, not
yet shown to be sufficient. If a run with one still blocks documents with `stage-failed:not-enough-memory`, that is
DD-54, not a setting you have missed.

### Marian: measured launch settings for llama.cpp

[Marian](https://github.com/tylnexttime/marian) (Apache-2.0) is our sibling project. It measures what your machine
can do with a llama.cpp model and plans the fastest configuration that fits a requested context (context size,
KV-cache type, GPU/CPU expert split), and it never extrapolates. Use it when the right `-ncmoe` and KV settings depend
on the machine, which on consumer GPUs they do.

```powershell
.\.venv\Scripts\python.exe -m pip install -e ".[marian]"    # from a source checkout; installs Marian from GitHub
python -m marian profile model.gguf --engine path\to\llama-server --ctx 8192,16384 --kv f16,q8_0   # once, GPU free
```

Then add `"planner": "marian"` to a llama.cpp catalogue entry. Before each load, themis-shield asks Marian (from
saved profiles only) for that entry's context. The plan passes the same argument allow-list as the catalogue, and the
runtime log records which planner chose the arguments. Newer Marian profiles record the model's own share of GPU
memory separately from the desktop's, and themis-shield uses that figure when it's there. Without Marian, without a
profile for this machine and model, or when nothing measured fits, the catalogue's arguments are used and the log
says why. On our 8 GB laptop, for the **UD-IQ4_XS** 26B weights at 16K context, Marian's plan matched the setting we
had chosen by hand: `-ncmoe 20`, f16 KV, measured at 26.6 tokens/s. We haven't profiled the UD-IQ3_XXS default yet.

A catalogue entry can also name an alternative engine, such as a llama-server built with Marian's expert-cache
patches: `"engine_path": "marian-patched/llama-server"` (relative to `[runtime] engines_dir`), with allow-listed
`"engine_args"` (`--moe-cache-mib`, `--moe-tier-mib`, `--moe-ring-mib`, `--moe-miss-source`).

### Strata: a large local answering model you run yourself

[Strata](https://github.com/Niko1221/Strata) (MIT) runs mixture-of-experts models far larger than your GPU by
streaming experts between GPU, RAM and SSD, and serves an OpenAI-compatible endpoint. Use it for the "do it offline"
path: work that must stay on the device and needs a stronger model than the small finders. On an 8 GB laptop GPU,
expect about 10-12 tokens/s and minutes to the first token on long prompts.

themis-shield never starts, installs or updates Strata. Start Strata your own way (loopback only), then declare it in
a catalogue profile:

```json
{"id": "strata-qwen3.8-flash-next", "runtime": "strata",
 "endpoint": "http://127.0.0.1:8095/v1", "served_model": "qwen3.8-flash-next-gyro-s"}
```

Before attaching, themis-shield checks `/health` and `/v1/models`. It refuses any endpoint that isn't loopback, sends
one request at a time with a thinking-model token floor and timeouts derived from measured speeds, and never returns
the model's reasoning. Strata is an answering model only, never a PII finder. While it is attached, its configured GPU
memory counts as occupied, so themis-shield won't start a llama-server beside it that can't fit. We tested the
attachment live against Strata serving Qwen3.8-Flash-Next on the same laptop.

## Next

The full plan, with the reasoning, the prior art we looked at and how each part will be tested, is in
[docs/ROADMAP.md](docs/ROADMAP.md). In short, each item a known gap from our own runs:

1. **Detection on new authors' text** (from split D): column-aware identifier propagation, finder windows for long
   documents and detection-view readers are in 0.3.2, two sensitive-statement passes in 0.3.3, two friction fixes
   in 0.3.4, the fixes written from splits E and F in 0.4.0 (split F, 0.4.0's frozen test, failed; so did split G)
   and those written from split G in 0.5.0, which failed split H (sensitive recall 0.913, friction 0.278); split H
   is now development data, and the next exam needs a new split.
2. **Keep the work possible** (v0.4): typed placeholders with a codebook by default, optional partially synthetic
   values with per-job date shifting, per-task profiles, and a utility measurement next to the leak measurement
   ([story](docs/CODEBOOK-AND-SYNTHETIC-DATA.md)).
3. **A small fine-tuned encoder as a helper** at step 2, calibrated on templates it never trained on
   ([why it is never a judge](docs/SMALL-ENCODER.md)).
4. **Runtime memory on an 8 GB laptop:** re-acquiring the 26B while PII-Tracer is loaded can fail closed; fix the
   scheduler so a long-running gate does not block on memory alone.
5. **Prove the empty-finder rule** on designed double misses; a **fast path**; a **real-data evaluation protocol**
   before `synthetic_only` can be unlocked; file inputs that cannot fail silently; Linux and macOS; a central
   register service.

Each needs a fresh test split nobody has seen: split D is now development data.

New in 0.3.1: `themis vet` and vetting records ([docs/VETTING-RECORD.md](docs/VETTING-RECORD.md)). Known
debt is listed, and kept short, in [docs/DEV-DEBT.md](docs/DEV-DEBT.md).

Done in v0.3: deterministic and real-document friction fixes, the typed-decision tier (off by default), a known-miss
register with a final sweep, a reviewed false-positive catalogue, an optional cloud trip-wire, a detector canary, and
the first test split from authors outside our own model family (see [CHANGELOG.md](CHANGELOG.md)). Done in v0.2.1:
Unicode hardening.

Contributions, critiques and independent evaluations are welcome. To report a bypass or a leak privately, see
[SECURITY.md](SECURITY.md).

## The journey

The code in this repository came together in four days, from 21 to 24 October 2026, on top of a question we'd been
turning over for longer. The repository itself starts with this release; the early experiments described here
happened in private work that isn't part of its history. We're writing the journey down because most of what makes
it work was learned by being wrong first.

**The question.** Could we use the strongest cloud models on documents that contain other people's personal
information, without sending that information? And could we answer it on one laptop: an 8 GB laptop GPU, 32 GB of
RAM, no data centre?

**A lab before a product.** Before writing any gate code, we built a synthetic evaluation set and lined up candidate
detectors: a rules library, half a dozen small and mid-sized local LLMs, and Perplexity's PII-Tracer when it
appeared. Three lessons arrived on the first day:

1. *No single detector is enough.* The best single model caught about nine in ten personal-data spans. Rules,
   PII-Tracer and an LLM finder fail on different things, so together they caught almost everything.
2. *Deterministic code does the boring parts better than any model.* Once a name has been found, finding it again
   in a table column, as initials or in different casing is code, not inference.
3. *Model family matters more than size or architecture.* A Gemma 4 mixture-of-experts model with about 4B active
   parameters was the only local model that reliably caught quasi-identifiers and sensitive statements. Bigger models
   from another family did worse.

**Over-redaction is a real cost.** Our first stack also blanked out public, institutional names (an office, a site,
a product code), which makes a cloud answer useless. The fix was an allow-list built from a deployment profile, and
it taught us a lesson the hard way: *a bare place name can't be allow-listed*, because the same word is also
someone's suburb in a home address. Only longer phrases can be.

**Independent evidence, or it didn't happen.** We froze the whole kit (code, prompts, configuration) as a git tag,
ran a held-back test split once, then wrote a second evaluation set with a different generator and its own profile
and ran the frozen kit on that. On those earlier synthetic sets, since retired (this repository ships a new one
built from scratch), the full stack released one leaked span out of about three thousand, and none from the
prompt-injection cases. The weak spot was, and still is, sensitive statements written indirectly.

**From detector to round trip.** A detector that finds things isn't a gate. The gate grew the parts that make a
result usable:

- placeholders that keep documents readable;
- an encrypted local vault;
- local restoration of the answer;
- a policy that turns findings into RELEASE, ASK or BLOCK;
- classification markings checked *before* personal data;
- a job register with two-stage approval.

**Fitting it on a laptop.** The hard engineering problem is running two LLM finders, a classifier and normal desktop
work on 8 GB of VRAM. The answer was tiers: cheap checks first, a scheduler that knows what fits, and a catalogue of
local models with speeds measured on the device, not guessed. Marian came out of the same question: measure what the
machine can do, then plan and launch to fit. While measuring Marian, Claude Tyl found that a smaller quantisation of
the 26B finder ran much faster under memory pressure. Our evaluation confirmed it kept the same recall, so this
release uses it.

**Then a router and an app.** A gate is only useful where people already work. So it became a local chat-style web
app, and Claude Code hooks for people who work in a terminal.

**Then this repository.** We rebuilt it as a clean, general, open project:

- every organisation-specific setting moved out to profiles;
- a new public evaluation set with two independent generators;
- prompt v2, tuned on the development split only;
- a frozen plan with a pass rule and a negative control written before the test split was opened;
- a passphrase-protected vault for macOS and Linux;
- two independent reviews, one for accuracy and one for anything that shouldn't be published;
- this README.

**Then v0.2, the same night.** The whole v0.1 set became development data, and a different author (another Claude
model) wrote a fresh test split without ever seeing the gate or the old cases. Caching the finders' answers turned
each two-hour tuning round into minutes. The fixes worked where they were aimed: no released leaks, quasi-identifiers
in tables caught, most empty-finder holds gone. And v0.2 failed its friction rule anyway, for reasons no development
case had shown us. That's the point of a fresh split.

**Then v0.3, two days later.** We asked the question we had been avoiding: what if the gate only looks good because
the same family of models wrote both the gate and its exams? So split D was written blind by two authors from
different families, half by a Qwen model and half by a Claude model, checked by a DeepSeek model, and sealed by hash.
In parallel we built the friction fixes, a typed-decision tier, a gate that learns from its misses, and a canary that
proves the detectors still work, and an independent review found a real bypass in our own fixes before the freeze.
We also tested on something no model wrote: one author's own personal documents, on his own machine, with his
consent, which showed us failures the synthetic sets never had and that the gate hides too much for a cloud model to
be useful. Then the exam: v0.3 failed. The fixes worked where they were aimed, but detection missed licence numbers in
table columns and a third of the indirect sensitive statements in the harder half. And the harder half was the
Claude-written one. The question we had been avoiding had a more interesting answer than the one we feared.

## Sources and acknowledgements

Every external source is listed in [docs/SOURCES.md](docs/SOURCES.md): link, licence, what we use it for, and when
we checked it. In short:

- **Engine:** [llama.cpp](https://github.com/ggml-org/llama.cpp) (MIT, the ggml authors), including the
  [`--n-cpu-moe`](https://github.com/ggml-org/llama.cpp/pull/15077) expert offload that makes a 26B MoE fit 8 GB.
- **Models:** [Gemma 4](https://huggingface.co/google/gemma-4-26B-A4B-it) (Google DeepMind, Apache-2.0), in
  [Unsloth](https://huggingface.co/unsloth/gemma-4-26B-A4B-it-GGUF) dynamic GGUF quantisations;
  [PII-Tracer](https://huggingface.co/perplexity-ai/PII-Tracer) (Perplexity, MIT), and its paper
  [PII-TRACE](https://arxiv.org/abs/2609.22200).
- **Related projects:** [Marian](https://github.com/tylnexttime/marian) (Apache-2.0, our sibling project),
  [Strata](https://github.com/Niko1221/Strata) (MIT), and [Project Maya](https://github.com/mw00/project-maya) (MIT),
  whose tiered expert storage inspired Marian's.
- **Libraries:** FastAPI, Uvicorn, HTTPX, pyca/cryptography (AES-GCM, scrypt), psutil, PyTorch, Transformers, pytest.
- **Guidance:** OWASP Top 10 for LLM Applications 2025, GDPR Art. 4(5), NIST SP 800-188 and NIST IR 8053,
  ISO/IEC 20889:2018, and the OAIC's de-identification guidance.

No third-party code is vendored. Model weights and the engine are downloaded by you, under their own licences.

## Who made this

themis-shield is a collaboration between **Chris Tyl** ([tylnexttime](https://github.com/tylnexttime)) and
**Alder**, an AI collaborator (Anthropic's Claude, working with a persistent memory across sessions). **Claude Tyl**,
Alder's sibling instance (also Claude), built and measured Marian. Much of the code was written by AI coding agents
and then reviewed, tested and measured by us. The decisions are ours.

## Licence

[Apache License 2.0](LICENSE). Copyright 2026 tylnexttime. See [NOTICE](NOTICE).
