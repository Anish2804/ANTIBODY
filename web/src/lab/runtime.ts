/** One interface to the engine, whether it runs in this browser or in a local workspace. */
import type { Method } from "./attribution";
import type { Columns, DatasetSummary, Row } from "./dataset";
import type { Doubt, Edits, Investigation, Judged, Overview, Prediction, Settings, Target } from "./experiment";
import type { Limits } from "./gate";
import type { Answer, Name } from "./language";
import type { ModelComparison } from "./models";

export type Source =
  | { kind: "built-in"; key: "banking" | "sms" }
  | { kind: "table"; columns: Columns };

export interface Opening {
  source: Source;
  settings: Settings;
  /** Share of training labels to falsify on purpose; 0 uses the data as it is. */
  planted: number;
  /** Ignore the shipped vectors and encode every text here. */
  recompute: boolean;
}
export interface Encoding { checked: number; lowestCosine: number }
export interface Opened {
  overview: Overview;
  labels: string[];
  summary: DatasetSummary;
  seenTests: number;
  planted: string[];
  seconds: Record<string, number>;
  dataset: { name: string; licence: string; source: string; problems: Record<string, number>; dropped: number };
  features: Record<string, unknown>;
  encoding: Encoding | null;
}
export interface Table { rows: number; columns: string[]; guess: Columns; sample: Record<string, unknown>[] }
export interface Step { stage: string; done: number; total: number }
export type OnStep = (step: Step) => void;

export class RuntimeError extends Error {
  constructor(readonly code: string, message: string) {
    super(message);
  }
}

export interface Runtime {
  /** True when texts stay on this machine and no account is needed. */
  readonly local: boolean;
  read(name: string, kind: string, file: Blob): Promise<Table>;
  fromHub(name: string, limit: number, onStep: OnStep): Promise<Table>;
  open(opening: Opening, onStep: OnStep): Promise<Opened>;
  records(query: string, label: string | null, from: number, count: number): Promise<{ total: number; rows: Row[] }>;
  predict(texts: string[]): Promise<Prediction[]>;
  investigate(targets: Target[], methods: Method[], shown: number, verify: number, onStep: OnStep): Promise<Investigation>;
  doubtful(shown: number, onStep: OnStep): Promise<Doubt[]>;
  compare(edits: Edits, targets: Target[], limits: Limits, onStep: OnStep): Promise<Judged[]>;
  report(includeData: boolean): Promise<Record<string, unknown>>;
  model(candidate?: string): Promise<Record<string, unknown> | Blob>;
  /** Stores the accepted repair under a name and returns its version. Only a workspace has it. */
  keep?(name: string): Promise<number>;
  /** Stops the running computation. In the browser the trained model is lost with it. */
  cancel(): void;
  /** The page closed. */
  leave(): void;
}

export interface OpenedModel { labels: string[]; features: string; fingerprint: string }
export type Side = "first" | "second";

interface Pending { resolve: (value: unknown) => void; reject: (error: Error) => void; onStep?: OnStep }

export class BrowserRuntime implements Runtime {
  readonly local = true;
  private worker: Worker | null = null;
  private next = 0;
  /** Held here because stopping a computation ends the worker that had read the table. */
  private table: { method: string; args: unknown[] } | null = null;
  private readonly pending = new Map<number, Pending>();

  private start(): Worker {
    const worker = new Worker(new URL("./worker.ts", import.meta.url), { type: "module" });
    worker.onmessage = (event: MessageEvent<{ id: number; value?: unknown; error?: { code: string; message: string }; progress?: Step }>) => {
      const { id, value, error, progress } = event.data;
      const waiting = this.pending.get(id);
      if (!waiting) return;
      if (progress) return waiting.onStep?.(progress);
      this.pending.delete(id);
      if (error) waiting.reject(new RuntimeError(error.code, error.message));
      else waiting.resolve(value);
    };
    worker.onerror = () => this.stop(new RuntimeError("WORKER_FAILED", "the background worker stopped; it may have run out of memory"));
    return worker;
  }

  private call<T>(method: string, args: unknown[], onStep?: OnStep): Promise<T> {
    if (!this.worker) {
      this.worker = this.start();
      if (this.table && method !== this.table.method) void this.call(this.table.method, this.table.args).catch(() => {});
    }
    const id = ++this.next;
    return new Promise<T>((resolve, reject) => {
      this.pending.set(id, { resolve: resolve as (value: unknown) => void, reject, onStep });
      this.worker!.postMessage({ id, base: document.baseURI, method, args });
    });
  }

  private stop(reason: RuntimeError) {
    this.worker?.terminate();
    this.worker = null;
    for (const waiting of this.pending.values()) waiting.reject(reason);
    this.pending.clear();
  }

  private async choose(method: string, args: unknown[]): Promise<Table> {
    this.table = null;
    const found = await this.call<Table>(method, args);
    this.table = { method, args };
    return found;
  }
  read = async (name: string, kind: string, file: Blob) => this.choose("read", [name, kind, await file.text()]);
  fromHub = async (name: string, limit: number, onStep: OnStep) => this.choose("adopt", [name, await hubRows(name, limit, onStep)]);
  open = (opening: Opening, onStep: OnStep) => this.call<Opened>("open", [opening], onStep);
  records = (query: string, label: string | null, from: number, count: number) => this.call<{ total: number; rows: Row[] }>("records", [query, label, from, count]);
  predict = (texts: string[]) => this.call<Prediction[]>("predict", [texts]);
  investigate = (targets: Target[], methods: Method[], shown: number, verify: number, onStep: OnStep) => this.call<Investigation>("investigate", [targets, methods, shown, verify], onStep);
  doubtful = (shown: number, onStep: OnStep) => this.call<Doubt[]>("doubtful", [shown], onStep);
  compare = (edits: Edits, targets: Target[], limits: Limits, onStep: OnStep) => this.call<Judged[]>("compare", [edits, targets, limits], onStep);
  report = (includeData: boolean) => this.call<Record<string, unknown>>("report", [navigator.userAgent, includeData]);
  model = (candidate?: string) => this.call<Record<string, unknown>>("model", [candidate]);
  loadModel = (side: Side, text: string, onStep: OnStep) => this.call<OpenedModel>("loadModel", [side, text], onStep);
  askModels = (text: string) => this.call<Partial<Record<Side, { label: string; chance: number }>>>("askModels", [text]);
  openLanguage = (onStep: OnStep) => this.call<{ sha256: string }>("openLanguage", [], onStep);
  askLanguage = (prompt: string, name: Name, onStep: OnStep) => this.call<Answer>("askLanguage", [prompt, name], onStep);
  compareModels = (source: Source, onStep: OnStep) => this.call<ModelComparison>("compareModels", [source], onStep);
  cancel() {
    this.stop(new RuntimeError("CANCELLED", "stopped"));
  }
  leave = () => this.cancel();
}

/** Reads a public dataset through Hugging Face's own viewer service, only after a click. */
async function hubRows(name: string, limit: number, onStep: OnStep): Promise<Record<string, unknown>[]> {
  if (!/^[\w.-]+(\/[\w.-]+)?$/.test(name)) throw new RuntimeError("BAD_NAME", "write the name as owner/dataset");
  const ask = async (path: string, query: Record<string, string>) => {
    const response = await fetch(`https://datasets-server.huggingface.co/${path}?${new URLSearchParams(query)}`, { credentials: "omit", referrerPolicy: "no-referrer" })
      .catch(() => { throw new RuntimeError("HUB_UNREACHABLE", "Hugging Face could not be reached"); });
    if (!response.ok) throw new RuntimeError("HUB_REFUSED", response.status === 404 ? "there is no public dataset of that name, or its viewer is off" : `Hugging Face answered ${response.status}`);
    return response.json() as Promise<unknown>;
  };
  const { splits } = (await ask("splits", { dataset: name })) as { splits: { config: string; split: string }[] };
  const first = splits[0];
  if (!first) throw new RuntimeError("HUB_REFUSED", "the dataset has no readable split");
  const wanted = splits.filter((s) => s.config === first.config && /^(train|validation|dev|test)/.test(s.split)).slice(0, 3);
  const chosen = wanted.length ? wanted : [first];
  const share = Math.ceil(limit / chosen.length);
  const rows: Record<string, unknown>[] = [];
  for (const { config, split } of chosen) {
    for (let offset = 0, total = Infinity; offset < Math.min(share, total); offset += 100) {
      const page = (await ask("rows", { dataset: name, config, split, offset: String(offset), length: "100" })) as {
        num_rows_total: number; rows: { row: Record<string, unknown> }[]; features: { name: string; type: { _type: string; names?: string[] } }[];
      };
      total = page.num_rows_total;
      const named = page.features.filter((f) => f.type._type === "ClassLabel" && f.type.names);
      for (const { row } of page.rows) {
        const copy = { ...row, split };
        for (const f of named) (copy as Record<string, unknown>)[f.name] = f.type.names![row[f.name] as number] ?? null; // -1 marks a withheld label
        rows.push(copy);
      }
      onStep({ stage: `read ${split}`, done: rows.length, total: limit });
      if (!page.rows.length) break;
    }
  }
  return rows;
}
