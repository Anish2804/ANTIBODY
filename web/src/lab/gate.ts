/** Browser counterpart of antibody.workbench.gate. */
import { binomialUpperBound, groupedBootstrap } from "../metrics";
import { argmax } from "./attribution";

const BINS = 10;

export interface Limits {
  min_cases: number;
  max_broken: number;
  max_accuracy_loss: number;
  max_label_drop: number;
  min_label_cases: number;
  max_calibration_increase: number;
  protected_label: string | null;
}
export const LIMITS: Limits = {
  min_cases: 200, max_broken: 0.02, max_accuracy_loss: 0.01, max_label_drop: 0.05, min_label_cases: 20,
  max_calibration_increase: 0.02, protected_label: null,
};

export interface LabelMetrics { cases: number; precision: number; recall: number; f1: number }
export interface Metrics {
  cases: number;
  accuracy: number;
  precision: number;
  recall: number;
  f1: number;
  loss: number;
  calibration_error: number;
  labels: Record<string, LabelMetrics>;
}
export interface Rule { code: string; value: number | boolean | null; limit: number | boolean; passed: boolean; otherwise: "REJECT" | "HOLD" }
export interface Verdict {
  outcome: "ELIGIBLE" | "HOLD" | "REJECT";
  reasons: string[];
  rules: Rule[];
  worst_label: string | null;
  before: Metrics;
  after: Metrics;
  fixed: number;
  broken: number;
  still_right: number;
  still_wrong: number;
  accuracy_change: [number, number];
  mcnemar_p: number;
}

export function metrics(p: Float64Array, truth: number[], labels: string[]): Metrics {
  const k = labels.length;
  const found = new Int32Array(k), real = new Int32Array(k), hit = new Int32Array(k);
  const gap = new Float64Array(BINS);
  let right = 0, loss = 0;
  truth.forEach((t, i) => {
    const a = argmax(p, i, k);
    const sure = p[i * k + a]!;
    found[a]!++;
    real[t]!++;
    if (a === t) { hit[t]!++; right++; }
    gap[Math.min(Math.floor(sure * BINS), BINS - 1)]! += Number(a === t) - sure;
    loss -= Math.log(Math.max(p[i * k + t]!, 1e-300));
  });
  const each = labels.map((_, j): LabelMetrics => {
    const precision = found[j] ? hit[j]! / found[j]! : 0;
    const recall = real[j] ? hit[j]! / real[j]! : 0;
    return { cases: real[j]!, precision, recall, f1: precision + recall ? (2 * precision * recall) / (precision + recall) : 0 };
  });
  const present = each.filter((m) => m.cases);
  const mean = (name: "precision" | "recall" | "f1") => present.reduce((s, m) => s + m[name], 0) / present.length;
  return {
    cases: truth.length, accuracy: right / truth.length, precision: mean("precision"), recall: mean("recall"), f1: mean("f1"),
    loss: loss / truth.length, calibration_error: gap.reduce((s, g) => s + Math.abs(g), 0) / truth.length,
    labels: Object.fromEntries(labels.map((l, j) => [l, each[j]!])),
  };
}

/** Two-sided exact McNemar p-value. */
function mcnemar(fixed: number, broken: number): number {
  const n = fixed + broken;
  if (!n) return 1;
  let term = 0.5 ** n, tail = 0;
  for (let i = 0; i <= Math.min(fixed, broken); i++) {
    tail += term;
    term *= (n - i) / (i + 1);
  }
  return Math.min(1, 2 * tail);
}

export function judge(
  before: Float64Array, after: Float64Array, truth: number[], labels: string[], limits: Limits,
  facts: { targetsFixed: number; targets: number; leaked: number; changed: boolean },
): Verdict {
  const k = labels.length;
  const was = truth.map((t, i) => argmax(before, i, k) === t);
  const now = truth.map((t, i) => argmax(after, i, k) === t);
  const count = (a: boolean, b: boolean) => was.filter((w, i) => w === a && now[i] === b).length;
  const fixed = count(false, true), broken = count(true, false);
  const change = groupedBootstrap(was.map((w, i) => Number(now[i]) - Number(w)), truth.map((_, i) => String(i)));
  const old = metrics(before, truth, labels), fresh = metrics(after, truth, labels);
  const bound = binomialUpperBound(broken, was.filter(Boolean).length);
  let worst: string | null = null, drop = -Infinity;
  for (const label of labels) {
    if (old.labels[label]!.cases < limits.min_label_cases) continue;
    const d = old.labels[label]!.recall - fresh.labels[label]!.recall;
    if (d > drop) { drop = d; worst = label; }
  }
  const calibration = fresh.calibration_error - old.calibration_error;
  const rule = (code: string, value: Rule["value"], limit: Rule["limit"], passed: boolean, otherwise: Rule["otherwise"] = "REJECT"): Rule => ({ code, value, limit, passed, otherwise });
  const rules = [
    rule("MODEL_CHANGED", facts.changed, true, facts.changed),
    rule("NO_TEST_CASE_IN_TRAINING", facts.leaked, 0, facts.leaked === 0),
    rule("TARGETS_FIXED", facts.targetsFixed, facts.targets, facts.targetsFixed === facts.targets),
    rule("BROKEN_ANSWERS", bound, limits.max_broken, bound <= limits.max_broken),
    rule("ACCURACY_CHANGE", change[0], -limits.max_accuracy_loss, change[0] >= -limits.max_accuracy_loss),
    rule("WORST_LABEL_DROP", worst === null ? null : drop, limits.max_label_drop, worst === null || drop <= limits.max_label_drop),
    rule("CALIBRATION_CHANGE", calibration, limits.max_calibration_increase, calibration <= limits.max_calibration_increase),
    rule("ENOUGH_CASES", truth.length, limits.min_cases, truth.length >= limits.min_cases, "HOLD"),
  ];
  if (limits.protected_label !== null) {
    const own = labels.indexOf(limits.protected_label);
    const lost = truth.filter((t, i) => t === own && was[i] && !now[i]).length;
    rules.push(rule("PROTECTED_LABEL", lost, 0, lost === 0));
  }
  const failed = rules.filter((r) => !r.passed);
  return {
    outcome: !failed.length ? "ELIGIBLE" : failed.some((r) => r.otherwise === "REJECT") ? "REJECT" : "HOLD",
    reasons: failed.map((r) => r.code), rules, worst_label: worst, before: old, after: fresh,
    fixed, broken, still_right: count(true, true), still_wrong: count(false, false), accuracy_change: change, mcnemar_p: mcnemar(fixed, broken),
  };
}
