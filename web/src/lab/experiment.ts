/** Browser counterpart of antibody.workbench.experiment. Stages compute; none reads a stored answer. */
import { METHODS, agreement, argmax, doubtfulLabels, influenceDirection, leaveOut, order, queryLoss, score, type LeaveOut, type Method } from "./attribution";
import { DatasetError, SPLITS, bucket, byCode, fingerprint, labelsOf, normalize, type Dataset, type Row, type Split } from "./dataset";
import { WordStatistics, type Featurizer } from "./features";
import { LIMITS, judge, metrics, type Limits, type Metrics, type Verdict } from "./gate";
import { dot, fit, multiply, probabilities, roundHalfEven, stack, withBias, type Fit, type Matrix, type Problem } from "./linear";

export const FORMAT = "antibody.experiment/1";
export const LIMITATIONS = [
  "The pretrained encoder, if used, is frozen. Attribution covers the records that trained the classifier on top of it, never the encoder's own pretraining data.",
  "Influence is a first-order estimate for single records. The retrained comparisons are the test.",
  "Changed labels are as right as the person who reviewed them.",
  "Word features keep the original vocabulary after a repair, so a term that only an added record contains is not learned.",
  "The verdict covers cases like the test split. It does not cover other languages or topics.",
];

export interface Settings { features: "words" | "encoder" | "language"; l2: number }
export interface Target { text: string; label: string; record_id: string | null }
export interface Edits { remove: string[]; relabel: Record<string, string>; weight: Record<string, number>; add: [text: string, label: string][] }
export interface Training { objective: number; gradient_norm: number; steps: number; parameters: number; relative_change?: number }
export interface Failure { id: string; text: string; label: string; answer: string; confidence: number; label_probability: number }
export interface Overview { training: Training; dev: Metrics; test: Metrics; failures: Failure[] }
export interface Prediction { text: string; answer: string; confidence: number; read: boolean; probabilities: Record<string, number> }
export interface Suspect {
  id: string; rank: number; text: string; label: string; score: number; ranks: Partial<Record<Method, number>>;
  best_label: string; relabel_effect?: number;
}
export interface Verification {
  /** Absent for a language model: there, only whole groups are checked by retraining. */
  records?: { id: string; predicted: number; actual: number }[];
  agreement?: { pearson: number | null; spearman: number | null };
  group_size: number;
  removing_top: Partial<Record<Method, number>>;
}
export interface Investigation {
  targets: Target[]; methods: Method[]; records: number; details: Record<string, Record<string, number>>;
  method_seconds: Record<string, number>; suspects: Suspect[]; loss: number; verification?: Verification;
}
export interface Judged {
  name: string; edits: Edits; training: Training; limits: Limits; changed_limits: string[];
  targets: (Target & { before: string; after: string; fixed: boolean; probability_before: number; probability_after: number })[];
  verdict: Verdict;
}
export interface Doubt { id: string; text: string; label: string; label_probability: number; suggested: string }
/** Runs leaveOut for every group, in order of the groups. */
export type Retrain = (task: LeaveOut, groups: number[][], onDone: (done: number) => void) => Promise<number[]>;
const here: Retrain = async (task, groups, onDone) => groups.map((g, i) => {
  const change = leaveOut(task, g);
  onDone(i + 1);
  return change;
});
export type Progress = (stage: string, done: number, total: number) => void;

const describe = (f: Fit): Training => ({ objective: f.objective, gradient_norm: f.gradientNorm, steps: f.steps, parameters: f.weights.length });
const now = () => performance.now() / 1000;

export class Experiment {
  readonly labels: string[];
  readonly train: Row[];
  private readonly dev: Row[];
  private readonly test: Row[];
  readonly seenTests: number;
  readonly seconds: Record<string, number> = {};
  private weights: Float64Array | null = null;
  private training: Training | null = null;
  private readonly matrix = {} as Record<Split, Matrix>;
  private readonly position: Map<string, number>;
  private readonly report: { investigations: Investigation[]; candidates: Judged[]; doubtful?: Doubt[] } = { investigations: [], candidates: [] };
  private readonly candidates = new Map<string, Float64Array>();

  constructor(
    readonly dataset: Dataset, readonly settings: Settings = { features: "words", l2: 0.1 },
    readonly featurizer: Featurizer = new WordStatistics(), private readonly progress: Progress = () => {},
    private readonly retrain: Retrain = here,
  ) {
    const of = (s: Split) => dataset.records.filter((r) => r.split === s);
    this.labels = labelsOf(dataset);
    this.train = of("train");
    this.dev = of("dev");
    const known = new Set([...this.train, ...this.dev].map((r) => normalize(r.text)));
    // A test case the model or the investigator has seen says nothing about new ones.
    this.test = of("test").filter((r) => !known.has(normalize(r.text)));
    this.seenTests = of("test").length - this.test.length;
    if (!this.test.length) throw new DatasetError("EMPTY_SPLIT", "every test row also occurs in train or dev");
    this.position = new Map(this.train.map((r, i) => [r.id, i]));
  }

  private async timed<T>(name: string, work: () => T | Promise<T>): Promise<T> {
    const started = now();
    const value = await work();
    this.seconds[name] = (this.seconds[name] ?? 0) + now() - started;
    return value;
  }

  private async features(texts: string[], stage = "encode"): Promise<Matrix> {
    return withBias(await this.featurizer.transform(texts, (done, total) => this.progress(stage, done, total)));
  }

  private problem(): Problem {
    return {
      features: this.matrix.train, targets: Int32Array.from(this.train, (r) => this.label(r.label)),
      classes: this.labels.length, l2: this.settings.l2, importance: new Float64Array(this.train.length).fill(1),
    };
  }

  private fitted(): Float64Array {
    if (!this.weights) throw new Error("call fit() first");
    return this.weights;
  }

  private label(name: string): number {
    const k = this.labels.indexOf(name);
    if (k < 0) throw new DatasetError("UNKNOWN_LABEL", `the model has no label “${name}”`);
    return k;
  }

  private place(id: string): number {
    const i = this.position.get(id);
    if (i === undefined) throw new DatasetError("UNKNOWN_RECORD", `${id} is not a training record`);
    return i;
  }

  async fit(): Promise<Overview> {
    await this.timed("features", async () => {
      this.featurizer.fit(this.train.map((r) => r.text));
      const rows = { train: this.train, dev: this.dev, test: this.test };
      for (const s of SPLITS) this.matrix[s] = await this.features(rows[s].map((r) => r.text), `encode ${s}`);
    });
    const fitted = await this.timed("training", () => fit(this.problem(), undefined, (step) => this.progress("train", step, 0)));
    this.weights = fitted.weights;
    this.training = describe(fitted);
    return this.overview();
  }

  overview(): Overview {
    const w = this.fitted(), k = this.labels.length;
    const truth = (rows: Row[]) => rows.map((r) => this.label(r.label));
    const dev = probabilities(this.matrix.dev, w, k);
    // Only dev failures are listed. Test failures stay hidden, or repairs would be fitted to them.
    const failures = this.dev.flatMap((r, i): Failure[] => {
      const a = argmax(dev, i, k);
      if (this.labels[a] === r.label) return [];
      return [{ id: r.id, text: r.text, label: r.label, answer: this.labels[a]!, confidence: dev[i * k + a]!, label_probability: dev[i * k + this.label(r.label)]! }];
    }).sort((a, b) => b.confidence - a.confidence || byCode(a.id, b.id));
    return {
      training: this.training!, dev: metrics(dev, truth(this.dev), this.labels),
      test: metrics(probabilities(this.matrix.test, w, k), truth(this.test), this.labels), failures,
    };
  }

  async predict(texts: string[], candidate?: string): Promise<Prediction[]> {
    const k = this.labels.length;
    const x = await this.features(texts);
    const p = probabilities(x, candidate === undefined ? this.fitted() : this.candidates.get(candidate)!, k);
    return texts.map((text, i) => {
      const row = Array.from(p.subarray(i * k, (i + 1) * k));
      const best = row.map((_, j) => j).sort((a, b) => row[b]! - row[a]! || a - b);
      return {
        text, answer: this.labels[best[0]!]!, confidence: row[best[0]!]!,
        // Without one known term only the bias answers, so the text was not read at all.
        read: !x.start || x.start[i + 1]! - x.start[i]! > 1,
        probabilities: Object.fromEntries(best.slice(0, 5).map((j) => [this.labels[j]!, row[j]!])),
      };
    });
  }

  async investigate(targets: Target[], methods: Method[] = [...METHODS], shown = 20, verify = 20): Promise<Investigation> {
    if (!targets.length || !methods.length) throw new DatasetError("NO_TARGET", "choose at least one wrong answer and one method");
    const w = this.fitted(), problem = this.problem(), k = this.labels.length;
    const answers = targets.map((t) => this.label(t.label));
    const ids = this.train.map((r) => r.id);
    const scores = {} as Record<Method, Float64Array>;
    const details: Investigation["details"] = {}, seconds: Record<string, number> = {};
    const { x, projected } = await this.timed("attribution", async () => {
      const x = await this.features(targets.map((t) => t.text));
      methods.forEach((m, i) => {
        const started = now();
        const found = score(m, problem, w, x, answers, ids);
        scores[m] = found.scores;
        details[m] = found.details;
        seconds[m] = now() - started;
        this.progress("attribute", i + 1, methods.length);
      });
      return { x, projected: multiply(problem.features, influenceDirection(problem, w, x, answers).x, k) };
    });
    const ranked = Object.fromEntries(methods.map((m) => [m, order(scores[m])])) as Record<Method, number[]>;
    const main = methods[0]!;
    const suspects = ranked[main].slice(0, shown).map((i, n): Suspect => {
      let best = 0;
      for (let j = 1; j < k; j++) if (projected[i * k + j]! < projected[i * k + best]!) best = j;
      return {
        id: ids[i]!, rank: n + 1, text: this.train[i]!.text, label: this.train[i]!.label, score: scores[main][i]!,
        ranks: Object.fromEntries(methods.map((m) => [m, ranked[m].indexOf(i) + 1])),
        best_label: this.labels[best]!, relabel_effect: projected[i * k + best]! - projected[i * k + problem.targets[i]!]!,
      };
    });
    const loss = queryLoss(x, answers, w, k);
    const result: Investigation = { targets, methods, records: ids.length, details, method_seconds: seconds, suspects, loss };
    if (verify && scores.influence) {
      result.verification = await this.timed("verification", () => this.verify(problem, x, answers, scores, ranked, loss, verify));
    }
    this.report.investigations.push(result);
    return result;
  }

  /** Half of the checked records are the top suspects, half are spread over the whole ranking. */
  private async verify(problem: Problem, x: Matrix, answers: number[], scores: Record<Method, Float64Array>, ranked: Record<Method, number[]>, before: number, count: number): Promise<Verification> {
    const full = ranked.influence;
    const top = full.slice(0, Math.ceil(count / 2));
    const rest = full.slice(top.length);
    const more = Math.min(count - top.length, rest.length);
    const spread = Array.from({ length: more }, (_, i) => rest[roundHalfEven((i * (rest.length - 1)) / Math.max(1, count - top.length - 1))]!);
    const chosen = [...new Set([...top, ...spread])];
    const size = Math.min(10, Math.floor(full.length / 2));
    const used = Object.keys(scores) as Method[];
    const groups = [...chosen.map((i) => [i]), ...used.map((m) => ranked[m].slice(0, size))];
    const actual = await this.retrain({ problem, weights: this.fitted(), x, answers, before }, groups,
      (done) => this.progress("retrain", done, groups.length));
    const predicted = chosen.map((i) => -scores.influence[i]!);
    return {
      records: chosen.map((i, n) => ({ id: this.train[i]!.id, predicted: predicted[n]!, actual: actual[n]! })),
      agreement: agreement(predicted, actual.slice(0, chosen.length)), group_size: size,
      removing_top: Object.fromEntries(used.map((m, n) => [m, actual[chosen.length + n]!])),
    };
  }

  async doubtful(shown = 20): Promise<Doubt[]> {
    const { given, preferred } = await this.timed("label check", () =>
      doubtfulLabels(this.problem(), this.train.map((r) => r.id), 5, (done, total) => this.progress("check labels", done, total)));
    const found = this.train.map((r, i): Doubt => ({ id: r.id, text: r.text, label: r.label, label_probability: given[i]!, suggested: this.labels[preferred[i]!]! }))
      .filter((d) => d.suggested !== d.label).sort((a, b) => a.label_probability - b.label_probability).slice(0, shown);
    this.report.doubtful = found;
    return found;
  }

  /** Retrains on the changed data beside the original model, which stays as it is. */
  async repair(name: string, edits: Edits): Promise<Training> {
    const named = [...edits.remove, ...Object.keys(edits.relabel), ...Object.keys(edits.weight)];
    if (new Set(named).size !== named.length) throw new DatasetError("CONTRADICTORY_EDITS", "one record has two different changes");
    if (!named.length && !edits.add.length) throw new DatasetError("NO_EDITS", "choose at least one change");
    const w = this.fitted(), problem = this.problem();
    for (const id of edits.remove) problem.importance[this.place(id)] = 0;
    for (const [id, weight] of Object.entries(edits.weight)) {
      if (!(weight > 0 && weight <= 100)) throw new DatasetError("BAD_WEIGHT", "weights lie above 0 and at most at 100");
      problem.importance[this.place(id)] = weight;
    }
    const before = new Set(problem.targets);
    for (const [id, label] of Object.entries(edits.relabel)) problem.targets[this.place(id)] = this.label(label);
    if (edits.add.length) {
      problem.features = stack(problem.features, await this.features(edits.add.map(([text]) => text)));
      problem.targets = Int32Array.from([...problem.targets, ...edits.add.map(([, label]) => this.label(label))]);
      problem.importance = Float64Array.from([...problem.importance, ...edits.add.map(() => 1)]);
    }
    const left = new Set([...problem.targets].filter((_, i) => problem.importance[i]! > 0));
    if (left.size < before.size) throw new DatasetError("LABEL_LOST", "the change leaves a label without training records");
    const fitted = await this.timed("repair", () => fit(problem, w, (step) => this.progress("repair", step, 0)));
    this.candidates.set(name, fitted.weights);
    const moved = fitted.weights.map((v, i) => v - w[i]!);
    return { ...describe(fitted), relative_change: Math.sqrt(dot(moved, moved) / dot(w, w)) };
  }

  async judge(name: string, edits: Edits, training: Training, targets: Target[], limits: Limits = LIMITS): Promise<Judged> {
    if (limits.protected_label !== null) this.label(limits.protected_label);
    const k = this.labels.length;
    const after = this.candidates.get(name)!;
    const result = await this.timed("evaluation", async (): Promise<Judged> => {
      const texts = targets.map((t) => t.text);
      const old = await this.predict(texts), fresh = await this.predict(texts, name);
      const hidden = new Set(this.test.map((r) => normalize(r.text)));
      const answered = targets.map((t, i) => ({
        ...t, before: old[i]!.answer, after: fresh[i]!.answer, fixed: fresh[i]!.answer === t.label,
        probability_before: old[i]!.probabilities[t.label] ?? 0, probability_after: fresh[i]!.probabilities[t.label] ?? 0,
      }));
      const verdict = judge(
        probabilities(this.matrix.test, this.fitted(), k), probabilities(this.matrix.test, after, k),
        this.test.map((r) => this.label(r.label)), this.labels, limits,
        { targetsFixed: answered.filter((a) => a.fixed).length, targets: targets.length, changed: training.relative_change! > 1e-9,
          leaked: edits.add.filter(([text]) => hidden.has(normalize(text))).length },
      );
      const changed = (Object.keys(LIMITS) as (keyof Limits)[]).filter((key) => limits[key] !== LIMITS[key]);
      return { name, edits, training, limits, changed_limits: changed, targets: answered, verdict };
    });
    this.report.candidates.push(result);
    return result;
  }

  /** The reviewed change beside other uses of the same records and a random control. */
  async compare(edits: Edits, targets: Target[], limits: Limits = LIMITS): Promise<Judged[]> {
    const named = [...edits.remove, ...Object.keys(edits.relabel), ...Object.keys(edits.weight)];
    const none: Edits = { remove: [], relabel: {}, weight: {}, add: [] };
    const plans: [string, Edits][] = [["reviewed", edits]];
    if (named.length) {
      const chosen = new Set(named);
      const others = this.train.map((r) => r.id).filter((id) => !chosen.has(id))
        .map((id) => [bucket(`control/${id}`, 0), id] as const).sort((a, b) => a[0] - b[0]).map(([, id]) => id);
      plans.push(
        ["remove instead", { ...none, remove: named }],
        ["weight 0.1 instead", { ...none, weight: Object.fromEntries(named.map((id) => [id, 0.1])) }],
        ["remove as many random records", { ...none, remove: others.slice(0, named.length) }],
      );
    }
    const seen = new Set<string>();
    const results: Judged[] = [];
    for (const [name, plan] of plans) {
      const key = JSON.stringify(plan);
      if (seen.has(key)) continue;
      seen.add(key);
      this.progress("compare", results.length + 1, plans.length);
      results.push(await this.judge(name, plan, await this.repair(name, plan), targets, limits));
    }
    return results;
  }

  async toReport(host: string, includeData: boolean): Promise<Record<string, unknown>> {
    const { name, licence, source, records, problems, dropped } = this.dataset;
    return {
      format: FORMAT, runtime: "browser", host,
      dataset: {
        name, licence, source, records: records.length, problems, dropped, fingerprint: await fingerprint(this.dataset),
        splits: Object.fromEntries(SPLITS.map((s) => [s, records.filter((r) => r.split === s).length])),
      },
      settings: this.settings, features: this.featurizer.describe(), tests_seen_in_training: this.seenTests,
      overview: this.overview(), ...this.report, seconds: this.seconds, limitations: LIMITATIONS,
      ...(includeData && { records }),
    };
  }

  /** The model as plain JSON, for the candidate of that name or the original. */
  exportModel(candidate?: string): Record<string, unknown> {
    const w = candidate === undefined ? this.fitted() : this.candidates.get(candidate)!;
    return {
      format: "antibody.classifier/1", labels: this.labels, settings: this.settings, features: this.featurizer.describe(),
      ...(this.featurizer instanceof WordStatistics && { vocabulary: this.featurizer.vocabulary, idf: [...this.featurizer.idf] }),
      weights: Array.from({ length: w.length / this.labels.length }, (_, r) => [...w.subarray(r * this.labels.length, (r + 1) * this.labels.length)]),
    };
  }
}
