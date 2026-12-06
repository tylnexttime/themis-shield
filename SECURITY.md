# Security policy

themis-shield is a **preview** (0.5.0). It is meant for rehearsals on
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
  named environment variables.

Out of scope:

- detection misses that the published evaluation already reports
  (`eval/RESULTS.md`): missed quasi-identifiers, the known released leaks,
  look-alikes held for review. New, reproducible miss patterns are still
  welcome as ordinary issues with synthetic examples;
- someone with access to the user's account or files (the register's
  append-only triggers stop application bugs, not a local administrator);
- the skeleton modules listed in [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md),
  which are not wired into the running gate;
- third-party models, engines and cloud services themselves.

## Known limits

Behaviour that is known and documented, so that nobody relies on the opposite. See also the README's
"What it does not do yet".

- **A single indirect sensitive statement is often released in clear.** This is a boundary of the system, not a
  control that failed. When a short text's only personal content is one sensitive statement written indirectly (a
  treatment, an adjustment, a court date, a prayer time, a union role, without the category's usual word), the
  default build often lets it through unchanged. Measured on 06/12/2026 on split S, an internal synthetic set of 547
  short workplace notes (40 to 120 words; each positive holds exactly one such statement and nothing else personal),
  with release 0.5.0's default build:

  | the person is | notes | released with the statement in clear |
  |---|---|---|
  | named only by role or relation ("the new storeperson") | 227 | 85 (37%) |
  | named once | 160 | 30 (19%) |

  By category, across both: disability 35 of 50, union 24 of 50, religion 16 of 50, health 14 of 50, ethnicity 10 of
  48, family violence 6 of 46, criminal 5 of 50, sexuality 5 of 43. The worst category is the one to read, not the
  mean. The 160 negatives (the same topics, no individual) were held 12 times.
  Why nothing else catches these: both finders miss the same statements far more often than chance would predict
  (1.6 to 2.6 times what independent finders would; "two finders" here does not mean two independent witnesses).
  The empty-finder hold fires only when the PII-Tracer found something or the document sensitivity score is at
  least 0.5, which a role-only note rarely gives it. Asking the thorough finder's model again sentence by sentence
  (the opt-in typed tier's Q-I) recovered 19 of 110 on the experimental Qwen4-pair build, not enough to recommend it. A person named only by a role is still
  identifiable inside a workplace. Do not send such notes through the gate expecting the statement to be caught.
  It is not a short-note limit only: the same statements rewritten into 400 to 750 word documents, with other named
  people and ordinary content around them, were covered *less* often by this build (of 365 statements, 43 found only
  in the short form against 9 only in the long form); union, religion and health lost most.
- **Markings written with look-alike letters.** Marking detection reads the
  text and its NFKC form. NFKC does not fold letters from other scripts, so a
  marking that uses one (a Cyrillic Е inside `RESTRICTED`) is not recognised:
  the document is classified as unmarked and routed as such. Only the
  personal-data decision then stands between it and the cloud.
- **Restoration is lexical outside URLs.** A placeholder that the cloud reply
  writes inside a URL (a scheme run such as `https://...`, a markdown link or
  image target, or an HTML `src`/`href`/`action` value) is left as the
  placeholder and counted as `withheld_in_url` in the `themis` report. Every
  other placeholder it issued is put back wherever the reply writes it,
  without looking at the context. A placeholder in a command, in code, in a
  tool-call argument that is not a URL, or in any other non-URL context is
  restored to the real value there. A client that executes the reply (running
  the command or the tool call) or builds a request from it can send that
  value onwards. See "Restore safety" in
  [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md).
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
