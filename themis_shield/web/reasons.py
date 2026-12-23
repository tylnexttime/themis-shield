"""Authoritative, value-free plain-English reason catalogue.

Enum values are read from the installed contract, not guessed in JavaScript.
"""

from themis_shield.detectors.escalation import (
    ATTACHMENT, DOCUMENT_SENSITIVE, INJECTION_SIGNAL, LONG_TEXT, PII_FOUND, THOROUGH,
)
from themis_shield.register.models import REASONS, MARKING_REASONS
from themis_shield.register.two_stage import STAGE_REASONS
from themis_shield.register.gate_records import GATE_RECORD_REASONS
from themis_shield.register.review_records import GATE_REASON, REVIEW_REASONS, TRIPWIRE_REASON
from themis_shield.routing import RouteReasonCode
from themis_shield.types import ReasonCode


FIXED = {
    "ROUTE_LOCAL_MARKING": "The marking or security caveat requires local-only processing.",
    "ROUTE_SENSITIVE_LOCAL_OR_CONFIRM": "Choose local processing, or confirm the finished de-identified cloud package.",
    "ROUTE_CLOUD_HANDLING_ASK": "The information management marker requires confirmation before cloud use.",
    "ROUTE_CLOUD_PII": "Cloud is a candidate only after de-identification, policy checks and job approval.",
    "ROUTE_LOCAL_POLICY": "The use-case policy requires local-only processing.",
    "INVALID_CONVERSATION": "The conversation identifier is invalid.",
    "REGISTER_INTAKE_CONTRACT": "The register did not return a valid logged job.",
    "ROUTER_RECORD_CAPACITY": "The router's bounded job cache is full.",
    "DETECTION_UNAVAILABLE": "Required local detection could not be completed.",
    "DETECTION_TIMEOUT": "The overall local detection deadline elapsed. Release is blocked.",
    "GATE_BUSY": "Detection could not start within its admission deadline. Release is blocked.",
    "POLICY_BLOCK": "The technical policy blocked release.",
    "CANONICAL_HISTORY_NEEDS_REASSESSMENT": "Previously tokenised history needs a fresh assessment.",
    "PII_IN_PROTOCOL_FIELD": "Personal information was found in a protocol field that cannot be rewritten.",
    "KNOWN_VALUE_IN_TEXT": (
        "A value found earlier in this conversation is still in the text, as it was or in another form."
    ),
    "TOOL_PROTOCOL": "The returned tool-call protocol is invalid.",
    "CLOUD_INCOMPLETE": "The cloud answer did not complete successfully.",
    "TOOL_NOT_ALLOWED": "The returned tool is not authorised.",
    "TOOL_TOKEN_NOT_STRICT": "A tool argument contains a non-strict placeholder.",
    "RESTORATION_OR_REQUIRED_STAGE_FAILED": "Restoration or another required answer stage failed.",
    "REGISTER_UNAVAILABLE": "The authoritative register could not be verified.",
    "INVALID_REQUEST": "The request is invalid or exceeds the local bound.",
    "CONVERSATION_CAPACITY": "The bounded conversation store is full.",
    "CONVERSATION_BUSY": "Another request is using this conversation.",
    "JOB_ALREADY_COMPLETED": "This job is complete; new work needs a new request.",
    "APPROVAL_NOT_ACTIVE": "This job is closed and has no active permission to send.",
    "APPROVAL_USED": (
        "The approval of this job was already used for one send. An approval is good for one send, whatever became of it."
    ),
    "LOCAL_AUTHORITY_REQUIRED": "Authorised local processing is required.",
    "SPARK_NOT_CONFIGURED": "The DGX Spark target is not configured; there is no cloud fallback.",
    "LOCAL_OUTPUT_INCOMPLETE": "The local answer did not complete successfully.",
    "DESTINATION_NOT_AUTHORISED": "The requested cloud destination is not authorised for this use case.",
    "PACKAGE_CHANGED": "The clean package differs from the bound package; reassessment is required.",
    "REQUESTER_CONFIRM_REQUIRED": "The requester must confirm the finished clean package.",
    "OPERATOR_APPROVAL_REQUIRED": "Both operator approval stages must be complete before sending.",
    "APPROVED_TOKENISED": "The approved, bound package was sent with placeholders.",
    "UNSUPPORTED_OR_UNSAFE_CONTENT": "The content is unsupported or cannot safely be fully inspected.",
    "REQUIRED_STAGE_FAILED": "A required processing stage failed; release is blocked.",
    "LOOPBACK_REQUIRED": "Only a connection from this computer is permitted.",
    "LOOPBACK_HOST_REQUIRED": "The local gate host header is required.",
    "ORIGIN_DENIED": "The browser origin is not permitted.",
    "LOCAL_BEARER_REQUIRED": "A valid local session or bearer credential is required.",
    "OPERATOR_CREDENTIAL_REQUIRED": (
        "Operator actions need the Operator's own credential (operator-token, or a browser session opened with "
        "`themis serve --open-operator`); the client token and the client session are refused."
    ),
    "CONTENT_ENCODING_UNSUPPORTED": "Encoded request bodies are not supported.",
    "FRONT_DOOR_FAILED": "The local API front door failed closed.",
    "CALIBRATION_MAINTENANCE": "Calibration or maintenance currently excludes detection.",
    "NOT_FOUND_OR_EXPIRED": "The requested local item is missing or expired.",
    "OPERATION_REFUSED": "The controlled local operation was refused.",
    "INVALID_OR_UNSAFE_REQUEST": "The local request is invalid or unsafe.",
    "REQUIRED_SERVICE_UNAVAILABLE": "A required local service is unavailable.",
    "LAUNCHER_CODE_INVALID": "The launcher code is invalid, expired or already used.",
    "RUNTIME_UNAVAILABLE": "Local runtime status could not be read.",
    "STATUS_UNAVAILABLE": "The gate's status could not be read.",
    "INVALID_PREVIEW": "The preview request is invalid.",
    "PREVIEW_EXPIRED": "The preview has expired; check again.",
    "INVALID_CHAT_OR_PREVIEW_BINDING": "The chat does not exactly match its preview.",
    "CHAT_FAILED": "Chat processing failed; check the register before retrying.",
    "INVALID_JSON": "The request is not valid supported JSON.",
    "OPERATOR_CONSOLE_DISABLED": "The Operator console is disabled.",
    "INVALID_OPERATOR_ACTION": "The operator action is invalid.",
    "INVALID_HANDOVER": "The handover request is invalid.",
    "HANDOVER_NOT_APPROVED": (
        "A clean package is built and handed over only while its job has a current approval for exactly that package. "
        "This job has none: it is still waiting, or it was refused, sent, withdrawn or changed, or its approval lapsed."
    ),
    "INVALID_PEER_CHECK": "The peer-check request is invalid.",
    "INVALID_SETTINGS": "The settings request is invalid.",
    "INVALID_CALIBRATION": "The calibration request is invalid.",
    "CALIBRATION_JOB_CAPACITY": "The bounded calibration job store is full.",
    "CALIBRATION_FAILED": "Calibration failed; no measurement was recorded.",
    "CALIBRATION_NOT_FOUND": "The calibration job is not available.",
    "HOOK_OPERATION_FAILED": "The hook operation failed closed.",
    "VOLUME": "The job exceeds the routine document or word limit.",
    "LONG_DURATION": "The requested duration exceeds the routine limit.",
    "REPEAT_SIGNAL": "Repeated overrides or refusals require major-job review.",
    "NEW_SOURCE": "A new data source requires major-job review.",
    "NEW_CONFIGURATION": "A new cloud configuration requires major-job review.",
    "BATCH": "Scheduled or repeated batch work requires major-job review.",
    "CONTRACT_SCOPE": "Restricted-contract scope requires major-job review.",
    "NO_ENDORSEMENT": "No matching current use-case endorsement is available.",
    "STATE_CHANGE": "The work changes register state and requires major-job review.",
    "SENSITIVE_STATEMENT": "Sensitive statements require major-job review.",
    "ASSESSED": "The marking has been assessed.",
    "UNMARKED": "No protective marking was recognised.",
    "UNRESOLVED": "The marking is unresolved; release is not authorised.",
    "FINISHED": "Processing finished.",
    "NO_OUTPUT": "Processing closed without output.",
    "STOPPED": "Processing was stopped.",
    "CHECKED": "The clean package was peer-checked.",
    "REVIEW_REQUIRED": "Further peer review is required.",
    "KNOWN_MISS_HIT": "The de-identified text matches the known-miss register; check the listed findings, then confirm.",
    "KNOWN_MISS_STALE": "An imported known-miss snapshot is older than the configured limit; a person checks the text, or an Operator re-imports a current export.",
    "TRIPWIRE_UNAVAILABLE": "The cloud trip-wire could not be completed; the job stopped (fail closed).",
    "TRIPWIRE_FLAGGED": (
        "The cloud trip-wire flagged possible residual personal information in the approved package. Nothing was "
        "replaced; the job went back to the Operator to re-approve the same package or refuse it."
    ),
    "TRIPWIRE_REVIEW_REQUIRED": "An Operator must re-approve or refuse the flagged package before this job can continue.",
    "TRIPWIRE_NOT_CONVERGED": (
        "NOT CONVERGED: the cloud trip-wire still reported personal information after its last correction round. "
        "The Operator checks the listed rounds and the package before approving or refusing it."
    ),
    "TRIPWIRE_NOT_RUN": (
        "This package was prepared before the cloud trip-wire was switched on, so it was never checked; start the "
        "work again as a new request."
    ),
    "REVIEW_UNAVAILABLE": (
        "The highlighted text of this job is not in this gate's memory (the gate restarted or the conversation "
        "expired); the requester sends again to rebuild it."
    ),
    "REVIEW_REBUILD_REQUIRED": (
        "An undo removed a placeholder from this job's package, so the highlighted text shown was out of date. The "
        "requester sends again to rebuild the package; then settle the point on the new text."
    ),
    "PACKAGE_NOT_SHOWN": (
        "This decision was taken on a text that is not the one on record now: the clean package changed after that "
        "page showed it, or the page did not say which text it showed. Nothing was recorded."
    ),
    "INVALID_REVIEW_ACTION": "The review action is invalid.",
    "INVALID_REPLACEMENT_SPAN": (
        "The chosen span must cover the point, keep whole placeholders and not be empty or blank."
    ),
    "OPERATOR_REPLACEMENT_NOT_APPLIED": (
        "A placeholder the Operator added did not appear in the rebuilt package; the job stopped (fail closed)."
    ),
    "POINT_NOT_SETTLED": "This point is not settled, so there is nothing to undo.",
    "UNDO_UNAVAILABLE": (
        "This replacement was made before the gate restarted, so the placeholder it added can no longer be "
        "identified and it cannot be undone. Stop the document, or approve it as it stands."
    ),
    "PLACEHOLDER_IN_USE": (
        "The placeholder this replacement added is already part of what was sent, or of another job's package, so "
        "it is kept and the replacement cannot be undone."
    ),
    "REVIEW_CLOSED": "This job is closed (stopped, refused or completed), so its originals are no longer shown.",
    "PLACEHOLDER_SHARED": (
        "Another replacement in this job reuses the placeholder this one added (the same value was replaced there "
        "too). Undo that replacement first, then this one."
    ),
    "REPLACEMENT_TOO_SHORT": (
        "The text to replace is too short or too common a word to keep in the codebook (its letters occur in ordinary "
        "words, so the cloud answer would be refused). Widen the span to take in a neighbouring word, or settle the "
        "point another way."
    ),
    "REPLACEMENT_NOT_ACCEPTED": (
        "This span holds a placeholder, and it cannot be replaced with that category. So as to say nothing about the "
        "hidden original, the gate does not say why. Choose the placeholder's own category, widen the span to take in "
        "a neighbouring word, or settle the point another way."
    ),
    "REPLACEMENT_CATEGORY_WEAKER": (
        "The chosen category is weaker than a placeholder inside the span. Pick that placeholder's category or a "
        "stronger one."
    ),
    "TRIPWIRE_NOT_PENDING": (
        "Nothing is waiting for a trip-wire decision on this job: re-approve and refuse apply only to a package the "
        "check after approval sent back."
    ),
    # 0.6.1: codes a person met with no text (the page showed its unknown-code fallback). The bare sweep code is the
    # response code of a hold or refusal (catalogues.gate KnownMissSweep.reason), beside KNOWN_MISS_HIT and _STALE.
    "KNOWN_MISS_DEADLINE": (
        "The known-miss sweep did not finish within its deadline, so a person checks the text before it is sent."
    ),
    "OUTBOUND_MESSAGES_MISMATCH": (
        "The messages the gate de-identified could not be paired with your own messages, so the answer was not "
        "restored or shown (fail closed)."
    ),
    # 0.6.1 review M2: codes the page puts in a reason block that had no text. The start-up notice (Overview) reuses
    # the notice's own fixed text (catalogues.gate.TRIPWIRE_ALIAS_TEXT, below); the hold point an Operator settles;
    # the two kinds of point the gate or the trip-wire settled by themselves.
    "TRIPWIRE_UNREPLACED": (
        "The cloud trip-wire flagged a short or common-word name that the gate never replaces by itself, so an Operator "
        "decides it."
    ),
    "REPLACED_BY_GATE": "The gate replaced this value with a placeholder by itself; no person needs to settle it.",
    "REPLACED_BY_TRIPWIRE": (
        "The cloud trip-wire's correction loop replaced this value with a placeholder; no person needs to settle it."
    ),
}

# 0.6.1 review M2: why text in pictures cannot be read (formats.ocr.available; GET /api/status ocr.reason). Fixed words.
OCR = {
    "ocr-unavailable": (
        "Text in pictures cannot be read on this computer: the optional OCR packages are not installed, so scanned "
        "pages and pictures are held, never treated as empty."
    ),
    "ocr-models-missing": (
        "Text in pictures cannot be read: the OCR model files are missing, so scanned pages and pictures are held."
    ),
    "ocr-models-changed": (
        "Text in pictures cannot be read: the OCR model files differ from the ones the gate pins, so OCR is not "
        "started and scanned pages and pictures are held."
    ),
}

# 0.6.1: the cloud client's failure codes (cloud/openai_compat.py, cloud/anthropic_messages.py). The router refuses
# the job with the code (router_flow.handle, fail_job), so the page showed the unknown-code fallback for all of them.
CLOUD = {
    "CREDENTIAL_UNAVAILABLE": (
        "The cloud key could not be read: the environment variable named by [cloud] api_key_env is empty or not "
        "in the form of a key. The request was not sent."
    ),
    "CREDENTIAL_IN_PAYLOAD": "The cloud key itself appeared in the text about to be sent, so it was not sent.",
    "CLOUD_HTTP": "The cloud service answered with an error instead of an answer.",
    "CLOUD_TRANSPORT": "The connection to the cloud service failed.",
    "CLOUD_PROTOCOL": "The cloud service's answer was not in the expected format, so it was not used.",
    "CLOUD_REFUSED": "The cloud service refused to answer this request.",
    "CLOUD_RESPONSE_BOUND": "The cloud answer was larger or slower than the gate's limit, so it was not used.",
    "CLOUD_EVENT_BOUND": "One part of the streamed cloud answer was larger than the gate's limit, so it was not used.",
    "CLOUD_RELEASE_LOCK": (
        "The gate's last check before sending refused the package (its marking, its fingerprint or an original "
        "value in it), so nothing was sent."
    ),
    "CAPTURE_UNAVAILABLE": (
        "The gate could not write its local copy of what it sends, so it did not send anything."
    ),
    "UNSUPPORTED_REQUEST": (
        "The request uses something the configured cloud interface does not support, so it was not sent."
    ),
    "UNSUPPORTED_TOOL": "The request names a tool the configured cloud interface does not support, so it was not sent.",
    "INVALID_JOB_ID": "The job identifier was not in the expected form, so nothing was sent.",
}

# 0.6.1: the kind of a failed detection stage (detectors.contracts failure_code, the engine's stage-timeout), which
# GET /api/canary reports as a detector's error_code. Fixed words, never an exception message.
STAGE_FAILURES = {
    "stage-failed": "A detector could not run.",
    "stage-failed:not-enough-memory": "The computer did not have enough free memory (RAM or GPU) to load a model.",
    "stage-failed:gpu-probe": "The check of free GPU memory did not answer in time.",
    "stage-failed:target-unavailable": "The local model could not be reached or started.",
    "stage-failed:typed-configuration": "The typed tier's model is not in the model catalogue.",
    "stage-failed:runtime": "The local model engine failed.",
    "stage-failed:transport": "The connection to the local model engine failed.",
    "stage-failed:os": "The operating system refused an operation the detector needed.",
    "stage-failed:out-of-memory": "A model ran out of memory while it worked.",
    "stage-timeout": "A detector took longer than its time limit.",
}

# 0.6.1: plain text for the policy codes that had only generated text ("Technical policy reason: ..."). Used for the
# catalogue only; the Operator's point lines (point_reason) keep reading POLICY.
PLAIN_POLICY = {
    "SECURITY_MARKING": "A security marking at or above the local-only level keeps this text away from the cloud.",
    "NON_CONVERGENCE": "De-identification did not settle: replacing values kept producing new findings.",
    "UNSUPPORTED_CONTENT": "The text holds content the gate cannot inspect, so it is not released.",
    "DESTINATION_DENIED": "The cloud destination is not allowed for this use, so nothing is released to it.",
    "AUTHENTICATION_FAILED": "The gate could not authenticate the request, so nothing is released.",
    "VAULT_UNAVAILABLE": (
        "The encrypted local store of originals could not be used, so nothing is replaced or sent."
    ),
    "TOKEN_EXHAUSTED": "The gate ran out of placeholder codes for this conversation.",
    "PAYLOAD_CHANGED": "What would be sent changed after the check, so it is not released.",
    "AMBIGUOUS_ENTITY": "The gate could not tell which person or thing a word refers to.",
    "UNKNOWN_TOKEN": "The answer held a placeholder the gate did not issue for this conversation.",
    "DROPPED_TOKEN": "The answer left out a placeholder that was in what was sent.",
    "INVENTED_TOKEN": "The answer held a placeholder that the cloud made up.",
    "MANGLED_TOKEN": "The answer changed the written form of a placeholder; the gate matched it to its original.",
    "AMBIGUOUS_TOKEN": "A placeholder in the answer could stand for more than one original.",
}

# 0.6.1: the codes of a job that is held, said plainly: stopped for a person, and what has left this computer (map 9.1,
# item 1). Only codes given to a held response and never to a refusal (router_flow.held, the confirmation hold,
# catalogues.tripwire); the known-miss codes are left out because a job already approved is refused under them.
# The text is static, so it must be true in every configuration: with `[tripwire] before_human` on (or the deprecated
# `enabled`), the cloud double-check has read the de-identified package before any person confirms or approves it
# (router_flow.handle, catalogues.tripwire.protect), so "nothing was sent" is never said here. Every sentence starts
# "Waiting for a person:"; the page leaves that sentence out where it says the same thing itself (once, not twice).
HELD_PREFIX = "Waiting for a person:"
HELD = {
    # Before any approval. The trip-wire may or may not be on: say only what is true either way.
    "REQUESTER_CONFIRM_REQUIRED": (
        "Waiting for a person: nothing has been sent to the cloud answer model; where the cloud double-check "
        "(trip-wire) runs before the person, it has already read the de-identified text."
    ),
    "OPERATOR_APPROVAL_REQUIRED": (
        "Waiting for a person: nothing has been sent to the cloud answer model; where the cloud double-check "
        "(trip-wire) runs before the person, it has already read the de-identified text."
    ),
    # Only the correction loop (before_human) gives this code: the cloud double-check read every round's package.
    "TRIPWIRE_NOT_CONVERGED": (
        "Waiting for a person: the cloud double-check (trip-wire) has read the de-identified text and its correction "
        "rounds replaced with placeholders the values they could; the task was not sent to the cloud answer model."
    ),
    # Only the check of the approved package (after_human) gives these two: that package was read, the task not sent.
    "TRIPWIRE_FLAGGED": (
        "Waiting for a person: the cloud double-check (trip-wire) has read the approved de-identified package; the "
        "task was not sent to the cloud answer model."
    ),
    "TRIPWIRE_REVIEW_REQUIRED": (
        "Waiting for a person: the cloud double-check (trip-wire) has read the approved de-identified package; the "
        "task was not sent to the cloud answer model."
    ),
}
HELD_CODES = tuple(HELD)

# 0.6.1: what the person can do, one plain sentence per catalogue code (GET /api/reasons "next_steps"). Fixed text
# only: no value, no placeholder to fill, nothing from a file. A job the gate refused stays refused, and the same text
# sent again in the same conversation finds that job again (router_flow.log), so a fresh start means a new conversation.
_FAULT = "Reload the page and try again; if it happens again, tell the maintainer: it points to a fault, not your text."
_NEW_CONVERSATION = "Start the work again in a new conversation; if the same code comes back, tell the maintainer."
_RECORD = "Nothing is needed from you: this is a line in the job's record, which the Jobs screen shows."
_STAGES = "Nothing is needed from you: this records a step of the Operator's two approvals."
_POINT_RECORD = "Nothing is needed from you: this records what an Operator did with a highlighted point."
_BOARD = (
    "Wait for the review board's decision, which is recorded outside this page with the themis register command; "
    "nothing is sent until then."
)
_ESCALATE = "Nothing is needed from you: the thorough finder also runs, so the check takes longer."
_FINDINGS = (
    "Read the findings, then edit the text and choose \"Check before sending\" again, choose \"Send using the local "
    "model\", or choose \"Send to the cloud, de-identified\", which holds the job until a person confirms it."
)
_RESTORE = "Ask again in a new conversation; if it keeps happening, choose \"Send using the local model\"."
_CLOUD_RETRY = (
    "Start the work again in a new conversation later, as a new job with its own approval; if it fails again, tell the "
    "maintainer, who can check the cloud endpoint and the key."
)
_MARKING = "Nothing is needed from you unless the marking shown is wrong; then correct it in the text and check again."

NEXT_STEPS = {
    # Route reasons (the route choice after a check).
    "ROUTE_LOCAL_MARKING": (
        "Choose \"Send using the local model\"; only if the marking is wrong, correct it in the text and choose \"Check "
        "before sending\" again."
    ),
    "ROUTE_SENSITIVE_LOCAL_OR_CONFIRM": (
        "Choose \"Send using the local model\", or \"Send to the cloud, de-identified\", which confirms the finished "
        "de-identified package."
    ),
    "ROUTE_CLOUD_HANDLING_ASK": (
        "Choose \"Send using the local model\"; a cloud send waits until a person confirms the finished package."
    ),
    "ROUTE_CLOUD_PII": (
        "Choose \"Send to the cloud, de-identified\" if you want the cloud: names and details are replaced first, and "
        "nothing reaches the cloud answer model until the job has its approval; a cloud double-check (trip-wire), "
        "where it is switched on before the person, reads the de-identified text before that."
    ),
    "ROUTE_LOCAL_POLICY": (
        "Choose \"Send using the local model\"; only the maintainer can authorise the cloud, in the configuration "
        "file, with a restart."
    ),
    # Gate and web codes.
    "INVALID_CONVERSATION": _FAULT,
    "REGISTER_INTAKE_CONTRACT": (
        "Try again in a moment; if it happens again, tell the maintainer and keep the gate's terminal "
        "open."
    ),
    "ROUTER_RECORD_CAPACITY": (
        "Try again later, when older jobs have closed; if it keeps happening, the maintainer restarts the gate."
    ),
    "DETECTION_UNAVAILABLE": (
        "Try again when the computer is less busy (close programs that use the GPU or memory); if it keeps happening, "
        "look at the self-test and the memory figures and tell the maintainer."
    ),
    "DETECTION_TIMEOUT": "Send a shorter text, or try again when the computer is idle.",
    "GATE_BUSY": "Wait for the other check to finish, then try again.",
    "POLICY_BLOCK": "Read the findings to see why, then remove what was blocked or choose \"Send using the local model\".",
    "CANONICAL_HISTORY_NEEDS_REASSESSMENT": (
        "Start a new conversation and send the text there: an earlier message in this one now needs a check it "
        "cannot get."
    ),
    "KNOWN_VALUE_IN_TEXT": (
        "Remove that value from the text, or start a new conversation without it: what is in this one already stays in "
        "it. A short name can be part of another word; write it out in full."
    ),
    "PII_IN_PROTOCOL_FIELD": (
        "Remove the personal detail from that field (a field such as a tool name the gate cannot rewrite), or choose "
        "\"Send using the local model\"."
    ),
    "TOOL_PROTOCOL": _NEW_CONVERSATION,
    "CLOUD_INCOMPLETE": _CLOUD_RETRY,
    "TOOL_NOT_ALLOWED": (
        "Ask again in a new conversation without asking for that tool, or choose \"Send using the local model\"; "
        "which tools are allowed is the maintainer's decision, not a step to get past this refusal."
    ),
    "TOOL_TOKEN_NOT_STRICT": "Ask again in a new conversation, or choose \"Send using the local model\".",
    "RESTORATION_OR_REQUIRED_STAGE_FAILED": _NEW_CONVERSATION,
    "REGISTER_UNAVAILABLE": (
        "Try again in a moment; if it happens again, restart the gate and tell the maintainer, because the job "
        "register could not be checked."
    ),
    "INVALID_REQUEST": "Send a shorter text or fewer attachments; if it happens again, tell the maintainer.",
    "CONVERSATION_CAPACITY": (
        "Wait for idle conversations to close (after 4 hours), or ask the maintainer to restart the gate."
    ),
    "CONVERSATION_BUSY": "Wait for the answer to the message already being processed, then check and send yours again.",
    "JOB_ALREADY_COMPLETED": "Read the answer already given; for new work, start a new conversation.",
    "APPROVAL_NOT_ACTIVE": (
        "Start the work again in a new conversation; this job is closed and cannot be reopened. It is a new job, so it "
        "needs a new approval."
    ),
    "APPROVAL_USED": (
        "Start the work again in a new conversation, which makes a new job with its own approval; an approval that was "
        "used cannot be withdrawn."
    ),
    "LOCAL_AUTHORITY_REQUIRED": (
        "Ask the maintainer to switch on local answering ([gate] local_authorised) and restart the gate; until then "
        "nothing is answered by the local model."
    ),
    "SPARK_NOT_CONFIGURED": "Set the local target back to \"This computer\" in Settings, then check and send again.",
    "LOCAL_OUTPUT_INCOMPLETE": "Check and send again, or ask a shorter question; if it keeps happening, tell the maintainer.",
    "DESTINATION_NOT_AUTHORISED": (
        "Choose \"Send using the local model\"; only the maintainer can authorise the cloud, in the configuration "
        "file, with a restart."
    ),
    "PACKAGE_CHANGED": "Choose \"Check before sending\" and send again: the job is checked afresh against what would now be sent.",
    "REQUESTER_CONFIRM_REQUIRED": (
        "Choose \"Send using the local model\", or confirm from the coding assistant or an API client by sending the "
        "same request again with the X-Themis-Confirm header set to the job ID (this page cannot send that "
        "confirmation)."
    ),
    "OPERATOR_APPROVAL_REQUIRED": (
        "Wait for the Operator to \"Approve the summary\" and \"Approve the exact text that will be sent\" (the job "
        "shows its due time), then press \"Send now\" on the held job; approval never sends by itself."
    ),
    "APPROVED_TOKENISED": (
        "Read the answer; the job shows what the cloud saw, which held placeholders instead of names and details."
    ),
    "UNSUPPORTED_OR_UNSAFE_CONTENT": (
        "Send plain text instead (no pictures, files or other content the gate cannot "
        "read)."
    ),
    "REQUIRED_STAGE_FAILED": _NEW_CONVERSATION,
    "LOOPBACK_REQUIRED": "Use the browser on this computer; the gate only answers this computer.",
    "LOOPBACK_HOST_REQUIRED": (
        "Open the page at the address 127.0.0.1 with the gate's port, not at localhost or a "
        "name."
    ),
    "ORIGIN_DENIED": (
        "Nothing is needed from you: another page tried to reach the gate and was refused; use the gate's own page."
    ),
    "LOCAL_BEARER_REQUIRED": (
        "Operator: run `themis serve --open-operator` again while the gate runs; requester: open the page again with "
        "the gate's link, and if that link was used or your 8-hour session ended, ask whoever runs the gate to start "
        "it again with `themis serve --open`, after the Operator's open reviews are done, because a restart clears "
        "them."
    ),
    "OPERATOR_CREDENTIAL_REQUIRED": (
        "Open the Operator's page with `themis serve --open-operator` while the gate runs; the requester's sign-in "
        "cannot do this."
    ),
    "CONTENT_ENCODING_UNSUPPORTED": _FAULT,
    "FRONT_DOOR_FAILED": _FAULT,
    "CALIBRATION_MAINTENANCE": "Wait for the calibration to finish, then try again.",
    "NOT_FOUND_OR_EXPIRED": "Start again: the job or check is no longer there (it expired, or the gate restarted).",
    "OPERATION_REFUSED": (
        "Look at the job's state: the action is not allowed now (an approval of your own job, or a closed job, for "
        "example)."
    ),
    "INVALID_OR_UNSAFE_REQUEST": _FAULT,
    "REQUIRED_SERVICE_UNAVAILABLE": (
        "Try again in a moment; if it happens again, look at the gate's terminal and tell the maintainer."
    ),
    "LAUNCHER_CODE_INVALID": (
        "Requester: stop the gate and start it again with `themis serve --open`; Operator: run "
        "`themis serve --open-operator` again while the gate runs. A link works once, within 2 minutes."
    ),
    "RUNTIME_UNAVAILABLE": "Reload the page; if it happens again, tell the maintainer.",
    "STATUS_UNAVAILABLE": "Reload the page; if it happens again, tell the maintainer. Nothing was sent or changed.",
    "INVALID_PREVIEW": _FAULT,
    "PREVIEW_EXPIRED": "Check the text again before sending: a check is valid for 10 minutes.",
    "INVALID_CHAT_OR_PREVIEW_BINDING": "Check the text again before sending: it changed after it was checked.",
    "CHAT_FAILED": "Look at the jobs list before trying again: a job may have been made.",
    "INVALID_JSON": _FAULT,
    "OPERATOR_CONSOLE_DISABLED": (
        "Ask the maintainer to set [gate] operator_console_enabled = true and restart the gate."
    ),
    "INVALID_OPERATOR_ACTION": _FAULT,
    "INVALID_HANDOVER": _FAULT,
    "HANDOVER_NOT_APPROVED": (
        "If the job still waits, wait for the Operator's two approvals and choose \"Build package\" again; if it is "
        "closed, start the work again in a new conversation."
    ),
    "INVALID_PEER_CHECK": _FAULT,
    "INVALID_SETTINGS": "Choose one of the values offered in Settings, then save again.",
    "INVALID_CALIBRATION": _FAULT,
    "CALIBRATION_JOB_CAPACITY": "Wait for a calibration already running to finish, then start this one again.",
    "CALIBRATION_FAILED": (
        "Close programs that use the GPU or memory and run the calibration again; if it fails again, tell the "
        "maintainer."
    ),
    "CALIBRATION_NOT_FOUND": "Start the calibration again.",
    "HOOK_OPERATION_FAILED": (
        "Check that the gate is running on port 8742, then repeat the action in the coding assistant."
    ),
    # Major-job reasons (the job goes to the review board).
    "VOLUME": (
        "Split the work into requests of at most 5 documents and 20,000 words, or wait for the review board's "
        "decision."
    ),
    "LONG_DURATION": "Ask for a shorter period (at most 7 days), or wait for the review board's decision.",
    "REPEAT_SIGNAL": _BOARD,
    "NEW_SOURCE": _BOARD,
    "NEW_CONFIGURATION": _BOARD,
    "BATCH": _BOARD,
    "CONTRACT_SCOPE": _BOARD,
    "NO_ENDORSEMENT": _BOARD,
    "STATE_CHANGE": _BOARD,
    "SENSITIVE_STATEMENT": "Choose \"Send using the local model\", or wait for the review board's decision.",
    # Marking reasons.
    "ASSESSED": _MARKING,
    "UNMARKED": _MARKING,
    "UNRESOLVED": "Correct the marking so the gate can read it, or choose \"Send using the local model\".",
    "MANDATORY_LOCAL": "Choose \"Send using the local model\" for this text.",
    # Completion and peer-check codes.
    "FINISHED": "Nothing is needed from you: the job is finished.",
    "NO_OUTPUT": "Start the work again in a new conversation if you still need an answer.",
    "STOPPED": "Start the work again in a new conversation if you still need the answer: this one was cut off.",
    "CHECKED": "Nothing is needed from you: the clean package was checked by a second person.",
    "REVIEW_REQUIRED": "Ask a second person to check the clean package again before it is used.",
    # Known miss and trip-wire.
    "KNOWN_MISS_HIT": _FINDINGS,
    "KNOWN_MISS_STALE": (
        "Read the de-identified text carefully before it is confirmed, or ask the Operator to import a current list "
        "of past misses."
    ),
    "KNOWN_MISS_DEADLINE": (
        "Read the de-identified text carefully before it is confirmed, or choose \"Send using the local model\"."
    ),
    "TRIPWIRE_UNAVAILABLE": _NEW_CONVERSATION,
    "TRIPWIRE_FLAGGED": (
        "Operator: read the listed findings, then \"Re-approve this package\" or \"Refuse the job\" on the Review "
        "screen; requester: wait for that."
    ),
    "TRIPWIRE_REVIEW_REQUIRED": (
        "Operator: \"Re-approve this package\" or \"Refuse the job\" under \"Cloud double-check (trip-wire)\" on the "
        "Review screen; requester: wait for that."
    ),
    "TRIPWIRE_NOT_CONVERGED": (
        "Operator: read the listed rounds and the package, then approve or refuse it; requester: wait for that."
    ),
    "TRIPWIRE_NOT_RUN": "Start the work again in a new conversation, so the package is made and checked afresh.",
    # Operator review.
    "REVIEW_UNAVAILABLE": (
        "Requester: send the same text again, so the highlighted text is rebuilt; Operator: wait for that, then settle "
        "the points."
    ),
    "REVIEW_REBUILD_REQUIRED": (
        "Requester: check and send the same text again to rebuild the package; Operator: then settle the point on the "
        "new text."
    ),
    "PACKAGE_NOT_SHOWN": (
        "Operator: reload the page, open the job from the Queue again and read the text as it is now, then decide."
    ),
    "INVALID_REVIEW_ACTION": _FAULT,
    "INVALID_REPLACEMENT_SPAN": (
        "Choose a span that covers the point, keeps whole placeholders and is not blank, then replace again."
    ),
    "OPERATOR_REPLACEMENT_NOT_APPLIED": _NEW_CONVERSATION,
    "POINT_NOT_SETTLED": (
        "Nothing to undo: settle the point first (\"Not personal: leave it\", \"Replace it\" or \"Stop the "
        "document\")."
    ),
    "UNDO_UNAVAILABLE": "Stop the document, or approve it as it stands.",
    "PLACEHOLDER_IN_USE": "Leave the replacement as it is, or stop the document.",
    "REVIEW_CLOSED": "Nothing is needed: the job is closed; start a new conversation for new work.",
    "PLACEHOLDER_SHARED": "Undo the other replacement that uses the same placeholder first, then this one.",
    "REPLACEMENT_TOO_SHORT": (
        "Widen the span with \"Extend to the next word\", or settle the point another way (\"Not personal: leave it\" "
        "or \"Stop the document\")."
    ),
    "REPLACEMENT_NOT_ACCEPTED": (
        "Choose the placeholder's own category, widen the span to take in a neighbouring word, or settle the point "
        "another way."
    ),
    "REPLACEMENT_CATEGORY_WEAKER": "Choose that placeholder's category or a stronger one, then replace again.",
    "TRIPWIRE_NOT_PENDING": "Nothing is needed: there is no trip-wire decision to make on this job.",
    # Register reasons (lines of a job's record).
    "INTAKE": _RECORD,
    "LOCAL_AUTHORISED": _RECORD,
    "SUBMITTED": _RECORD,
    "MAJOR": _BOARD,
    "OPERATOR_DOUBT": _BOARD,
    "ROUTINE_APPROVED": "Press \"Send now\" on the held job in Chat to send it, if you have not already.",
    "BOARD_APPROVED": "Press \"Send now\" on the held job in Chat to send it, if you have not already.",
    "PILOT_APPROVED": (
        "Nothing is needed from you: the gate approved this itself (test mode, the pilot fixture), not a person."
    ),
    "REFUSED": (
        "Start again differently in a new conversation (for example with \"Send using the local model\"); this job "
        "will not be sent."
    ),
    "REFERRED": _BOARD,
    "WITHDRAWN": "Start the work again in a new conversation if you still need it.",
    "COMPLETED": "Nothing is needed from you: the job is finished.",
    "EXPIRED": "Start the work again in a new conversation: the job's approval has lapsed.",
    "BINDING_CHANGED": "Check and send the text again: what was approved changed, so the job is checked afresh.",
    "REVISED": _RECORD,
    "OFFLINE": "Restart the gate and tell the maintainer: the job register or its audit could not be used.",
    "RECONCILED": _RECORD,
    "PEER_CHECKED": _RECORD,
    "CONFIRMED": _RECORD,
    "SYNCED": _RECORD,
    # Gate records (trip-wire, known miss, self-test).
    "TRIPWIRE_SENT": _RECORD,
    "TRIPWIRE_CORRECTED": _RECORD,
    "TRIPWIRE_CLEAR": _RECORD,
    "TRIPWIRE_MALFORMED": _NEW_CONVERSATION,
    "KNOWN_MISS_ASK": (
        "Operator: read the package for the listed past miss before approving it; requester: wait for "
        "that."
    ),
    "TRIPWIRE_CONFIRMED": "Start again differently in a new conversation; this job will not be sent.",
    "TRIPWIRE_REJECTED": _RECORD,
    "DETECTOR_CANARY_FAILED": (
        "Requester: \"Run the self-test now\" on the Overview; if it fails again, close programs that use the GPU or "
        "memory, or tell the maintainer; the Operator's session cannot run it."
    ),
    "DETECTOR_CANARY_PENDING": (
        "Requester: \"Run the self-test now\" on the Overview, or wait for it; cloud-bound work waits until it "
        "passes."
    ),
    # Operator review records.
    "POINT_NOT_PERSONAL": _POINT_RECORD,
    "POINT_REPLACED": _POINT_RECORD,
    "STOPPED_BY_OPERATOR": (
        "Start again differently in a new conversation if you still need it; nothing of this job is "
        "sent."
    ),
    "PACKAGE_REOPENED": (
        "Requester: check and send the same text again, so the clean package is rebuilt with the Operator's "
        "replacement."
    ),
    "REVIEW_POINTS_UNRESOLVED": (
        "Settle every highlighted point (\"Not personal: leave it\", \"Replace it\" or \"Stop the document\"), then "
        "approve."
    ),
    "POINT_UNDONE": "Operator: settle the point again before approving.",
    # The Operator's two stages.
    "STAGE1_REQUESTED": "Operator: read the de-identified summary, then \"Approve the summary\" (step 1) or refuse it.",
    "STAGE1_APPROVED": _STAGES,
    "PACKAGE_READY": "Operator: \"Approve the exact text that will be sent\" (step 2) or refuse it.",
    "PACKAGE_FAILED": _NEW_CONVERSATION,
    "STAGE2_APPROVED": _STAGES,
    "STAGE1_REASSESS": "Operator: read the changed summary, then \"Approve the summary\" again (step 1) or refuse it.",
    "GATE_REFUSED": _NEW_CONVERSATION,
    "SEND_AUTHORISED": _STAGES,
    "SEND_STOPPED": (
        "Start the work again in a new conversation if you still need the whole answer; that is a new job with its own "
        "approval."
    ),
    "APPROVAL_WITHDRAWN": (
        "Requester: start the work again in a new conversation if you still need it; the Operator took this approval "
        "back."
    ),
    "ABANDONED_SYNTHETIC": "Start the work again in a new conversation; this one was withdrawn after 30 idle minutes.",
    # Escalation: both finders run.
    "ESCALATE:tier1-personal-finding": _ESCALATE,
    "ESCALATE:document-sensitivity": _ESCALATE,
    "ESCALATE:text-length": _ESCALATE,
    "ESCALATE:attachment": _ESCALATE,
    "ESCALATE:injection-signal": _ESCALATE,
    "ESCALATE:thorough": _ESCALATE,
    # Policy reasons.
    "BLOCK:stage-failed": (
        "Try again when the computer is less busy (close programs that use the GPU or memory), or choose \"Send using "
        "the local model\"."
    ),
    "BLOCK:stage-timeout": "Send a shorter text, or try again when the computer is idle.",
    "BLOCK:stage-missing": "Try again; if it happens again, tell the maintainer.",
    "BLOCK:malformed-output": "Try again; if it happens again, tell the maintainer.",
    "BLOCK:incomplete-output": "Try again; if it happens again, tell the maintainer.",
    "ASK:unmatched-llm-values": "Read the whole de-identified text before it is confirmed or approved.",
    "BLOCK:secret": "Remove the password, key or token from the text, then check again.",
    "BLOCK:security-marking": "Choose \"Send using the local model\" for this text.",
    "BLOCK:non-convergence": "Shorten or simplify the text, then check again.",
    "BLOCK:unsupported-content": "Send plain text instead.",
    "BLOCK:destination-denied": "Choose \"Send using the local model\".",
    "BLOCK:authentication-failed": "Reload the page and sign in again; if it happens again, tell the maintainer.",
    "BLOCK:vault-unavailable": "Restart the gate and tell the maintainer.",
    "BLOCK:token-exhausted": "Start a new conversation and send the text there.",
    "BLOCK:payload-changed": "Check the text again before sending.",
    "ASK:sensitive": "Read the de-identified text, then edit it or choose \"Send using the local model\"; a cloud send waits for a person.",
    "ASK:disagreement-empty-llm": "Read the text for names and details yourself, and edit it where one was missed.",
    "ASK:disagreement-few-persons": "Check the names in the text yourself, and edit it where one was missed.",
    "ASK:quasi-identifier": "Edit the text so the detail no longer singles someone out, or let a person check it.",
    "ASK:injection-signal": "Check that the instruction-like words are meant, and edit the text if they are not.",
    "ASK:ambiguous-entity": "Check the text yourself, and edit it where a word could point to a person.",
    "ASK:typed-indirect": _FINDINGS,
    "ASK:known-miss-hit": _FINDINGS,
    "ASK:known-miss-stale": _FINDINGS,
    "BLOCK:known-miss-unreadable": (
        "Tell the maintainer, who can check the known-miss register file; nothing is released until "
        "then."
    ),
    "ASK:known-miss-deadline": _FINDINGS,
    "RESTORE:unknown-token": _RESTORE,
    "RESTORE:dropped-token": (
        "Check the answer for anything it left out, and ask again in a new conversation if that matters."
    ),
    "RESTORE:invented-token": _RESTORE,
    "RESTORE:mangled-token": "Read the answer as usual: the changed placeholder was matched to its original.",
    "RESTORE:ambiguous-token": _RESTORE,
    # Cloud failures (the job was refused; nothing more is sent for it).
    "CREDENTIAL_UNAVAILABLE": (
        "Ask the maintainer to put the cloud key in the environment variable that [cloud] api_key_env names and "
        "restart the gate; then start the work again in a new conversation."
    ),
    "CREDENTIAL_IN_PAYLOAD": (
        "Remove the key from your text, start the work again in a new conversation, and tell the maintainer to "
        "replace the key."
    ),
    "CLOUD_HTTP": _CLOUD_RETRY,
    "CLOUD_TRANSPORT": (
        "Check this computer's network connection, then start the work again in a new conversation. The approval is used "
        "up even if nothing reached the cloud service: the new job needs its own."
    ),
    "CLOUD_PROTOCOL": _CLOUD_RETRY,
    "CLOUD_REFUSED": (
        "Rephrase the request and start again in a new conversation, or choose \"Send using the local model\"."
    ),
    "CLOUD_RESPONSE_BOUND": "Ask for a shorter answer in a new conversation, or choose \"Send using the local model\".",
    "CLOUD_EVENT_BOUND": _CLOUD_RETRY,
    "CLOUD_RELEASE_LOCK": _NEW_CONVERSATION,
    "CAPTURE_UNAVAILABLE": (
        "Tell the maintainer that the gate's capture folder cannot be written; then start the work again in a new "
        "conversation."
    ),
    "UNSUPPORTED_REQUEST": "Send plain text without tools or attachments, in a new conversation.",
    "UNSUPPORTED_TOOL": "Ask without that tool, in a new conversation.",
    "INVALID_JOB_ID": _NEW_CONVERSATION,
    "OUTBOUND_MESSAGES_MISMATCH": _NEW_CONVERSATION,
    # Stage failure kinds (the self-test's detail).
    "stage-failed": "Run the detector self-test again; if it fails again, tell the maintainer.",
    "stage-failed:not-enough-memory": (
        "Close programs that use the GPU or memory (another gate, games, video, a browser using the GPU), then run "
        "the self-test again."
    ),
    "stage-failed:gpu-probe": "Run the self-test again; if it keeps failing, check the GPU driver.",
    "stage-failed:target-unavailable": (
        "Check that the engine and the model files are in place (`themis runtime --config` with your configuration "
        "file and the word list), then run the self-test again."
    ),
    "stage-failed:typed-configuration": "Ask the maintainer to set [typed] model_role to a model in the catalogue.",
    "stage-failed:runtime": (
        "Tell the maintainer: the engine's own files (DLLs, the GPU runtime) or a part of a split model may be "
        "missing."
    ),
    "stage-failed:transport": "Run the self-test again.",
    "stage-failed:os": "Run the self-test again; if it keeps failing, tell the maintainer.",
    "stage-failed:out-of-memory": "Close programs that use the GPU or memory, then run the self-test again.",
    "stage-timeout": "Run the self-test again when the computer is idle.",
    # 0.6.1 review M2: codes the page shows that had no next step.
    "TRIPWIRE_ENABLED_ALIAS": (
        "Ask the maintainer to replace [tripwire] enabled with before_human = true or after_human = true, whichever "
        "placement is meant, and restart the gate."
    ),
    "TRIPWIRE_UNREPLACED": (
        "Operator: settle the point (\"Not personal: leave it\", \"Replace it\" or \"Stop the document\") before "
        "approving; requester: wait for that."
    ),
    "REPLACED_BY_GATE": _POINT_RECORD,
    "REPLACED_BY_TRIPWIRE": _POINT_RECORD,
    "ocr-unavailable": (
        "Nothing is needed for plain text; to read scanned pages and pictures, the maintainer installs the OCR extra "
        "(`pip install -e \".[ocr]\"`) and restarts the gate."
    ),
    "ocr-models-missing": (
        "Ask the maintainer to reinstall the OCR extra (`pip install -e \".[ocr]\"`), which brings the model files, and "
        "restart the gate."
    ),
    "ocr-models-changed": (
        "Ask the maintainer to reinstall the pinned OCR package version (`pip install -e \".[ocr]\"`) and restart the "
        "gate; changed model files are never used."
    ),
}
POLICY = {
    "STAGE_FAILED": "A required detection stage failed.",
    "STAGE_TIMEOUT": "A required detection stage timed out.",
    "MALFORMED_OUTPUT": "Required detector output is malformed.",
    "INCOMPLETE_OUTPUT": "Required detector output is incomplete.",
    "UNMATCHED_LLM_VALUES": "A local finder reported several values that are not in the text word for word. Check the de-identified text before sending.",
    "STAGE_MISSING": "A required detection stage is missing.",
    "SECRET": "A secret finding blocks release.",
    "SENSITIVE": "Sensitive information requires confirmation and review.",
    "DISAGREEMENT_EMPTY_LLM": "The finders returned no findings despite contrary tracer evidence.",
    "DISAGREEMENT_FEW_PERSONS": "The finders found substantially fewer people than the tracer.",
    "QUASI_ID": "A detail that can single someone out without naming them (a quasi-identifier) requires confirmation and review.",
    "INJECTION_SIGNAL": "Possible instruction injection requires confirmation and review.",
    "KNOWN_MISS_HIT": "The de-identified text matches an entry in the known-miss register; check the finding before confirming.",
    "KNOWN_MISS_STALE": "An imported known-miss snapshot is older than the configured limit; the job needs a human check.",
    "KNOWN_MISS_UNREADABLE": "The known-miss register could not be read; release is blocked.",
    "KNOWN_MISS_DEADLINE": "The known-miss sweep did not finish within its deadline; a person checks the text before it is sent.",
    "TYPED_INDIRECT": "A sentence no detector flagged may reveal a sensitive fact about a person; check it before confirming.",
}


# Operator review: one plain-English line per held point, from the hold reason and a label. Fixed text only; the
# point's value is never part of it.
TOPICS = {
    "HEALTH": "someone's health", "DISABILITY": "someone's disability",
    "INDIGENOUS": "whether someone is Aboriginal or Torres Strait Islander",
    "SEXUALITY": "someone's sexuality", "RELIGION": "someone's religion",
    "CRIMINAL": "someone's criminal record or offending", "FAMILY_VIOLENCE": "family violence involving someone",
    "ETHNICITY": "someone's ethnicity", "UNION": "someone's trade union membership",
}
VALUE_KINDS = {
    "PERSON": "a name", "EMAIL": "an email address", "PHONE": "a phone number", "ADDRESS": "an address",
    "DATE_OF_BIRTH": "a date of birth", "OTHER_DATE": "a date", "URL_PERSONAL": "a personal web address",
    "USERNAME": "a username", "QUASI_ID": "a detail that could single someone out",
    "PAYMENT_CARD": "a payment card number", "BANK_ACCOUNT": "a bank account number",
}
POINT_REASONS = {
    "ASK:quasi-identifier": "a detail that could single someone out without naming them",
    "ASK:disagreement-few-persons": (
        "the detectors disagreed on whether this is a name (one found far more people than the others)"
    ),
    "ASK:injection-signal": "words that look like instructions to the AI model",
    "ASK:typed-indirect": "a sentence that may reveal a sensitive fact about someone",
    "ASK:unmatched-llm-values": (
        "a finder reported values that are not in the text word for word: read the whole text"
    ),
    "ASK:known-miss-hit": "the text matches an entry in the known-miss register",
    "TRIPWIRE_UNREPLACED": (
        "a short or common-word name the cloud trip-wire flagged; the gate never replaces such a word by itself, "
        "so you decide"
    ),
    "ASK:known-miss-stale": "the known-miss register snapshot is out of date: read the whole text",
    "ASK:known-miss-deadline": "the known-miss check did not finish in time: read the whole text",
    "ASK:ambiguous-entity": "the gate could not tell which person or thing this refers to",
}


def value_kind(label):
    if label in TOPICS:
        return "a statement about " + TOPICS[label]
    if label in VALUE_KINDS:
        return VALUE_KINDS[label]
    return "an identifier" if label else "personal information"


def point_reason(reason, label):
    """The one-line reason shown beside a highlighted point (category and why), from fixed text only."""
    if reason == "ASK:sensitive":
        return "a statement about " + TOPICS.get(label, "a sensitive matter concerning someone")
    if reason == "ASK:disagreement-empty-llm":
        return "the detectors disagreed on whether this is " + VALUE_KINDS.get(label, "personal information")
    if reason == GATE_REASON:
        return value_kind(label) + ", replaced by the gate"
    if reason == TRIPWIRE_REASON:
        return value_kind(label) + ", replaced by the cloud trip-wire's correction loop"
    if reason in POINT_REASONS:
        return POINT_REASONS[reason]
    item = next((code for code in ReasonCode if code.value == reason), None)
    return POLICY.get(item.name, "a technical hold") if item is not None else "a technical hold"


def catalogue():
    from themis_shield.catalogues.gate import TRIPWIRE_ALIAS_NOTICE, TRIPWIRE_ALIAS_TEXT
    result = {
        **FIXED, **CLOUD, **STAGE_FAILURES, **OCR, **REASONS, **STAGE_REASONS, **GATE_RECORD_REASONS,
        **REVIEW_REASONS, TRIPWIRE_ALIAS_NOTICE: TRIPWIRE_ALIAS_TEXT,
    }
    result.update({
        PII_FOUND: "Tier-1 personal findings require both finder tiers.",
        DOCUMENT_SENSITIVE: "The document sensitivity score requires both finder tiers.",
        LONG_TEXT: "The text length requires both finder tiers.",
        ATTACHMENT: "Attachments require both finder tiers.",
        INJECTION_SIGNAL: "Possible instruction injection requires both finder tiers.",
        THOROUGH: "A thorough check requires both finder tiers.",
    })
    for item in RouteReasonCode:
        result[item.value] = FIXED[item.name]
    for item in ReasonCode:
        # Every installed enum member gets readable text. Named technical
        # reasons have explicit explanations, including BLOCK:/ASK: values.
        result[item.value] = POLICY.get(item.name) or PLAIN_POLICY.get(
            item.name, "Technical policy reason: " + item.name.replace("_", " ").lower() + ".",
        )
    for code in MARKING_REASONS:
        result.setdefault(code, FIXED.get(code, code.replace("_", " ").capitalize() + "."))
    for code in HELD_CODES:
        result[code] = result[code] + " " + HELD[code]
    return result


def next_steps():
    """One plain sentence per catalogue code: what the person can do (0.6.1). Fixed text only, value-free."""
    return dict(NEXT_STEPS)
