"""Vetting records: one value-free evidence record for each data release vetted through the gate.

A data release (a folder of text documents) is run through the same pipeline as a chat request: markings, tiered
detection, the policy decision, the reviewed false-positive catalogue and the known-miss final sweep. RELEASE
documents are written de-identified, with their placeholder map kept in the local vault (the codebook). ASK documents
wait for a person's recorded resolution. BLOCK documents are never written.

The record says what was done and how well the method is known to work, in seven parts. The gate fills parts 1, 3
and the method baseline of part 4, and pre-fills what it can of parts 5 and 6. A person completes the rest, and the
sign-offs in part 7 are always people's. The record is evidence for a decision, never the decision.

The rules the record keeps:
- Counts, never values. No document text, finding value, file name or codebook entry is written into it, and the
  serialised record is checked against every value the run protected before it is saved.
- One record per release. Changed content is a new release and needs a new record.
- No hash of original, held or withheld content (DEV-DEBT DD-62, review 4 R4-02). Beside the de-identified copy, a
  hash of the original is an offline oracle: hash a guessed name into a placeholder's place, or every short code, and
  compare. The record holds hashes of derived (released) text only. The input hashes a person needs to resolve an
  ASK or decide a picture go to the operator-only record (``OPERATOR_RECORD``), written only when asked for, into
  local-only/, never into release/ or the package, and never signed.
- Unresolved ASKs make the record "incomplete"; nothing in it ever says "approved".
"""

from __future__ import annotations

from collections import Counter
from dataclasses import dataclass, field, replace
from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import re
from typing import Any, Iterable, Mapping, Sequence

from . import __version__

SCHEMA_VERSION = "2"          # 2: no input, checked or picture hashes in the record (DD-62)
# The operator-only record (DD-62): the hashes of original, checked and picture content that a resolutions file names.
# Local only: never in release/ or the package, never signed. Written only with --operator-record.
OPERATOR_RECORD = "operator-only-record.json"
OPERATOR_SCHEMA_VERSION = "1"
OPERATOR_NOTE = ("OPERATOR ONLY. This is not the vetting record: never sign, release, package or send it. It holds "
                 "sha256 hashes of the original and held content (documents as read, text checked after the picture "
                 "decisions, pictures' bytes); beside the de-identified release they would let anyone test guesses "
                 "(a name in a placeholder's place, a short code). Use it to write a resolutions file, keep it with "
                 "the codebook and document-index.json, and destroy it with them.")
ROUTES = ("cloud-deidentified", "local-only")
RESOLUTIONS = ("release", "exclude")
# 0.6.2: a document the gate would release by itself while a person's exclusion does not match the release exactly, so
# that this may be the document they excluded. It is held: releasing it could undo the exclusion.
EXCLUSION_NOT_APPLIED = "ASK:exclusion-not-applied"
EXCLUSION_NOT_APPLIED_TEXT = (
    "A person's exclusion does not match this release exactly: the document they excluded was changed, has another "
    "number now, or was taken out. This may be that document, so it is held, not released.")
EXCLUSION_NOT_APPLIED_STEP = (
    "What to do: run again with --operator-record, find the excluded document, and correct its entry in the resolutions "
    "file with the number and sha256 listed there; if the file was taken out of the release, remove the entry.")
# Pictures (docs/FORMATS.md, "Pictures"). assist needs a local vision model that is not built yet: it applies review.
PICTURE_MODES = ("assist", "review", "block")
PICTURE_DECISIONS = ("clear", "withhold")
PICTURE_DECISIONS_NOT_BUILT = ("redact", "replace-with-text")     # need the vision model or a review screen
ASSIST_FALLBACK = ("assist needs a local vision model, which is not built yet: review applies instead (a person "
                   "decides every picture; nothing is released on a model's word)")
_SHA256 = re.compile(r"[0-9a-f]{64}")
# Stands where a withheld picture was while the text is checked and substituted (the real marker, with the
# placeholder brackets, is put in afterwards: substitution would escape brackets that came in with the text).
# Review 4, R4-10: no words (a finder took "themis" for a name once and the whole release was refused): three
# private-use code points, which no detector reads as personal data.
WITHHELD_SENTINEL = ""
TEXT_SUFFIXES = (".txt", ".md", ".csv", ".tsv", ".json", ".jsonl", ".xml", ".html", ".htm", ".log")
_IDENTIFIER = re.compile(r"[A-Za-z0-9][A-Za-z0-9._:/-]{0,79}")
_ROLE = re.compile(r"[A-Za-z][A-Za-z0-9 .,&()/-]{0,79}")
# Values shorter than this are not searched for in the serialised record: a short value ("Data", an initial) would
# match inside the record's own words and refuse every record. The record holds no document text by construction;
# this is the second key. Derived documents get the stricter check (verify_no_originals) on every value.
MIN_RECORD_CHECK_CHARS = 6

# The method baseline: what the frozen evaluation measured for a version, quoted as published (eval/RESULTS-*.md).
# A version not listed here inherits the most recent evaluated version below it, and the record says so.
METHOD_BASELINES: dict[str, dict[str, Any]] = {
    "0.3.0": {
        "evaluated": "27/10/2026", "frozen_kit": "eval-kit-v0.3-frozen", "split": "D",
        "cases": 404, "gold_spans": 5841, "clean_cases": 125, "verdict": "FAIL",
        "results": "eval/RESULTS-v0.3.md",
        "by_typed_tier": {
            "off": {"released_leaks": 28, "r_any": 0.937, "r_full": 0.911, "sensitive_r_any": 0.740,
                    "clean_friction": 0.304},
            "on": {"released_leaks": 28, "r_any": 0.937, "r_full": 0.911, "sensitive_r_any": 0.740,
                   "clean_friction": 0.248},
        },
        "known_gaps": [
            "identifier numbers in table columns no rule matches (21 of the 28 released spans were driver licence "
            "numbers in identifier columns)",
            "indirect sensitive statements (sensitive-statement R_any 0.740; 0.665 on the harder half)",
        ],
    },
    # DD-58: the later frozen results, quoted as published. Splits G and H measured the default build only (typed
    # tier off); a record with the typed tier on is given these figures and told that.
    "0.4.0": {
        "evaluated": "12/11/2026", "frozen_kit": "eval-kit-v0.6-frozen", "split": "G",
        "cases": 180, "gold_spans": 2716, "clean_cases": 65, "verdict": "FAIL",
        "results": "eval/RESULTS-v0.6.md",
        "by_typed_tier": {
            "off": {"released_leaks": 0, "r_any": 0.9915, "r_full": 0.9540, "sensitive_r_any": 0.939,
                    "clean_friction": 0.308},
        },
        "known_gaps": [
            "sensitive statements (R_any 0.939; UNION 0.853, FAMILY_VIOLENCE 0.913, CRIMINAL 0.915; negative "
            "statements 39 of 43)",
            "clean-document friction 0.308 (fiction about invented people held, configuration files blocked as secrets)",
        ],
    },
    "0.5.0": {
        "evaluated": "14/11/2026", "frozen_kit": "eval-kit-v0.7-frozen", "split": "H",
        "cases": 158, "gold_spans": 2588, "clean_cases": 54, "verdict": "FAIL",
        "results": "eval/RESULTS-v0.7.md",
        "by_typed_tier": {
            "off": {"released_leaks": 0, "r_any": 0.9818, "r_full": 0.9513, "sensitive_r_any": 0.913,
                    "clean_friction": 0.278},
        },
        "known_gaps": [
            "sensitive statements (R_any 0.913, 316 of 346)",
            "clean-document friction 0.278 (15 of 54 clean documents held)",
            "indirectly worded sensitive statements about one person (SECURITY.md, Known limits: released in clear "
            "in 43% of notes naming the person only by role, internal split S)",
        ],
    },
}
# The finder configuration every published frozen result was measured with.
EVALUATED_FINDERS = {"catalogue": "built-in", "prompt": "v2"}


class VettingError(ValueError):
    """The release, its metadata or a resolution cannot be vetted as given."""


def _version_key(version: str) -> tuple[int, ...]:
    return tuple(int(part) for part in re.findall(r"\d+", version)[:3])


def method_baseline(version: str = __version__, *, typed_enabled: bool = False, finder: Mapping | None = None) -> dict:
    """The baseline for this version, or the latest evaluated one below it (``inherited_from`` says which). With a
    finder configuration other than the evaluated one (``finder``: catalogue and prompt), the record says that no
    frozen evaluation covers it (DD-58)."""
    evaluated = sorted((v for v in METHOD_BASELINES if _version_key(v) <= _version_key(version)), key=_version_key)
    if not evaluated:
        return {"available": False, "note": f"no frozen evaluation covers themis-shield {version}"}
    source = evaluated[-1]
    entry = METHOD_BASELINES[source]
    arms = entry["by_typed_tier"]
    measured = "on" if typed_enabled and "on" in arms else "off"
    arm = arms[measured]
    notes = []
    if typed_enabled and measured == "off":
        notes.append(f"split {entry['split']} measured the typed tier off only; these figures are that arm")
    by_slot = finder.get("prompt_by_slot") if finder is not None else None
    if finder is not None and (
        any(finder.get(k) != v for k, v in EVALUATED_FINDERS.items())
        or (by_slot is not None and (not isinstance(by_slot, Mapping)
                                     or any(v != EVALUATED_FINDERS["prompt"] for v in by_slot.values())))
    ):
        prompt = finder.get("prompt")
        if isinstance(by_slot, Mapping):
            prompt = f"{prompt}: " + ", ".join(f"{slot} {version}" for slot, version in by_slot.items())
        notes.append("no frozen evaluation covers this finder configuration (catalogue "
                     f"{finder.get('catalogue')}, prompt {prompt}); every published frozen result used "
                     "the built-in Gemma pair with prompt v2. Nearest published for the Qwen4 pair with prompt v3: "
                     "split S, internal and synthetic, not a frozen exam (SECURITY.md, Known limits)")
    extra = {"notes": notes} if notes else {}
    return {
        "available": True, "evaluated_version": source,
        "inherited_from": None if source == version else source,
        "typed_tier": "on" if typed_enabled else "off",
        **{key: entry[key] for key in ("evaluated", "frozen_kit", "split", "cases", "gold_spans", "clean_cases",
                                       "verdict", "results", "known_gaps")},
        **arm,
        **extra,
    }


def sha256_text(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def release_sha256(document_hashes: Sequence[str]) -> str:
    """The release's identity: sha256 over its documents' sha256s, in order. Names never take part."""
    return hashlib.sha256("\n".join(document_hashes).encode("ascii")).hexdigest()


def _check(pattern, value, what):
    if not isinstance(value, str) or not pattern.fullmatch(value):
        raise VettingError(f"invalid {what}")
    return value


@dataclass(frozen=True)
class ReleaseInfo:
    """Part 1. Identifiers are the deployment's own (an asset register id, an object name, a release id)."""

    asset: str
    object: str
    release_id: str
    purpose: str
    route: str
    references: tuple[str, ...] = ()

    def __post_init__(self):
        for name in ("asset", "object", "release_id"):
            _check(_IDENTIFIER, getattr(self, name), name)
        for item in self.references:
            _check(_IDENTIFIER, item, "reference")
        if self.route not in ROUTES:
            raise VettingError(f"route must be one of {', '.join(ROUTES)}")
        if not isinstance(self.purpose, str) or not self.purpose.strip() or len(self.purpose) > 300:
            raise VettingError("purpose must be 1-300 characters")


@dataclass
class DocumentOutcome:
    """One document of the release, by position and content hash only."""

    index: int
    sha256: str
    chars: int
    decision: str
    reasons: tuple[str, ...] = ()
    label_counts: dict[str, int] = field(default_factory=dict)
    resolution: dict | None = None
    derived_sha256: str | None = None
    marking: str | None = None
    # number, sha256, bytes, reasons, decision: never a name or content. The sha256 is for the operator-only record.
    pictures: list[dict] = field(default_factory=list)
    # sha256 of the text actually checked after the picture decisions (only for a document with pictures): a
    # resolution must name it, so a person's release does not survive a change of picture decisions (R4-06).
    checked_sha256: str | None = None

    @property
    def pictures_undecided(self) -> int:
        return sum(1 for item in self.pictures if item["decision"] is None)

    @property
    def unresolved(self) -> bool:
        """An ASK nobody resolved, or one released by a person while a picture in it still has no decision."""
        if self.decision != "ASK":
            return False
        if self.resolution is None:
            return True
        return self.resolution["resolution"] == "release" and self.pictures_undecided > 0

    def view(self) -> dict:
        """The record's row: no hash of the original, the checked text or a picture (DD-62); derived hash only."""
        return {
            "index": self.index, "chars": self.chars, "marking": self.marking,
            "decision": self.decision,
            "reasons": list(self.reasons), "findings_by_label": dict(sorted(self.label_counts.items())),
            "resolution": self.resolution, "derived": self.derived_sha256 is not None,
            "derived_sha256": self.derived_sha256,
            "pictures": [{key: value for key, value in item.items() if key != "sha256"} for item in self.pictures],
        }

    def operator_view(self) -> dict:
        """The operator-only record's row: the hashes a resolutions file names (DD-62)."""
        return {
            "index": self.index, "sha256": self.sha256, "checked_sha256": self.checked_sha256,
            "decision": self.decision, "unresolved": self.unresolved,
            "pictures": [{"number": item.get("number"), "sha256": item["sha256"], "bytes": item["bytes"],
                          "decision": item["decision"]} for item in self.pictures],
        }


def build_record(
    release: ReleaseInfo,
    documents: Sequence[DocumentOutcome],
    *,
    gate: Mapping[str, Any],
    codebook: Mapping[str, Any],
    checks: Sequence[tuple[str, bool, str]] = (),
    derived_release_id: str | None = None,
    generated_utc: datetime | None = None,
) -> dict:
    """The JSON record (schema 1). Pure: it reads nothing and writes nothing."""
    generated = (generated_utc or datetime.now(timezone.utc)).astimezone(timezone.utc)
    decisions = Counter(item.decision for item in documents)
    labels: Counter[str] = Counter()
    for item in documents:
        labels.update(item.label_counts)
    asks = [item for item in documents if item.decision == "ASK"]
    unresolved = [item.index for item in asks if item.unresolved]
    derived = [item for item in documents if item.derived_sha256 is not None]
    return {
        "schema": "themis-shield/vetting-record", "schema_version": SCHEMA_VERSION,
        "status": "incomplete" if unresolved else "ready-for-review",
        "generated_utc": generated.isoformat(timespec="seconds"),
        "part1_identity": {
            "asset": release.asset, "object": release.object, "release_id": release.release_id,
            "documents": len(documents), "references": list(release.references),
            "purpose": release.purpose, "route": release.route,
        },
        "part2_classification": {"completed_by": None, "marking": None, "marking_source": None, "pii_state": None,
                                 "pii_kinds": None, "ceiling_check": None,
                                 "gate_markings": dict(sorted(Counter(item.marking or "UNREAD"
                                                                      for item in documents).items())),
                                 "gate_held_local_only": sum(1 for item in documents
                                                             if "ROUTE_LOCAL_MARKING" in item.reasons)},
        "part3_run": {
            "gate": dict(gate),
            "decisions": {key: decisions.get(key, 0) for key in ("RELEASE", "ASK", "BLOCK")},
            "findings_by_label": dict(sorted(labels.items())),
            "asks": [{"index": item.index, "reasons": list(item.reasons), "resolution": item.resolution}
                     for item in asks],
            "unresolved_asks": unresolved,
            "derived": {"release_id": derived_release_id, "documents": len(derived),
                        "release_sha256": release_sha256([item.derived_sha256 for item in derived])
                        if derived else None},
            "documents": [item.view() for item in documents],
        },
        "part4_effectiveness": {
            "method_baseline": method_baseline(gate.get("version", __version__),
                                               typed_enabled=bool(gate.get("typed_tier")),
                                               finder=gate.get("finder")),
            "this_release": {"spot_check": None, "quasi_identifiers": None, "small_cells": None, "linkage": None,
                             "residual_risk": None, "acceptance_criterion": None, "completed_by": None,
                             "peer_checked_by": None},
        },
        "part5_codebook": {**dict(codebook), "restoration_roles": None, "key_rotation": None,
                           "retention_and_disposal": None, "custodian": None},
        "part6_inspection": {
            "automated": [{"check": name, "passed": passed, "detail": detail} for name, passed, detail in checks],
            "manual": [], "not_checked": None,
        },
        "part7_signoffs": [
            {"role": "data custodian", "who": None, "when": None, "conditions": None, "expires": None},
            {"role": "information security", "who": None, "when": None, "conditions": None, "expires": None},
        ],
    }


def build_operator_record(release: ReleaseInfo, documents: Sequence[DocumentOutcome], *,
                          generated_utc: datetime | None = None) -> dict:
    """The operator-only record (DD-62): the input, checked and picture hashes the vetting record leaves out, and a
    resolutions template for what is still held. Local only, never signed. Pure: it reads nothing and writes nothing."""
    generated = (generated_utc or datetime.now(timezone.utc)).astimezone(timezone.utc)
    template_documents, template_pictures = {}, {}
    for item in documents:
        if item.unresolved:
            entry = {"sha256": item.sha256, "resolution": None, "by_role": None, "note": ""}
            if item.checked_sha256 is not None:
                entry["checked_sha256"] = item.checked_sha256
            template_documents[str(item.index)] = entry
        for picture in item.pictures:
            if picture["decision"] is None:
                template_pictures.setdefault(picture["sha256"], {"decision": None, "by_role": None, "note": ""})
    return {
        "schema": "themis-shield/operator-only-record", "schema_version": OPERATOR_SCHEMA_VERSION,
        "note": OPERATOR_NOTE, "generated_utc": generated.isoformat(timespec="seconds"),
        "release_id": release.release_id,
        "release_sha256": release_sha256([item.sha256 for item in documents]),
        "documents": [item.operator_view() for item in documents],
        # Fill in resolution / decision and by_role, then pass it as --resolutions. A null is refused, so an unfilled
        # entry can never release anything. A document's checked_sha256 changes with its picture decisions: after
        # deciding pictures, run again with --operator-record and resolve the document against the new value.
        "resolutions_template": {"release_id": release.release_id, "documents": template_documents,
                                 "pictures": template_pictures},
    }


def assert_value_free(serialised: str, originals: Iterable[str]) -> None:
    """Refuse a record that contains any protected value (case-insensitive) of MIN_RECORD_CHECK_CHARS or more."""
    haystack = serialised.casefold()
    for value in originals:
        needle = value.strip().casefold()
        if len(needle) >= MIN_RECORD_CHECK_CHARS and needle in haystack:
            raise VettingError("the record would contain a protected value; nothing was written")


# --------------------------------------------------------------------------------------------------------------------
def _blank(value) -> str:
    return "_to be completed_" if value in (None, "", []) else str(value)


def render_markdown(record: Mapping[str, Any]) -> str:
    """The human copy of the record, with the same content as the JSON."""
    p1, p3, p4 = record["part1_identity"], record["part3_run"], record["part4_effectiveness"]
    p5, p6, gate = record["part5_codebook"], record["part6_inspection"], p3["gate"]
    base = p4["method_baseline"]
    lines = [
        f"# Vetting record: {p1['asset']} / {p1['object']} / release {p1['release_id']}",
        "",
        f"Status: **{record['status']}**. Generated {record['generated_utc']} by themis-shield {gate.get('version')} "
        f"(configuration sha256 `{gate.get('config_sha256')}`). Counts only: this record holds no document text, "
        "finding value, file name or codebook entry.",
        "",
        "## 1. Identity",
        "",
        f"- Asset `{p1['asset']}` · object `{p1['object']}` · release `{p1['release_id']}`",
        f"- {p1['documents']} documents. No hash of original or held content is written here (DEV-DEBT DD-62): "
        "hashes of the content as read are in the operator-only record, kept local, never signed or released",
        f"- References: {', '.join(f'`{r}`' for r in p1['references']) or 'none'}",
        f"- Purpose: {p1['purpose']}",
        f"- Requested route: {p1['route']}",
        "",
        "## 2. Classification and personal information",
        "",
        "- Marking and its source: _to be completed_",
        "- Personal information present (yes / no / unknown) and the evidence: _to be completed_",
        "- Kinds of personal information: _to be completed_",
        "- Ceiling check (nothing above the system's ceiling): _to be completed_",
        "- Markings the gate read, by class: " + ", ".join(
            f"{k} {v}" for k, v in record["part2_classification"]["gate_markings"].items()),
        f"- Documents kept local for their marking (never in the derived release): "
        f"{record['part2_classification']['gate_held_local_only']}",
        "",
        "## 3. De-identification run",
        "",
        f"- themis-shield {gate.get('version')}; detection `{gate.get('detection')}`, policy `{gate.get('policy')}`, "
        f"typed tier {'on' if gate.get('typed_tier') else 'off'}, false-positive catalogue "
        f"{'on' if gate.get('fp_catalogue') else 'off'}, known-miss register {'on' if gate.get('known_miss') else 'off'}",
        f"- Synthetic-only deployment: {'yes' if gate.get('synthetic_only') else 'no'}",
        f"- Pictures: mode `{(gate.get('pictures') or {}).get('configured')}`, applied as "
        f"`{(gate.get('pictures') or {}).get('applied')}`"
        + (f" ({gate['pictures']['fallback']})" if (gate.get("pictures") or {}).get("fallback") else ""),
        f"- Decisions: RELEASE {p3['decisions']['RELEASE']} · ASK {p3['decisions']['ASK']} · "
        f"BLOCK {p3['decisions']['BLOCK']}",
        "- Findings by type (counts): " + (", ".join(f"{k} {v}" for k, v in p3["findings_by_label"].items()) or "none"),
        f"- Derived release: `{_blank(p3['derived']['release_id'])}`, {p3['derived']['documents']} documents, "
        f"sha256 `{p3['derived']['release_sha256'] or '-'}`",
        "",
        "| Document | Decision | Reasons | Resolution | Derived sha256 (first 12) |",
        "|---|---|---|---|---|",
    ]
    for item in p3["documents"]:
        resolution = item["resolution"]
        lines.append(
            f"| {item['index']} | {item['decision']} | {', '.join(item['reasons']) or '-'} "
            f"| {resolution['resolution'] + ' by ' + resolution['by_role'] if resolution else '-'} "
            f"| {'`' + item['derived_sha256'][:12] + '`' if item['derived'] else 'no'} |"
        )
    pictures = [(item["index"], picture) for item in p3["documents"] for picture in item.get("pictures") or ()]
    if pictures:
        lines += ["", "Pictures (by number in the document and size only; a person's decision is keyed by the "
                  "picture's sha256, which only the operator-only record holds):", "",
                  "| Document | Picture | Bytes | Reasons | Decision |", "|---|---|---|---|---|"]
        for index, picture in pictures:
            decision = (f"{picture['decision']} by {picture['by_role']}" if picture["decision"] else "**held**")
            lines.append(f"| {index} | {picture['number']} | {picture['bytes']} | "
                         f"{', '.join(picture['reasons']) or '-'} | {decision} |")
    if p3["unresolved_asks"]:
        lines += ["", f"**Unresolved ASKs:** documents {', '.join(map(str, p3['unresolved_asks']))}. The record stays "
                      "incomplete until a person resolves each one."]
    if any(EXCLUSION_NOT_APPLIED in item["reasons"] for item in p3["documents"]):
        lines += ["", f"`{EXCLUSION_NOT_APPLIED}`: {EXCLUSION_NOT_APPLIED_TEXT} {EXCLUSION_NOT_APPLIED_STEP}"]
    lines += ["", "## 4. Does it work?", "", "**Method baseline** (the gate's measured performance on its frozen "
              "evaluation, not on this release):", ""]
    if base["available"]:
        inherited = (f" Inherited from {base['inherited_from']}: this version has not been evaluated separately."
                     if base["inherited_from"] else "")
        lines += [
            f"- Split {base['split']} ({base['cases']} synthetic cases, {base['gold_spans']} personal spans), "
            f"frozen kit `{base['frozen_kit']}`, {base['evaluated']}, typed tier {base['typed_tier']}: "
            f"**{base['verdict']}**.{inherited}",
            f"- Released leaks {base['released_leaks']} of {base['gold_spans']} spans · R_any {base['r_any']:.3f} · "
            f"R_full {base['r_full']:.3f} · sensitive-statement R_any {base['sensitive_r_any']:.3f} · "
            f"clean-document friction {base['clean_friction']:.3f} ({base['results']})",
            "- Known gaps: " + "; ".join(base["known_gaps"]),
        ]
        lines += [f"- **Note:** {note}." for note in base.get("notes", ())]
    else:
        lines.append(f"- {base['note']}")
    lines += [
        "", "**This release** (a person, peer-checked):", "",
        "- Spot check (sample size, findings): _to be completed_",
        "- Quasi-identifiers considered: _to be completed_",
        "- Small groups (threshold, action): _to be completed_",
        "- Linkage with other releases: _to be completed_",
        "- Residual risk, and the acceptance criterion it was judged against: _to be completed_",
        "", "## 5. Codebook custody", "",
        f"- Store: {p5.get('store')}; handle `{p5.get('handle')}`; {p5.get('entries')} entries; integrity sha256 "
        f"`{p5.get('integrity_sha256')}` (over placeholders, never values); key protector {p5.get('protector')}",
        "- Who may restore; key rotation; retention and disposal; custodian: _to be completed_",
        "", "## 6. Inspection checklist", "", "| # | Check | Result | Detail |", "|---|---|---|---|",
    ]
    for number, item in enumerate(p6["automated"], 1):
        lines.append(f"| {number} | {item['check']} | {'pass' if item['passed'] else 'FAIL'} | {item['detail']} |")
    lines += ["", "Checks by the person vetting, and what was not checked: _to be completed_", "",
              "## 7. Sign-offs", "", "| Role | Who | When | Conditions | Expires |", "|---|---|---|---|---|"]
    for item in record["part7_signoffs"]:
        lines.append(f"| {item['role']} | | | | |")
    return "\n".join(lines) + "\n"


# --------------------------------------------------------------------------------------------------------------------
class _HeldFile:
    """Hold one release file open while it is checked and read (DEV-DEBT DD-51, review 2 R2-29).

    The walk decides "not a link" and the read happens later: a file swapped for a link in between would be read. On
    Windows the file is opened once without following a reparse point, with a share mode that lets others read it
    but not write, rename or delete it, so it stays the file that was checked until it has been read (the adapters
    open it again by path, for reading, which the share mode allows). The link and hard-link checks are made on that
    handle. Elsewhere it is opened with O_NOFOLLOW and checked with fstat (a swap there can only be seen, not stopped)."""

    def __init__(self, path: Path):
        self.path = path
        self.link: str | None = None
        self._handle = None
        self._fd = None
        if os.name == "nt":
            self._open_windows()
        else:
            self._fd = os.open(path, os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0))
            if os.fstat(self._fd).st_nlink > 1:
                self.link = "hard-link"

    def _open_windows(self) -> None:
        import ctypes
        import ctypes.wintypes as wt
        k32 = ctypes.WinDLL("kernel32", use_last_error=True)
        k32.CreateFileW.restype = wt.HANDLE
        k32.CreateFileW.argtypes = [wt.LPCWSTR, wt.DWORD, wt.DWORD, ctypes.c_void_p, wt.DWORD, wt.DWORD, wt.HANDLE]
        k32.GetFileInformationByHandle.argtypes = [wt.HANDLE, ctypes.c_void_p]
        k32.CloseHandle.argtypes = [wt.HANDLE]

        class INFO(ctypes.Structure):
            _fields_ = [("attributes", wt.DWORD), ("created", wt.FILETIME), ("accessed", wt.FILETIME),
                        ("written", wt.FILETIME), ("volume", wt.DWORD), ("size_high", wt.DWORD),
                        ("size_low", wt.DWORD), ("links", wt.DWORD), ("index_high", wt.DWORD),
                        ("index_low", wt.DWORD)]
        generic_read, share_read, open_existing = 0x80000000, 0x1, 3
        open_reparse_point, reparse_attribute = 0x00200000, 0x400
        handle = k32.CreateFileW(str(self.path), generic_read, share_read, None, open_existing,
                                 open_reparse_point, None)
        if not handle or handle == wt.HANDLE(-1).value:
            raise OSError(ctypes.get_last_error(), "cannot open release file")
        self._handle, self._k32 = handle, k32
        info = INFO()
        if not k32.GetFileInformationByHandle(handle, ctypes.byref(info)):
            self.close()
            raise OSError(ctypes.get_last_error(), "cannot inspect release file")
        if info.attributes & reparse_attribute:
            self.link = "link"
        elif info.links > 1:
            self.link = "hard-link"

    def read(self) -> bytes:
        if self._fd is None:
            import msvcrt
            self._fd = msvcrt.open_osfhandle(self._handle, os.O_RDONLY)
            self._handle = None              # the descriptor owns the handle now; closing it closes both
        chunks = []
        while chunk := os.read(self._fd, 1 << 20):
            chunks.append(chunk)
        return b"".join(chunks)

    def close(self) -> None:
        if self._fd is not None:
            os.close(self._fd)
            self._fd = None
        if self._handle is not None:
            self._k32.CloseHandle(self._handle)
            self._handle = None

    def __enter__(self):
        return self

    def __exit__(self, *_exc) -> None:
        self.close()


def _release_files(folder: Path):
    """(path, link reason or None) for every file under the folder, sorted, without following any link: a symlink or
    junction (file or directory) is reported, never entered; a file with more than one hard link is reported too."""
    found = []
    pending = [Path(folder)]
    while pending:
        directory = pending.pop()
        try:
            entries = list(os.scandir(directory))
        except OSError:
            found.append((Path(directory), "os-error"))
            continue
        for entry in entries:
            path = Path(entry.path)
            try:
                if entry.is_symlink() or (hasattr(entry, "is_junction") and entry.is_junction()):
                    found.append((path, "link"))
                elif entry.is_dir(follow_symlinks=False):
                    pending.append(path)
                elif entry.is_file(follow_symlinks=False):
                    # os.stat, not entry.stat(): on Windows a DirEntry's st_nlink is always 0.
                    found.append((path, "hard-link" if os.stat(path, follow_symlinks=False).st_nlink > 1 else None))
            except OSError:
                found.append((path, "os-error"))
    return sorted(found, key=lambda item: item[0].relative_to(folder).as_posix())


class ReleaseItem(tuple):
    """(relative path, text or None, held parts), plus ``extraction``: the adapters' Extraction for an adapted file
    (its pictures as units, for the picture decisions), None for a plain text file. Compares as the plain tuple."""

    extraction = None


def read_release(folder: Path, layouts: dict | None = None) -> list[tuple]:
    """(relative path, text or None, held parts) for every file under the folder, sorted.

    Plain text files are read as before. Any other file goes through the file adapters (docs/FORMATS.md, OCR first):
    its text package is checked like any document, and the reason codes of parts it could not read (pictures,
    a Power BI data model, residue in a database) travel as the third element, so the document is held for an
    Operator (ASK) even if detection finds nothing. text None = the file could not be read at all (BLOCK); the
    third element then holds the fixed reason. Reason codes are fixed literals, never names or content. Each item
    also carries the adapters' Extraction (``item.extraction``), so vet_release can decide pictures one by one.
    """
    from .formats import FormatError, extract
    from .formats.base import render_with_layout
    folder = Path(folder)
    if not folder.is_dir():
        raise VettingError("release folder not found")
    result = []
    root = folder.resolve()
    for path, link in _release_files(folder):
        relative = path.relative_to(folder).as_posix()
        text, parts, extraction = None, (), None
        if link:
            # A link (symlink, junction, hard link) can point anywhere: ~/.ssh, another person's folder, or back into
            # the release (every file read once per level: R2-18). Never followed, never read.
            try:
                inside = path.resolve().is_relative_to(root)
            except OSError:
                inside = False
            result.append((relative, None, (link,) if inside else ("link-outside-release",)))
            continue
        try:
            guard = _HeldFile(path)
        except OSError:                       # locked or vanished: this file is blocked, the run goes on (R2-29)
            result.append((relative, None, ("os-error",)))
            continue
        with guard:
            if guard.link:                    # became a link after the walk saw it (DD-51)
                result.append((relative, None, (guard.link,)))
                continue
            if path.suffix.lower() in TEXT_SUFFIXES:
                try:
                    text = guard.read().decode("utf-8-sig")
                except UnicodeDecodeError:
                    text, parts = None, ("not-utf8-text",)
                except OSError:
                    text, parts = None, ("os-error",)
                if text is not None and text.count("\x00") > max(4, len(text) // 100):
                    # UTF-16 without a byte-order mark decodes as "UTF-8" with a NUL between letters: no pattern
                    # would match, and the values would be released (R2-01).
                    text, parts = None, ("text-encoding",)
            else:
                try:
                    extraction = extract(path)    # the adapters reopen the path to read; the guard keeps it this file
                    # The file's own name never travels in a vetted release (documents are numbered; the name is in
                    # local-only/document-index.json): its "file name" surface is dropped here. themis extract keeps it.
                    extraction.surfaces = [s for s in extraction.surfaces
                                           if not (s.kind == "name" and s.address == "file name")]
                    text, layout = render_with_layout(extraction)
                    if layouts is not None:          # where each surface sits, for the clean package
                        layouts[relative] = (layout, [surface.kind for surface in extraction.surfaces])
                    parts = tuple(sorted({item.reason for item in extraction.unreadable}))
                except FormatError as error:
                    text, parts, extraction = None, (str(error),), None
        item = ReleaseItem((relative, text, parts))
        item.extraction = extraction if text is not None else None
        result.append(item)
    if not result:
        raise VettingError("release folder is empty")
    return result


def load_resolutions(path: Path | None) -> dict[int, dict]:
    """``{"documents": {"<index>": {"sha256": ..., "resolution": "release"|"exclude", "by_role": ..., "note": ...}}}``.
    The sha256 (and, for a document with pictures, checked_sha256) come from the operator-only record (DD-62)."""
    if path is None:
        return {}
    data = _resolutions_json(path)
    documents = data.get("documents", {})
    if documents is None:
        documents = {}
    if not isinstance(documents, dict):
        raise VettingError("resolutions are keyed by document index")
    result = {}
    for key, value in documents.items():
        if not str(key).isdecimal() or not isinstance(value, dict):
            raise VettingError("resolutions are keyed by document index")
        if value.get("resolution") not in RESOLUTIONS:
            raise VettingError(f"resolution must be one of {', '.join(RESOLUTIONS)}")
        _check(_ROLE, value.get("by_role"), "resolution role")
        note = value.get("note") or ""
        if not isinstance(note, str) or len(note) > 300:
            raise VettingError("resolution note must be text of at most 300 characters")
        if int(key) in result:            # "1" and "01": the later entry replaced the earlier without a word
            raise VettingError("two resolutions name the same document")
        result[int(key)] = {"sha256": str(value.get("sha256", "")), "resolution": value["resolution"],
                            "by_role": value["by_role"], "note": note}
        if value.get("checked_sha256") is not None:
            result[int(key)]["checked_sha256"] = str(value["checked_sha256"])
    return result


def _resolutions_json(path) -> dict:
    """The resolutions file: a JSON object, with no key given twice (review 4, R4-12, R4-13), and no entries under a
    name nothing reads: an exclusion under "document" was ignored while the picture decisions beside it applied."""
    def no_duplicates(pairs):
        keys = [key for key, _ in pairs]
        if len(keys) != len(set(keys)):
            raise VettingError("a resolutions file names the same key twice")
        return dict(pairs)
    try:
        data = json.loads(Path(path).read_text(encoding="utf-8"), object_pairs_hook=no_duplicates)
    except (json.JSONDecodeError, RecursionError):
        raise VettingError("the resolutions file is not valid JSON") from None
    if not isinstance(data, dict):
        raise VettingError("the resolutions file must be a JSON object")
    if any(isinstance(value, (dict, list)) for key, value in data.items() if key not in ("documents", "pictures")):
        raise VettingError("a resolutions file holds its entries under documents or pictures, and nowhere else")
    return data


def load_picture_decisions(path: Path | None, release_id: str | None = None) -> dict[str, dict]:
    """``{"pictures": {"<sha256>": {"decision": "clear"|"withhold", "by_role": ..., "note": ...}}}``, in the same
    resolutions file. One decision per picture, keyed by its sha256 as the operator-only record lists it (never the
    vetting record, DD-62): the same picture
    (the same bytes) anywhere in the release gets the same decision. Redact and replace-with-text are designed but
    not built (they need the local vision model or a review screen): refused with that reason."""
    if path is None:
        return {}
    data = _resolutions_json(path)
    pictures = data.get("pictures") or {}
    # Bound to one release (review 4, R4-11): an earlier job's file must not clear pictures nobody looked at here.
    if pictures and release_id is not None and data.get("release_id") != release_id:
        raise VettingError("picture decisions must name this release (\"release_id\" in the resolutions file)")
    if not isinstance(pictures, dict):
        raise VettingError("picture decisions are keyed by the picture's sha256")
    result = {}
    for key, value in pictures.items():
        sha = str(key).strip().lower()
        if not _SHA256.fullmatch(sha) or not isinstance(value, dict):
            raise VettingError("picture decisions are keyed by the picture's sha256")
        if sha in result:
            raise VettingError("two decisions name the same picture")
        decision = value.get("decision")
        if decision in PICTURE_DECISIONS_NOT_BUILT:
            raise VettingError(f"picture decision {decision} is not built yet (it needs the local vision model or a "
                               "review screen); use clear or withhold")
        if decision not in PICTURE_DECISIONS:
            raise VettingError(f"picture decision must be one of {', '.join(PICTURE_DECISIONS)}")
        _check(_ROLE, value.get("by_role"), "picture decision role")
        note = value.get("note") or ""
        if not isinstance(note, str) or len(note) > 300:
            raise VettingError("picture decision note must be text of at most 300 characters")
        result[sha] = {"decision": decision, "by_role": value["by_role"], "note": note}
    return result


def picture_mode(configured: str = "assist") -> dict:
    """The picture mode as configured and as applied: assist (the default) applies review until the local vision
    model exists, and the record says so."""
    if configured not in PICTURE_MODES:
        raise VettingError(f"[pictures] mode must be one of {', '.join(PICTURE_MODES)}")
    return {"configured": configured, "applied": "review" if configured == "assist" else configured,
            "fallback": ASSIST_FALLBACK if configured == "assist" else None}


def _picture_units(extraction, applied: str, decisions: Mapping[str, dict]):
    """(text package after the decisions, the withheld pictures in marker order, the record's picture entries, ASK
    reasons for pictures still without a decision, hold reasons not about a picture)."""
    from .formats.base import render_package_with_layout
    views, decided, withheld = [], set(), set()
    for number, picture in enumerate(extraction.pictures, start=1):
        reasons = sorted({item.reason for item in extraction.unreadable if item.picture == picture.sha256})
        if applied == "block":
            decision = {"decision": "withhold", "by_role": "mode:block", "note": ""}
        else:
            decision = decisions.get(picture.sha256)
        if decision is not None:
            decided.add(picture.sha256)
            if decision["decision"] == "withhold":
                withheld.add(picture.sha256)
        views.append({"number": number, "sha256": picture.sha256, "bytes": picture.size, "reasons": reasons,
                      "decision": decision["decision"] if decision else None,
                      "by_role": decision["by_role"] if decision else None,
                      "note": decision["note"] if decision else None})
    order: list[str] = []

    def marker(sha: str) -> str:
        order.append(sha)
        return WITHHELD_SENTINEL

    text, layout = render_package_with_layout(extraction, decided=decided, withheld=withheld, marker=marker)
    held = {f"ASK:picture-held:{item.reason}" for item in extraction.unreadable
            if item.picture is not None and item.picture not in decided}
    # Review 4, R4-08: every picture unit without a decision holds the document, whether or not it has a hold of
    # its own (a unit whose OCR failed, or one with no reason recorded, was released undecided).
    if any(picture.sha256 not in decided for picture in extraction.pictures):
        held.add("ASK:picture-held:undecided")
    # DD-64: text tagged with a picture that is no unit here could never be withheld or cleared: hold, fail closed.
    from .formats.base import picture_shas
    units = {picture.sha256 for picture in extraction.pictures}
    if any(sha not in units for surface in extraction.surfaces for sha in picture_shas(surface.picture)):
        held.add("ASK:picture-held:undecided")
    parts = tuple(sorted({item.reason for item in extraction.unreadable if item.picture is None}))
    numbers = {picture.sha256: n for n, picture in enumerate(extraction.pictures, start=1)}
    return text, [numbers[sha] for sha in order], views, tuple(sorted(held)), parts, layout


def _put_markers(derived: str, order: Sequence[int]) -> str | None:
    """Swap each sentinel for its picture's marker, \u27e6IMG:n\u27e7 with n the picture's number in the record's list for this
    document (review 4, R4-09: no address and no hash bits travel); None (fail closed) when the sentinels did not
    survive intact."""
    if derived.count(WITHHELD_SENTINEL) != len(order):
        return None
    for number in order:
        derived = derived.replace(WITHHELD_SENTINEL, f"\u27e6IMG:{number}\u27e7 picture withheld", 1)
    return derived


def _finder_configuration(router) -> dict:
    """Which finder pair and prompt this run used (DD-58): the catalogue profile's name, or "built-in".

    With the opt-in per-slot override set, "prompt" is the one version every slot used, or "mixed", and
    "prompt_by_slot" gives each slot's version; without it the record is what it was before the override existed."""
    from .detectors import llm_finder
    settings = getattr(router, "runtime_settings", None)
    catalogue_file = getattr(settings, "catalogue_file", None)
    record = {"catalogue": Path(catalogue_file).stem if catalogue_file else "built-in",
              "prompt": llm_finder.finder_prompt_label()}
    if llm_finder.finder_prompt_overridden():
        record["prompt_by_slot"] = llm_finder.finder_prompt_versions()
    return record


def _with_escapes_read(result, evidence, shown_result, shown_evidence, shown):
    """One decision and one set of findings from the two readings of a document: the stricter decision, and every finding
    of either, those of the text with its escapes written out put back to where they stand in the file."""
    order = ("RELEASE", "ASK", "BLOCK")
    if shown_result.decision.value != "RELEASE":
        result = replace(result, reasons=tuple(dict.fromkeys((*result.reasons, *shown_result.reasons))),
                         decision=max(result.decision, shown_result.decision, key=lambda item: order.index(item.value)))

    def moved(span):
        return None if span is None else type(span)(*shown.to_source(span.start, span.end))
    found = (replace(item, span=moved(item.span), statement_span=moved(item.statement_span))
             for item in shown_evidence.findings)
    return result, replace(evidence, findings=tuple(dict.fromkeys((*evidence.findings, *found))))


def _without_escapes(value: str) -> list[str]:
    """A protected value as a person reads it, when the file spelled it with escapes. Not one so short without them that
    every text would hold it ("A" and a written line break: "a")."""
    from .formats.spelling import readings
    found = {item.text.strip() for item in readings(value)} - {value}
    return sorted(plain for plain in found if sum(map(str.isalnum, plain)) >= (4 if plain.isascii() else 2))


def _label(finding) -> str:
    primary = getattr(finding, "primary_label", None)
    return str(getattr(primary, "value", primary) or "UNKNOWN")


def vet_release(
    router,
    documents: Sequence[tuple[str, str | None]],
    release: ReleaseInfo,
    out_dir: Path,
    *,
    resolutions: Mapping[int, dict] | None = None,
    codebook_vault=None,
    config_sha256: str = "",
    gate_versions: Mapping[str, Any] | None = None,
    now: datetime | None = None,
    pictures_mode: str = "assist",
    picture_decisions: Mapping[str, dict] | None = None,
    layouts: Mapping[str, tuple] | None = None,
    package: bool = False,
    operator_record: bool = False,
) -> dict:
    """Vet a release with the router's own pipeline; write the derived documents, the record and a local index.

    Pictures (in files read through the adapters) are decided one by one (``pictures_mode``, docs/FORMATS.md):
    review holds every picture for a person's ``picture_decisions`` (clear or withhold, by sha256); block withholds
    every picture with no person needed; assist applies review until the local vision model exists. A withheld
    picture's OCR text is left out of the derived document and a marker stands where it was.

    ``out_dir/release/`` holds the derived documents (``doc-0001.<ext>``; names never travel), ``out_dir/local-only/
    document-index.json`` maps positions back to file names and must stay with the codebook, and
    ``out_dir/vetting-record.{json,md}`` is the record, with no hash of original or held content (DD-62). With
    ``operator_record`` those hashes, which a resolutions file names, go to ``out_dir/local-only/`` + OPERATOR_RECORD
    (never signed, never released, never packaged). The codebook goes to ``codebook_vault`` (the CLI opens a
    dedicated vault file per release; the chat vault's four-hour idle expiry would make a release unrestorable).
    """
    from .catalogues.gate import decide_with_catalogue, final_sweep
    from .cloud.openai_compat import canonical
    from .detectors.markings import detect_markings, summarise_markings
    from .routing import Route, route_request
    from .detectors.typed import typed_settings
    from .placeholders import SENSITIVE_LABELS, TokenAllocator
    from .formats.base import embedded_picture
    from .formats.spelling import readings
    from .substitute import OriginalLeakError, SubstitutionError, substitute, verify_no_originals

    out_dir = Path(out_dir)
    if out_dir.exists() and any(out_dir.iterdir()):
        raise VettingError("output folder must be new or empty")
    resolutions = dict(resolutions or {})
    mode = picture_mode(pictures_mode)
    picture_decisions = dict(picture_decisions or {})
    extractions = [getattr(item, "extraction", None) or (item[3] if len(item) > 3 else None) for item in documents]
    seen_pictures: set[str] = set()
    documents = [(item[0], item[1], tuple(item[2]) if len(item) > 2 else ()) for item in documents]
    hashes = [sha256_text(text) if text is not None else hashlib.sha256(b"").hexdigest() + ":unreadable"
              for _, text, _parts in documents]
    release_hash = release_sha256(hashes)
    excluded = {entry["sha256"] for entry in resolutions.values() if entry["resolution"] == "exclude"}
    # An excluded document whose content is nowhere here was changed or taken out. Changed, it may stand at any number
    # (a file added or removed moves them all): until the entry is corrected, nothing is released by itself.
    # Found elsewhere is not enough: it can be a copy (or, for files that could not be read, any other such file).
    excluded_lost = any(
        entry["resolution"] == "exclude" and not (0 < i <= len(hashes) and hashes[i - 1] == entry["sha256"])
        for i, entry in resolutions.items())
    # The codebook handle is printed in the record, so it is never a piece of a content hash (DD-62): it comes from
    # the release's identifiers, which the record names anyway. The same release in the same codebook keeps its
    # placeholders (the clean package is deterministic for the same codebook).
    conversation_id = "vet-" + hashlib.sha256("\n".join(
        ("themis-vet-codebook", release.asset, release.object, release.release_id)).encode("utf-8")).hexdigest()[:16]
    vault = router.vault if codebook_vault is None else codebook_vault
    allocator = TokenAllocator(conversation_id, vault)
    outcomes, derived_texts, checks, cuts = [], {}, [], {}
    unreadable = 0
    for index, ((name, text, parts), digest) in enumerate(zip(documents, hashes), 1):
        if text is None:
            unreadable += 1
            reason = parts[0] if parts else "not-utf8-text"
            outcomes.append(DocumentOutcome(index, digest, 0, "BLOCK", (
                "BLOCK:not-utf8-text" if reason == "not-utf8-text" else f"BLOCK:file-not-read:{reason}",)))
            continue
        extraction, marker_order, picture_hold = extractions[index - 1], [], ()
        pictures, layout = [], None
        as_read = text            # the package as read: every picture's text, before any picture decision
        if extraction is not None and extraction.pictures:
            # The document's identity (digest) stays the whole package as read; what is checked and released is the
            # package after the picture decisions (withheld pictures' OCR text left out).
            text, marker_order, pictures, picture_hold, parts, layout = _picture_units(
                extraction, mode["applied"], picture_decisions)
            seen_pictures.update(item["sha256"] for item in pictures)
        elif extraction is not None:
            from .formats.base import render_with_layout
            rendered, layout = render_with_layout(extraction)
            if rendered != text:               # the layout must describe exactly the text that is substituted
                layout = None
        elif layouts and name in layouts:
            layout = layouts[name][0]
        kinds = [surface.kind for surface in extraction.surfaces] if extraction is not None else (
            layouts[name][1] if layouts and name in layouts else None)
        parts_hold = tuple(f"ASK:file-parts-not-read:{reason}" for reason in parts)
        outcome = DocumentOutcome(index, digest, len(text), "BLOCK", pictures=pictures,
                                  checked_sha256=sha256_text(text) if pictures else None)
        outcomes.append(outcome)
        # The same text with the escapes of JSON, XML, HTML and YAML written out, layer by layer: what a person sees when
        # the released file is opened. Everything below looks at all of them.
        shown = readings(as_read)
        # A picture carried as text (a data: URI, a base64 or hex image) is no picture unit: nobody can clear or
        # withhold it alone. Block mode promises that no picture leaves: the document is blocked; otherwise a person
        # decides (review 4, R4-03).
        if embedded_picture(as_read) or any(embedded_picture(item.text) for item in shown):
            if mode["applied"] == "block":
                outcome.reasons = ("BLOCK:embedded-picture",)
                continue
            if "ASK:file-parts-not-read:embedded-picture" not in parts_hold:
                parts_hold += ("ASK:file-parts-not-read:embedded-picture",)
        # Markings first, as on the chat path (router_flow): a local-only marking never reaches a derived release,
        # and a marking that needs a person's confirmation holds the document for ASK. Read from the package AS READ:
        # a marking stamped only in a picture that is then withheld still decides the route (review 4, R4-01).
        routing = route_request(summarise_markings(tuple(
            detect_markings(reading) for reading in (as_read, *(item.text for item in shown)))), router.use_case)
        outcome.marking = routing.audit_fields.marking_class.name
        if routing.route == Route.LOCAL_ONLY:
            outcome.reasons = (routing.audit_fields.reason_code.value,)
            continue
        marking_hold = routing.audit_fields.reason_code.value if routing.mandatory_ask else None
        canary = getattr(router, "canary", None)
        try:
            if canary is not None:
                canary.before_cloud_work()
            evidence = router._scan(text)
            shown = shown if text == as_read else readings(text)
            shown_evidence = [router._scan(item.text) for item in shown]
        except Exception:
            outcome.reasons = ("BLOCK:detection-incomplete",)
            continue
        # As on the chat path: a failing, or not yet run, detector canary blocks cloud-bound work.
        blocked = canary.block_reason() if canary is not None else None
        if blocked is not None:
            outcome.reasons = (str(blocked),)
            continue
        result, evidence = decide_with_catalogue(router, text, evidence)
        for item, its_evidence in zip(shown, shown_evidence):
            result, evidence = _with_escapes_read(
                result, evidence, *decide_with_catalogue(router, item.text, its_evidence), item)
        if any(item.too_deep for item in shown):                              # an escape was left unread
            parts_hold = tuple(dict.fromkeys((*parts_hold, "ASK:file-parts-not-read:too-deep")))
        outcome.label_counts = dict(Counter(_label(item) for item in evidence.findings))
        outcome.decision = result.decision.value
        outcome.reasons = tuple(reason.value for reason in result.reasons)
        if outcome.decision == "BLOCK":
            continue
        # A sensitive finding must name its statement span to be substituted. The finders copy the statement itself
        # as the value, so its own span is the statement (the chat path widens to the whole message instead, which
        # would empty a whole document here). Without this every document with one was BLOCKed (DD-15).
        findings = tuple(
            replace(item, statement_span=item.span)
            if item.statement_span is None and item.labels & SENSITIVE_LABELS else item
            for item in evidence.findings
        )
        try:
            substituted = substitute(text, findings, allocator)
            derived = substituted.tokenised_text
            # For the clean package: the text as substituted, its layout, and the de-identified text before the picture
            # markers go in (the markers stand in pieces that are no surface).
            cuts[index] = (text, substituted.replacements, layout, kinds, derived)
        except (SubstitutionError, PermissionError):
            outcome.decision, outcome.reasons = "BLOCK", outcome.reasons + ("BLOCK:substitution-failed",)
            continue
        swept = result
        for reading in (derived, *(item.text for item in readings(derived))):
            swept = final_sweep(router, canonical({"text": reading}), swept)
        outcome.decision = swept.decision.value
        outcome.reasons = tuple(reason.value for reason in swept.reasons)
        if marking_hold is not None:
            outcome.decision, outcome.reasons = "ASK", outcome.reasons + (marking_hold,)
        if parts_hold and outcome.decision != "BLOCK":
            # Parts the adapters could not read (a data model, database residue, a picture with no identity): a
            # person decides.
            outcome.decision, outcome.reasons = "ASK", outcome.reasons + parts_hold
        if picture_hold and outcome.decision != "BLOCK":
            # Pictures still without a person's decision (review): one decision per picture, by sha256.
            outcome.decision, outcome.reasons = "ASK", outcome.reasons + picture_hold
        if outcome.decision == "RELEASE":
            # Nothing holds it now, but something did when a person excluded it: its pictures have been decided since,
            # or a detector found less this time. Before 0.6.2 the exclusion was ignored here and it was released.
            entry = resolutions.get(index)
            matches = entry is not None and entry["sha256"] == digest
            if matches and entry["resolution"] == "exclude":
                outcome.resolution = {k: entry[k] for k in ("resolution", "by_role", "note")}
                continue
            if not matches and (excluded_lost or digest in excluded
                                or entry is not None and entry["resolution"] == "exclude"):
                outcome.decision, outcome.reasons = "ASK", outcome.reasons + (EXCLUSION_NOT_APPLIED,)
                continue
        if outcome.decision == "ASK":
            resolution = resolutions.get(index)
            if resolution is not None and outcome.checked_sha256 is not None \
                    and resolution.get("checked_sha256") != outcome.checked_sha256:
                resolution = None             # given for other picture decisions: stale (R4-06)
            if resolution is not None and resolution["sha256"] == digest:
                outcome.resolution = {k: resolution[k] for k in ("resolution", "by_role", "note")}
                if resolution["resolution"] == "exclude":
                    continue
            else:
                continue
            if picture_hold:
                continue                      # released only when every picture in it has a decision
        if marker_order:
            derived = _put_markers(derived, marker_order)
            if derived is None:
                outcome.decision, outcome.reasons = "BLOCK", outcome.reasons + ("BLOCK:substitution-failed",)
                continue
        suffix = Path(name).suffix.lower()
        # An adapted file (docx, xlsx, pdf, ...) is released as its de-identified text package, never under its own
        # extension: a .docx name on a text file would mislead.
        derived_texts[index] = (suffix if suffix in TEXT_SUFFIXES else ".txt", derived)
    mapping = allocator.mapping()
    # A value whose spelling had escapes in it is looked for in every spelling, in every reading of every text.
    originals = tuple(mapping.values())
    originals += tuple(plain for value in originals for plain in _without_escapes(value))
    leaked = []
    for index, (_, derived) in list(derived_texts.items()):
        try:
            for reading in (derived, *(item.text for item in readings(derived))):
                verify_no_originals(reading, originals)
        except OriginalLeakError:
            leaked.append(index)
            outcome = outcomes[index - 1]
            outcome.decision, outcome.reasons = "BLOCK", outcome.reasons + ("BLOCK:original-in-output",)
            del derived_texts[index]
    for index, (_, derived) in derived_texts.items():
        outcomes[index - 1].derived_sha256 = sha256_text(derived)
    checks += [
        ("every file read as UTF-8 text", unreadable == 0, f"{unreadable} not read, held as BLOCK"),
        # Written output is verified either way; a document held here is a detection miss worth a person's look.
        ("no protected value left in any derived document", True,
         f"{len(derived_texts)} derived documents verified"
         + (f"; {len(leaked)} held because a value found elsewhere in the release was left in them (a detection "
            f"miss: documents {', '.join(map(str, leaked))})" if leaked else "")),
        ("ASK resolutions match the document hashes",
         all(0 < i <= len(outcomes) and resolutions[i]["sha256"] == outcomes[i - 1].sha256 for i in resolutions),
         "a release whose hash does not match is not applied; an exclusion that does not match holds documents"),
    ]
    unmatched = sorted(set(picture_decisions) - seen_pictures)
    if mode["applied"] == "block":
        checks.append(("picture decisions match pictures in this release", True,
                       "mode block: every picture withheld; picture decisions are not used"))
    else:
        checks.append(("picture decisions match pictures in this release", not unmatched,
                       f"{len(unmatched)} picture decisions name no picture in this release and were ignored"))
    typed = typed_settings()
    gate = {
        "version": __version__, "config_sha256": config_sha256 or None,
        **{key: str(value) for key, value in (gate_versions or {}).items() if key in ("detection", "policy")},
        "typed_tier": bool(getattr(typed, "enabled", False)),
        "fp_catalogue": getattr(router, "fp_catalogue", None) is not None,
        "known_miss": getattr(router, "known_miss", None) is not None,
        "synthetic_only": True,
        "pictures": mode,
        "finder": _finder_configuration(router),
    }
    tokens = sorted(mapping)
    protector = getattr(vault, "_protector", None)
    codebook = {
        "store": "themis-shield codebook vault (encrypted SQLite; location is the custodian's record, not this one)",
        "handle": conversation_id, "entries": len(tokens),
        "integrity_sha256": hashlib.sha256("\n".join(tokens).encode("utf-8")).hexdigest(),
        "protector": type(protector).__name__ if protector is not None else "in-memory (tests only)",
    }
    record = build_record(
        release, outcomes, gate=gate, codebook=codebook, checks=checks,
        derived_release_id=f"{release.release_id}-deid" if derived_texts else None, generated_utc=now,
    )
    serialised = json.dumps(record, indent=1, ensure_ascii=False)
    markdown = render_markdown(record)
    names = [item[0] for item in documents]
    assert_value_free(serialised + markdown, originals)
    operator_serialised = None
    if operator_record:
        operator_serialised = json.dumps(build_operator_record(release, outcomes, generated_utc=now), indent=1,
                                         ensure_ascii=False)
        assert_value_free(operator_serialised, originals)
    # The package is built and checked BEFORE anything is written (review 4, R4-05): a refusal leaves nothing behind.
    package_bytes = (_clean_package_bytes(record, outcomes, documents, derived_texts, cuts, originals)
                     if package else None)
    (out_dir / "release").mkdir(parents=True, exist_ok=True)
    (out_dir / "local-only").mkdir(parents=True, exist_ok=True)
    for index, (suffix, derived) in derived_texts.items():
        (out_dir / "release" / f"doc-{index:04d}{suffix}").write_text(derived, encoding="utf-8", newline="")
    (out_dir / "local-only" / "document-index.json").write_text(json.dumps({
        "note": "Local only. Maps document positions to file names; keep it with the codebook, never with the "
                "derived release.",
        "release_sha256": release_hash, "documents": {str(i): name for i, name in enumerate(names, 1)},
    }, indent=1, ensure_ascii=False), encoding="utf-8")
    if operator_serialised is not None:
        (out_dir / "local-only" / OPERATOR_RECORD).write_text(operator_serialised + "\n", encoding="utf-8")
    (out_dir / "vetting-record.json").write_text(serialised + "\n", encoding="utf-8")
    (out_dir / "vetting-record.md").write_text(markdown, encoding="utf-8")
    if package_bytes is not None:
        (out_dir / "clean-package.zip").write_bytes(package_bytes)
    return record


def _clean_package_bytes(record, outcomes, documents, derived_texts, cuts, originals) -> bytes:
    """clean-package.zip (docs/FORMATS.md, "The clean package"): the released documents only, cut back into their
    surfaces where that is exact; the manifest is checked against every protected value, like the record. The
    surfaces and clean.md are pieces of the derived documents, which were each verified free of every protected value
    already; checking them again by substring refused runs on the package's own headings (a protected "Lea" inside
    "release": review 4, R4-05)."""
    from .formats.package import build_vet_package, split_derived, write_zip
    docs = []
    for outcome, (name, _text, _parts) in zip(outcomes, documents):
        released = derived_texts.get(outcome.index)
        surfaces = None
        if released is not None and outcome.index in cuts:
            original, replacements, layout, kinds, before_markers = cuts[outcome.index]
            if layout is not None and kinds is not None:
                surfaces = split_derived(original, before_markers, replacements, layout, kinds)
        docs.append({"index": outcome.index, "decision": outcome.decision, "reasons": outcome.reasons,
                     "derived_sha256": outcome.derived_sha256,
                     "derived": released[1] if released is not None else None, "surfaces": surfaces})
    members = build_vet_package(docs, {
        "release_id": record["part3_run"]["derived"]["release_id"],
        "release_sha256": record["part3_run"]["derived"]["release_sha256"],
    })
    assert_value_free(members["manifest.json"], originals)
    return write_zip(members)


# --------------------------------------------------------------------------------------------------------------------
# A release's codebook must outlive the chat vault's idle expiry; retention and disposal are the custodian's rule.
CODEBOOK_IDLE_EXPIRY_SECONDS = 25 * 365 * 24 * 60 * 60


def _codebook_vault(path: Path, config: Mapping[str, Any]):
    """A new vault file for one release's codebook, under the deployment's own key protector."""
    from .protectors import build_protector
    from .vault import Vault

    vault_config = dict(config.get("vault") or {})
    return Vault(
        path, protector=build_protector(vault_config), idle_expiry_seconds=CODEBOOK_IDLE_EXPIRY_SECONDS,
        insecure_test_only=vault_config.get("insecure_test_only", False) is True,
    )


def main(argv: list[str] | None = None) -> int:
    import argparse

    parser = argparse.ArgumentParser(
        prog="themis vet",
        description="Vet a data release (a folder of files: text, Office, PDF, SQLite and more; docs/FORMATS.md): "
                    "de-identify it with the gate's own pipeline and "
                    "write a value-free vetting record. Exit 0 = ready for review, 3 = incomplete (unresolved ASKs).",
    )
    parser.add_argument("folder", type=Path)
    parser.add_argument("--out", type=Path, required=True, help="new or empty folder for the outputs")
    parser.add_argument("--codebook", type=Path, required=True, help="new codebook vault file for this release")
    parser.add_argument("--asset", required=True)
    parser.add_argument("--object", required=True)
    parser.add_argument("--release", required=True, help="the release id")
    parser.add_argument("--purpose", required=True)
    parser.add_argument("--route", required=True, choices=ROUTES)
    parser.add_argument("--reference", action="append", default=[],
                        help="a related register id (use case, change request); repeatable")
    parser.add_argument("--resolutions", type=Path, default=None, help="a person's ASK resolutions (JSON)")
    parser.add_argument("--config", type=Path, default=None)
    parser.add_argument("--package", action="store_true",
                        help="also write clean-package.zip: manifest, surfaces and clean text of the released documents")
    parser.add_argument("--operator-record", action="store_true",
                        help=f"also write local-only/{OPERATOR_RECORD}: the document and picture sha256s a resolutions "
                             "file names (operator only; never sign, release or send it)")
    args = parser.parse_args(argv)
    from . import integration, startup
    from .router import GateFailure

    try:
        release = ReleaseInfo(args.asset, args.object, args.release, args.purpose, args.route,
                              tuple(args.reference))
        if args.codebook.exists():
            raise VettingError("codebook file already exists; each release gets its own")
        layouts: dict = {}
        documents = read_release(args.folder, layouts)
        resolutions = load_resolutions(args.resolutions)
        decisions = load_picture_decisions(args.resolutions, release.release_id)
        config_path = args.config or integration.default_config_path()
        config = integration.load_config(config_path)
        section = dict(config.get("pictures") or {})
        if set(section) - {"mode"}:
            raise VettingError("unknown [pictures] settings")
        mode = picture_mode(section.get("mode", "assist"))["configured"]
        router = integration.build_router(config_path)
        startup.check_models(router)
        startup.check_canary(router)
        with _codebook_vault(args.codebook, config) as codebook:
            record = vet_release(
                router, documents, release, args.out, resolutions=resolutions, codebook_vault=codebook,
                config_sha256=hashlib.sha256(Path(config_path).read_bytes()).hexdigest(),
                gate_versions=integration.configure_versions(config), pictures_mode=mode,
                picture_decisions=decisions, layouts=layouts, package=args.package,
                operator_record=args.operator_record,
            )
    except (VettingError, startup.StartupRefused, OSError, ValueError, PermissionError) as error:
        print(f"themis vet refused: {error}", file=__import__("sys").stderr)
        return 2
    except GateFailure as error:              # the known-miss register could not be read: refuse, no traceback (R4-14)
        print(f"themis vet refused: {error}", file=__import__("sys").stderr)
        return 2
    run = record["part3_run"]
    print(f"{record['status']}: RELEASE {run['decisions']['RELEASE']}, ASK {run['decisions']['ASK']}, "
          f"BLOCK {run['decisions']['BLOCK']}; {run['derived']['documents']} derived documents")
    print(f"record: {args.out / 'vetting-record.md'} (and .json)")
    operator_path = args.out / "local-only" / OPERATOR_RECORD
    if args.operator_record:
        print(f"operator-only record (hashes for a resolutions file; never sign, release or send it): {operator_path}")
    if any(EXCLUSION_NOT_APPLIED in item["reasons"] for item in run["documents"]):
        print(f"{EXCLUSION_NOT_APPLIED}: {EXCLUSION_NOT_APPLIED_TEXT} {EXCLUSION_NOT_APPLIED_STEP}")
    if run["unresolved_asks"]:
        print(f"unresolved ASKs: documents {', '.join(map(str, run['unresolved_asks']))}; resolve them in a "
              "resolutions file and run again into a new folder")
        if args.operator_record:
            print(f"the hashes the resolutions file needs, and a template, are in {operator_path}")
        else:
            print("the vetting record holds no hash of original content (DD-62): run again with --operator-record "
                  f"to write the hashes the resolutions file needs to {operator_path} (operator only)")
        return 3
    return 0
