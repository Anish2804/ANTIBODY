/** Browser counterparts of antibody.evals.scoring and antibody.domain.gates. Parity is tested. */
import type { Transitions } from "./types";

export function transitions(baseline: string, candidate: string): Transitions {
  if (baseline.length !== candidate.length) throw new Error("unpaired outcomes");
  const counts = { pass_pass: 0, fail_to_pass: 0, pass_to_fail: 0, fail_fail: 0 };
  for (let i = 0; i < baseline.length; i++) {
    const before = baseline[i] === "1";
    const after = candidate[i] === "1";
    if (before) counts[after ? "pass_pass" : "pass_to_fail"]++;
    else counts[after ? "fail_to_pass" : "fail_fail"]++;
  }
  return counts;
}

const ratio = (part: number, whole: number) => (whole > 0 ? part / whole : null);

export const fixRate = (t: Transitions) => ratio(t.fail_to_pass, t.fail_to_pass + t.fail_fail);
export const regressionRate = (t: Transitions) => ratio(t.pass_to_fail, t.pass_pass + t.pass_to_fail);
export const netGain = (t: Transitions) =>
  ratio(t.fail_to_pass - t.pass_to_fail, t.pass_pass + t.fail_to_pass + t.pass_to_fail + t.fail_fail);

/** log(n!) by direct summation: exact enough and simple for the few hundred cases used here. */
function logFactorial(n: number): number {
  let sum = 0;
  for (let i = 2; i <= n; i++) sum += Math.log(i);
  return sum;
}

/** One-sided exact upper bound on a failure probability. */
export function binomialUpperBound(failures: number, total: number, confidence = 0.95): number {
  if (total === 0 || failures === total) return 1;
  const choose = Array.from(
    { length: failures + 1 },
    (_, k) => logFactorial(total) - logFactorial(k) - logFactorial(total - k),
  );
  let low = failures / total;
  let high = 1;
  for (let step = 0; step < 60; step++) {
    const p = (low + high) / 2;
    let cumulative = 0;
    for (let k = 0; k <= failures; k++) {
      cumulative += Math.exp(choose[k]! + k * Math.log(p) + (total - k) * Math.log1p(-p));
    }
    if (cumulative > 1 - confidence) low = p;
    else high = p;
  }
  return high;
}

/** Small seeded generator, so a repeated calculation shows the same interval. */
function mulberry32(seed: number): () => number {
  let state = seed;
  return () => {
    state = (state + 0x6d2b79f5) | 0;
    let t = Math.imul(state ^ (state >>> 15), 1 | state);
    t = (t + Math.imul(t ^ (t >>> 7), 61 | t)) ^ t;
    return ((t ^ (t >>> 14)) >>> 0) / 4294967296;
  };
}

/** Percentile bootstrap of the mean delta over whole groups. */
export function groupedBootstrap(deltas: number[], groups: string[], draws = 4000): [number, number] {
  const index = new Map<string, number>();
  const sums: number[] = [];
  const sizes: number[] = [];
  deltas.forEach((delta, i) => {
    const group = groups[i]!;
    if (!index.has(group)) {
      index.set(group, sums.length);
      sums.push(0);
      sizes.push(0);
    }
    const g = index.get(group)!;
    sums[g]! += delta;
    sizes[g]! += 1;
  });
  const random = mulberry32(727);
  const means = new Float64Array(draws);
  for (let d = 0; d < draws; d++) {
    let sum = 0;
    let size = 0;
    for (let k = 0; k < sums.length; k++) {
      const g = Math.floor(random() * sums.length);
      sum += sums[g]!;
      size += sizes[g]!;
    }
    means[d] = sum / size;
  }
  means.sort();
  return [means[Math.floor(draws * 0.025)]!, means[Math.ceil(draws * 0.975) - 1]!];
}

/** Mean share of hits among the first ``depth`` records, over the incidents of one seed. */
export function precisionAt(hits: string[], depth: number): number {
  const shares = hits.map((h) => [...h.slice(0, depth)].filter((c) => c === "1").length / depth);
  return shares.reduce((a, b) => a + b, 0) / shares.length;
}

export interface GateInput {
  benefitLower: number;
  minBenefit: number;
  retentionFailures: number;
  retentionSupport: number;
  minSupport: number;
  maxRegression: number;
}

export interface GateResult {
  outcome: "REJECT" | "HOLD" | "ELIGIBLE";
  upperBound: number;
  reasons: string[];
}

/** The benefit and retention rules of the release gate, with rejection taking precedence. */
export function decide(g: GateInput): GateResult {
  const upperBound = binomialUpperBound(g.retentionFailures, g.retentionSupport);
  const reject: string[] = [];
  const hold: string[] = [];
  if (g.retentionSupport < g.minSupport) hold.push("RETENTION_SAMPLE_INSUFFICIENT");
  else if (upperBound > g.maxRegression) reject.push("RETENTION_REGRESSION");
  if (g.benefitLower < g.minBenefit) hold.push("BENEFIT_BELOW_MINIMUM");
  const outcome = reject.length ? "REJECT" : hold.length ? "HOLD" : "ELIGIBLE";
  return { outcome, upperBound, reasons: [...reject, ...hold] };
}
