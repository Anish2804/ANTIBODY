import { fixRate, groupedBootstrap, netGain, regressionRate, transitions } from "./metrics";
import type { Case, Evidence, Transitions } from "./types";

export interface Request {
  baseline: string;
  candidate: string;
  seeds: string[];
  /** Only cohorts whose training labels were corrupted. */
  targetOnly: boolean;
}

export interface Summary {
  transitions: Transitions;
  fixRate: number | null;
  regressionRate: number | null;
  gain: number;
  interval: [number, number];
  baselineAccuracy: number;
  candidateAccuracy: number;
  cases: number;
}

export interface Result {
  benefit: Summary;
  retention: Summary;
  /** Distinct groups the baseline passes in every selected seed's run, and how many regress. */
  retentionSupport: number;
  retentionFailures: number;
}

const pick = (outcomes: string, keep: boolean[]) =>
  [...outcomes].filter((_, i) => keep[i]).join("");

function summarize(baseline: string[], candidate: string[], cases: Case[]): Summary {
  const counts = baseline.map((b, s) => transitions(b, candidate[s]!));
  const total = counts.reduce((a, b) => ({
    pass_pass: a.pass_pass + b.pass_pass,
    fail_to_pass: a.fail_to_pass + b.fail_to_pass,
    pass_to_fail: a.pass_to_fail + b.pass_to_fail,
    fail_fail: a.fail_fail + b.fail_fail,
  }));
  const observations = cases.length * baseline.length;
  // Average seeds within a case first: repeated runs are not additional cases.
  const deltas = cases.map((_, i) => {
    let sum = 0;
    baseline.forEach((b, s) => (sum += Number(candidate[s]![i]) - Number(b[i])));
    return sum / baseline.length;
  });
  return {
    transitions: total,
    fixRate: fixRate(total),
    regressionRate: regressionRate(total),
    gain: netGain(total)!,
    interval: groupedBootstrap(deltas, cases.map((c) => c.group)),
    baselineAccuracy: (total.pass_pass + total.pass_to_fail) / observations,
    candidateAccuracy: (total.pass_pass + total.fail_to_pass) / observations,
    cases: cases.length,
  };
}

export function compute(evidence: Evidence, request: Request): Result {
  const outcomes = (arm: string, split: "lockbox" | "retention") =>
    request.seeds.map((seed) => evidence.runs[seed]![arm]![split]);
  const keep = evidence.cases.lockbox.map((c) => !request.targetOnly || c.target);
  const benefit = summarize(
    outcomes(request.baseline, "lockbox").map((o) => pick(o, keep)),
    outcomes(request.candidate, "lockbox").map((o) => pick(o, keep)),
    evidence.cases.lockbox.filter((_, i) => keep[i]),
  );
  const before = outcomes(request.baseline, "retention");
  const after = outcomes(request.candidate, "retention");
  const supported = new Set<string>();
  const failed = new Set<string>();
  evidence.cases.retention.forEach((c, i) => {
    if (!before.every((o) => o[i] === "1")) return;
    supported.add(c.group);
    if (after.some((o) => o[i] === "0")) failed.add(c.group);
  });
  return {
    benefit,
    retention: summarize(before, after, evidence.cases.retention),
    retentionSupport: supported.size,
    retentionFailures: failed.size,
  };
}
