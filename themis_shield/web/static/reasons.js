/* Exact server codes; unknown-code fallback remains deliberately visible.
   The reason catalogue comes from GET /api/reasons: {reasons: {code: text}} and, from gates that have it,
   {next_steps: {code: text}}: one sentence saying what a person can do. Without next_steps the page says so in
   plain words; it never invents a next step. */
import { node } from "./render.js";

let reasons = Object.freeze({});
let steps = null;
export function installReasons(value, nextSteps) {
  if (!value || typeof value !== "object" || Array.isArray(value)) throw new Error("Invalid reason catalogue.");
  const clean = {};
  for (const [code, text] of Object.entries(value)) {
    if (typeof text !== "string" || !text.trim()) throw new Error("Incomplete reason catalogue.");
    clean[code] = text;
  }
  reasons = Object.freeze(clean);
  steps = null;
  if (nextSteps && typeof nextSteps === "object" && !Array.isArray(nextSteps)) {
    const next = {};
    for (const [code, text] of Object.entries(nextSteps)) if (typeof text === "string" && text.trim()) next[code] = text;
    steps = Object.freeze(next);
  }
}
export function hasNextSteps() { return steps !== null; }
export function why(code) {
  if (Array.isArray(code)) return code.map(why).join(" ");
  if (!code) return "No additional reason supplied.";
  return reasons[code] ||
    `The gate supplied reason code ${String(code)}. No further explanation is mapped in this app.`;
}
export function nextStep(code) {
  return steps && typeof code === "string" && Object.hasOwn(steps, code) ? steps[code] : null;
}
/* A reason as a person reads it: the plain text, then what to do, then the code, small. `text` replaces the
   catalogue text of a single code (an empty string leaves it out, when the reason is already written above). */
export function reasonBlock(code, { text } = {}) {
  const codes = (Array.isArray(code) ? code : [code]).filter(item => typeof item === "string" && item);
  const box = node("div", null, "reasons");
  if (!codes.length) { box.append(node("p", why(null), "muted")); return box; }
  for (const item of codes) {
    const block = node("div", null, "reason");
    const said = text === undefined || codes.length !== 1 ? why(item) : text;
    if (said) block.append(node("p", said, "reason-text"));
    const step = nextStep(item);
    const next = node("p", null, step ? "reason-next" : "reason-next missing");
    if (step) next.append(node("strong", "What to do: "), document.createTextNode(step));
    else next.textContent = steps === null
      ? "What to do: not given by this version of the gate."
      : "What to do: not given for this reason.";
    block.append(next, node("p", `Code ${item}`, "reason-code"));
    box.append(block);
  }
  return box;
}
