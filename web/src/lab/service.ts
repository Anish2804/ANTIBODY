/** The same interface as BrowserRuntime, computed by the worker of a workspace server. */
import type { CreateExperiment, ImportDataset, KeepModel } from "../requests";
import { ApiError, get, post } from "../api";
import { explain } from "../console";
import type { Method } from "./attribution";
import type { DatasetSummary, Row, Split } from "./dataset";
import type { Doubt, Edits, Investigation, Judged, Overview, Prediction, Target } from "./experiment";
import type { Limits } from "./gate";
import { RuntimeError, type Opened, type Opening, type OnStep, type Runtime, type Source, type Step, type Table } from "./runtime";

const POLL_MILLISECONDS = 500;

interface Planned { stage_id: string; job_id: string }
interface StageRow { status: string; progress: Partial<Step>; result: unknown; error: string | null }
interface Stored { dataset_id: string }
interface Described {
  name: string; licence: string; source: string; fingerprint: string; records: number; splits: Record<Split, number>;
  labels: Record<string, Record<Split, number>>; duplicates: number; crossing_splits: number; problems: Record<string, number>; dropped: number;
}
interface Fitted {
  labels: string[]; planted: string[]; conflicts: Row[][];
  report: { overview: Overview; seconds: Record<string, number>; dataset: Described; features: Record<string, unknown>; tests_seen_in_training: number };
}

const summary = (d: Described, conflicts: Row[][]): DatasetSummary => ({
  records: d.records, splits: d.splits, duplicates: d.duplicates, conflicts, crossing: d.crossing_splits, fingerprint: d.fingerprint,
  labels: Object.entries(d.labels).map(([name, n]): [string, number] => [name, n.train + n.dev + n.test]).sort((a, b) => b[1] - a[1]),
});

/** Service errors carry a code for programs and a sentence for people. */
async function readable<T>(call: Promise<T>): Promise<T> {
  try {
    return await call;
  } catch (error) {
    throw new RuntimeError(error instanceof ApiError ? error.code : "UNREACHABLE", (error instanceof ApiError && error.detail) || explain(error));
  }
}

/** A classifier is JSON and an adapter of a language model a zip archive; the type says which. */
export async function modelFile(path: string): Promise<Blob> {
  const response = await fetch(path);
  if (!response.ok) throw new RuntimeError("MODEL_NOT_FOUND", `the model could not be downloaded (${response.status})`);
  return response.blob();
}

export class ServiceRuntime implements Runtime {
  readonly local = false;
  private file: { name: string; format: string; content: Blob } | null = null;
  private hub = "";
  private dataset = "";
  private planted = 0;
  private experiment = "";
  private compared = "";
  private waiting: { job: string; stopped: boolean } | null = null;

  read(name: string, format: string, content: Blob): Promise<Table> {
    this.file = { name, format, content };
    return readable(post<Table>(`/v1/lab/preview?${new URLSearchParams({ format })}`, content));
  }

  fromHub(name: string): Promise<Table> {
    this.file = null;
    this.hub = name;
    return readable(post<Table>("/v1/lab/import/preview", { name } satisfies ImportDataset));
  }

  private async store(source: Source): Promise<Stored> {
    if (source.kind === "table" && !this.file) return post<Stored>("/v1/lab/import", { name: this.hub, ...source.columns } satisfies ImportDataset);
    if (source.kind === "built-in") {
      const response = await fetch(`./lab/${source.key}.json`);
      if (!response.ok) throw new RuntimeError("ASSET_MISSING", "the example data is missing from this installation");
      const given = (await response.json()) as { name: string; licence: string; source: string; records: Row[] };
      return this.upload(new Blob([JSON.stringify(given.records)]), { name: given.name, licence: given.licence, source: given.source, format: "json" });
    }
    const { name, format, content } = this.file!;
    const columns = Object.fromEntries(Object.entries(source.columns).filter(([, column]) => column)) as Record<string, string>;
    return this.upload(content, { name, format, ...columns });
  }
  private upload = (content: Blob, query: Record<string, string>) => post<Stored>(`/v1/lab/datasets?${new URLSearchParams(query)}`, content);

  async open({ source, settings, planted }: Opening, onStep: OnStep): Promise<Opened> {
    onStep({ stage: "store the data", done: 0, total: 0 });
    const planned = await readable((async () => {
      this.dataset = (await this.store(source)).dataset_id;
      this.planted = planted;
      return post<Planned & { experiment_id: string }>("/v1/lab/experiments", { dataset_id: this.dataset, settings, planted } satisfies CreateExperiment);
    })());
    this.experiment = planned.experiment_id;
    const { labels, planted: wrong, conflicts, report } = await this.wait<Fitted>(planned, onStep);
    return {
      overview: report.overview, labels, summary: summary(report.dataset, conflicts), planted: wrong, seconds: report.seconds,
      seenTests: report.tests_seen_in_training, dataset: report.dataset, features: report.features, encoding: null,
    };
  }

  private async wait<T>({ stage_id, job_id }: Planned, onStep?: OnStep): Promise<T> {
    const current = { job: job_id, stopped: false };
    this.waiting = current;
    for (;;) {
      if (current.stopped) throw new RuntimeError("CANCELLED", "stopped");
      const { status, progress, result, error } = await readable(get<StageRow>(`/v1/lab/stages/${stage_id}`));
      if (status === "SUCCEEDED") {
        this.waiting = null;
        return result as T;
      }
      if (status.startsWith("CANCEL")) throw new RuntimeError("CANCELLED", "stopped");
      if (status === "FAILED_FINAL" || status === "QUARANTINED") throw new RuntimeError("JOB_FAILED", error ?? "the job failed");
      onStep?.({ stage: progress.stage ?? "wait for a worker", done: progress.done ?? 0, total: progress.total ?? 0 });
      await new Promise((resolve) => setTimeout(resolve, POLL_MILLISECONDS));
    }
  }

  private async stage<T>(body: { kind: string } & Record<string, unknown>, onStep?: OnStep): Promise<T> {
    const planned = await readable(post<Planned>(`/v1/lab/experiments/${this.experiment}/stages`, body));
    const result = await this.wait<T>(planned, onStep);
    if (body.kind === "compare") this.compared = planned.stage_id;
    return result;
  }

  async records(query: string, label: string | null, from: number, count: number) {
    const asked = new URLSearchParams({ query, planted: String(this.planted), offset: String(from), limit: String(count), ...(label && { label }) });
    const { total, items } = await readable(get<{ total: number; items: Row[] }>(`/v1/lab/datasets/${this.dataset}/records?${asked}`));
    return { total, rows: items };
  }
  predict = (texts: string[]) => this.stage<Prediction[]>({ kind: "predict", texts });
  investigate = (targets: Target[], methods: Method[], shown: number, verify: number, onStep: OnStep) =>
    this.stage<Investigation>({ kind: "investigate", targets, methods, shown, verify }, onStep);
  doubtful = (shown: number, onStep: OnStep) => this.stage<Doubt[]>({ kind: "doubtful", shown }, onStep);
  compare = (edits: Edits, targets: Target[], limits: Limits, onStep: OnStep) => this.stage<Judged[]>({ kind: "compare", edits, targets, limits }, onStep);
  report = (includeData: boolean) => readable(get<Record<string, unknown>>(`/v1/lab/experiments/${this.experiment}/report?include_data=${includeData}`));
  /** Only the reviewed candidate is kept by the service. */
  model = () => modelFile(`/v1/lab/stages/${this.compared}/model`);
  keep = async (name: string) => {
    // Names allow letters, digits, spaces, dots and dashes.
    const allowed = name.replace(/[^\p{L}\p{N}_ .-]+/gu, " ").replace(/^[ .-]+/, "").trim().slice(0, 80) || "model";
    return (await readable(post<{ version: number }>("/v1/lab/models", { name: allowed, stage_id: this.compared } satisfies KeepModel))).version;
  };

  cancel() {
    const job = this.waiting?.job;
    this.leave();
    // A conflict means that the job has just finished, so there is nothing left to stop.
    if (job) post(`/v1/jobs/${job}/cancel`).catch(() => {});
  }
  /** The job goes on, and its result stays in the workspace. */
  leave() {
    if (this.waiting) this.waiting.stopped = true;
    this.waiting = null;
  }
}
