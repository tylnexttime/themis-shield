/* One-line meaning, risk grade and when it takes effect, for each key of the configuration file.
   Generated from the 0.6.0 settings map (SETTINGS.csv); read only, never sent anywhere. */
export const SETTINGS_META = Object.freeze({
 "canary": {
  "after_reload": {
   "meaning": "Re-checks a finder after every model load (one short call per load).",
   "risk": "changes friction",
   "when": "needs a restart"
  },
  "at_startup": {
   "meaning": "Runs the canary before serving; a failure refuses the start (CANARY_FAILED). Off, cloud work waits for a first pass.",
   "risk": "can make the gate refuse to start",
   "when": "needs a restart"
  },
  "enabled": {
   "meaning": "Known-answer checks of every detector; off, a silently broken detector is not noticed.",
   "risk": "changes what is released",
   "when": "needs a restart"
  },
  "every_documents": {
   "meaning": "Also re-checks after this many cloud-bound documents.",
   "risk": "changes friction",
   "when": "needs a restart"
  },
  "interval_minutes": {
   "meaning": "Re-checks every detector at most this often.",
   "risk": "changes friction",
   "when": "needs a restart"
  }
 },
 "capacity": {
  "file": {
   "meaning": "Measured throughput figures shown on the Models screen.",
   "risk": "cosmetic",
   "when": "read again on use"
  }
 },
 "cloud": {
  "api": {
   "meaning": "Which wire format the cloud endpoint speaks.",
   "risk": "cosmetic",
   "when": "needs a restart"
  },
  "api_key_env": {
   "meaning": "Which environment variable holds the cloud key (the key itself is never in the file).",
   "risk": "can make the gate refuse to start",
   "when": "needs a restart"
  },
  "api_version": {
   "meaning": "Adds an api-version query parameter (some hosted deployments need it).",
   "risk": "cosmetic",
   "when": "needs a restart"
  },
  "auth_style": {
   "meaning": "How the key is sent: an Authorization bearer header or an api-key header.",
   "risk": "cosmetic",
   "when": "needs a restart"
  },
  "base_url": {
   "meaning": "The one cloud endpoint the gate may send to.",
   "risk": "changes what is released",
   "when": "needs a restart"
  },
  "capture_dir": {
   "meaning": "Where the exact de-identified outbound payload and tokenised answer of each cloud job are kept (\"Show what the cloud saw\").",
   "risk": "cosmetic",
   "when": "needs a restart"
  },
  "deployment_type": {
   "meaning": "A label for where the cloud runs (regional, global), shown on the Models screen; it decides nothing.",
   "risk": "cosmetic",
   "when": "needs a restart"
  },
  "destination_id": {
   "meaning": "The approved destination's label, recorded with jobs and shown on the Models screen.",
   "risk": "cosmetic",
   "when": "needs a restart"
  },
  "max_tokens": {
   "meaning": "The longest answer the cloud may write.",
   "risk": "cosmetic",
   "when": "needs a restart"
  },
  "maximum_response_bytes": {
   "meaning": "The largest cloud answer accepted.",
   "risk": "changes friction",
   "when": "needs a restart"
  },
  "model": {
   "meaning": "The cloud model or deployment name sent with each request.",
   "risk": "changes what is released",
   "when": "needs a restart"
  },
  "profile": {
   "meaning": "Takes the endpoint settings from a named profile; keys in [cloud] override it.",
   "risk": "changes what is released",
   "when": "needs a restart"
  },
  "timeout_seconds": {
   "meaning": "How long the gate waits for the cloud answer.",
   "risk": "changes friction",
   "when": "needs a restart"
  }
 },
 "detection": {
  "finder_context": {
   "meaning": "Tells the local finder models where the text comes from (part of their prompt).",
   "risk": "changes what is released",
   "when": "needs a restart"
  },
  "finder_prompt": {
   "meaning": "Which prompt the local finder models get.",
   "risk": "changes what is released",
   "when": "needs a restart"
  },
  "finder_prompt_by_slot": {
   "meaning": "Gives one finder slot a different prompt (opt-in, 0.6; no measured result for mixes).",
   "risk": "changes what is released",
   "when": "needs a restart"
  },
  "fixes": {
   "meaning": "Switches individual detection fixes; the opt-in ones can lift holds and are not safe for release decisions per the example.",
   "risk": "changes what is released",
   "when": "needs a restart"
  },
  "institution_profile": {
   "meaning": "An allow-list of the organisation's own names, sites, mailboxes, codes and public dates: matching text is NOT replaced; also the finders' do-not-list items.",
   "risk": "changes what is released",
   "when": "needs a restart"
  },
  "rule_packs": {
   "meaning": "Which identifier rules run: core, the au pack of national identifiers and phones, international phones and IBAN (intl).",
   "risk": "changes what is released",
   "when": "needs a restart"
  },
  "tracer_artefact_manifest_id": {
   "meaning": "Records which PII-Tracer revision the operator reviewed (its code runs on this machine); recorded with results.",
   "risk": "can make the gate refuse to start",
   "when": "needs a restart"
  },
  "tracer_model_directory": {
   "meaning": "Where the PII-Tracer weights are loaded from (local copy only).",
   "risk": "can make the gate refuse to start",
   "when": "needs a restart"
  },
  "version": {
   "meaning": "Which detection behaviour runs; v0.1 is kept only to compare against.",
   "risk": "changes what is released",
   "when": "needs a restart"
  }
 },
 "false_positives": {
  "enabled": {
   "meaning": "Applies reviewed look-alike entries: no_hold entries stop a finding holding a document; allow entries leave the text unreplaced.",
   "risk": "changes what is released",
   "when": "needs a restart"
  },
  "path": {
   "meaning": "Where the catalogue lives.",
   "risk": "can make the gate refuse to start",
   "when": "needs a restart"
  },
  "scope": {
   "meaning": "Which entries apply (entries are scoped).",
   "risk": "changes what is released",
   "when": "needs a restart"
  }
 },
 "gate": {
  "allowed_local_tools": {
   "meaning": "Tool calls a chat client may carry through the gate; any other tool name in a request refuses it (TOOL_NOT_ALLOWED).",
   "risk": "changes what is released",
   "when": "needs a restart"
  },
  "local_authorised": {
   "meaning": "Allows answering on the local model; off, local work is held (LOCAL_AUTHORITY_REQUIRED).",
   "risk": "changes friction",
   "when": "needs a restart"
  },
  "operator_console_enabled": {
   "meaning": "Switches on the Operator's screens (Queue and Review) and every /api/operator route; off, nobody can approve in the browser.",
   "risk": "changes friction",
   "when": "needs a restart"
  },
  "operator_identity": {
   "meaning": "The approver name recorded against every browser approval and reveal (a label, not a login).",
   "risk": "cosmetic",
   "when": "needs a restart"
  },
  "pilot_fixture_enabled": {
   "meaning": "Lets the gate approve routine synthetic cloud jobs by itself, both stages, with no person (never a NOT CONVERGED or major job).",
   "risk": "changes what is released",
   "when": "needs a restart"
  },
  "requester_identity": {
   "meaning": "The name recorded as the person asking; nobody with this name may approve.",
   "risk": "can make the gate refuse to start",
   "when": "needs a restart"
  },
  "synthetic_cloud_authorised": {
   "meaning": "Allows the cloud route at all; off, every chat that would go to the cloud is refused (DESTINATION_NOT_AUTHORISED).",
   "risk": "changes what is released",
   "when": "needs a restart"
  },
  "synthetic_only": {
   "meaning": "Says this deployment handles invented data only; the gate will not run any other way.",
   "risk": "can make the gate refuse to start",
   "when": "needs a restart"
  }
 },
 "hooks": {
  "allowed_tools": {
   "meaning": "Which the coding assistant file tools may run.",
   "risk": "changes what is released",
   "when": "needs a restart"
  },
  "cloud_authorised": {
   "meaning": "Lets clean the coding assistant prompts and tool calls through; off, prompts with personal data get a de-identified draft and others are refused.",
   "risk": "changes what is released",
   "when": "needs a restart"
  },
  "deployment_type": {
   "meaning": "Label recorded for the hook jobs' deployment.",
   "risk": "cosmetic",
   "when": "needs a restart"
  },
  "destination_id": {
   "meaning": "Label recorded for hook jobs' destination.",
   "risk": "cosmetic",
   "when": "needs a restart"
  },
  "drafts_dir": {
   "meaning": "Where de-identified prompt drafts are written for the person to paste.",
   "risk": "cosmetic",
   "when": "needs a restart"
  },
  "model": {
   "meaning": "Label recorded for the hook jobs' model.",
   "risk": "cosmetic",
   "when": "needs a restart"
  },
  "roots": {
   "meaning": "The workspace folders file tools may touch; empty, every file tool is denied.",
   "risk": "changes what is released",
   "when": "needs a restart"
  }
 },
 "known_miss": {
  "enabled": {
   "meaning": "Checks the outgoing de-identified text against confirmed past misses; a hit sends the job to a person (ASK).",
   "risk": "changes friction",
   "when": "needs a restart"
  },
  "max_snapshot_age_days": {
   "meaning": "How old an imported shared snapshot may be before cloud-bound work goes to a person.",
   "risk": "changes friction",
   "when": "needs a restart"
  },
  "path": {
   "meaning": "Where the known-miss register lives (also used for trip-wire proposals).",
   "risk": "can make the gate refuse to start",
   "when": "needs a restart"
  },
  "sweep_deadline_seconds": {
   "meaning": "The time limit of the whole sweep; past it the job goes to a person (never released).",
   "risk": "changes friction",
   "when": "needs a restart"
  }
 },
 "legend": {
  "enabled": {
   "meaning": "Adds one line per placeholder to the cloud request saying what kind of value it hides (never the value).",
   "risk": "changes what is released",
   "when": "needs a restart"
  },
  "sensitive_categories": {
   "meaning": "Names the category of a hidden sensitive statement (for example health), which tells the cloud such a fact exists.",
   "risk": "changes what is released",
   "when": "needs a restart"
  }
 },
 "markings": {
  "confirm_at": {
   "meaning": "From this tier up, a document may go to the cloud only after the person confirms the finished package.",
   "risk": "changes what is released",
   "when": "needs a restart"
  },
  "local_only_at": {
   "meaning": "From this tier up, a document never leaves the computer; raising it lets higher-marked text reach the cloud.",
   "risk": "changes what is released",
   "when": "needs a restart"
  },
  "profile": {
   "meaning": "Which protective-marking words the gate recognises and what each tier is called.",
   "risk": "changes what is released",
   "when": "needs a restart"
  }
 },
 "pictures": {
  "mode": {
   "meaning": "What `themis vet` does with each picture: hold for a person's decision (assist, review) or withhold every picture (block).",
   "risk": "changes what is released",
   "when": "read by every `themis vet` run"
  }
 },
 "policy": {
  "quasi_id_ask": {
   "meaning": "On: any detail that could single someone out holds the document for a person; off: it is replaced and the document goes on.",
   "risk": "changes friction",
   "when": "needs a restart"
  },
  "version": {
   "meaning": "Which decision policy runs.",
   "risk": "changes what is released",
   "when": "needs a restart"
  }
 },
 "profiles": {
  "dir": {
   "meaning": "Where the deployment's own profiles live; a file there with a shipped name replaces the shipped one.",
   "risk": "changes what is released",
   "when": "needs a restart"
  }
 },
 "register": {
  "business_timezone": {
   "meaning": "The clock used for Operator due times (eight business hours, 09:00 to 17:00 Monday to Friday) and day-first display.",
   "risk": "cosmetic",
   "when": "needs a restart"
  },
  "factory": {
   "meaning": "Which code builds the job register; any other value imports and runs that code at start.",
   "risk": "can make the gate refuse to start",
   "when": "needs a restart"
  },
  "path": {
   "meaning": "Where the job register (jobs, approvals, review and audit records) is stored.",
   "risk": "can make the gate refuse to start",
   "when": "needs a restart"
  }
 },
 "runtime": {
  "catalogue": {
   "meaning": "Which local models sit behind the finder slots; a different pair detects differently.",
   "risk": "changes what is released",
   "when": "needs a restart"
  },
  "engines_dir": {
   "meaning": "Where alternative llama-server builds named by catalogue entries are looked up.",
   "risk": "can make the gate refuse to start",
   "when": "needs a restart"
  },
  "marian_objective": {
   "meaning": "Which speed Marian's launch plan favours.",
   "risk": "cosmetic",
   "when": "needs a restart"
  },
  "marian_profiles_dir": {
   "meaning": "Where the optional Marian planner's saved launch profiles are read.",
   "risk": "cosmetic",
   "when": "needs a restart"
  },
  "settings_file": {
   "meaning": "Points at the JSON file that says where the engine and models are and how the scheduler behaves.",
   "risk": "can make the gate refuse to start",
   "when": "needs a restart"
  },
  "strata_api_key_env": {
   "meaning": "Which variable holds the key of a self-run Strata server, if it has one.",
   "risk": "cosmetic",
   "when": "needs a restart"
  }
 },
 "tripwire": {
  "after_human": {
   "meaning": "One cloud check of exactly the approved package before sending; any finding sends it back to the Operator.",
   "risk": "changes friction",
   "when": "needs a restart"
  },
  "before_human": {
   "meaning": "The correction loop: a cloud model reads the de-identified package BEFORE any person approves it and flags leftovers, which are replaced.",
   "risk": "changes what is released",
   "when": "needs a restart"
  },
  "enabled": {
   "meaning": "Read only when neither toggle is present; true then means before_human (it meant after approval in 0.3 and 0.4).",
   "risk": "changes what is released",
   "when": "needs a restart"
  },
  "max_completion_tokens": {
   "meaning": "The longest trip-wire reply.",
   "risk": "changes friction",
   "when": "needs a restart"
  },
  "max_rounds": {
   "meaning": "Correction rounds before a package goes to the Operator marked NOT CONVERGED.",
   "risk": "changes friction",
   "when": "needs a restart"
  }
 },
 "typed": {
  "ask_all": {
   "meaning": "-",
   "risk": "can make the gate refuse to start",
   "when": "needs a restart"
  },
  "enabled": {
   "meaning": "Switches on the typed-decision tier: the local model answers short multiple-choice questions that may lift (or add) certain holds.",
   "risk": "changes what is released",
   "when": "needs a restart"
  },
  "families": {
   "meaning": "Which question families may act.",
   "risk": "changes what is released",
   "when": "needs a restart"
  },
  "indirect_substitute": {
   "meaning": "A Q-I sentence is replaced as well as held.",
   "risk": "changes what is released",
   "when": "needs a restart"
  },
  "margin": {
   "meaning": "How clear an answer must be; closer than this is \"unsure\" and changes nothing.",
   "risk": "changes what is released",
   "when": "needs a restart"
  },
  "max_document_chars": {
   "meaning": "A longer document is never put to the subject question and keeps its hold.",
   "risk": "changes friction",
   "when": "needs a restart"
  },
  "max_state_chars": {
   "meaning": "How much text around a finding each question shows the model.",
   "risk": "changes friction",
   "when": "needs a restart"
  },
  "min_label_mass": {
   "meaning": "How much of the model's answer must be one of the option letters.",
   "risk": "changes what is released",
   "when": "needs a restart"
  },
  "mixed_families": {
   "meaning": "Lets several families together lift one hold.",
   "risk": "changes what is released",
   "when": "needs a restart"
  },
  "model_role": {
   "meaning": "Which local model answers the questions.",
   "risk": "changes what is released",
   "when": "needs a restart"
  },
  "subject_capture": {
   "meaning": "-",
   "risk": "can make the gate refuse to start",
   "when": "needs a restart"
  },
  "subject_lift": {
   "meaning": "The subject check: may lift a sole sensitive-statement hold when the model says the text is a general rule or fiction.",
   "risk": "changes what is released",
   "when": "needs a restart"
  },
  "subject_margin": {
   "meaning": "How clear a subject answer must be.",
   "risk": "changes what is released",
   "when": "needs a restart"
  },
  "temperatures": {
   "meaning": "Calibration of each family's answer confidence.",
   "risk": "changes what is released",
   "when": "needs a restart"
  }
 },
 "vault": {
  "insecure_test_only": {
   "meaning": "Permits the null protector (no protection); tests only.",
   "risk": "changes what is released",
   "when": "needs a restart"
  },
  "passphrase_env": {
   "meaning": "Which variable holds the vault passphrase (passphrase protector); on a terminal the gate asks for it instead.",
   "risk": "can make the gate refuse to start",
   "when": "needs a restart"
  },
  "path": {
   "meaning": "Where the chat vault (originals behind placeholders) is stored.",
   "risk": "can make the gate refuse to start",
   "when": "needs a restart"
  },
  "protector": {
   "meaning": "How the key of the encrypted vault (the codebook of originals) is protected.",
   "risk": "can make the gate refuse to start",
   "when": "needs a restart"
  }
 }
});
