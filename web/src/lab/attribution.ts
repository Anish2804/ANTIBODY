/** Browser counterpart of antibody.workbench.attribution. Higher scores are more suspect. */
import { bucket } from "./dataset";
import { curvature, descend, fit, logSoftmax, multiply, multiplyTransposed, probabilities, residual, solve, type Matrix, type Problem } from "./linear";

export const METHODS = ["influence", "gradient", "checkpoints", "neighbours", "random"] as const;
export type Method = (typeof METHODS)[number];
const DESCENT_STEPS = 200;
const CHECKPOINTS = 5;
const SOLVER_TOLERANCE = 1e-8;

/** <along, gradient of each record's loss> without forming any record's gradient. */
function pull(problem: Problem, w: Float64Array, along: Float64Array): Float64Array {
  const k = problem.classes;
  const projected = multiply(problem.features, along, k);
  const r = residual(problem, w);
  const out = new Float64Array(problem.targets.length);
  for (let i = 0; i < r.length; i++) out[Math.floor(i / k)]! += projected[i]! * r[i]!;
  return out;
}

export function queryGradient(x: Matrix, answers: number[], w: Float64Array, k: number): Float64Array {
  const p = probabilities(x, w, k);
  answers.forEach((a, i) => (p[i * k + a]! -= 1));
  return multiplyTransposed(x, p, k);
}

export const influenceDirection = (problem: Problem, w: Float64Array, x: Matrix, answers: number[]) =>
  solve(curvature(problem, w), queryGradient(x, answers, w, problem.classes), SOLVER_TOLERANCE);

const negate = (v: Float64Array) => v.map((n) => -n);

export function score(method: Method, problem: Problem, w: Float64Array, x: Matrix, answers: number[], ids: string[]): { scores: Float64Array; details: Record<string, number> } {
  const k = problem.classes;
  switch (method) {
    case "influence": {
      const found = influenceDirection(problem, w, x, answers);
      return { scores: negate(pull(problem, w, found.x)), details: { solver_residual: found.residual } };
    }
    case "gradient":
      return { scores: negate(pull(problem, w, queryGradient(x, answers, w, k))), details: {} };
    case "checkpoints": {
      const { kept, rate } = descend(problem, DESCENT_STEPS, CHECKPOINTS);
      const scores = new Float64Array(ids.length);
      for (const at of kept) pull(problem, at, queryGradient(x, answers, at, k)).forEach((v, i) => (scores[i]! -= rate * v));
      return { scores, details: { steps: DESCENT_STEPS, checkpoints: CHECKPOINTS } };
    }
    case "neighbours": {
      // X^T of the queries is a columns x queries matrix, so this yields every record-query product.
      const q = x.rows;
      const identity = new Float64Array(q * q);
      for (let i = 0; i < q; i++) identity[i * q + i] = 1;
      const near = multiply(problem.features, multiplyTransposed(x, identity, q), q);
      // The bias column adds 1 to every product.
      const scores = new Float64Array(ids.length);
      for (let i = 0; i < ids.length; i++) for (let j = 0; j < q; j++) if (problem.targets[i] !== answers[j]) scores[i]! += near[i * q + j]! - 1;
      return { scores, details: {} };
    }
    case "random":
      return { scores: Float64Array.from(ids, (id) => bucket(`shuffle/${id}`, 0)), details: {} };
  }
}

export const order = (scores: Float64Array): number[] =>
  Array.from(scores, (_, i) => i).sort((a, b) => scores[b]! - scores[a]! || a - b);

export function queryLoss(x: Matrix, answers: number[], w: Float64Array, k: number): number {
  const logs = logSoftmax(multiply(x, w, k), k);
  return answers.reduce((sum, a, i) => sum - logs[i * k + a]!, 0);
}

/** One retraining task. It can be sent to another thread. */
export interface LeaveOut { problem: Problem; weights: Float64Array; x: Matrix; answers: number[]; before: number }

/** The causal test: retrain without a group and measure how the queried loss changes. */
export function leaveOut({ problem, weights, x, answers, before }: LeaveOut, group: number[]): number {
  const importance = problem.importance.slice();
  for (const i of group) importance[i] = 0;
  return queryLoss(x, answers, fit({ ...problem, importance }, weights).weights, problem.classes) - before;
}

export function correlation(a: number[], b: number[]): number | null {
  const mean = (v: number[]) => v.reduce((s, n) => s + n, 0) / v.length;
  const ma = mean(a), mb = mean(b);
  let xy = 0, xx = 0, yy = 0;
  a.forEach((v, i) => {
    xy += (v - ma) * (b[i]! - mb);
    xx += (v - ma) ** 2;
    yy += (b[i]! - mb) ** 2;
  });
  return xx * yy > 0 ? xy / Math.sqrt(xx * yy) : null;
}

const ranks = (v: number[]) => v.map((x) => v.filter((y) => y < x).length + (v.filter((y) => y === x).length + 1) / 2);

export const agreement = (predicted: number[], actual: number[]) => ({
  pearson: correlation(predicted, actual),
  spearman: correlation(ranks(predicted), ranks(actual)),
});

/** Out-of-fold probability of each given label and the label the other folds prefer. */
export function doubtfulLabels(problem: Problem, ids: string[], folds = 5, onFold: (done: number, total: number) => void = () => {}): { given: Float64Array; preferred: Int32Array } {
  const k = problem.classes;
  const fold = ids.map((id) => Math.floor(bucket(`fold/${id}`, 0) * folds));
  const given = new Float64Array(ids.length);
  const preferred = new Int32Array(ids.length);
  let start: Float64Array | undefined;
  for (let f = 0; f < folds; f++) {
    if (!fold.includes(f)) continue;
    const importance = problem.importance.map((s, i) => (fold[i] === f ? 0 : s));
    start = fit({ ...problem, importance }, start).weights;
    const p = probabilities(problem.features, start, k);
    fold.forEach((held, i) => {
      if (held !== f) return;
      given[i] = p[i * k + problem.targets[i]!]!;
      preferred[i] = argmax(p, i, k);
    });
    onFold(f + 1, folds);
  }
  return { given, preferred };
}

export function argmax(p: Float64Array, row: number, k: number): number {
  let best = 0;
  for (let j = 1; j < k; j++) if (p[row * k + j]! > p[row * k + best]!) best = j;
  return best;
}
