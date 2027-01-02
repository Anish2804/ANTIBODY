/** Runs every computation of the live experiment away from the page, so the page stays responsive. */
import { DatasetError, bucket, build, fingerprint, plantErrors, readRows, summarize, guessColumns, type Dataset, type Row } from "./dataset";
import { Experiment, type Edits, type Target } from "./experiment";
import { Encoder, WordPiece, type RunEncoder, type VectorCache } from "./features";
import { compiled } from "./kernel";
import { useKernel } from "./linear";
import { inThreads } from "./retrain";
import { LIMITS, type Limits } from "./gate";
import { Classifier, compareModels } from "./models";
import { argmax, type Method } from "./attribution";
import { BytePairs, LanguageModel, fetchModel, sha256, type ModelFile, type Name, type TokenizerFile } from "./language";
import type { Encoding, Opening, Side, Source } from "./runtime";

const WIDTH = 384;
let current: { run: Experiment; planted: string[] } | null = null;
let rows: { name: string; cells: Record<string, unknown>[] } | null = null;
let encoder: Promise<{ tokenizer: WordPiece; run: RunEncoder; digest: string }> | null = null;
let report: (stage: string, done: number, total: number) => void = () => {};

/** Resolved against the page: a worker's own address lies in the assets folder. */
let base = "";
const asset = (name: string) => new URL(`lab/${name}`, base).href;

async function download(name: string): Promise<ArrayBuffer> {
  const response = await fetch(asset(name));
  if (!response.ok) throw new DatasetError("ASSET_MISSING", `${name} could not be loaded (${response.status})`);
  const total = Number(response.headers.get("content-length")) || 0;
  const reader = response.body!.getReader();
  const parts: Uint8Array<ArrayBuffer>[] = [];
  let size = 0;
  for (;;) {
    const { done, value } = await reader.read();
    if (done) break;
    parts.push(value);
    size += value.length;
    if (total > 1e6) report("download model", size, Math.max(size, total));
  }
  return new Blob(parts).arrayBuffer();
}

async function startOnnx() {
  const [ort, wasm] = await Promise.all([import("onnxruntime-web/wasm"), import("onnxruntime-web/ort-wasm-simd-threaded.wasm?url")]);
  ort.env.wasm.wasmPaths = { wasm: new URL(wasm.default, import.meta.url).href };
  // Threads need cross-origin isolation headers, which a static host cannot send.
  ort.env.wasm.numThreads = 1;
  return ort;
}

async function startLanguage() {
  const about = JSON.parse(new TextDecoder().decode(await download("language/model.json"))) as ModelFile;
  const [ort, files] = await Promise.all([
    startOnnx(), fetchModel((name) => asset(`language/${name}`), about, (done, total) => report("download model", done, total)),
  ]);
  report("start model", 0, 0);
  const graph = new Uint8Array(about.bytes);
  let at = 0;
  for (const name of Object.keys(files).filter((n) => n.startsWith("model-")).sort()) {
    graph.set(files[name]!, at);
    at += files[name]!.length;
  }
  const tokenizer = new BytePairs(JSON.parse(new TextDecoder().decode(files["tokenizer.json"])) as TokenizerFile);
  const model = new LanguageModel(ort, await ort.InferenceSession.create(graph), tokenizer, about);
  const wear = (name: Name) => model.adapter(name, files[`${name}.bin`]!.buffer);
  return { model, adapters: { faulty: wear("faulty"), repaired: wear("repaired") } };
}
let language: Awaited<ReturnType<typeof startLanguage>> | null = null;

async function startEncoder() {
  const [ort, model, vocabulary] = await Promise.all([startOnnx(), download("minilm-q8.onnx"), download("vocabulary.txt")]);
  const digest = await sha256(model);
  const session = await ort.InferenceSession.create(model);
  const run: RunEncoder = async (ids) => {
    const shape = [1, ids.length];
    const tensor = (fill: (i: number) => number) => new ort.Tensor("int64", BigInt64Array.from(ids, (_, i) => BigInt(fill(i))), shape);
    const out = await session.run({ input_ids: tensor((i) => ids[i]!), attention_mask: tensor(() => 1), token_type_ids: tensor(() => 0) });
    return out[session.outputNames[0]!]!.data as Float32Array;
  };
  return { tokenizer: new WordPiece(new TextDecoder().decode(vocabulary).split("\n")), run, digest };
}

async function loadSource(source: Source): Promise<Dataset> {
  if (source.kind === "table") {
    if (!rows) throw new DatasetError("EMPTY", "choose a file first");
    return build(rows.name, rows.cells, source.columns);
  }
  const given = JSON.parse(new TextDecoder().decode(await download(`${source.key}.json`))) as { name: string; licence: string; source: string; records: Row[] };
  return { ...given, problems: {}, dropped: 0 };
}

const loaded: Partial<Record<Side, Classifier>> = {};

async function readyEncoder() {
  encoder ??= startEncoder();
  return encoder.catch((error: unknown) => {
    encoder = null;
    throw error;
  });
}

const ready = compiled().then(useKernel);

async function open({ source, settings, planted: share, recompute }: Opening) {
  await ready;
  let dataset = await loadSource(source);
  let planted: string[] = [];
  if (share > 0) ({ dataset, planted } = plantErrors(dataset, share, 1));
  let featurizer: Encoder | undefined;
  let encoding: Encoding | null = null;
  if (settings.features === "encoder") {
    const { tokenizer, run, digest } = await readyEncoder();
    let cache: VectorCache | undefined;
    if (source.kind === "built-in" && source.key === "banking" && !recompute) {
      const values = new Float32Array(await download("banking-minilm.bin"));
      cache = { texts: new Map(dataset.records.map((r, i) => [r.text, i])), values, width: WIDTH };
      // The shipped vectors are checked against this browser on a few rows, chosen by hash.
      const live = new Encoder(tokenizer, run, digest, WIDTH);
      let worst = 1;
      const sample = dataset.records.map((r, i) => [bucket(`sample/${r.id}`, 0), i] as const).sort((a, b) => a[0] - b[0]).slice(0, 12);
      for (const [, i] of sample) {
        const own = await live.vector(dataset.records[i]!.text);
        const shipped = values.subarray(i * WIDTH, (i + 1) * WIDTH);
        worst = Math.min(worst, own.reduce((s, v, j) => s + v * shipped[j]!, 0));
      }
      encoding = { checked: sample.length, lowestCosine: worst };
      if (worst < 0.98) cache = undefined;
    }
    featurizer = new Encoder(tokenizer, run, digest, WIDTH, cache);
  }
  const run = new Experiment(dataset, settings, featurizer, (stage, done, total) => report(stage, done, total), inThreads);
  const overview = await run.fit();
  current = { run, planted };
  return {
    overview, labels: run.labels, summary: await summarize(dataset), seenTests: run.seenTests, planted, seconds: run.seconds,
    dataset: { name: dataset.name, licence: dataset.licence, source: dataset.source, problems: dataset.problems, dropped: dataset.dropped },
    features: run.featurizer.describe(), encoding,
  };
}

const active = () => {
  if (!current) throw new DatasetError("NO_EXPERIMENT", "train a model first");
  return current.run;
};

const methods = {
  open,
  read: (name: string, kind: string, text: string) => {
    const cells = readRows(text, kind);
    rows = { name, cells };
    return { rows: cells.length, columns: [...new Set(cells.slice(0, 100).flatMap((r) => Object.keys(r)))], guess: guessColumns(cells), sample: cells.slice(0, 5) };
  },
  adopt: (name: string, cells: Record<string, unknown>[]) => {
    rows = { name, cells };
    return { rows: cells.length, columns: Object.keys(cells[0] ?? {}), guess: guessColumns(cells), sample: cells.slice(0, 5) };
  },
  records: (query: string, label: string | null, from: number, count: number) => {
    const needle = query.trim().toLowerCase();
    const found = active().dataset.records.filter((r) => (!label || r.label === label) && (!needle || r.text.toLowerCase().includes(needle) || r.id === needle));
    return { total: found.length, rows: found.slice(from, from + count) };
  },
  predict: (texts: string[]) => active().predict(texts),
  investigate: (targets: Target[], chosen: Method[], shown: number, verify: number) => active().investigate(targets, chosen, shown, verify),
  doubtful: (shown: number) => active().doubtful(shown),
  compare: (edits: Edits, targets: Target[], limits: Limits) => active().compare(edits, targets, limits),
  report: async (host: string, includeData: boolean) => ({
    ...(await active().toReport(host, includeData)),
    ...(current!.planted.length && { planted_errors: current!.planted }),
  }),
  model: (candidate?: string) => active().exportModel(candidate),
  loadModel: async (side: Side, text: string) => {
    await ready;
    let given: { features?: { kind?: string } };
    try {
      given = JSON.parse(text) as typeof given;
    } catch {
      throw new DatasetError("UNKNOWN_MODEL", "the file is not JSON");
    }
    const model = await Classifier.open(given, async () => {
      const { tokenizer, run, digest } = await readyEncoder();
      return { featurizer: new Encoder(tokenizer, run, digest, WIDTH), digest };
    });
    loaded[side] = model;
    return { labels: model.labels, features: given.features!.kind!, fingerprint: model.fingerprint };
  },
  askModels: async (text: string) => {
    const answers: Partial<Record<Side, { label: string; chance: number }>> = {};
    for (const [side, model] of Object.entries(loaded) as [Side, Classifier][]) {
      const p = await model.probabilities([text]);
      const best = argmax(p, 0, model.labels.length);
      answers[side] = { label: model.labels[best]!, chance: p[best]! };
    }
    return answers;
  },
  openLanguage: async () => {
    language ??= await startLanguage();
    return { sha256: language.model.about.sha256, adapters: language.model.about.adapters };
  },
  askLanguage: async (prompt: string, name: Name) => {
    if (!language) throw new DatasetError("NO_MODEL", "load the model first");
    return language.model.answer(prompt, language.adapters[name], (count) => report(`answer ${name}`, count, 0));
  },
  compareModels: async (source: Source) => {
    if (!loaded.first || !loaded.second) throw new DatasetError("NO_MODEL", "open both models first");
    const dataset = await loadSource(source);
    return compareModels(loaded.first, loaded.second, dataset, await fingerprint(dataset), LIMITS, (done, total) => report("encode test", done, total));
  },
};
export type Methods = typeof methods;

self.onmessage = async (event: MessageEvent<{ id: number; base: string; method: keyof Methods; args: unknown[] }>) => {
  const { id, method, args } = event.data;
  base = event.data.base;
  let last = 0;
  report = (stage, done, total) => {
    const at = performance.now();
    if (at - last < 80 && done !== total) return;
    last = at;
    self.postMessage({ id, progress: { stage, done, total } });
  };
  try {
    const call = methods[method] as (...a: unknown[]) => unknown;
    self.postMessage({ id, value: await call(...args) });
  } catch (error) {
    const known = error instanceof DatasetError;
    self.postMessage({ id, error: { code: known ? error.code : "FAILED", message: error instanceof Error ? error.message : String(error) } });
  }
};
