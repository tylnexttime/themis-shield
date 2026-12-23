import { api, request, streamChat, health, GateError } from "./api.js";
import {
  $, node, button, plain, date, numeric, duration, plural, badge, chip, counts, fields, table, row, markdown
} from "./render.js";
import { installReasons, why, reasonBlock } from "./reasons.js";
import { SETTINGS_META } from "./settings-meta.js";

const cleanURL = new URL(location.href);
if (cleanURL.searchParams.has("t")) {
  cleanURL.searchParams.delete("t");
  history.replaceState(null, "", cleanURL.pathname + cleanURL.search + cleanURL.hash);
}

/* One scrolling message column; findings are never inside the fixed composer. */
const findings = $("findings");
$("messages").append(findings);

const state = {
  ready: false, busy: false, reading: false, screen: "overview", settings: {},
  models: { local: [], cloud: [] }, turns: [], attachments: [], preview: null, retry: null,
  conversation: crypto.randomUUID(), localOnly: false, held: new Map(),
  calibrations: new Map(), stopped: false, controller: null,
  // GET /api/status: "pending" until asked, "ok" with the object, "missing" when this gate has no such route (404),
  // "error" when it answered something else. Nothing on the page is guessed when it is not "ok".
  status: null, statusSource: "pending", runtime: null, canary: null, health: null, jobs: null,
  queue: [], queueLabel: "", reviewJob: null, navigated: false
};
const idPath = id => encodeURIComponent(id);
const jobID = job => job?.job_id ?? job?.id;
const markingClass = marking => typeof marking === "string" ? marking : marking?.class || "Not supplied";
// The server enforces the marking policy; this client-side check is a conservative belt over it.
const mandatoryLocal = marking => marking?.local_only === true
  || /\b(RESTRICTED|SECRET|TOP[_ ]SECRET)\b/i.test(markingClass(marking));
const unexpired = value => !value || Number.isFinite(Date.parse(value)) && Date.parse(value) > Date.now();
const approved = job => job?.stage1 === "approved" && job?.package === "ready" && job?.stage2 === "approved" && unexpired(job.expiry);
const terminalJob = job => /refused|withdrawn|expired|completed/i.test(job?.status || "") ||
  job?.stage1 === "refused" || job?.stage2 === "refused" || job?.package === "failed" || !unexpired(job?.expiry);
const localFits = model => model.available === true && model.variants?.some(variant => variant.fits_now === true);
const isOperator = () => state.statusSource === "ok" && state.status?.role === "operator";
// False once the gate itself has refused this browser the Operator's queue for want of the Operator's credential:
// from then on the page does not ask again and says so calmly, in place of the refusal banner. The gate decides
// this, never the page's own reading of the role.
const holdsOperator = () => !state.requesterOnly;
const REQUESTER_ONLY = "This browser holds the requester's session only. The queue and the review belong to the " +
  "Operator: open the Operator's page by running themis serve --open-operator while the gate runs.";
const NOT_FROM_GATE = "Not available from this version of the gate.";
function listResponse(data, key) {
  if (Array.isArray(data)) return data;
  if (Array.isArray(data?.[key])) return data[key];
  throw new GateError(`The ${key} list is incomplete.`);
}
/* The error banner. A refusal that carries the gate's reason code shows it through the same reason block as the rest
   of the page (review M1): the plain text, "What to do", and the code small. */
function fail(error) {
  if (error?.name === "AbortError") return;
  const banner = $("error");
  if (typeof error?.code === "string" && error.code) {
    banner.replaceChildren(node("p", error.lead || "The gate refused the request.", "error-lead"), reasonBlock(error.code));
  } else banner.replaceChildren(node("p", error?.message || "The local action failed. Nothing further was sent.", "error-lead"));
  banner.hidden = false;
}
function notice(text) { $("notice").textContent = text; }
async function action(work) {
  $("error").hidden = true;
  $("error").replaceChildren();
  try { return await work(); } catch (error) { fail(error); return null; }
}
/* Background refreshes never raise the error banner; the screen they feed says "not available" instead. */
async function quietly(work) { try { return await work(); } catch { return null; } }

/* ------------------------------------------------------------------------------------------ plain words --- */
const STATUS_WORDS = {
  "Logged": ["Recorded: checks running or waiting", ""],
  "Auto-Allowed-Local": ["Allowed to answer on this computer", "ok"],
  "Awaiting-Operator": ["Held: waiting for the Operator", "held"],
  "Escalated-Review": ["Referred to the review board (outside this page)", "held"],
  "Approved": ["Approved: ready to send", "ok"],
  "Refused": ["Refused: nothing sent", "stop"],
  "Expired": ["Approval expired: nothing sent", "stop"],
  "Withdrawn": ["Withdrawn: nothing sent", ""],
  "Completed": ["Completed", "ok"],
  "Held-Offline": ["Held: the register was unavailable", "held"]
};
function statusChip(status) {
  const [words, tone] = STATUS_WORDS[status] || [status || "Unknown status", ""];
  const box = node("span", null, "actions");
  box.append(chip(words, tone));
  if (status && STATUS_WORDS[status]) box.append(node("span", status, "hint code"));
  return box;
}
const STEP_WORDS = { requested: "waiting", pending: "waiting", approved: "approved", refused: "refused" };
const PACKAGE_WORDS = { building: "being built", ready: "built", failed: "could not be built" };
const JOB_WORDS = { fast: "Fast finder", thorough: "Thorough finder" };
const SLOT_JOBS = { "gemma4-e4b": "Fast finder", "gemma4-26b-a4b": "Thorough finder" };
// The closed list the gate sends (web/detection.py DETECTION_STAGES); any other value is shown as its code.
const STAGE_WORDS = {
  detecting: "Checking a text", "self-test": "Running the detector self-test",
  overrun: "Still checking, past the time allowed: the result will be refused"
};
const DECISIONS = {
  RELEASE: ["No problems found", "ok", null],  // the sentence depends on the configuration: releaseWords()
  ASK: ["A person must look first", "held", "Edit the text and check it again, or choose \"Send using the local model\". A cloud send waits until a person confirms the finished package."],
  BLOCK: ["Cannot go to the cloud", "stop", "Choose \"Send using the local model\" where it is offered, or remove the cause and check again. There is no override."]
};
const ROUTE_WORDS = {
  local: "Answered on this computer", "cloud-tokenised": "Sent to the cloud with placeholders",
  held: "Held: waiting for a person", blocked: "Blocked: nothing sent"
};
/* What has left this computer while a job waits (review H1). The cloud trip-wire's before_human mode reads the
   de-identified package BEFORE any person confirms or approves it; its after_human mode reads the approved package
   just before the task. The page says "nothing was sent" only when the gate reports a configuration in which that is
   true; when it cannot tell, it uses the wording that is true in every configuration. */
const HELD_MEANS = "Held means waiting for a person. Nothing was removed and nothing was sent.";
const HELD_TRIPWIRE_BEFORE = "Held means waiting for a person. The de-identified text has already been read by the cloud double-check (trip-wire); nothing else was sent.";
const HELD_TRIPWIRE_AFTER = "Held means waiting for a person. Nothing was sent to the cloud answer model; a job the cloud double-check (trip-wire) sent back after approval has already been read by it.";
const HELD_ANY = "Held means waiting for a person. Nothing has been sent to the cloud answer model; where the cloud double-check (trip-wire) runs before the person, it has already read the de-identified text.";
const RELEASE_OPERATOR = "An Operator still approves every cloud send before anything leaves this computer.";
const RELEASE_OPERATOR_TRIPWIRE = "An Operator still approves every send to the cloud answer model. Before that approval the cloud double-check (trip-wire) reads the de-identified text; nothing else leaves this computer first.";
const RELEASE_PILOT = "Test mode is on: the gate may approve a routine cloud job by itself, with no person.";
const RELEASE_ANY = "Nothing is sent to the cloud answer model until the job is approved. Where the cloud double-check (trip-wire) runs before the person, it reads the de-identified text first.";
/* The trip-wire's two modes from the configuration file as loaded ([tripwire]; catalogues.gate.settings): with
   before_human or after_human written, those decide; with neither, the deprecated `enabled` means before_human.
   null when the gate did not supply its configuration. */
function tripwireModes() {
  if (state.statusSource !== "ok" || unavailable("config")) return null;
  const tables = state.status.config.tables;
  if (!tables || typeof tables !== "object") return null;
  const trip = tables.tripwire;
  if (Array.isArray(state.status.notices) && state.status.notices.includes("TRIPWIRE_ENABLED_ALIAS")) return { before: true, after: false };
  if (trip === undefined) return { before: false, after: false };
  if (!trip || typeof trip !== "object") return null;
  if ("before_human" in trip || "after_human" in trip) return { before: trip.before_human === true, after: trip.after_human === true };
  return { before: trip.enabled === true, after: false };
}
/* The test mode that approves by itself: from /api/settings; null when the gate did not say. */
function pilotSetting() {
  const value = state.settings?.pilot_fixture_enabled;
  return typeof value === "boolean" ? value : null;
}
function heldMeans({ local = false } = {}) {
  if (local) return HELD_MEANS;  // the trip-wire never runs for local-only work
  const modes = tripwireModes();
  if (!modes) return HELD_ANY;
  if (modes.before) return HELD_TRIPWIRE_BEFORE;
  if (modes.after) return HELD_TRIPWIRE_AFTER;
  return HELD_MEANS;
}
function releaseWords() {
  const pilot = pilotSetting(), modes = tripwireModes();
  if (pilot === true) {
    if (modes && !modes.before) return RELEASE_PILOT;
    return `${RELEASE_PILOT} ${modes ? "Before that, the cloud double-check (trip-wire) reads the de-identified text." : "Where the cloud double-check (trip-wire) runs before the person, it reads the de-identified text first."}`;
  }
  if (pilot === null || !modes) return RELEASE_ANY;
  return modes.before ? RELEASE_OPERATOR_TRIPWIRE : RELEASE_OPERATOR;
}
/* A held reason's catalogue text without its own "Waiting for a person: ..." sentence, where the page says what held
   means itself (said once, not twice). */
function withoutHeldSentence(code) {
  const text = why(code), at = text.indexOf(" Waiting for a person:");
  return at > 0 ? text.slice(0, at) : text;
}
function finderName(slot) { return SLOT_JOBS[slot] || slot; }

/* ------------------------------------------------------------------------------------------- status ---- */
async function loadStatus() {
  const controller = new AbortController(), timer = setTimeout(() => controller.abort(), 8000);
  try {
    const data = await api("/api/status", { signal: controller.signal });
    if (!data || typeof data !== "object" || Array.isArray(data)) throw new GateError("Incomplete status.");
    state.status = data; state.statusSource = "ok";
  } catch (error) {
    state.status = null;
    state.statusSource = error?.status === 404 ? "missing" : "error";
  } finally { clearTimeout(timer); }
}
const unavailable = key => state.statusSource !== "ok" || state.status?.[key] == null
  || (Array.isArray(state.status?.unavailable) && state.status.unavailable.includes(key));
function notAvailable(key) {
  if (state.statusSource === "missing") return NOT_FROM_GATE;
  if (state.statusSource !== "ok") return "Not available: the gate did not answer the status request.";
  return `Not available: the gate could not say (${key}).`;
}
function renderRole() {
  const title = $("role-title"), session = $("role-session");
  if (state.statusSource !== "ok" || !["client", "operator"].includes(state.status?.role)) {
    title.textContent = "Your role: not available";
    session.textContent = state.statusSource === "missing"
      ? "This version of the gate does not say which role this browser holds."
      : "The gate did not say which role this browser holds.";
    return;
  }
  // Review M3: the one-browser flow (--open, then --open-operator) leaves both cookies; the gate then names the client
  // first (role) and lists both (roles). Say so: the requester's actions and the Operator's screens both work here.
  const roles = Array.isArray(state.status.roles) ? state.status.roles : [state.status.role];
  const both = roles.includes("client") && roles.includes("operator");
  title.textContent = both ? "This browser holds both the requester's and the Operator's session"
    : state.status.role === "operator" ? "You are the Operator" : "You are the requester";
  const ends = state.status.session_expires_at, whose = both ? "The requester's session" : "Session";
  const tail = both ? " The Operator's session end is not shown." : "";
  if (ends === null) session.textContent = (both ? "The requester is signed in with a token: no session end." : "Signed in with a token: no session end.") + tail;
  else if (typeof ends === "string" && Number.isFinite(Date.parse(ends))) {
    const left = duration((Date.parse(ends) - Date.now()) / 1000);
    session.textContent = (left ? `${whose} ends ${date(ends)} (in ${left}).` : `${whose} ended ${date(ends)}. Open the page again through the launcher.`) + tail;
  } else session.textContent = `${whose} end: not available.${tail}`;
}
function applyRole() {
  for (const element of document.querySelectorAll(".operator-only")) element.hidden = !isOperator();
  $("canary-run").hidden = isOperator();
  setBusy(state.busy, $("composer-status").textContent);  // the requester's controls follow the role
}

/* ---------------------------------------------------------------------------------------- overview ---- */
async function loadJobCounts() {
  state.jobs = listResponse(await api("/api/jobs"), "jobs");
  updateCounts();
}
function updateCounts() {
  const jobs = state.jobs || [];
  const held = jobs.filter(job => ["Awaiting-Operator", "Escalated-Review", "Held-Offline"].includes(job.status)).length;
  $("jobs-count").textContent = `${held} held`; $("jobs-count").hidden = !held;
  const waiting = state.queue.length;
  $("queue-count").textContent = `${waiting} waiting`; $("queue-count").hidden = !waiting || !operatorEnabled();
}
async function loadHealth() {
  try { state.health = await health(); } catch { state.health = { status: 0, body: null }; }
}
function renderOverview() {
  const jobs = state.jobs;
  const by = status => (jobs || []).filter(job => job.status === status).length;
  if (!jobs) {
    $("ov-waiting").textContent = "?";
    $("ov-waiting-hint").textContent = "The job list could not be read.";
    $("ov-ready").textContent = "?";
  } else {
    const operator = by("Awaiting-Operator"), board = by("Escalated-Review"), offline = by("Held-Offline");
    $("ov-waiting").textContent = String(operator + board);
    const parts = [`${operator} for the Operator`, `${board} for the review board`];
    if (offline) parts.push(`${offline} held because the register was unavailable`);
    $("ov-waiting-hint").textContent = `${parts.join(", ")}. ${heldMeans()}`;
    $("ov-ready").textContent = String(jobs.filter(approved).length);
  }
  renderHealth(); renderSelfTest(); renderMachine(); renderGate();
}
function renderHealth() {
  const box = $("ov-health"), result = state.health;
  if (!result) { box.replaceChildren(node("p", "Checking…", "hint")); return; }
  if (!result.body) {
    box.replaceChildren(chip("Not available"), node("p", result.status === 401
      ? "Only the requester's session can read the gate's health; the Operator's cannot."
      : "The gate did not answer the health check.", "hint"));
    return;
  }
  const body = result.body, ok = body.gate === "ok";
  const parts = node("p", `Register: ${body.register === "ok" ? "working" : "unavailable"}. Vault: ${body.vault === "ok" ? "working" : "unavailable"}.`, "hint");
  box.replaceChildren(chip(ok ? "Working" : "Unavailable", ok ? "ok" : "stop"), parts);
  if (!ok) box.append(node("p", "Nothing can be sent while the gate is unavailable. Restart the gate; tell the maintainer if it stays.", "hint"));
}
function renderSelfTest() {
  const box = $("ov-selftest"), data = state.canary;
  if (!data) { box.replaceChildren(chip("Not available"), node("p", "The self-test state could not be read.", "hint")); return; }
  if (!data.enabled) {
    box.replaceChildren(chip("Switched off"), node("p", "The detector self-test is switched off in the configuration: a silently broken detector would not be noticed.", "hint"));
    return;
  }
  const detectors = Object.values(data.detectors || {});
  const failing = detectors.filter(item => item.status === "fail").map(item => finderName(item.detector));
  const checked = detectors.map(item => Date.parse(item.checked_utc)).filter(Number.isFinite);
  const last = checked.length ? date(new Date(Math.max(...checked)).toISOString()) : null;
  const [label, tone, text] = data.state === "healthy"
    ? ["Healthy", "ok", `Every detector (${detectors.length}) passed its last self-test${last ? `, last at ${last}` : ""}.`]
    : data.state === "degraded"
      ? ["Failing", "stop", `Failing: ${failing.join(", ") || "a detector"}. Cloud sending is blocked; local work still runs.`]
      : ["Not yet run", "held", "Not every detector has been tested yet. Cloud sending waits for it; local work still runs."];
  box.replaceChildren(chip(label, tone), node("p", text, "hint"));
  if (!isOperator() && data.state !== "healthy") box.append(button("Run the self-test now", () => action(runCanary)));
}
function finderRow(job, finders, loaded) {
  const finder = finders?.find(item => item.job === job);
  const name = JOB_WORDS[job];
  if (!finder) {
    return row(name, state.statusSource === "ok" && Array.isArray(state.status.finders)
      ? "The gate did not name a model for this job." : `Model: ${notAvailable("finders").toLowerCase()}`);
  }
  const model = finder.display_name || finder.model_id || "not named";
  const hint = `${model}${finder.prompt ? `, prompt ${finder.prompt}` : ""}.` +
    (job === "thorough" ? " Runs when a document needs a second look." : "");
  const isLoaded = loaded.includes(finder.model_id) || loaded.includes(finder.slot);
  return row(name, hint, state.runtime ? chip(isLoaded ? "Loaded" : "Not loaded", isLoaded ? "ok" : "") : null);
}
function renderMachine() {
  const box = $("ov-machine"), runtime = state.runtime, loaded = runtime?.loaded_models || [];
  const finders = state.statusSource === "ok" && Array.isArray(state.status.finders) ? state.status.finders : null;
  box.replaceChildren(finderRow("fast", finders, loaded), finderRow("thorough", finders, loaded));
  if (!runtime) box.append(row("Memory", "Not available: the gate's runtime view could not be read."));
  else {
    const r = runtime.resources || {};
    const memory = runtime.resource_error
      ? `The memory reading failed (${plain(runtime.resource_error)}).`
      : `${numeric(r.ram_available_gb, " GB")} of ${numeric(r.ram_total_gb, " GB")} memory free. ` +
        `Graphics memory: ${numeric(r.vram_free_gb, " GB")} of ${numeric(r.vram_total_gb, " GB")} free.`;
    box.append(row("Memory", memory));
    const queue = Array.isArray(runtime.queue) ? runtime.queue.length : runtime.queue;
    const busy = runtime.loading || runtime.inference_active;
    box.append(row("Local models now",
      `Loaded: ${loaded.join(", ") || "none"}. ${runtime.loading ? "Loading a model. " : ""}` +
      `${Number.isFinite(queue) ? `${queue} request${queue === 1 ? "" : "s"} waiting.` : ""}` +
      (runtime.status ? ` Last state: ${plain(runtime.status)}.` : ""),
      chip(busy ? "Busy" : "Idle", busy ? "held" : "")));
  }
  const ocr = state.status?.ocr;
  if (unavailable("ocr") || !ocr) box.append(row("Reading text in pictures (OCR)", notAvailable("ocr")));
  else if (!ocr.available) {
    const reason = node("div"); reason.append(node("p", "Not available on this computer.", "hint"));
    if (ocr.reason) reason.append(reasonBlock(ocr.reason));
    box.append(row("Reading text in pictures (OCR)", reason, chip("Off", "held")));
  } else {
    box.append(row("Reading text in pictures (OCR)",
      `Setting: ${plain(ocr.setting)}. The gate itself would use the ${plain(ocr.gate_process).toUpperCase()}; ` +
      `scanned PDFs are read in a separate, memory-limited process on the ${plain(ocr.pdf_child).toUpperCase()}.`,
      chip(plain(ocr.gate_process).toUpperCase(), "info")));
  }
  const detection = state.status?.detection;
  if (unavailable("detection") || !detection) box.append(row("Check in progress", notAvailable("detection")));
  else box.append(row("Check in progress", detectionText(detection), chip(detection.active ? "Busy" : "Idle", detection.active ? "held" : "")));
}
function detectionText(detection) {
  if (!detection.active) return detection.waiting ? `No check running; ${detection.waiting} waiting.` : "No check running.";
  const stage = detection.stage ? STAGE_WORDS[detection.stage] || `Step: ${detection.stage}` : "Starting";
  const spent = duration(detection.elapsed_seconds), limit = duration(detection.deadline_seconds);
  return `${stage}. ${spent || "Time not supplied"}${limit ? ` of the ${limit} allowed` : ""}.` +
    (detection.waiting ? ` ${detection.waiting} more waiting behind it.` : "");
}
function renderGate() {
  const box = $("ov-gate"), status = state.status;
  if (state.statusSource !== "ok") {
    box.replaceChildren(row("Version, configuration and stores", NOT_FROM_GATE + " The Models and Settings screens show what this gate does supply."));
    return;
  }
  box.replaceChildren(row("Version", status.version ? `themis-shield ${plain(status.version)}` : "Not supplied",
    chip(status.synthetic_only === true ? "Invented data only" : "Synthetic flag not supplied", status.synthetic_only === true ? "held" : "")));
  const config = status.config;
  box.append(row("Configuration file", config
    ? `${plain(config.path)}, loaded ${date(config.loaded_at)}. The file as loaded is on the Settings screen, read only.`
    : notAvailable("config")));
  const notices = Array.isArray(status.notices) ? status.notices : [];
  if (notices.length) {
    const list = node("div"); list.append(reasonBlock(notices));
    box.append(row(`Start-up notices (${notices.length})`, list, chip("Notice", "held")));
  } else box.append(row("Start-up notices", "None."));
  // Review L5: the server names an unavailable store with a dotted name (stores.vault) and says "enabled": false for a
  // catalogue that is switched off; both are said plainly, never "not supplied entries".
  const stores = status.stores;
  if (!stores || typeof stores !== "object") box.append(row("Stores", notAvailable("stores")));
  else {
    const gone = name => stores[name] == null || (Array.isArray(status.unavailable) && status.unavailable.includes(`stores.${name}`));
    const vault = stores.vault, miss = stores.known_miss, fp = stores.false_positives;
    const age = duration(miss?.snapshot_age_seconds);
    const vaultText = gone("vault") ? "Vault: not available" : `Vault: ${numeric(vault.conversations)} conversations, ${numeric(vault.mappings)} placeholders`;
    const missText = gone("known_miss") ? "Previously missed details: not available"
      : miss.enabled === false ? "Previously missed details: off"
        : `Previously missed details: ${numeric(miss.entries)} entries${age ? `, snapshot ${age} old` : ""}`;
    const fpText = gone("false_positives") ? "Accepted false positives: not available"
      : fp.enabled === false ? "Accepted false positives: off" : `Accepted false positives: ${numeric(fp.entries)}`;
    box.append(row("Stores", `${vaultText}. ${missText}. ${fpText}. Counts only; no value is ever shown.`));
  }
  const missing = Array.isArray(status.unavailable) ? status.unavailable : [];
  if (missing.length) box.append(row("Not available from this gate", missing.map(plain).join(", ")));
}

/* ------------------------------------------------------------------------------------------- chat ---- */
function setBusy(value, text = "") {
  state.busy = value;
  $("composer-status").textContent = text;
  // Review L4: in the Operator's session the gate refuses the requester's actions (401), so they are not offered.
  const disabled = !state.ready || value || state.reading || !!state.retry || isOperator();
  for (const id of ["prompt", "files", "check"]) $(id).disabled = disabled;
  $("chat-local").disabled = !state.ready || value || state.reading || isOperator();
  $("chat-cloud").disabled = !state.ready || value || state.reading || state.localOnly || isOperator();
  $("handover-build").disabled = isOperator();
  $("new-chat").disabled = value || state.reading;
  $("discard-preview").disabled = value;
  for (const control of $("attachments").querySelectorAll("button")) control.disabled = disabled;
  for (const control of findings.querySelectorAll("button")) control.disabled = value;
}
function invalidate() {
  state.preview = null;
  findings.hidden = true;
  findings.replaceChildren();
  $("discard-preview").hidden = !state.retry;
}
/* Progress of a check: the gate's own stage and time when it reports them (GET /api/status), otherwise only the
   time this page has waited, said plainly. */
const progress = { timer: null, started: 0, kind: "", detection: undefined, polling: false, ticks: 0 };
function startProgress(kind) {
  stopProgress();
  Object.assign(progress, { started: Date.now(), kind, detection: undefined, ticks: 0 });
  $("check-progress").hidden = false;
  renderProgress();
  progress.timer = setInterval(() => {
    progress.ticks++;
    if (state.statusSource === "ok" && progress.ticks % 2 === 1) pollProgress();
    renderProgress();
  }, 1000);
}
function stopProgress() {
  clearInterval(progress.timer); progress.timer = null;
  $("check-progress").hidden = true; $("check-progress").replaceChildren();
}
async function pollProgress() {
  if (progress.polling) return;
  progress.polling = true;
  try { const data = await api("/api/status"); progress.detection = data?.detection ?? null; }
  catch { progress.detection = null; }
  finally { progress.polling = false; }
}
function renderProgress() {
  if (!progress.timer && progress.ticks) return;
  const box = $("check-progress"), waited = duration((Date.now() - progress.started) / 1000) || "0 s";
  const detection = progress.detection;
  box.replaceChildren(node("p", progress.kind === "recheck"
    ? "Checking the same text again before sending, on this computer."
    : "Checking on this computer. Nothing leaves this computer during the check.", ""));
  // Review L6: the gate reports its own detection, whoever started it (this page, another tab, a coding assistant);
  // so the step shown is the gate's current check, and the others wait behind it.
  if (detection?.active) box.append(node("p", "The gate's current check, which may be another request's while this one waits:", "hint"));
  if (detection?.active) {
    const bar = node("progress");
    if (Number.isFinite(detection.deadline_seconds) && detection.deadline_seconds > 0 && Number.isFinite(detection.elapsed_seconds)) {
      bar.max = detection.deadline_seconds; bar.value = Math.min(detection.elapsed_seconds, detection.deadline_seconds);
    }
    bar.setAttribute("aria-label", "Time used of the gate's limit for one check");
    box.append(node("p", detectionText(detection)), bar);
  } else if (state.statusSource === "ok" && detection && !detection.active) {
    box.append(node("p", "The gate reports no check running yet: this one is starting or about to finish.", "hint"));
  } else {
    box.append(node("p", state.statusSource === "ok"
      ? "The gate did not report the step it is on."
      : "Step-by-step progress is not available from this version of the gate. A first check can take several minutes while a model loads; the gate stops a check at its time limit (600 seconds unless changed at start).", "hint"));
  }
  box.append(node("p", `Waited so far: ${waited}.`, "hint"));
}
function makeSnapshot() {
  const current = { role: "user", text: $("prompt").value, attachments: state.attachments.map(file => ({ ...file })) };
  if (!current.text.trim() && !current.attachments.length) throw new GateError("Enter a synthetic message or attach supported text.");
  const turns = [...state.turns.map(turn => ({
    role: turn.role, text: turn.text, attachments: (turn.attachments || []).map(file => ({ ...file }))
  })), current];
  const messages = turns.map(turn => ({ role: turn.role, content: turn.text }));
  if (JSON.stringify(messages).length > 6 * 1024 * 1024) throw new GateError("The complete conversation is too large. Do not split work to evade major-job review.");
  return {
    turns, messages, current,
    previewText: turns.map(turn => `[${turn.role}]\n${turn.text}`).join("\n\n"),
    previewAttachments: turns.flatMap(turn => turn.attachments),
    models: { local: $("chat-local").value, cloud: $("chat-cloud").value },
    conversation: state.conversation, localOnly: state.localOnly
  };
}
const previewBody = (snapshot, intent) => ({ text: snapshot.previewText, attachments: snapshot.previewAttachments, intent });
function routeOptions(preview) {
  const input = preview.route_options;
  const rows = Array.isArray(input) ? input : Object.entries(input || {}).map(([route, reasons]) => ({ route, reasons }));
  return rows.map(item => typeof item === "string"
    ? { route: item, reasons: preview.route_reasons?.[item] || [] }
    : { route: item?.route ?? item?.option, reasons: item?.reasons ?? item?.reason ?? item?.reason_code ?? [] }
  ).filter(item => ["local", "cloud"].includes(item.route));
}
function validatePreview(preview) {
  if (!preview || typeof preview.preview_id !== "string" || !["RELEASE", "ASK", "BLOCK"].includes(preview.decision)
      || typeof preview.marking?.class !== "string" || !Array.isArray(preview.findings?.replacements)
      || !preview.findings?.counts_by_label || typeof preview.size?.routine !== "boolean"
      || !Number.isInteger(preview.size?.documents) || !Number.isInteger(preview.size?.words)
      || preview.size.documents < 0 || preview.size.words < 0
      || preview.decision !== "BLOCK" && !routeOptions(preview).length) throw new GateError("Incomplete preview. No send is available.");
  return preview;
}
const fingerprint = preview => JSON.stringify({
  marking: preview.marking, findings: preview.findings, size: preview.size, decision: preview.decision,
  reasons: preview.reasons, options: routeOptions(preview)
});
function tierTimes(tiers) {
  return ["1", "2", "3"].map((tier, index) => {
    const names = ["quick checks", "fast finder", "thorough finder"], item = tiers?.[tier];
    return !item ? `${names[index]}: not supplied` : item.ran === false ? `${names[index]}: not run`
      : `${names[index]} ${numeric(Number.isFinite(item.ms) ? item.ms / 1000 : null, " s")}`;
  }).join(" · ");
}
const pilotOn = () => state.settings.pilot_fixture_enabled === true;
function renderPreview(record, message = "") {
  const { value: preview, snapshot } = record;
  findings.replaceChildren(node("h2", "What the check found"));
  if (message) findings.append(node("p", message, "callout held"));
  const [words, tone, then] = DECISIONS[preview.decision];
  const outcome = node("div", null, "outcome");
  outcome.append(chip(words, tone), node("span", `Decision code ${preview.decision}`, "hint code"));
  findings.append(outcome, node("p", preview.decision === "RELEASE" ? releaseWords() : then));
  if (Array.isArray(preview.reasons) ? preview.reasons.length : preview.reasons) findings.append(reasonBlock(preview.reasons));
  findings.append(node("h3", `Protective marking: ${preview.marking.label || preview.marking.class}`), reasonBlock(preview.marking.reason_code));
  if (mandatoryLocal(preview.marking) || preview.marking.banner) findings.append(node("p",
    preview.marking.banner || `${preview.marking.label || preview.marking.class}: stays on your computer; local model only; slower`, "protected"));
  findings.append(node("h3", "Names and details found"), counts(preview.findings.counts_by_label),
    node("p", `${preview.findings.replacements.length} items will be replaced with placeholders before any cloud send. The originals stay in the vault on this computer.`),
    node("p", `Size: ${preview.size.routine ? "routine" : "major: the review board must decide"}, ` +
      `${plural(preview.size.documents, "document")}, ${plural(preview.size.words, "word")}. Routine size does not override other major flags.`, "hint"),
    node("p", `Time taken: ${tierTimes(preview.tiers)}`, "hint"));
  findings.append(node("h3", "Where it can go"));
  const options = node("ul", null, "route-list");
  for (const option of routeOptions(preview)) {
    const item = node("li");
    item.append(node("strong", option.route === "local" ? "On this computer (local model)" : "To the cloud, with names and details replaced"),
      reasonBlock(option.reasons));
    options.append(item);
  }
  findings.append(options);
  if (preview.documents?.length > 1) {
    const details = node("details"), summary = node("summary", "Per-document checks and stage status");
    details.append(summary);
    for (const document of preview.documents) details.append(node("p",
      `Document ${document.document}: ${document.decision} · ${tierTimes(document.tiers)} · ` +
      Object.entries(document.stage_status || {}).map(([stage, status]) => `${stage}: ${status.status}`).join("; ")));
    findings.append(details);
  }
  findings.append(node("p", "Nothing has left this computer. The check runs again just before sending; if anything changed, you are asked again.", "hint"));
  const controls = node("div", null, "actions");
  if (preview.decision !== "BLOCK") for (const option of routeOptions(preview)) {
    if (option.route === "cloud" && (snapshot.localOnly || mandatoryLocal(preview.marking))) continue;
    const model = snapshot.models[option.route];
    const eligible = option.route === "local" ? state.models.local.some(item => item.id === model && localFits(item))
      : state.models.cloud.some(item => item.id === model);
    controls.append(button(option.route === "local" ? "Send using the local model" : "Send to the cloud, de-identified",
      () => action(() => sendChecked(option.route)), { disabled: !eligible || state.busy, primary: true }));
  }
  else findings.append(node("p", "Blocked. Edit and check again; there is no override.", "protected"));
  findings.append(controls);
  if (preview.decision !== "BLOCK" && routeOptions(preview).some(option => option.route === "cloud")) findings.append(node("p",
    pilotSetting() === true ? "A cloud send is approved automatically in test mode when it is routine; otherwise it waits for the Operator."
      : pilotSetting() === false ? `A cloud send is held for the Operator first. ${heldMeans()}`
        : `A cloud send waits for its approval first. ${heldMeans()}`, "hint"));
  findings.hidden = false;
  $("discard-preview").hidden = false;
  findings.scrollIntoView({ block: "start" });
}
async function checkDraft() {
  if (!state.ready || state.busy || state.reading) return;
  setBusy(true, "Checking locally…");
  startProgress("check");
  try {
    const snapshot = state.retry?.snapshot || makeSnapshot();
    const intent = snapshot.localOnly ? "local" : state.retry?.intent || "auto";
    state.preview = { value: validatePreview(await api("/api/preview", {
      method: "POST", body: previewBody(snapshot, intent)
    })), snapshot, intent };
  } finally { stopProgress(); setBusy(false); }
  if (state.preview) { renderPreview(state.preview); notice("Findings ready. Review them before choosing where it goes."); }
  await loadCanary().catch(() => {});
}
function appendUser(turn, intent) {
  $("messages").querySelector(".empty")?.remove();
  const article = node("article", null, "message user"), header = node("header"), body = node("div");
  header.append(node("strong", "You"), badge("", `Asked for: ${intent === "local" ? "this computer" : "the cloud, de-identified"}`));
  markdown(body, turn.text);
  article.append(header, body);
  if (turn.attachments.length) article.append(node("p", `Attached in memory: ${turn.attachments.map(file => file.name).join(", ")}`, "muted"));
  $("messages").insertBefore(article, findings);
}
function appendAssistant() {
  const article = node("article", null, "message assistant"), header = node("header"), route = node("span");
  route.append(badge("", "Checking the route…"));
  header.append(node("strong", "Gate answer"), route);
  const body = node("div"), reason = node("div", null, "why"), extras = node("div");
  reason.textContent = "Waiting for verified route metadata.";
  article.append(header, body, reason, extras);
  $("messages").insertBefore(article, findings);
  return { article, route, body, reason, extras, follow: true };
}
async function sendChecked(intent) {
  if (!state.ready || state.busy || state.reading || !state.preview) return;
  const old = state.preview, snapshot = old.snapshot;
  if (!routeOptions(old.value).some(option => option.route === intent)
      || intent === "cloud" && (snapshot.localOnly || mandatoryLocal(old.value.marking))) throw new GateError("This route is not eligible.");
  setBusy(true, "Rechecking before sending…");
  try {
    let fresh;
    startProgress("recheck");
    try { fresh = validatePreview(await api("/api/preview", { method: "POST", body: previewBody(snapshot, intent) })); }
    finally { stopProgress(); }
    state.preview = { value: fresh, snapshot, intent };
    if (fresh.decision === "BLOCK" || fingerprint(fresh) !== fingerprint(old.value)
        || !routeOptions(fresh).some(option => option.route === intent)
        || intent === "cloud" && mandatoryLocal(fresh.marking)) {
      setBusy(false);
      renderPreview(state.preview, "The second check changed the findings or where the text may go. Review and choose again. Nothing further was sent.");
      return;
    }
    if (state.retry && !approved(await api(`/api/jobs/${idPath(state.retry.job)}`))) throw new GateError("The held job is not currently approved.");
    const model = snapshot.models[intent];
    if (!(intent === "local" ? state.models.local.some(item => item.id === model && localFits(item))
      : state.models.cloud.some(item => item.id === model))) throw new GateError("The selected model is not eligible.");
    const isRetry = !!state.retry;
    if (!isRetry) appendUser(snapshot.current, intent);
    if (mandatoryLocal(fresh.marking) || snapshot.localOnly) { state.localOnly = true; $("local-lock").hidden = false; }
    const answer = appendAssistant(), controller = new AbortController();
    state.controller = controller;
    let text = "", scheduled = null;
    const render = () => {
      scheduled = null;
      markdown(answer.body, text);
      if (answer.follow) answer.article.scrollIntoView({ block: "end" });
    };
    try {
      const metadata = await streamChat({
        preview_id: fresh.preview_id, messages: snapshot.messages,
        model: intent === "local" ? "themis/local:" + model : model,
        confirm_cloud: intent === "cloud", conversation_id: snapshot.conversation
      }, delta => {
        const log = $("messages");
        answer.follow = log.scrollHeight - log.scrollTop - log.clientHeight < 100;
        text += delta;
        if (text.length > 2 * 1024 * 1024) throw new GateError("Answer exceeds the local display limit. Check the register.");
        if (!scheduled) scheduled = setTimeout(render, 90);
      }, controller.signal);
      if (scheduled) clearTimeout(scheduled);
      render();
      finishAnswer(answer, text, metadata, snapshot, intent);
      if (["local", "cloud-tokenised"].includes(metadata.route)) state.turns = [
        ...snapshot.turns, { role: "assistant", text, attachments: [] }
      ];
      if (!isRetry) { $("prompt").value = ""; state.attachments = []; renderAttachments(); }
      state.retry = null;
      invalidate();
      notice(metadata.route === "held" ? "Held: the held job below says what it waits for. This page never sends by itself." : "Response complete.");
      await loadCanary().catch(() => {});
    } catch (error) {
      if (scheduled) clearTimeout(scheduled);
      render();
      answer.route.replaceChildren(badge("", "Outcome not verified"));
      answer.reason.textContent = "No verified final route was received. Check the Jobs screen before retrying.";
      throw error;
    } finally { state.controller = null; }
  } finally { setBusy(false); if (state.preview) renderPreview(state.preview); }
}
function finishAnswer(answer, text, metadata, snapshot, intent) {
  answer.route.replaceChildren(badge(metadata.route, ROUTE_WORDS[metadata.route]));
  // A held reason's own "Waiting for a person" sentence is left out here: the held box below says it, once.
  answer.reason.replaceChildren(node("strong", "Why: "), metadata.route === "held" && typeof metadata.reason === "string"
    ? reasonBlock(metadata.reason, { text: withoutHeldSentence(metadata.reason) }) : reasonBlock(metadata.reason));
  if (metadata.tiers_ms) answer.extras.append(node("p", "Check times: " + Object.entries(metadata.tiers_ms)
    .map(([tier, ms]) => `${["", "quick checks", "fast finder", "thorough finder"][tier] || `tier ${tier}`} ${numeric(Number.isFinite(ms) ? ms / 1000 : null, " s")}`).join(" · "), "hint"));
  if (metadata.unknown_tokens || metadata.dropped_tokens) answer.extras.append(node("p",
    `Fidelity warning: ${numeric(metadata.unknown_tokens)} unknown placeholders; ${numeric(metadata.dropped_tokens)} omitted placeholders. Do not guess values.`, "protected"));
  if (metadata.withheld_in_url) answer.extras.append(node("p",
    `Withheld in a link: ${numeric(metadata.withheld_in_url)} placeholder${metadata.withheld_in_url === 1 ? "" : "s"} the cloud wrote inside a web address ` +
    "stayed as placeholders, so no real value goes into a link. Do not guess values.", "protected"));
  if (metadata.route === "cloud-tokenised") cloudView(answer.extras, metadata.job_id, text);
  if (metadata.route === "held") startHeld(answer, metadata.job_id, snapshot, intent, metadata.reason);
  if (state.localOnly && metadata.route === "cloud-tokenised") fail(new GateError("Safety mismatch: cloud processing reported for a local-only conversation. Stop and investigate."));
}
/* "Show what the cloud saw": the exact de-identified payload and the cloud's tokenised answer, fetched on request.
   The restored answer exists only in the chat where it arrived (page memory), so the Jobs screen shows two columns. */
function cloudView(container, id, restored) {
  const label = node("label", null, "cloud-toggle"), toggle = node("input"), view = node("div", null, "cloud-view");
  toggle.type = "checkbox";
  label.append(toggle, document.createTextNode("Show what the cloud saw"));
  view.hidden = true;
  container.append(label, view);
  let loaded = false, pending = false;
  toggle.addEventListener("change", () => action(async () => {
    view.hidden = !toggle.checked;
    if (!toggle.checked || loaded || pending) return;
    pending = true;
    try {
      const data = await api(`/api/jobs/${idPath(id)}/cloud-view`);
      if (data.payload === undefined || data.answer === undefined) throw new GateError("Cloud-view fields are incomplete.");
      view.replaceChildren();
      const columns = [["Sent to the cloud (placeholders only)", data.payload], ["The cloud's answer (placeholders only)", data.answer]];
      if (typeof restored === "string") columns.push(["Restored answer, on this computer only", restored]);
      for (const [heading, value] of columns) {
        const column = node("section");
        column.append(node("h3", heading), node("pre", plain(value)));
        view.append(column);
      }
      loaded = true;
    } catch (error) { toggle.checked = false; view.hidden = true; throw error; }
    finally { pending = false; }
  }));
}
function stageIndicators(job) {
  if (["local", "LOCAL_ONLY"].includes(job.route)) return node("p", "Local only: no cloud approval stages", "muted");
  const result = node("div", null, "stage-line");
  result.append(badge(job.stage1, `Step 1, the summary: ${STEP_WORDS[job.stage1] || job.stage1 || "not started"}`),
    badge(job.package, `The exact text: ${PACKAGE_WORDS[job.package] || job.package || "not built yet"}`),
    badge(job.stage2, `Step 2, the exact text: ${STEP_WORDS[job.stage2] || job.stage2 || "not started"}`));
  return result;
}
/* The held sentence for one job: from the configuration when the gate supplies it; otherwise the reason's own
   catalogue sentence (written to be true in every configuration), or the page's own sentence that is. */
function heldFor(reason, local) {
  if (local || tripwireModes()) return heldMeans({ local });
  const text = typeof reason === "string" ? why(reason) : "", at = text.indexOf(" Waiting for a person:");
  if (at < 0) return HELD_ANY;
  const rest = text.slice(at + " Waiting for a person:".length).trim();
  return `Held means waiting for a person. ${rest.charAt(0).toUpperCase()}${rest.slice(1)}`;
}
function startHeld(answer, id, snapshot, intent, reason) {
  const box = node("section", null, "held-box"), detail = node("div"), pollStatus = node("p", "Checking approval status…", "hint");
  const send = button("Send now", () => action(async () => {
    if (state.busy || state.reading) throw new GateError("Finish the current local action first.");
    state.retry = { job: id, snapshot, intent };
    invalidate(); setBusy(false); await showScreen("chat"); await checkDraft();
    notice("Held job checked again. Review the findings, then send; nothing was sent by itself.");
  }), { disabled: true, primary: true });
  const record = { id, detail, pollStatus, send, timer: null, errors: 0, polling: false };
  const actions = node("div", null, "actions");
  actions.append(send, button("Check status again", () => action(() => pollHeld(record))));
  box.append(node("p", heldFor(reason, intent === "local"), "callout held"),
    node("p", (pilotSetting() === false ? "The Operator approves in two steps: "
      : pilotSetting() === true ? "Test mode is on: the gate may approve a routine job by itself; otherwise the Operator approves in two steps: "
        : "Where the test mode that approves by itself is on, the gate may approve a routine job; otherwise the Operator approves in two steps: ")
      + "the summary, then the exact text that will be sent. When both are done, Send now checks the same text again and sends it. This page never sends by itself."),
    node("h3", `Held job ${id}`), detail, pollStatus, actions);
  answer.extras.append(box);
  state.held.set(record, record);
  action(() => pollHeld(record));
}
async function pollHeld(record) {
  if (state.stopped || record.polling || !state.held.has(record)) return;
  clearTimeout(record.timer);
  record.polling = true;
  try {
    const job = await api(`/api/jobs/${idPath(record.id)}`);
    record.errors = 0;
    const status = node("span"); status.append(statusChip(job.status));
    record.detail.replaceChildren(stageIndicators(job), fields([
      ["Status", status], ["Due", date(job.due)], ["Approval expiry", date(job.expiry)]
    ]));
    record.send.disabled = !approved(job);
    if (approved(job)) { record.pollStatus.textContent = "Approved and ready. Send now checks the text again first; nothing is sent by itself."; return; }
    if (terminalJob(job)) { record.pollStatus.textContent = "This job cannot be sent. Polling stopped."; return; }
    record.pollStatus.textContent = "Waiting for approval. Next check in 30 seconds; no automatic send.";
    record.timer = setTimeout(() => action(() => pollHeld(record)), 30000);
  } catch (error) {
    record.send.disabled = true;
    const seconds = Math.min(120, 30 * 2 ** Math.min(record.errors++, 2));
    record.pollStatus.textContent = `Status check failed. Send disabled. Next check in ${seconds} seconds.`;
    record.timer = setTimeout(() => action(() => pollHeld(record)), seconds * 1000);
    throw error;
  } finally { record.polling = false; }
}
function renderAttachments() {
  $("attachments").replaceChildren();
  state.attachments.forEach((file, index) => {
    const li = node("li");
    li.append(node("span", `${file.name} (${numeric(file.text.length)} characters)`),
      button(`Remove ${file.name}`, () => { state.attachments.splice(index, 1); invalidate(); renderAttachments(); },
        { disabled: state.busy || state.reading || !!state.retry }));
    $("attachments").append(li);
  });
}
async function readFiles(files) {
  if (!state.ready || state.busy || state.reading || state.retry) return;
  const chosen = Array.from(files);
  if (!chosen.length) return;
  state.reading = true; invalidate(); setBusy(false, "Reading text files locally…");
  try {
    if (chosen.some(file => !/\.(txt|md|csv)$/i.test(file.name))) throw new GateError("Choose only .txt, .md or .csv UTF-8 text.");
    if (chosen.some(file => file.size > 2 * 1024 * 1024)
        || state.attachments.reduce((n, file) => n + file.bytes, 0) + chosen.reduce((n, file) => n + file.size, 0) > 4 * 1024 * 1024) {
      throw new GateError("Attachments exceed 2 MiB per file or 4 MiB per draft.");
    }
    const loaded = [];
    for (const file of chosen) {
      let text;
      try { text = new TextDecoder("utf-8", { fatal: true }).decode(await file.arrayBuffer()); }
      catch { throw new GateError("An attachment is not UTF-8. No files from this selection were attached."); }
      if (/[\u0000-\u0008\u000b\u000c\u000e-\u001f]/.test(text)) throw new GateError("Unsupported binary controls. No files from this selection were attached.");
      loaded.push({ name: file.name, text, bytes: file.size });
    }
    state.attachments.push(...loaded); renderAttachments(); notice("Text read in this browser only. Check before sending.");
  } finally { state.reading = false; $("files").value = ""; setBusy(false); }
}

/* ------------------------------------------------------------------------------------------ models ---- */
function populateModels() {
  for (const id of ["chat-local", "default-local"]) {
    const select = $(id), previous = select.value || state.settings.default_local_model;
    select.replaceChildren(node("option", "Choose an available local model")); select.firstChild.value = "";
    for (const model of state.models.local) {
      const option = node("option", model.display_name || model.id);
      option.value = model.id; option.disabled = !localFits(model); select.append(option);
    }
    if (state.models.local.some(model => model.id === previous && localFits(model))) select.value = previous;
    select.disabled = !state.ready || state.busy;
  }
  for (const id of ["chat-cloud", "default-cloud"]) {
    const select = $(id), previous = select.value || state.settings.default_cloud_model;
    select.replaceChildren(node("option", "Choose an approved cloud model")); select.firstChild.value = "";
    for (const model of state.models.cloud) {
      const option = node("option", model.display_name || model.id); option.value = model.id; select.append(option);
    }
    if (state.models.cloud.some(model => model.id === previous)) select.value = previous;
    select.disabled = !state.ready || state.busy || id === "chat-cloud" && state.localOnly;
  }
}
const ROLE_WORDS = { "finder-fast": "fast finder", "finder-thorough": "thorough finder", answer: "answers" };
function renderCatalogue() {
  $("local-models").replaceChildren();
  for (const model of state.models.local) {
    const card = node("article", null, "card");
    card.append(node("h3", model.display_name || model.id),
      node("p", `${model.runtime} · used for: ${(model.roles || []).map(role => ROLE_WORDS[role] || role).join(", ") || "nothing"}`, "hint"),
      node("p", `Reading rate (prefill), tokens/hour: ${numeric(model.tokens_per_hour_estimate)}`));
    if (!model.available) card.append(node("p", `Unavailable: ${model.unavailable_reason || "not configured"}`, "muted"));
    for (const variant of model.variants || []) {
      const section = node("section"), progressBar = node("progress"), status = node("p", "", "hint");
      progressBar.max = 100; progressBar.hidden = true; progressBar.setAttribute("aria-label", `Calibration progress for ${model.id}, ${variant.mode}`);
      status.setAttribute("role", "status");
      const calibrate = button("Calibrate on this device", () => action(() =>
        calibrateModel(model, variant, { progress: progressBar, status, calibrate })), { disabled: !model.available || !variant.fits_now || isOperator() });
      const head = node("div", null, "outcome");
      head.append(node("strong", `${variant.mode} mode`), chip(variant.fits_now ? "Fits now" : "Does not fit now", variant.fits_now ? "ok" : ""));
      section.append(head,
        node("p", `Prompt: ${numeric(variant.expected_prompt_tok_s, " tok/s")} · Generation: ${numeric(variant.expected_gen_tok_s, " tok/s")}`),
        node("p", variant.measured_label || "estimated (reference device)", "hint"), calibrate, progressBar, status);
      card.append(section);
    }
    $("local-models").append(card);
  }
  if (!state.models.local.length) $("local-models").append(node("p", "No local model in the catalogue.", "muted"));
  $("cloud-models").replaceChildren();
  for (const model of state.models.cloud) {
    const card = node("article", null, "card");
    card.append(node("h3", model.display_name || model.id), fields([
      ["Model ID", model.id], ["Approved destination", model.destination_id], ["Deployment", model.deployment_type]
    ])); $("cloud-models").append(card);
  }
  if (!state.models.cloud.length) $("cloud-models").append(node("p", "No cloud model is approved in this configuration.", "muted"));
}
async function loadModels() {
  const data = await api("/api/models");
  if (!Array.isArray(data?.local) || !Array.isArray(data?.cloud)
      || [...data.local, ...data.cloud].some(model => typeof model.id !== "string")) throw new GateError("Incomplete model catalogue.");
  state.models = data; populateModels(); renderCatalogue();
}
async function calibrateModel(model, variant, ui) {
  const key = `${model.id}:${variant.mode}`;
  if (state.calibrations.has(key)) throw new GateError("This variant is already being calibrated.");
  ui.calibrate.disabled = true; ui.progress.hidden = false; ui.progress.removeAttribute("value");
  ui.status.textContent = "Starting local calibration…";
  try {
    const result = await api("/api/calibrate", { method: "POST", body: { model_id: model.id, mode: variant.mode } });
    if (typeof result?.job !== "string") throw new GateError("No calibration job ID supplied.");
    const record = { key, id: result.job, ui, start: Date.now(), timer: null };
    state.calibrations.set(key, record); await pollCalibration(record);
  } catch (error) {
    ui.progress.hidden = true; ui.calibrate.disabled = false;
    ui.status.textContent = "Calibration failed; no measurement invented."; state.calibrations.delete(key); throw error;
  }
}
async function pollCalibration(record) {
  if (state.stopped) return;
  try {
    const result = await api(`/api/calibrate/${idPath(record.id)}`);
    record.ui.status.textContent = `Calibration ${record.id}: ${result.status || "running"}`;
    if (/^(completed|complete|succeeded|done)$/i.test(result.status)) {
      state.calibrations.delete(record.key); await loadModels(); await loadCapacity(); return;
    }
    if (/^(failed|cancelled|blocked)$/i.test(result.status) || Date.now() - record.start > 30 * 60 * 1000) throw new GateError("Calibration did not complete within the polling window.");
    record.timer = setTimeout(() => action(() => pollCalibration(record)), 2000);
  } catch (error) {
    state.calibrations.delete(record.key); record.ui.calibrate.disabled = false; record.ui.progress.hidden = true;
    record.ui.status.textContent = "Calibration status unverified; backend work may still be running."; throw error;
  }
}
async function loadCapacity() {
  const data = await api("/api/capacity");
  if (!Array.isArray(data.tiers)) throw new GateError("Incomplete capacity table. No rates invented.");
  const rate = data.end_to_end_input_tokens_per_hour, job = data.reference_job;
  let line = "Measured end-to-end checking: not supplied; no pipeline capacity measurement is assumed.";
  if (Number.isFinite(rate) && rate > 0 && job?.measured === true && data.measured_utc) {
    line = `Measured end-to-end checking: about ${numeric(Math.round(rate / 100) * 100)} input tokens/hour ` +
      `on the ${job.documents}-document reference job, measured ${date(data.measured_utc).split(",")[0]}.`;
  }
  $("capacity").replaceChildren(node("p", line), table("Capacity supplied by the gate",
    ["Tier or model", "Prefill tok/s", "Decode tok/s", "Reading rate (prefill), tokens/hour", "Evidence"],
    data.tiers.map(item => [
      item.model_id ?? item.tier, numeric(item.prefill_tok_s), numeric(item.decode_tok_s),
      numeric(Number.isFinite(item.prefill_tok_s) ? item.prefill_tok_s * 3600 : null),
      item.measured_label ?? item.label ?? (item.measured === true ? "Measured" : "Estimated")
    ])));
}
// Detector self-test (the v0.3 canary): while a detector's known-answer check is failing (or has not yet run),
// cloud-bound work is blocked by the server and this band says why. Local-only work is unaffected.
async function loadCanary() {
  const data = await api("/api/canary");
  state.canary = data;
  const band = $("canary-band");
  if (state.screen === "overview") renderSelfTest();
  if (!data.enabled || !data.cloud_blocked) { band.hidden = true; return; }
  const failing = Object.values(data.detectors || {}).filter(item => item.status === "fail")
    .map(item => `${finderName(item.detector)}${item.failed?.length ? " (" + item.failed.join(", ") + ")" : ""}`);
  $("canary-text").textContent = data.state === "degraded"
    ? `Detector self-test failing: ${failing.join("; ") || "a detector"}. Cloud sending is blocked; local-only work still runs.`
    : "Detector self-test not yet run on every detector. Cloud sending waits for it; local-only work still runs.";
  band.hidden = false;
}
async function runCanary() {
  $("canary-run").disabled = true;
  try { notice("Running the detector self-test…"); await api("/api/canary/run", { method: "POST", body: {} }); await loadCanary(); renderSelfTest(); notice("Detector self-test finished."); }
  finally { $("canary-run").disabled = false; }
}
async function loadRuntime() {
  const data = await api("/api/runtime"), resources = data.resources || {};
  state.runtime = data;
  $("runtime").replaceChildren(fields([
    ["Loaded model IDs", (data.loaded_models || []).join(", ") || "None"],
    ["Memory free / total", `${numeric(resources.ram_available_gb)} / ${numeric(resources.ram_total_gb)} GB`],
    ["Graphics memory free / total", `${numeric(resources.vram_free_gb)} / ${numeric(resources.vram_total_gb)} GB`],
    ["Queued work", numeric(Array.isArray(data.queue) ? data.queue.length : data.queue)]
  ]));
}

/* -------------------------------------------------------------------------------------------- jobs ---- */
function fillStatusFilter() {
  const select = $("job-status");
  if (select.options.length > 1) return;
  for (const [status, [words]] of Object.entries(STATUS_WORDS)) {
    const option = node("option", `${words} (${status})`); option.value = status; select.append(option);
  }
}
async function loadJobs() {
  const status = $("job-status").value.trim();
  const jobs = listResponse(await api("/api/jobs" + (status ? `?status=${encodeURIComponent(status)}` : "")), "jobs");
  if (!status) { state.jobs = jobs; updateCounts(); }
  const list = $("jobs-list");
  list.replaceChildren();
  for (const job of jobs) {
    const id = jobID(job), item = node("div", null, "row");
    const who = node("div");
    who.append(node("div", id || "Missing job ID", "job-id"),
      node("p", `${job.route === "local" ? "On this computer" : "Cloud route"} · marking ${markingClass(job.marking ?? job.marking_class)}`, "hint"));
    const what = node("div");
    what.append(statusChip(job.status), stageIndicators(job));
    const when = node("p", job.due ? `Due ${date(job.due)}` : "", "hint");
    const controls = node("div", null, "actions");
    controls.append(button("Details", () => action(() => openJob(id)), { disabled: !id }),
      button("Handover", () => action(async () => { $("handover-id").value = id; await showScreen("handover"); }),
        { disabled: !id || ["local", "LOCAL_ONLY"].includes(job.route) || isOperator() }));
    // The gate decides (it refuses an approval that was used); the button is there for a browser that holds the
    // Operator's session, beside the requester's or alone.
    if (job.status === "Approved" && (state.status?.roles || [state.status?.role]).includes("operator")) {
      controls.append(button("Withdraw the approval", () => action(async () => {
        if (!window.confirm("Withdraw this approval? The job is refused and cannot be sent; the requester starts again.")) return;
        await api(`/api/operator/${idPath(id)}/withdraw-approval`, { method: "POST", body: {} });
        await loadJobs();
        notice(`The approval of ${id} was withdrawn before it was used. The job is refused.`);
      }), { kind: "danger" }));
    }
    item.append(who, what, when, controls);
    list.append(item);
  }
  if (!jobs.length) list.append(node("p", status ? "No job has this status." : "No jobs yet.", "empty"));
}
async function openJob(id) {
  const job = await api(`/api/jobs/${idPath(id)}`);
  $("drawer-title").textContent = `Job ${id}`;
  const status = node("span"); status.append(statusChip(job.status));
  $("drawer-content").replaceChildren(stageIndicators(job), fields([
    ["Status", status], ["Route", job.route === "local" ? "On this computer" : "Cloud route"],
    ["Marking", markingClass(job.marking ?? job.marking_class)],
    ["Clean summary", job.summary || "Not supplied"], ["Due", date(job.due)], ["Approval expiry", date(job.expiry)],
    ["Tier", plain(job.tier)], ["Timings", plain(job.timings)]
  ]), node("h3", "Finding counts"), counts(job.counts));
  if (job.route !== "local") {
    const box = node("div");
    $("drawer-content").append(node("h3", "What the cloud saw"),
      node("p", "Shown only for a job that was sent. The restored answer exists only in the chat where it arrived.", "hint"), box);
    cloudView(box, id, null);
  }
  if (!$("job-drawer").open) $("job-drawer").showModal();
}

/* Operator review, point by point. The review payload is value-free (placeholders stand where values were). An
   original is fetched only when the Operator asks for one point, shown in that point's element only, and never kept
   anywhere else: re-rendering the review, a reload or leaving the page drops it. */
const REVIEW_CATEGORIES = {
  person: "A person's name", contact: "A contact detail", address: "An address", identifier: "An identifier",
  date: "A date", statement: "A sensitive statement", "quasi-identifier": "A detail that could identify someone"
};
const SETTLED = { "not-personal": "Not personal: left as shown", replaced: "Replaced with a placeholder", stopped: "Document stopped here" };
const sentence = text => text ? text.charAt(0).toUpperCase() + text.slice(1) + "." : "";
function settledText(resolution) {
  const category = resolution.action === "replaced" && resolution.category
    ? ` (${REVIEW_CATEGORIES[resolution.category] || resolution.category})` : "";
  return `${SETTLED[resolution.action] || "Settled"}${category}, by ${resolution.by || "the Operator"}, ${date(resolution.at)}`;
}
/* The trip-wire's places in the review text: placeholders its correction loop added (settled, "T<round>") and
   findings it did not replace whose place is exact ("T<round>" for the loop's last round, "A" after approval). */
function tripwireMarks(review) {
  const marks = [];
  for (const item of review.gate_settled || []) {
    if (item.source !== "tripwire" || !Number.isInteger(item.start) || !Number.isInteger(item.end)) continue;
    marks.push({ start: item.start, end: item.end, className: "tripwire", label: `T${item.round ?? ""}`,
      title: `Added by the cloud double-check${item.round ? ` in round ${item.round}` : ""}: ${item.why}` });
  }
  const flagged = (items, label, title) => {
    for (const item of items || []) {
      if (!Number.isInteger(item.review_start) || !Number.isInteger(item.review_end)) continue;
      marks.push({ start: item.review_start, end: item.review_end, className: "tripwire-flag", label,
        title: `${title}: ${item.category || "OTHER"}` });
    }
  };
  for (const round of review.tripwire?.before_human?.rounds || []) {
    flagged(round.items, `T${round.round}`, `Flagged by the cloud double-check in round ${round.round} and not replaced`);
  }
  flagged(review.tripwire?.after_human?.items, "A", "Flagged by the cloud double-check after approval");
  return marks;
}
function reviewText(review) {
  const block = node("pre", null, "review-text");
  const points = review.points.filter(point => point.kind !== "document" && Number.isInteger(point.start)
    && Number.isInteger(point.end)).map(point => ({
    start: point.start, end: point.end, className: point.resolution ? "settled" : "", label: String(point.number),
    title: `Point ${point.number}: ${point.why}`
  }));
  const located = [], taken = [];
  for (const mark of [...points, ...tripwireMarks(review)]) {
    if (taken.some(([a, b]) => mark.start < b && mark.end > a)) continue;
    taken.push([mark.start, mark.end]); located.push(mark);
  }
  located.sort((a, b) => a.start - b.start);
  let cursor = 0;
  for (const item of located) {
    block.append(document.createTextNode(review.text.slice(cursor, item.start)));
    const mark = node("mark", review.text.slice(item.start, item.end), item.className);
    mark.title = item.title;
    mark.append(node("sup", item.label));
    block.append(mark);
    cursor = item.end;
  }
  block.append(document.createTextNode(review.text.slice(cursor)));
  return block;
}
function nextWordEnd(text, end) {
  let index = end;
  while (index < text.length && /\s/.test(text[index]) && text[index] !== "\n") index++;
  while (index < text.length && !/\s/.test(text[index])) index++;
  return index;
}
function replaceForm(review, point, base) {
  const form = node("form", null, "replace-form");
  form.hidden = true;
  const number = (label, value) => {
    const wrapper = node("label", label), input = node("input");
    input.type = "number"; input.min = "0"; input.max = String(review.text.length); input.value = String(value);
    wrapper.append(input);
    return [wrapper, input];
  };
  const [startLabel, start] = number("From character", point.start ?? 0);
  const [endLabel, end] = number("To character", point.end ?? 0);
  const categoryLabel = node("label", "Category"), category = node("select");
  for (const name of review.categories || Object.keys(REVIEW_CATEGORIES)) {
    const option = node("option", REVIEW_CATEGORIES[name] || name);
    option.value = name; category.append(option);
  }
  category.value = point.category || "person";
  categoryLabel.append(category);
  const preview = node("p", "", "muted");
  const update = () => {
    const a = Number(start.value), b = Number(end.value);
    preview.textContent = b > a ? `Becomes one placeholder: “${review.text.slice(a, b)}”` : "Choose a span that covers the point.";
  };
  start.addEventListener("input", update); end.addEventListener("input", update); update();
  const widen = button("Extend to the next word", () => { end.value = String(nextWordEnd(review.text, Number(end.value))); update(); });
  const confirm = node("button", "Confirm replacement", "primary");
  confirm.type = "submit";
  form.addEventListener("submit", event => {
    event.preventDefault();
    action(async () => {
      await api(`${base}/replace`, { method: "POST", body: {
        start: Number(start.value), end: Number(end.value), category: category.value, manifest_hash: review.manifest_hash
      } });
      notice("Replacement recorded in this job's codebook. The clean package is rebuilt when the requester sends again.");
      await loadOperator();
    });
  });
  form.append(startLabel, endLabel, widen, categoryLabel, preview, confirm);
  return form;
}
function undoneText(entry) {
  return `Undone: ${(SETTLED[entry.action] || "Settled").toLowerCase()}, by ${entry.by || "the Operator"}, ${date(entry.at)}; `
    + `undone by ${entry.undone_by || "the Operator"}, ${date(entry.undone_at)}`;
}
function reviewPoint(id, review, point) {
  const item = node("li", null, point.resolution ? "review-point settled" : "review-point");
  const head = node("div", null, "point-head");
  head.append(chip(`Point ${point.number}`, point.resolution ? "ok" : "held"),
    node("span", point.resolution ? "Settled" : "Needs your decision", "hint"));
  item.append(head, node("p", `${point.location}: ${sentence(point.why)}`));
  if (point.reason && !point.resolution) item.append(reasonBlock(point.reason, { text: "" }));
  for (const entry of point.undone || []) item.append(node("p", undoneText(entry), "muted"));
  const base = `/api/operator/${idPath(id)}/points/${idPath(point.id)}`;
  if (point.resolution) {
    item.append(node("p", settledText(point.resolution), "settled-note"));
    if (point.undo) {
      const actions = node("div", null, "actions");
      actions.append(button("Undo", () => action(async () => {
        await api(`${base}/undo`, { method: "POST", body: { manifest_hash: review.manifest_hash } });
        notice(point.resolution.action === "replaced"
          ? "Undone. The placeholder was removed from this job's codebook; the clean package is rebuilt without it when the requester sends again. The point is open again."
          : "Undone. The point is open again.");
        await loadOperator();
      })));
      item.append(actions);
    }
    return item;
  }
  const original = node("p", "", "original");
  original.hidden = true;
  const reveal = button("Show original (recorded)", () => action(async () => {
    if (!original.hidden) { original.textContent = ""; original.hidden = true; reveal.textContent = "Show original (recorded)"; return; }
    const data = await api(`${base}/reveal`, { method: "POST", body: {} });
    if (typeof data?.original !== "string") throw new GateError("The original could not be shown.");
    original.textContent = `Original, on this screen only and never recorded (the fact that you looked is): ${data.original}`;
    original.hidden = false; reveal.textContent = "Hide original";
    if (Number.isInteger(data.reveals)) {
      for (const count of document.querySelectorAll("#review-content .reveal-count")) count.textContent = revealCount(data.reveals);
    }
  }), { disabled: point.kind === "document" || !review.text_available });
  const form = replaceForm(review, point, base);
  const actions = node("div", null, "actions");
  actions.append(reveal,
    button("Not personal: leave it", () => action(async () => {
      await api(`${base}/not-personal`, { method: "POST", body: { manifest_hash: review.manifest_hash } });
      notice("Recorded: not personal. The text stays as shown; the gate itself does not change.");
      await loadOperator();
    }), { disabled: !review.text_available }),
    button("Replace it", () => { form.hidden = !form.hidden; }, { disabled: !review.text_available }),
    button("Stop the document", () => action(async () => {
      if (!window.confirm("Stop this document? The job is refused and the task is not sent. (With the cloud double-check's before_human mode on, the cloud model has already read the de-identified package.)")) return;
      await api(`${base}/stop`, { method: "POST", body: {} });
      notice("Document stopped. The task was not sent.");
      await loadOperator();
    }), { kind: "danger" }));
  item.append(actions, original, form);
  return item;
}
const TRIPWIRE_OUTCOMES = { clear: "nothing found", corrected: "corrected", not_converged: "still flagged (last round)" };
function tripwireFinding(item) {
  const where = Number.isInteger(item.start) ? `characters ${item.start}-${item.end} of the checked package` : null;
  const near = item.placeholder ? `next to ${item.placeholder}` : null;
  const parts = [`${item.category || "OTHER"}: ${[where, near].filter(Boolean).join(", ") || "no place given"}`];
  if (item.added?.length) parts.push(`replaced by ${item.added.join(", ")}`);
  else parts.push("not replaced");
  if (Number.isInteger(item.review_start)) parts.push("highlighted in the text");
  if (item.proposal) parts.push(`known-miss proposal ${item.proposal}`);
  return parts.join("; ");
}
function tripwireSection(id, review) {
  const trip = review?.tripwire;
  const section = node("section", null, "card tripwire");
  if (!trip || (!trip.before_human && !trip.after_human)) { section.hidden = true; return section; }
  section.append(node("h2", "Cloud double-check (trip-wire)"),
    node("p", "A cloud model reads the de-identified text and reports anything that still looks personal.", "hint"));
  const rounds = loop => {
    const list = node("ol", null, "tripwire-rounds");
    for (const round of loop.rounds) {
      const entry = node("li");
      const categories = Object.entries(round.categories || {}).map(([name, count]) => `${name} ${count}`).join(", ");
      entry.append(node("p", round.outcome === "clear" ? `Round ${round.round}: nothing found.`
        : `Round ${round.round}: ${round.findings} finding${round.findings === 1 ? "" : "s"} (${categories}), `
          + `${TRIPWIRE_OUTCOMES[round.outcome] || round.outcome}; added ${round.added.length ? round.added.join(", ") : "no placeholder"}.`));
      if (round.items?.length) {
        const items = node("ul");
        for (const item of round.items) items.append(node("li", tripwireFinding(item)));
        entry.append(items);
      }
      list.append(entry);
    }
    return list;
  };
  const loop = trip.before_human;
  if (loop) {
    section.append(node("p", loop.converged
      ? `Correction loop: the package came back clean in round ${loop.rounds.at(-1)?.round}.`
      : "Correction loop: NOT CONVERGED. The last round still reported personal information. Check the package before approving it.",
    loop.converged ? "settled-note" : "warning"));
    if (!loop.current) section.append(node("p", "These rounds checked an earlier version of the package.", "muted"));
    section.append(rounds(loop));
    if (loop.earlier?.length) {
      const details = node("details");
      details.append(node("summary", `Earlier correction loop${loop.earlier.length === 1 ? "" : "s"} on this job (before an Operator replacement changed the package): ${loop.earlier.length}`));
      for (const earlier of loop.earlier) details.append(rounds(earlier));
      section.append(details);
    }
  }
  const after = trip.after_human;
  if (after) {
    section.append(node("p", after.outcome === "flagged"
      ? `Check after approval: ${after.items.length} finding${after.items.length === 1 ? "" : "s"} in the approved package. Nothing was replaced and the task was not sent; the flagged text has already been read by the cloud model once.`
      : `Check after approval: ${after.outcome}.`, after.pending ? "warning" : "muted"));
    if (after.items.length) {
      const list = node("ul");
      for (const item of after.items) list.append(node("li", tripwireFinding(item)));
      section.append(list);
    }
    if (after.verdict) section.append(node("p", after.verdict === "rejected"
      ? "Re-approved by an Operator: the same package is sent unchanged." : "Refused by an Operator.", "settled-note"));
    if (after.pending) {
      const actions = node("div", null, "actions");
      actions.append(
        button("Re-approve this package", () => action(async () => {
          await api(`/api/operator/${idPath(id)}/tripwire/reapprove`, { method: "POST", body: {} });
          notice("Re-approved. The requester's next send delivers exactly this package, without another check.");
          await loadOperator();
        }), { primary: true }),
        button("Refuse the job", () => action(async () => {
          if (!window.confirm("Refuse this job? The task is not sent; the cloud double-check has already read this package.")) return;
          await api(`/api/operator/${idPath(id)}/tripwire/refuse`, { method: "POST", body: {} });
          notice("Refused. The task was not sent to the cloud answer model.");
          await loadOperator();
        }), { kind: "danger" }));
      section.append(actions);
    }
  }
  return section;
}
const revealCount = count => `${count} original${count === 1 ? "" : "s"} shown (recorded: who and when, never the value)`;
function revealSection(review) {
  const reveals = review?.reveals || [];
  const details = node("details", null, "reveal-audit");
  const summary = node("summary", "Reveal audit: ");
  summary.append(node("span", revealCount(reveals.length), "reveal-count"));
  details.append(summary);
  if (reveals.length) {
    const list = node("ul");
    for (const entry of reveals) list.append(node("li",
      `${entry.point ? `Point ${entry.point}` : "A point of an earlier package"}: shown to ${entry.by || "the Operator"}, ${date(entry.at)}`));
    details.append(list);
  }
  return details;
}
const operatorEnabled = () => state.settings.operator_console_enabled === true || state.settings.pilot_flags?.operator_console_enabled === true;
function sinceOf(job) {
  const since = job.created_utc ?? job.created ?? job.received_utc;
  return since && Number.isFinite(Date.parse(since)) ? since : null;
}
function waitingSince(job) {
  const since = sinceOf(job);
  if (!since) return "Waiting since: not available from this version of the gate.";
  return `Waiting since ${date(since)}${duration((Date.now() - Date.parse(since)) / 1000) ? ` (${duration((Date.now() - Date.parse(since)) / 1000)})` : ""}.`;
}
/* Why a job waits, in plain words, from the fields the queue supplies. */
function waitsFor(job) {
  const review = job.review || {}, open = review.unresolved || 0;
  if (review.tripwire?.after_human?.pending) return ["The cloud double-check flagged the approved text", "Re-approve the same package or refuse the job."];
  if (job.status === "Escalated-Review") return ["Referred to the review board", "Only the review board can approve it now, on the command line. From this page you can still stop the document at an open hold point, which refuses the job."];
  if (open) return [`${open} highlighted point${open === 1 ? "" : "s"} need${open === 1 ? "s" : ""} a decision`, "Settle each point, then approve in two steps."];
  if (job.stage1 === "requested") return [review.total ? "Every point is settled: ready for step 1" : "Nothing was held, but every cloud message waits for the Operator", "Read the text that would be sent, then approve the summary."];
  if (job.package === "building") return ["The exact text is being built", "It is built and bound when the requester sends again."];
  if (job.stage2 === "pending" && job.package === "ready") return ["Ready for step 2", "Approve the exact text that will be sent."];
  return ["Waiting for the Operator", heldMeans()];
}
function renderQueue() {
  const list = $("operator-queue");
  list.replaceChildren();
  const label = state.queueLabel && state.queueLabel.toLowerCase() !== "synthetic rehearsal" ? ` (${state.queueLabel})` : "";
  $("queue-label").textContent = `Synthetic rehearsal${label}`;
  $("queue-held").textContent = heldMeans();
  $("queue-since").hidden = !state.queue.length || state.queue.some(sinceOf);
  for (const job of state.queue) {
    const id = jobID(job), [title, hint] = waitsFor(job), item = node("div", null, "row");
    const who = node("div");
    who.append(node("div", id || "Missing job ID", "job-id"), node("p",
      `Chat message, cloud route · ${plural(job.size?.documents, "document")} · ${plural(job.size?.words, "word")}`, "hint"));
    const reasonCell = node("div");
    reasonCell.append(node("div", title), node("p", hint, "hint"));
    if (job.major_flags?.length) reasonCell.append(node("p", `Major job: ${job.major_flags.map(why_).join(" ")}`, "hint"));
    const when = node("div");
    when.append(chip(job.status === "Escalated-Review" ? "Review board" : "Waiting", "held"));
    if (sinceOf(job)) when.append(node("p", waitingSince(job), "hint"));
    when.append(node("p", `Due ${date(job.due)}`, "hint"));
    item.append(who, reasonCell, when, button("Review", () => action(() => openReview(id)), { primary: true, disabled: !id }));
    list.append(item);
  }
  if (!holdsOperator()) list.append(node("p", REQUESTER_ONLY, "empty"));
  else if (!state.queue.length) list.append(node("p", "No jobs are waiting for an Operator decision.", "empty"));
}
const why_ = code => why(code);
async function loadOperator() {
  if (!operatorEnabled()) throw new GateError("The Operator console is disabled.");
  if (!holdsOperator()) { state.queue = []; state.queueLabel = ""; renderQueue(); updateCounts(); return; }
  let data;
  try { data = await api("/api/operator/queue"); }
  catch (error) {
    if (error?.code !== "OPERATOR_CREDENTIAL_REQUIRED") throw error;
    state.requesterOnly = true; state.queue = []; state.queueLabel = ""; renderQueue(); updateCounts();
    if (state.screen === "review") await renderReview();
    return;
  }
  state.queue = listResponse(data, "jobs");
  state.queueLabel = typeof data?.label === "string" ? data.label : "";
  renderQueue(); updateCounts();
  if (state.screen === "review") await renderReview();
}
async function openReview(id) {
  state.reviewJob = id;
  await showScreen("review");
}
function stepTwoWhy(job, open, escalated) {
  if (escalated) return "Not possible here: the review board decides this job on the command line.";
  if (open) return `Not yet: settle every highlighted point first (${open} still open).`;
  if (job.stage2 === "approved") return `Done: the exact text is approved${job.expiry ? ` until ${date(job.expiry)}` : ""}; the requester sends it.`;
  if (job.package === "building") return "Not yet: the exact text is being built. It is built and bound when the requester sends again.";
  if (job.package === "failed") return "Not possible: the exact text could not be built.";
  if (job.package !== "ready") return "Not yet: there is no exact text to approve.";
  if (job.stage2 !== "pending") return `Not possible now: step 2 is ${STEP_WORDS[job.stage2] || job.stage2 || "not started"}.`;
  return job.stage1 === "approved" ? "Ready: read the text on the left, then approve it." : "Ready once the summary is approved (step 1 comes first).";
}
function decisionCard(id, job) {
  const card = node("section", null, "card");
  const review = job.review || {}, open = review.unresolved > 0, escalated = job.status === "Escalated-Review";
  card.append(node("h2", "Approve in two steps"));
  // Review L3 and L11: the board decides on the command line (the register refuses the Operator role there, DD-88),
  // but "Stop the document" at an open hold point still refuses the job from here (review_records.stop_document).
  if (escalated) {
    const callout = node("div", null, "callout held");
    callout.append(node("p", "Referred to the review board: only the board can approve or refuse this job now, on the "
      + "command line (replace BOARD-REFERENCE with the board's reference; to refuse, use themis register refuse with "
      + "the reason REFUSED and the same options, without --package). The command names the package of the text shown "
      + "here: if the text changes, it is refused."),
      node("code", `themis register approve ${id} --as-role review-board --reason BOARD_APPROVED --board-decision-id BOARD-REFERENCE --package ${review.manifest_hash}`, "command"),
      node("p", "From this page you can still stop the document at an open hold point, which refuses the job."));
    card.append(callout);
  }
  // Review L12: no shared reason list and no preset reason. Each decision records the one reason the register takes
  // for it: an approval ROUTINE_APPROVED, a refusal REFUSED, a referral OPERATOR_DOUBT for a routine job (the register
  // refuses any other there, sqlite_store.escalate) and MAJOR for a major one.
  const majorFlags = (job.major_flags || []).filter(flag => flag !== "OPERATOR_DOUBT");
  const REASON_FOR = { approve: "ROUTINE_APPROVED", refuse: "REFUSED", escalate: majorFlags.length ? "MAJOR" : "OPERATOR_DOUBT" };
  const all = [];
  async function decide(kind, stage) {
    for (const control of all) control.disabled = true;
    try {
      const reason = REASON_FOR[kind];
      await api(`/api/operator/${idPath(id)}/${kind}`, {
        // The hash of the text on this screen: the gate refuses an approval of any other package.
        method: "POST", body: stage ? { stage, reason, manifest_hash: review.manifest_hash } : { reason }
      });
      notice("Operator decision recorded. Sending stays the requester's own action."); await loadOperator();
    } finally { for (const control of all) if (control.isConnected) control.disabled = false; }
  }
  const one = button("Approve the summary", () => action(() => decide("approve", 1)),
    { primary: true, disabled: !id || open || job.stage1 !== "requested" || escalated });
  const two = button("Approve the exact text that will be sent", () => action(() => decide("approve", 2)),
    { primary: true, disabled: !id || open || job.package !== "ready" || job.stage2 !== "pending" || escalated });
  const steps = node("ol", null, "steps");
  const step = (number, done, title, hint, control, after) => {
    const item = node("li", null, "step"), text = node("div");
    item.append(node("span", done ? "Done" : String(number), done ? "step-number done" : "step-number"));
    text.append(node("strong", title), node("p", hint, "hint"), control);
    if (after) text.append(node("p", after, "hint"));
    item.append(text); return item;
  };
  steps.append(
    step(1, job.stage1 === "approved", "Approve the summary", "You agree this job may go, once every hold point is settled.", one,
      escalated ? "Not possible here: the review board decides."
        : open ? `Not yet: settle every highlighted point first (${review.unresolved} still open).`
          : job.stage1 === "approved" ? "Done." : null),
    step(2, job.stage2 === "approved", "Approve the exact text that will be sent", "Binds to the finished package. If anything changes after this, the job comes back to you.", two,
      stepTwoWhy(job, review.unresolved || 0, escalated)));
  // Review L3: the register turns an Operator's refusal of a major job waiting for the Operator into a referral to the
  // review board (sqlite_store.refuse), so the button says what it does.
  const major = !escalated && job.status === "Awaiting-Operator" && job.major_flags?.length > 0;
  const refuse = button(major ? "Refer (major job)" : "Refuse: nothing is sent", () => action(async () => {
    if (!window.confirm(major ? "Refer this major job to the review board? An Operator cannot refuse a major job; the board decides it."
      : "Refuse this job? Nothing more is sent.")) return;
    await decide("refuse");
  }), { kind: "danger", disabled: !id || escalated });
  const escalate = button("Refer to the review board", () => action(() => decide("escalate")), { disabled: !id || escalated });
  all.push(one, two, refuse, escalate);
  const others = node("div", null, "actions");
  others.append(refuse, escalate);
  const said = code => why(code).replace(/\.$/, "");
  const recorded = node("p", `Each decision records its own fixed reason: approving, "${said("ROUTINE_APPROVED")}"; `
    + `refusing, "${said("REFUSED")}"; referring, "${said(REASON_FOR.escalate)}".`, "hint");
  card.append(steps, others, recorded,
    node("p", "Referring a job to the review board means only the board can approve it, on the command line. From this page you can still stop the document at an open hold point, which refuses the job.", "hint"));
  if (job.major_flags?.length && !escalated) card.append(node("p", `Major job: ${job.major_flags.map(why_).join(" ")} Approving or refusing it refers it to the review board instead.`, "callout held"));
  return card;
}
async function renderReview() {
  const box = $("review-content"), id = state.reviewJob;
  $("review-state").replaceChildren();
  if (!id) {
    $("review-heading").textContent = "Review";
    if (!holdsOperator()) { box.replaceChildren(node("p", REQUESTER_ONLY, "hint")); return; }
    box.replaceChildren(node("p", "Choose a job to review.", "hint"));
    const list = node("div", null, "card rows");
    for (const job of state.queue) {
      const [title] = waitsFor(job);
      list.append(row(node("div", jobID(job), "job-id"), title, button("Review", () => action(() => openReview(jobID(job))), { primary: true })));
    }
    if (!state.queue.length) list.append(node("p", "No jobs are waiting for an Operator decision.", "empty"));
    box.append(list);
    return;
  }
  $("review-heading").textContent = `Review: ${id}`;
  const job = state.queue.find(item => jobID(item) === id);
  if (!job) {
    const current = await quietly(() => api(`/api/jobs/${idPath(id)}`));
    box.replaceChildren(node("p", "This job is no longer waiting for the Operator.", "callout info"));
    if (current) box.append(statusChip(current.status), stageIndicators(current));
    return;
  }
  const review = job.review;
  $("review-sub").textContent = `${sinceOf(job) ? waitingSince(job) + " " : ""}${job.due ? `Due ${date(job.due)}. ` : ""}${heldMeans()}`;
  $("review-state").append(statusChip(job.status));
  const layout = node("div", null, "review-layout"), main = node("div", null, "review-side"), side = node("div", null, "review-side");
  const textCard = node("section", null, "card");
  textCard.append(node("h2", "The text that would be sent"));
  if (review?.package === "building") textCard.append(node("p", "An Operator replacement changed the clean package. It is "
    + "rebuilt and bound again when the requester sends again; the text below is the earlier version.", "callout info"));
  if (review?.text_available) textCard.append(reviewText(review));
  if (review?.text_available && review.total) textCard.append(
    node("p", "Highlighted: the points that need your decision (numbered). Placeholders such as ⟦P:3fa2c1⟧ stand where names and details were; the originals stay in the vault on this computer.", "hint"));
  else if (review?.total) textCard.append(reasonBlock("REVIEW_UNAVAILABLE"));
  else if (!review?.text_available) textCard.append(node("p", "The de-identified text is not shown for this job.", "hint"));
  const facts = fields([
    ["Clean summary", job.summary || "No clean summary supplied."],
    ["Marking", markingClass(job.marking ?? job.marking_class)],
    ["Size", `${plural(job.size?.documents, "document")} · ${plural(job.size?.words, "word")}`],
    ["Major flags", job.major_flags?.length ? job.major_flags.map(why_).join(" ") : "None assessed"],
    ["Due", date(job.due)],
    ["Originals shown", revealCount((review?.reveals || []).length)]
  ]);
  facts.lastElementChild.classList.add("reveal-count");
  textCard.append(node("h3", "About this job"), facts, node("h3", "Names and details found"), counts(job.counts), stageIndicators(job));
  main.append(textCard);
  if (review?.gate_settled?.length) {
    const details = node("details", null, "card"), list = node("ul"), count = review.gate_settled.length;
    const settler = review.gate_settled.some(item => item.source === "tripwire") ? "the gate or the cloud double-check" : "the gate";
    details.append(node("summary", `Settled by ${settler}: ${count} placeholder${count === 1 ? "" : "s"}`));
    for (const item of review.gate_settled) list.append(node("li", `${item.location}: ${sentence(
      item.source === "tripwire" && item.round ? `${item.why} (round ${item.round})` : item.why)}`));
    details.append(list); main.append(details);
  }
  main.append(tripwireSection(id, review));
  const audit = node("section", null, "card"); audit.append(revealSection(review)); main.append(audit);
  const pointsCard = node("section", null, "card");
  if (review?.total) {
    pointsCard.append(node("h2", `Hold points: ${review.total - review.unresolved} of ${review.total} settled`),
      node("p", "Each point needs a decision before approval. Show original is recorded (who and when, never the value).", "hint"));
    const list = node("ol", null, "review-points");
    for (const point of review.points) list.append(reviewPoint(id, review, point));
    pointsCard.append(list);
  } else pointsCard.append(node("h2", "No hold points"),
    node("p", "Nothing held this job for a person. Every cloud message still waits for the Operator, even when nothing was found.", "hint"));
  side.append(pointsCard);
  if (!review?.tripwire?.after_human?.pending) side.append(decisionCard(id, job));
  else side.append(node("p", "The cloud double-check flagged the approved package: use \"Re-approve this package\" or \"Refuse the job\" under \"Cloud double-check (trip-wire)\".", "callout held"));
  layout.append(main, side);
  box.replaceChildren(layout);
}

/* ---------------------------------------------------------------------------------------- handover ---- */
function safeManifest(manifest) {
  return fields([
    ["Manifest hash", manifest.manifest_hash], ["Clean hashes", (manifest.files || []).map(file => `${file.path}: ${file.sha256}`).join("\n")],
    ["Marking", manifest.marking_class], ["Created", date(manifest.created_utc)],
    ["Clean summary", manifest.problem_summary_deid || "Not supplied"], ["Counts", plain(manifest.pii_counts)]
  ]);
}
async function buildHandover() {
  const id = $("handover-id").value.trim();
  if (!id) throw new GateError("Enter a job ID.");
  const job = await api(`/api/jobs/${idPath(id)}`);
  if (["local", "LOCAL_ONLY"].includes(job.route) || mandatoryLocal(job.marking ?? job.marking_class)) throw new GateError("Local-only work cannot enter cloud handover.");
  const manifest = await api("/api/handover", { method: "POST", body: { job_id: id } });
  const result = $("handover-result"), peer = node("pre", "Open the placeholders-only peer view."), peerStatus = node("p", "", "hint");
  result.replaceChildren(node("h2", `Clean package for ${id}`), safeManifest(manifest));
  const noteLabel = node("label", "Peer-check note (a fixed code)"), note = node("select");
  for (const code of ["CHECKED", "REVIEW_REQUIRED"]) { const option = node("option", why(code)); option.value = code; note.append(option); }
  noteLabel.append(note);
  let peerLoaded = false;
  const check = button("Mark peer-checked", () => action(async () => {
    if (!peerLoaded) throw new GateError("Open and review the peer view first.");
    await api(`/api/handover/${idPath(id)}/peer-check`, { method: "POST", body: { checked: true, note: note.value } });
    peerStatus.textContent = "Peer check recorded; this is not confirmation or approval.";
  }), { disabled: true });
  if (isOperator()) check.hidden = true;  // the gate refuses a peer check from the Operator's session
  const controls = node("div", null, "actions");
  controls.append(button("Open the peer view (placeholders only)", () => action(async () => {
    const data = await api(`/api/handover/${idPath(id)}/peer-view`);
    if (typeof data.text !== "string") throw new GateError("Incomplete peer view.");
    peer.textContent = data.text; peerLoaded = true; check.disabled = false;
  })), check, button("Download the approved zip (no vault)", () => action(() => downloadHandover(id)), { primary: true }));
  result.append(controls, peer, noteLabel, peerStatus);
}
async function downloadHandover(id) {
  const job = await api(`/api/jobs/${idPath(id)}`);
  if (["local", "LOCAL_ONLY"].includes(job.route) || mandatoryLocal(job.marking ?? job.marking_class) || !approved(job)) throw new GateError("Download held: no current approved cloud package.");
  const response = await request(`/api/handover/${idPath(id)}/download`, { accept: "application/zip" });
  if (!/application\/(zip|x-zip-compressed|octet-stream)/i.test(response.headers.get("content-type") || "")) throw new GateError("The download is not a zip.");
  const url = URL.createObjectURL(await response.blob()), anchor = node("a");
  anchor.href = url; anchor.download = `themis-${id.replace(/[^a-zA-Z0-9_-]/g, "_")}.zip`;
  document.body.append(anchor); anchor.click(); anchor.remove(); setTimeout(() => URL.revokeObjectURL(url), 30000);
  notice("Clean zip downloaded. Never add originals or the vault.");
}

/* ---------------------------------------------------------------------------------------- settings ---- */
const FLAG_WORDS = {
  pilot_fixture_enabled: "Test mode: the gate approves routine cloud jobs by itself (pilot fixture)",
  operator_console_enabled: "Operator console in the browser (for the whole gate, from the configuration file)"
};
const RISK_TONES = { "changes what is released": "stop", "can make the gate refuse to start": "stop", "changes friction": "held", cosmetic: "" };
function renderSettings() {
  $("local-target").value = state.settings.local_target || "laptop";
  const flags = {
    ...(state.settings.pilot_flags || {}),
    pilot_fixture_enabled: state.settings.pilot_fixture_enabled,
    operator_console_enabled: state.settings.operator_console_enabled
  };
  $("pilot-flags").replaceChildren(...Object.entries(flags).filter(([, value]) => typeof value === "boolean")
    .flatMap(([name, value]) => {
      const dt = node("dt", FLAG_WORDS[name] || name), dd = node("dd");
      dd.append(chip(value ? "On" : "Off", value ? "held" : ""), document.createTextNode(` ${name}`));
      return [dt, dd];
    }));
  $("operator-group").hidden = !operatorEnabled();
  $("pilot-band").hidden = !pilotOn();
  $("save-settings").disabled = !state.ready || isOperator();
}
function configValue(value) {
  if (typeof value === "boolean") return value ? "true" : "false";
  if (Array.isArray(value)) return value.length ? value.map(item => typeof item === "string" ? item : JSON.stringify(item)).join(", ") : "(empty list)";
  if (value === null) return "(not set)";
  if (typeof value === "object") return JSON.stringify(value, null, 1);
  if (value === "") return "(empty)";
  return String(value);
}
function renderConfig() {
  const box = $("config-in-force"), config = state.status?.config;
  if (state.statusSource !== "ok") {
    box.replaceChildren(node("p", state.statusSource === "missing"
      ? `${NOT_FROM_GATE} It has no read-only view of its configuration. The file it loaded is the one named by --config, by THEMIS_CONFIG, or config/local.toml in the folder it was started from.`
      : "Not available: the gate did not answer the status request.", "callout"));
    return;
  }
  if (!config || unavailable("config")) { box.replaceChildren(node("p", notAvailable("config"), "callout")); return; }
  box.replaceChildren(fields([
    ["File", plain(config.path)], ["Loaded", date(config.loaded_at)],
    ["SHA-256 of the file as loaded", plain(config.sha256)]
  ]));
  const tables = config.tables && typeof config.tables === "object" ? config.tables : {};
  if (!Object.keys(tables).length) box.append(node("p", "The gate supplied no values.", "hint"));
  for (const [name, values] of Object.entries(tables)) {
    const section = node("section", null, "config-table");
    section.append(node("h3", name ? `[${name}]` : "(top level)"));
    const list = node("div", null, "rows");
    const entries = values && typeof values === "object" && !Array.isArray(values) ? Object.entries(values) : [["(value)", values]];
    for (const [key, value] of entries) {
      const meta = SETTINGS_META[name]?.[key];
      const item = node("div", null, "row"), keyCell = node("div"), valueCell = node("div"), grade = node("div", null, "grade");
      keyCell.append(node("div", key, "key"));
      valueCell.append(node("div", configValue(value), "value"),
        node("p", meta ? meta.meaning : "No description of this key in this version of the page.", "hint"));
      if (meta) grade.append(chip(meta.risk.charAt(0).toUpperCase() + meta.risk.slice(1), RISK_TONES[meta.risk] ?? ""),
        node("span", meta.when.charAt(0).toUpperCase() + meta.when.slice(1), "hint"));
      item.append(keyCell, valueCell, grade);
      list.append(item);
    }
    section.append(list);
    box.append(section);
  }
  // Review M4: keys the gate's code does not read are counted by the server, never named (a name or value could hold
  // anything). Say how many, per table, so a misspelt key does not silently vanish (DD-75).
  const unlisted = config.unlisted_keys && typeof config.unlisted_keys === "object" ? config.unlisted_keys : null;
  if (!unlisted) box.append(node("p", "Whether the file holds settings the gate does not read: not supplied by this gate.", "hint"));
  else for (const [name, count] of Object.entries(unlisted)) {
    if (!Number.isInteger(count) || count < 1) continue;
    const where = name === "(top level)" ? "outside every table" : `in [${name}]`;
    box.append(node("p", `${plural(count, "setting")} ${where} ${count === 1 ? "is" : "are"} not read by the gate and ${count === 1 ? "is" : "are"} not shown.`, "callout held"));
  }
}
async function saveSettings() {
  if (!state.ready) throw new GateError("Settings are not ready.");
  const local = $("default-local").value, cloud = $("default-cloud").value;
  if (!state.models.local.some(model => model.id === local && localFits(model))
      || !state.models.cloud.some(model => model.id === cloud)) throw new GateError("Choose eligible defaults.");
  $("save-settings").disabled = true;
  try {
    state.settings = await api("/api/settings", { method: "POST", body: {
      local_target: "laptop", default_local_model: local, default_cloud_model: cloud
    } });
    renderSettings(); notice("Defaults saved for this run of the gate. Rehearsal switches were not changed.");
  } finally { $("save-settings").disabled = !state.ready || isOperator(); }
}

/* --------------------------------------------------------------------------------------- navigation ---- */
const OPERATOR_SCREENS = new Set(["queue", "review"]);
async function showScreen(name) {
  if (OPERATOR_SCREENS.has(name) && !operatorEnabled()) throw new GateError("The Operator console is disabled.");
  state.screen = name;
  for (const screen of document.querySelectorAll(".screen")) screen.hidden = screen.id !== `screen-${name}`;
  for (const control of document.querySelectorAll("[data-screen]")) {
    if (control.dataset.screen === name) control.setAttribute("aria-current", "page"); else control.removeAttribute("aria-current");
  }
  $("main").focus({ preventScroll: true });
  $("main").scrollTop = 0;
  if (name === "overview") renderOverview();
  if (name === "settings") renderConfig();
  if (state.ready && name === "jobs") await loadJobs();
  if (state.ready && name === "queue") await loadOperator();
  if (state.ready && name === "review") {
    if (!state.queue.length) await loadOperator(); else await renderReview();
  }
}
async function refreshOverview() {
  await Promise.all([loadStatus(), loadHealth(), quietly(loadRuntime), quietly(loadCanary), quietly(loadJobCounts)]);
  if (operatorEnabled() && holdsOperator()) await quietly(async () => {
    const data = await api("/api/operator/queue"); state.queue = listResponse(data, "jobs"); updateCounts();
  });
  renderRole(); applyRole(); renderOverview();
}

$("composer").addEventListener("submit", event => { event.preventDefault(); action(checkDraft); });
$("prompt").addEventListener("input", invalidate);
for (const id of ["chat-local", "chat-cloud"]) $(id).addEventListener("change", () => { state.retry = null; invalidate(); setBusy(false); });
$("discard-preview").addEventListener("click", () => { state.retry = null; invalidate(); setBusy(false); });
$("files").addEventListener("change", event => action(() => readFiles(event.target.files)));
for (const eventName of ["dragenter", "dragover"]) $("drop-zone").addEventListener(eventName, event => {
  event.preventDefault(); if (!state.busy && !state.reading) $("drop-zone").classList.add("dragging");
});
$("drop-zone").addEventListener("dragleave", () => $("drop-zone").classList.remove("dragging"));
$("drop-zone").addEventListener("drop", event => {
  event.preventDefault(); $("drop-zone").classList.remove("dragging");
  if (event.dataTransfer.files.length) action(() => readFiles(event.dataTransfer.files));
  else fail(new GateError("Drop local text files only; remote links are unsupported."));
});
window.addEventListener("dragover", event => event.preventDefault());
window.addEventListener("drop", event => event.preventDefault());
$("new-chat").addEventListener("click", () => {
  if (state.busy || state.reading) return;
  if ((state.turns.length || state.held.size || $("prompt").value || state.attachments.length)
      && !window.confirm("Discard page-memory conversation and stop polling? Backend jobs are not cancelled.")) return;
  for (const record of state.held.values()) clearTimeout(record.timer);
  state.held.clear(); state.turns = []; state.attachments = []; state.retry = null; state.localOnly = false;
  state.conversation = crypto.randomUUID(); $("prompt").value = ""; $("local-lock").hidden = true;
  $("messages").replaceChildren(node("p", "Start with a synthetic question or attach supported text files.", "empty"), findings);
  invalidate(); renderAttachments(); setBusy(false); $("prompt").focus();
});
for (const control of document.querySelectorAll("[data-screen]")) control.addEventListener("click", () => {
  state.navigated = true;
  action(() => showScreen(control.dataset.screen));
});
$("refresh-overview").addEventListener("click", () => action(refreshOverview));
$("refresh-models").addEventListener("click", () => action(async () => {
  if (state.busy) throw new GateError("Wait for the current send."); invalidate(); await loadModels(); await loadCapacity(); await loadRuntime();
}));
$("refresh-jobs").addEventListener("click", () => action(loadJobs));
$("canary-run").addEventListener("click", () => action(runCanary));
$("job-filter").addEventListener("submit", event => { event.preventDefault(); action(loadJobs); });
$("clear-filter").addEventListener("click", () => { $("job-status").value = ""; action(loadJobs); });
$("refresh-operator").addEventListener("click", () => action(loadOperator));
$("back-to-queue").addEventListener("click", () => action(() => showScreen("queue")));
$("close-drawer").addEventListener("click", () => $("job-drawer").close());
$("handover-form").addEventListener("submit", event => { event.preventDefault(); action(buildHandover); });
$("settings-form").addEventListener("submit", event => { event.preventDefault(); action(saveSettings); });
window.addEventListener("pagehide", () => {
  state.stopped = true; state.controller?.abort(); stopProgress(); clearInterval(state.background);
  for (const record of state.held.values()) clearTimeout(record.timer);
  for (const record of state.calibrations.values()) clearTimeout(record.timer);
  state.held.clear(); state.calibrations.clear(); state.turns = []; state.attachments = [];
  state.preview = null; state.retry = null; $("messages").replaceChildren(); $("handover-result").replaceChildren(); $("prompt").value = "";
  $("operator-queue").replaceChildren(); $("review-content").replaceChildren();
});
window.addEventListener("pageshow", event => { if (event.persisted) location.reload(); });
async function boot() {
  fillStatusFilter();
  await action(async () => {
    const catalogue = await api("/api/reasons");
    installReasons(catalogue.reasons, catalogue.next_steps);
    state.settings = await api("/api/settings"); await loadModels();
    state.ready = true; populateModels(); renderSettings(); setBusy(false);
    notice("Local session ready. Synthetic data only; check before sending.");
  });
  await Promise.all([loadStatus(), loadHealth()]);
  renderRole(); applyRole(); renderSettings();
  if (state.ready && isOperator()) notice("Operator session ready. Synthetic data only.");
  if (state.ready) {
    await action(loadCapacity); await action(loadRuntime); await action(loadCanary); await quietly(loadJobCounts);
    if (operatorEnabled() && holdsOperator()) await quietly(async () => {
      const data = await api("/api/operator/queue"); state.queue = listResponse(data, "jobs"); updateCounts();
    });
  }
  else notice("The app is not ready. Sending remains disabled. Reopen through the local launcher.");
  renderOverview();
  if (!state.navigated && isOperator() && operatorEnabled()) await action(() => showScreen("queue"));
  document.body.dataset.booted = "true";  // the first full render is done (the layout tests wait for it)
  // A quiet refresh of the role, the counts and the Overview; never the queue's or the chat's content.
  state.background = setInterval(() => {
    if (state.stopped || state.busy) return;
    quietly(async () => {
      await loadStatus(); renderRole(); applyRole();
      await quietly(loadJobCounts);
      if (state.screen === "overview") { await quietly(loadRuntime); await quietly(loadCanary); renderOverview(); }
    });
  }, 30000);
}
boot();
