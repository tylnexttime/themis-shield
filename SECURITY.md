# Security policy

themis-shield 0.6.2 is a **preview**. It is meant for rehearsals on
**synthetic data only**: the gate refuses to start unless
`[gate] synthetic_only = true`, and that switch is an attestation you make,
not a detector. Do not put real personal information through it.

## Reporting a bypass or a leak

Please report privately, through GitHub's private vulnerability reporting:
open <https://github.com/tylnexttime/themis-shield/security/advisories/new>
(Security tab, "Report a vulnerability"). Do not open a public issue, pull
request or discussion for a bypass until it is fixed.

Include, where you can:

- the version or commit, your OS and the configuration you used (remove any
  key or passphrase; the config file should never hold one anyway);
- the smallest **synthetic** input that shows the problem, and what left the
  device or what you expected to stay local;
- whether the problem needs local models, a particular rule pack or profile.

We aim to acknowledge a report within a week. This is a small project with no
bug bounty.

## What counts

In scope, for example:

- an original value (anything the detectors found and replaced) reaching the
  cloud request, a log, the register, a handover package or a hook response;
- a request leaving the device without the approval the policy requires, or
  after the approved clean package changed;
- a way around the fail-closed paths: startup checks, marking routing
  (`RESTRICTED` and similar staying local, for markings the gate recognises:
  see [Known limits](#known-limits)), the hook client's non-zero exits, the
  outgoing-request check;
- reading the vault without the user's key, or another local user's vault;
- the loopback server accepting requests from another host, origin or
  without the gate token;
- an Operator action (approve, refuse, escalate, the Operator queue) accepted
  with the client's credential (the gate token or the chat session), or the
  Operator token accepted as a client credential on `/v1` or the hooks API;
- an original shown by the Operator review's reveal reaching the register, an audit record, a log, browser storage,
  or any caller without the Operator credential (or its length or any of its text reaching the reveal audit row);
  an original shown with no reveal audit row written; or a held point's original reaching the cloud through an
  Operator action;
- a secret or credential being read from configuration files instead of the
  named environment variables;
- a file that `themis vet` or `themis extract` reads past its limits (a zip or
  picture bomb, entity expansion, a path outside the release folder), a part of
  a file whose content is neither read nor held (so it would leave unseen), or
  a crafted file that crashes a run instead of being refused (0.6 file
  adapters; see [docs/FORMATS.md](docs/FORMATS.md)).

Out of scope:

- detection misses that the published evaluation already reports
  (`eval/RESULTS.md`): missed quasi-identifiers, the known released leaks,
  look-alikes held for review. New, reproducible miss patterns are still
  welcome as ordinary issues with synthetic examples;
- indirectly worded sensitive statements released in clear, as described under
  "Known limits" below (a documented boundary, not a vulnerability);
- someone with access to the user's account or files (the register's
  append-only triggers stop application bugs, not a local administrator);
- the skeleton modules listed in [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md),
  which are not wired into the running gate;
- third-party models, engines and cloud services themselves.

## Known limits

Behaviour that is known and documented, so that nobody relies on the opposite. See also the README's
"What it does not do yet".

- **An indirectly worded sensitive statement about a person is often released in clear.** This is a boundary of the
  system, not a control that failed. A statement that reveals health, disability, religion, union membership and the
  like without the category's usual word (an adjustment made for someone, a court date, keeping Friday sundown free,
  being the staff representative in bargaining) is often not found by either local finder, and the document is then
  released with the statement unchanged. Measured on 06/12/2026 with release 0.5.0's default build (rule packs
  core, au and intl, generic finder context) on split S, an internal synthetic set of 547 short workplace notes
  (40 to 120 words; each positive holds exactly one such statement and nothing else personal). A statement counts as
  caught only if a finding with a sensitive label touches it; a name or role substituted inside it does not count.

  | the person is | notes | released with the statement in clear |
  |---|---|---|
  | named only by role or relation ("the new storeperson") | 227 | 98 (43%) |
  | named once | 160 | 43 (27%) |

  By category, both together: disability 35 of 50, union 28 of 50, religion 25 of 50, health 19 of 50, ethnicity 14
  of 48, family violence 8 of 46, criminal 7 of 50, sexuality 5 of 43. Read the worst category, not the mean. About
  half of the statements are open to an innocent reading (rated "arguable" by an independent model), so part of the
  rate depends on where one draws the line; counting only the statements it rated "clear", 37 of 199 were released in
  clear (19%), against 85 of 159 "arguable" ones. Of 160 notes on
  the same topics about no individual, 12 were held.

  **It is not a short-note limit.** The same statements rewritten into 400 to 750 word documents, with other named
  people and ordinary content around them, were released in clear more often by this build: 99 of 213 role-only and
  55 of 152 named (union 37 of 50, disability 33 of 40).

  **Why nothing else catches them.** The two finders miss the same statements together far more often than
  independent finders would (measured on the experimental Qwen4 + Gemma pair: 1.6 to 2.6 times), so two finders are not
  two independent witnesses on this shape. The empty-finder hold fires only when both finders return nothing AND the
  PII-Tracer found something or the document sensitivity score is at least 0.5; a note whose only personal content is
  the statement rarely meets that. The opt-in typed tier's Q-I asks only about sentences no finding touched, so it
  never asks about a statement's sentence once a name or role in it was found; on the experimental build it recovered
  19 of 110, not enough to recommend it.

  **Not tested:** first-person disclosures, facts spread over several turns of a conversation, tables and forms, and
  deliberate rewording to evade the finders (the gate is no control against a user who wants to get a statement
  through). **What to do:** keep free text about colleagues, students or clients on a local-only path; do not rely on
  the gate to catch a sensitive fact that is implied rather than stated.

  **An opt-in build narrows it (0.6, not the default).** The Qwen4 finder pair with finder prompt v3.1
  (`[runtime] catalogue = "qwen4-pair"`, `[detection] finder_prompt = "v3"`) released 30 of 387 of these statements
  in clear on held-out split S (worst category disability, 9 of 50) and held none of 160 notes about no one. The same
  prompt on the default Gemma pair released 43 but held 32 of those 160 notes, so it is not recommended there. Split S
  is one internal synthetic set whose held-out notes share their author model with the development notes; treat the
  figures as a reason to try the opt-in build on your own sample, not as a measured guarantee.
- **Files (0.6, `themis vet` and `themis extract`) are tested, not evaluated.** The file adapters are covered by
  tests on files built from invented values, including hostile ones, but no test split of real-looking files has
  measured what they miss. "Complete" means that every part the readers know was read, and it can be wrong: an
  independent review on 23/12/2026 found ordinary files with something that was neither read nor reported. The
  most serious cases are fixed in 0.6.2, except in PDFs; the rest is being fixed for 0.7. Look yourself at databases
  from which rows were deleted, text files in an old encoding, files packed inside a text file, and web pages with
  formatting inside a name or a number. Every picture holds its file for a person (OCR reads the text in it, not faces, signatures or photographs). Not read: **what a PDF page draws beside its text layer** (a
  signature or stamp drawn as lines, text turned into outlines, a background picture; a font without a letter map
  gives wrong letters), **earlier revisions inside an incrementally saved PDF** (text "deleted" by a later save
  can still be in the file and is not checked) and **first-page thumbnails** in Office and OpenDocument files (a
  picture of text that is read). An XFA PDF form is held, not read. Parts of an Office package that no adapter reads
  are read as plain text without their structure, so a value there is checked but its address is coarse. The chat
  path still takes text only.
- **A found value in another written form can leave in clear.** The gate replaces a name it found, and its parts, where they
  stand as words. A form that joins or changes them (`Mara_Quinlan.pdf`, `MaraQuinlan`, `mquinlan`, the name without its
  accents) is replaced only if a finder lists that form itself. The same holds for a number in another grouping and a date
  of birth in another format. **What to do:** look for file names, account names and paths when you review a job.
- **The Claude Code hooks do not see everything Claude Code sends.** According to its documentation no hook sees the content
  of CLAUDE.md and rules files, the text behind a slash command or a skill, the git status, the history of a resumed session
  or the input of a compaction. The gate's hook refuses a file named with `@` and an attachment (0.6.2), but only with the
  example managed settings and Claude Code 2.1.348 or later does it get what it needs to know. If Python cannot start, or the
  hook runs into its time limit, Claude Code keeps the original tool result and sends it. Only the first part of a long file
  can be read. **What to do:** use the example settings, keep personal data out of those files, and do not treat the hooks as
  the only control.
- **Markings written with look-alike letters.** Marking detection reads the
  text and its NFKC form. NFKC does not fold letters from other scripts, so a
  marking that uses one (a Cyrillic Е inside `RESTRICTED`) is not recognised:
  the document is classified as unmarked and routed as such. Only the
  personal-data decision then stands between it and the cloud.
- **Restoration is lexical outside URLs.** A placeholder that the cloud reply
  writes inside a web address (a markdown link, image or definition, an address
  in the text, or an attribute of an HTML tag, except the few that hold plain
  text, such as `alt`, `title` and `value`) is left as the
  placeholder and counted as `withheld_in_url` in the `themis` report. Not
  covered: an address without `https://`, `//` or `www.`
  (`example.com/?q=...`), addresses inside `<style>` or `<script>` blocks, a
  definition that stands before a `<base>` tag, what a form in the answer
  would send, and an address a program builds from parts of the answer. So do
  not show the raw HTML of an answer as a page. Every
  other placeholder it issued is put back wherever the reply writes it,
  without looking at the context. A placeholder in a command, in code, in a
  tool-call argument that is not a URL, or in any other non-URL context is
  restored to the real value there. A client that executes the reply (running
  the command or the tool call) or builds a request from it can send that
  value onwards. See "Restore safety" in
  [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md).
- **The gate shares this computer with other programs.** Start `themis serve`
  before Claude Code and before any program that uses the gate's API, and do
  not run other local web servers while an Operator session is open.
- **The Operator credential is separate, not a second person.** Approval
  needs the Operator token (`operator-token`) or a browser session opened with
  a one-use code minted by it; the gate token that API clients, agents and
  hooks hold is refused there. Both token files sit under the same OS user's
  profile, so a process running as that user can read both and approve. The
  separation stops a client that holds only the gate token; it does not prove
  that a second human approved.
- **The Operator can reveal originals.** In the Operator review, whoever holds the Operator credential can ask to
  see the original text of a highlighted point (one point per request). This is deliberate: some points can only be
  judged by reading them. The original is read from the local vault, returned to that request only and shown on that
  screen; it is not written to the register, the audit trail or a log, and the page does not keep it after it
  re-renders or reloads. The fact of each reveal is recorded (DD-30): one append-only, value-free row per reveal
  (`review_reveals` and `review_reveal_actors`: Operator identity, job, point, UTC time; never the value, its length
  or any text), written before the original is returned, so a reveal that cannot be recorded is not shown. Refused
  requests (wrong or missing credential) are refused at the boundary and leave no row. "Replace it" over a span
  that holds a placeholder answers every refusal that depends on the hidden original with one code
  (`REPLACEMENT_NOT_ACCEPTED`), so it is not a way to learn about a value without a recorded reveal (FR-02). It is still on the Operator's screen while shown, so treat the Operator credential like the
  vault key it opens.
