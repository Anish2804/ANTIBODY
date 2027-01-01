/** Browser counterpart of antibody.workbench.models: finished models without their training data. */
import { argmax } from "./attribution";
import { DatasetError, normalize, type Dataset } from "./dataset";
import { WordStatistics, type Featurizer } from "./features";
import { LIMITS, judge, type Limits, type Verdict } from "./gate";
import { probabilities, withBias } from "./linear";

const FORMAT = "antibody.classifier/1";
const MAX_LABELS = 150;
const MAX_TERMS = 8192;

export interface Described {
  labels: string[];
  features: { kind: string; sha256?: string };
  vocabulary?: string[];
  idf?: number[];
}
export interface ModelComparison {
  dataset: string; models: [string, string]; limits: Limits; left_out: number; verdict: Verdict;
  changed_answers: { id: string; text: string; label: string; first: string; second: string }[];
}

const refuse = (why: string) => new DatasetError("UNKNOWN_MODEL", why);
const names = (v: unknown, most: number): v is string[] =>
  Array.isArray(v) && v.length > 0 && v.length <= most && v.every((t) => typeof t === "string") && new Set(v).size === v.length;
const finite = (v: unknown): v is number[] => Array.isArray(v) && v.length > 0 && v.every((n) => typeof n === "number" && Number.isFinite(n));

/** Validate an untrusted file. Weights come back row by row, as the engine uses them. */
export function check(given: unknown): { described: Described; weights: Float64Array } {
  const g = given as Partial<Described> & { format?: string; weights?: unknown } | null;
  if (typeof g !== "object" || g?.format !== FORMAT) throw refuse("not a classifier exported by this project");
  if (!names(g.labels, MAX_LABELS) || g.labels.length < 2 || typeof g.features !== "object") throw refuse("the labels or features are not described");
  const width = g.labels.length, rows = g.weights;
  if (!Array.isArray(rows) || !rows.length || !rows.every((r) => finite(r) && r.length === width)) throw refuse("the weights do not match the labels");
  if (g.features.kind === "words") {
    if (!names(g.vocabulary, MAX_TERMS) || !finite(g.idf) || g.idf.length !== g.vocabulary.length) throw refuse("the vocabulary is not usable");
    if (rows.length !== g.vocabulary.length + 1) throw refuse("the weights do not match the vocabulary");
  } else if (g.features.kind !== "encoder" || typeof g.features.sha256 !== "string") throw refuse("the model names no known kind of features");
  const weights = new Float64Array(rows.length * width);
  (rows as number[][]).forEach((r, i) => weights.set(r, i * width));
  return { described: { labels: g.labels, features: g.features, vocabulary: g.vocabulary, idf: g.idf }, weights };
}

/** Digest of everything that determines an answer. Equal to the one Python computes. */
async function identify({ labels, vocabulary, idf, features }: Described, weights: Float64Array): Promise<string> {
  const text = JSON.stringify(labels) + JSON.stringify(vocabulary ?? [features.sha256]);
  const parts = [new TextEncoder().encode(text), new Uint8Array(Float64Array.from(idf ?? []).buffer), new Uint8Array(Float64Array.from(weights).buffer)];
  const hash = await crypto.subtle.digest("SHA-256", await new Blob(parts).arrayBuffer());
  return [...new Uint8Array(hash)].map((b) => b.toString(16).padStart(2, "0")).join("");
}

export class Classifier {
  private constructor(readonly labels: string[], readonly fingerprint: string, private readonly weights: Float64Array, private readonly featurizer: Featurizer) {}

  static async open(given: unknown, encoder: () => Promise<{ featurizer: Featurizer; digest: string }>): Promise<Classifier> {
    const { described, weights } = check(given);
    let featurizer: Featurizer;
    if (described.features.kind === "words") {
      const statistics = new WordStatistics();
      statistics.load(described.vocabulary!, described.idf!);
      featurizer = statistics;
    } else {
      const own = await encoder();
      if (own.digest !== described.features.sha256) throw new DatasetError("WRONG_ENCODER", `the model needs the encoder with digest ${described.features.sha256!.slice(0, 12)}`);
      featurizer = own.featurizer;
    }
    return new Classifier(described.labels, await identify(described, weights), weights, featurizer);
  }

  async probabilities(texts: string[], progress?: (done: number, total: number) => void): Promise<Float64Array> {
    return probabilities(withBias(await this.featurizer.transform(texts, progress)), this.weights, this.labels.length);
  }
}

/** May `second` replace `first`? Judged by the gate on the test part of a dataset. */
export async function compareModels(
  first: Classifier, second: Classifier, dataset: Dataset, digest: string, limits: Limits = LIMITS, progress?: (done: number, total: number) => void,
): Promise<ModelComparison> {
  const { labels } = first;
  const odd = [...labels.filter((l) => !second.labels.includes(l)), ...second.labels.filter((l) => !labels.includes(l))].sort();
  if (odd.length) throw new DatasetError("DIFFERENT_LABELS", `only one model knows ${odd.slice(0, 5).join(", ")}`);
  if (limits.protected_label !== null && !labels.includes(limits.protected_label)) throw new DatasetError("UNKNOWN_LABEL", `the models have no label “${limits.protected_label}”`);
  const seen = new Set(dataset.records.filter((r) => r.split !== "test").map((r) => normalize(r.text)));
  const tests = dataset.records.filter((r) => r.split === "test");
  const cases = tests.filter((r) => labels.includes(r.label) && !seen.has(normalize(r.text)));
  if (!cases.length) throw new DatasetError("EMPTY_SPLIT", "no test record has a label that the models know");
  const k = labels.length, texts = cases.map((r) => r.text);
  const before = await first.probabilities(texts, progress);
  const own = await second.probabilities(texts, progress);
  const place = labels.map((l) => second.labels.indexOf(l));
  const after = Float64Array.from(own, (_, i) => own[Math.floor(i / k) * k + place[i % k]!]!);
  const verdict = judge(before, after, cases.map((r) => labels.indexOf(r.label)), labels, limits,
    { targetsFixed: 0, targets: 0, leaked: 0, changed: first.fingerprint !== second.fingerprint });
  return {
    dataset: digest, models: [first.fingerprint, second.fingerprint], limits, left_out: tests.length - cases.length, verdict,
    changed_answers: cases.flatMap((r, i) => {
      const a = argmax(before, i, k), b = argmax(after, i, k);
      return a === b ? [] : [{ id: r.id, text: r.text, label: r.label, first: labels[a]!, second: labels[b]! }];
    }),
  };
}
