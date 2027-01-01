/** Browser counterpart of antibody.workbench.head: matrices, softmax regression and its solver. */

/** Rows are texts. Dense rows hold every column; sparse rows hold (index, value) pairs. */
export interface Matrix {
  rows: number;
  columns: number;
  values: Float64Array;
  /** Present for sparse matrices only. */
  start?: Int32Array;
  index?: Int32Array;
}

export interface Problem {
  /** Last column is the constant 1 of the bias. */
  features: Matrix;
  targets: Int32Array;
  classes: number;
  l2: number;
  importance: Float64Array;
}

export const GRADIENT_TOLERANCE = 1e-6;
const MAX_NEWTON_STEPS = 50;

interface Products {
  multiply(x: number, rows: number, columns: number, k: number, w: number, out: number): void;
  multiplyTransposed(x: number, rows: number, columns: number, k: number, r: number, out: number): void;
}

/** Below this size, copying in and out of WebAssembly memory costs more than it saves. */
const WORTH_IT = 100_000;
const PAGE = 65536;
const even = (n: number) => n + (n % 2);
const byFour = (n: number) => Math.ceil(n / 4) * 4;

/** A dense matrix held in WebAssembly memory beside room for one operand and one result. */
class Loaded {
  private readonly memory: WebAssembly.Memory;
  private readonly run: Products;
  private readonly rows: number;
  private readonly columns: number;
  private readonly after: number;

  constructor(module: WebAssembly.Module, private readonly x: Matrix) {
    this.rows = byFour(x.rows);
    this.columns = byFour(x.columns);
    this.after = this.rows * this.columns * 8;
    this.memory = new WebAssembly.Memory({ initial: Math.ceil(this.after / PAGE) });
    const into = new Float64Array(this.memory.buffer);
    for (let r = 0; r < x.rows; r++) into.set(x.values.subarray(r * x.columns, (r + 1) * x.columns), r * this.columns);
    this.run = new WebAssembly.Instance(module, { env: { memory: this.memory } }).exports as unknown as Products;
  }

  product(transposed: boolean, operand: Float64Array, k: number, out: Float64Array): void {
    const width = even(k);
    const from = transposed ? this.rows : this.columns, to = transposed ? this.columns : this.rows;
    const result = this.after + from * width * 8;
    const missing = result + to * width * 8 - this.memory.buffer.byteLength;
    if (missing > 0) this.memory.grow(Math.ceil(missing / PAGE));
    const into = new Float64Array(this.memory.buffer, this.after, from * width);
    copyRows(operand, k, into, width, transposed ? this.x.rows : this.x.columns);
    this.run[transposed ? "multiplyTransposed" : "multiply"](0, this.rows, this.columns, width, this.after, result);
    copyRows(new Float64Array(this.memory.buffer, result, to * width), width, out, k, transposed ? this.x.columns : this.x.rows);
  }
}

function copyRows(from: Float64Array, fromWidth: number, to: Float64Array, toWidth: number, rows: number) {
  if (fromWidth === toWidth) return to.set(from.subarray(0, rows * toWidth));
  const width = Math.min(fromWidth, toWidth);
  for (let r = 0; r < rows; r++) to.set(from.subarray(r * fromWidth, r * fromWidth + width), r * toWidth);
}

let kernel: WebAssembly.Module | null = null;
const loaded = new WeakMap<Matrix, Loaded>();

/** Use the compiled products of kernel.wat for large dense matrices. Without it, this file suffices. */
export function useKernel(module: WebAssembly.Module | null) {
  kernel = module;
}

function fast(x: Matrix): Loaded | null {
  if (!kernel || x.start || x.values.length < WORTH_IT) return null;
  let found = loaded.get(x);
  if (!found) loaded.set(x, (found = new Loaded(kernel, x)));
  return found;
}

/** out = X * W, where W is columns x k and stored by row. */
export function multiply(x: Matrix, w: Float64Array, k: number, out = new Float64Array(x.rows * k)): Float64Array {
  const quick = fast(x);
  if (quick) {
    quick.product(false, w, k, out);
    return out;
  }
  out.fill(0);
  const { rows, columns, values, start, index } = x;
  for (let r = 0; r < rows; r++) {
    const o = r * k;
    if (start) {
      for (let n = start[r]!; n < start[r + 1]!; n++) {
        const v = values[n]!;
        const c = index![n]! * k;
        for (let j = 0; j < k; j++) out[o + j]! += v * w[c + j]!;
      }
      continue;
    }
    const base = r * columns;
    let c = 0;
    // Four columns per pass keep the partial sums in registers; this loop is most of the work.
    for (; c + 3 < columns; c += 4) {
      const a = values[base + c]!, b = values[base + c + 1]!, d = values[base + c + 2]!, e = values[base + c + 3]!;
      const p = c * k, q = p + k, s = q + k, t = s + k;
      for (let j = 0; j < k; j++) out[o + j]! += a * w[p + j]! + b * w[q + j]! + d * w[s + j]! + e * w[t + j]!;
    }
    for (; c < columns; c++) {
      const v = values[base + c]!;
      for (let j = 0; j < k; j++) out[o + j]! += v * w[c * k + j]!;
    }
  }
  return out;
}

/** out = X^T * R, where R is rows x k. */
export function multiplyTransposed(x: Matrix, r: Float64Array, k: number, out = new Float64Array(x.columns * k)): Float64Array {
  const quick = fast(x);
  if (quick) {
    quick.product(true, r, k, out);
    return out;
  }
  out.fill(0);
  const { rows, columns, values, start, index } = x;
  if (start) {
    for (let i = 0; i < rows; i++) {
      for (let n = start[i]!; n < start[i + 1]!; n++) {
        const v = values[n]!;
        const c = index![n]! * k;
        for (let j = 0; j < k; j++) out[c + j]! += v * r[i * k + j]!;
      }
    }
    return out;
  }
  let i = 0;
  for (; i + 3 < rows; i += 4) {
    const p = i * k, q = p + k, s = q + k, t = s + k;
    const A = i * columns, B = A + columns, D = B + columns, E = D + columns;
    for (let c = 0; c < columns; c++) {
      const a = values[A + c]!, b = values[B + c]!, d = values[D + c]!, e = values[E + c]!;
      const o = c * k;
      for (let j = 0; j < k; j++) out[o + j]! += a * r[p + j]! + b * r[q + j]! + d * r[s + j]! + e * r[t + j]!;
    }
  }
  for (; i < rows; i++) {
    for (let c = 0; c < columns; c++) {
      const v = values[i * columns + c]!;
      for (let j = 0; j < k; j++) out[c * k + j]! += v * r[i * k + j]!;
    }
  }
  return out;
}

export function dot(a: Float64Array, b: Float64Array): number {
  let sum = 0;
  for (let i = 0; i < a.length; i++) sum += a[i]! * b[i]!;
  return sum;
}

/** Replaces each row of logits by its log probabilities. */
export function logSoftmax(logits: Float64Array, k: number): Float64Array {
  for (let o = 0; o < logits.length; o += k) {
    let top = -Infinity;
    for (let j = 0; j < k; j++) top = Math.max(top, logits[o + j]!);
    let sum = 0;
    for (let j = 0; j < k; j++) sum += Math.exp(logits[o + j]! - top);
    const shift = top + Math.log(sum);
    for (let j = 0; j < k; j++) logits[o + j]! -= shift;
  }
  return logits;
}

export function probabilities(x: Matrix, w: Float64Array, k: number): Float64Array {
  return logSoftmax(multiply(x, w, k), k).map(Math.exp);
}

/** s_i * (p_i - y_i): the objective's derivative at the logits. */
export function residual(problem: Problem, w: Float64Array): Float64Array {
  const { features, targets, classes: k, importance } = problem;
  const p = probabilities(features, w, k);
  for (let i = 0; i < targets.length; i++) {
    p[i * k + targets[i]!]! -= 1;
    for (let j = 0; j < k; j++) p[i * k + j]! *= importance[i]!;
  }
  return p;
}

function objective({ features, targets, classes: k, l2, importance }: Problem, w: Float64Array): number {
  const logs = logSoftmax(multiply(features, w, k), k);
  let sum = (l2 / 2) * dot(w, w);
  for (let i = 0; i < targets.length; i++) sum -= importance[i]! * logs[i * k + targets[i]!]!;
  return sum;
}

export function gradient(problem: Problem, w: Float64Array): Float64Array {
  const g = multiplyTransposed(problem.features, residual(problem, w), problem.classes);
  for (let i = 0; i < g.length; i++) g[i]! += problem.l2 * w[i]!;
  return g;
}

/** Product with the exact Hessian at w. The result is overwritten by the next call. */
export function curvature(problem: Problem, w: Float64Array): (v: Float64Array) => Float64Array {
  const { features, classes: k, l2, importance } = problem;
  const p = probabilities(features, w, k);
  const along = new Float64Array(p.length);
  const out = new Float64Array(w.length);
  return (v) => {
    multiply(features, v, k, along);
    for (let i = 0; i < importance.length; i++) {
      const o = i * k;
      let mean = 0;
      for (let j = 0; j < k; j++) mean += p[o + j]! * along[o + j]!;
      for (let j = 0; j < k; j++) along[o + j] = p[o + j]! * (along[o + j]! - mean) * importance[i]!;
    }
    multiplyTransposed(features, along, k, out);
    for (let i = 0; i < out.length; i++) out[i]! += l2 * v[i]!;
    return out;
  };
}

export function solve(product: (v: Float64Array) => Float64Array, right: Float64Array, tolerance: number, limit = 500): { x: Float64Array; residual: number } {
  const x = new Float64Array(right.length);
  const r = right.slice();
  const p = right.slice();
  const norm = dot(r, r);
  if (norm === 0) return { x, residual: 0 };
  let rr = norm;
  for (let n = 0; n < limit && rr > tolerance ** 2 * norm; n++) {
    const ap = product(p);
    const step = rr / dot(p, ap);
    for (let i = 0; i < x.length; i++) {
      x[i]! += step * p[i]!;
      r[i]! -= step * ap[i]!;
    }
    const next = dot(r, r);
    for (let i = 0; i < p.length; i++) p[i] = r[i]! + (next / rr) * p[i]!;
    rr = next;
  }
  return { x, residual: Math.sqrt(rr / norm) };
}

export interface Fit {
  weights: Float64Array;
  objective: number;
  gradientNorm: number;
  steps: number;
}

export function fit(problem: Problem, start?: Float64Array, onStep: (step: number, norm: number) => void = () => {}): Fit {
  let w: Float64Array = start ? start.slice() : new Float64Array(problem.features.columns * problem.classes);
  let value = objective(problem, w);
  let scale = 0;
  for (const s of problem.importance) scale += s;
  scale = Math.max(1, scale);
  const rounding = 1e-13 * Math.max(1, Math.abs(value));
  for (let step = 0; step <= MAX_NEWTON_STEPS; step++) {
    const g = gradient(problem, w);
    const norm = Math.sqrt(dot(g, g));
    onStep(step, norm);
    const found = { weights: w, objective: value, gradientNorm: norm, steps: step };
    if (norm <= GRADIENT_TOLERANCE) return found;
    const direction = solve(curvature(problem, w), g.map((v) => -v), Math.min(0.1, Math.sqrt(norm / scale))).x;
    const slope = dot(direction, g);
    for (let size = 1; ; size /= 2) {
      if (size < 1e-10) return found;
      const next = w.map((v, i) => v + size * direction[i]!);
      const reached = objective(problem, next);
      if (reached > value + 1e-4 * size * slope + rounding) continue;
      w = next;
      value = reached;
      break;
    }
  }
  throw new Error("the classifier did not converge");
}

/** Plain gradient descent from zero; returns evenly spaced checkpoints and the rate each stands for. */
export function descend(problem: Problem, steps: number, keep: number): { kept: Float64Array[]; rate: number } {
  const w = new Float64Array(problem.features.columns * problem.classes);
  let scale = problem.l2;
  for (const s of problem.importance) scale += s;
  // Python rounds halves to even; these products are whole numbers plus one half only for odd ratios.
  const marks = new Set(Array.from({ length: keep }, (_, i) => roundHalfEven((steps * (i + 0.5)) / keep)));
  const kept: Float64Array[] = [];
  for (let step = 0; step < steps; step++) {
    if (marks.has(step)) kept.push(w.slice());
    const g = gradient(problem, w);
    for (let i = 0; i < w.length; i++) w[i]! -= g[i]! / scale;
  }
  return { kept, rate: steps / kept.length / scale };
}

export function roundHalfEven(x: number): number {
  const low = Math.floor(x);
  if (x - low !== 0.5) return Math.round(x);
  return low % 2 === 0 ? low : low + 1;
}

/** Adds the bias column. */
export function withBias(x: Matrix): Matrix {
  const columns = x.columns + 1;
  if (!x.start) {
    const values = new Float64Array(x.rows * columns);
    for (let r = 0; r < x.rows; r++) {
      values.set(x.values.subarray(r * x.columns, (r + 1) * x.columns), r * columns);
      values[(r + 1) * columns - 1] = 1;
    }
    return { rows: x.rows, columns, values };
  }
  const values = new Float64Array(x.values.length + x.rows);
  const index = new Int32Array(values.length);
  const start = new Int32Array(x.rows + 1);
  for (let r = 0; r < x.rows; r++) {
    const from = x.start[r]!, to = x.start[r + 1]!, at = from + r;
    values.set(x.values.subarray(from, to), at);
    index.set(x.index!.subarray(from, to), at);
    values[to + r] = 1;
    index[to + r] = x.columns;
    start[r + 1] = to + r + 1;
  }
  return { rows: x.rows, columns, values, start, index };
}

export function stack(a: Matrix, b: Matrix): Matrix {
  const values = new Float64Array(a.values.length + b.values.length);
  values.set(a.values);
  values.set(b.values, a.values.length);
  if (!a.start) return { rows: a.rows + b.rows, columns: a.columns, values };
  const index = new Int32Array(values.length);
  index.set(a.index!);
  index.set(b.index!, a.values.length);
  const start = new Int32Array(a.rows + b.rows + 1);
  start.set(a.start);
  b.start!.forEach((n, i) => (start[a.rows + i] = a.values.length + n));
  return { rows: a.rows + b.rows, columns: a.columns, values, start, index };
}

/** The listed rows of a matrix, in that order. */
export function take(x: Matrix, rows: number[]): Matrix {
  if (!x.start) {
    const values = new Float64Array(rows.length * x.columns);
    rows.forEach((r, i) => values.set(x.values.subarray(r * x.columns, (r + 1) * x.columns), i * x.columns));
    return { rows: rows.length, columns: x.columns, values };
  }
  const start = new Int32Array(rows.length + 1);
  rows.forEach((r, i) => (start[i + 1] = start[i]! + x.start![r + 1]! - x.start![r]!));
  const values = new Float64Array(start[rows.length]!);
  const index = new Int32Array(values.length);
  rows.forEach((r, i) => {
    values.set(x.values.subarray(x.start![r]!, x.start![r + 1]!), start[i]!);
    index.set(x.index!.subarray(x.start![r]!, x.start![r + 1]!), start[i]!);
  });
  return { rows: rows.length, columns: x.columns, values, start, index };
}
