/** What the engine's codes mean, in the words shown to people. */
import type { Method } from "./attribution";
import type { Rule } from "./gate";
import type { Step } from "./runtime";

/** Rankings a service may report beside those of this browser. */
export type Ranking = Method | "keyword";

export const METHOD_NAMES: Record<Ranking, string> = {
  keyword: "Shared words (BM25)",
  influence: "Influence function", gradient: "Gradient alignment", checkpoints: "Checkpoints (TracIn)",
  neighbours: "Similar text, other label", random: "Random order",
};

export const METHOD_NOTES: Record<Ranking, string> = {
  keyword: "Looks for records that share rare words with the question. Uses no model.",
  influence: "Estimates how the error would change if the record were removed and the model retrained.",
  gradient: "Compares training directions only and ignores how records interact.",
  checkpoints: "Adds up gradient products along a separate gradient descent run.",
  neighbours: "Looks for similar texts that carry a different label. Uses no model.",
  random: "The floor that every method has to beat.",
};

const PROBLEMS: Record<string, string> = {
  MISSING_TEXT: "had no text", MISSING_LABEL: "had no label", LABEL_TOO_LONG: "had a label over 100 characters",
  TEXT_SHORTENED: "were cut to 2,000 characters", UNKNOWN_SPLIT: "named an unknown split and were assigned one",
};
export const problemText = (code: string, count: number) => `${count} ${count === 1 ? "row" : "rows"} ${PROBLEMS[code] ?? code}`;

const share = (v: Rule["value"] | Rule["limit"]) => (typeof v === "number" ? `${(v * 100).toFixed(1)}%` : "none");
const points = (v: Rule["value"] | Rule["limit"]) => {
  if (typeof v !== "number") return "none";
  const size = Math.abs(v * 100).toFixed(1);
  return `${v < 0 && size !== "0.0" ? "\u2212" : ""}${size} points`;
};
const whole = (v: Rule["value"] | Rule["limit"]) => String(v ?? "none");

export const RULES: Record<string, { name: string; show: (v: Rule["value"] | Rule["limit"]) => string; limit: string }> = {
  MODEL_CHANGED: { name: "The model changed", show: (v) => (v ? "yes" : "no"), limit: "must be" },
  NO_TEST_CASE_IN_TRAINING: { name: "Test questions added to training", show: whole, limit: "exactly" },
  TARGETS_FIXED: { name: "Chosen wrong answers now right", show: whole, limit: "all" },
  BROKEN_ANSWERS: { name: "Right answers that broke, upper bound", show: share, limit: "at most" },
  ACCURACY_CHANGE: { name: "Accuracy change, lower bound", show: points, limit: "at least" },
  WORST_LABEL_DROP: { name: "Largest loss for one label", show: points, limit: "at most" },
  CALIBRATION_CHANGE: { name: "Calibration error change", show: points, limit: "at most" },
  ENOUGH_CASES: { name: "Test questions", show: whole, limit: "at least" },
  PROTECTED_LABEL: { name: "New errors in the protected label", show: whole, limit: "exactly" },
};

const STAGES: Record<string, string> = {
  "download model": "Downloading the language model", "encode train": "Reading the training texts", "encode dev": "Reading the practice questions",
  "encode test": "Reading the test questions", encode: "Reading the text", train: "Training", attribute: "Ranking the training records",
  retrain: "Retraining without one record at a time", "check labels": "Checking labels against the rest of the data", repair: "Retraining on the changed data",
  compare: "Judging the alternatives", "start model": "Unpacking the language model",
  "answer faulty": "The model before the repair is writing", "answer repaired": "The repaired model is writing",
};
export function stepText({ stage, done, total }: Step): string {
  const name = STAGES[stage] ?? stage;
  if (stage === "download model") return `${name}: ${(done / 1e6).toFixed(0)} of ${(total / 1e6).toFixed(0)} MB`;
  if (stage === "start model") return name;
  if (stage.startsWith("answer ")) return `${name}: ${done} tokens`;
  return total ? `${name}: ${done} of ${total}` : `${name}: step ${done}`;
}

export const label = (name: string) => name.replaceAll("_", " ");
export const seconds = (s: number) => (s < 1 ? `${Math.round(s * 1000)} ms` : `${s.toFixed(1)} s`);
