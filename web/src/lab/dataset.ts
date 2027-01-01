/** Browser counterpart of antibody.workbench.datasets. Files are read here and never uploaded. */

export type Split = "train" | "dev" | "test";
export const SPLITS: Split[] = ["train", "dev", "test"];
export interface Row { id: string; text: string; label: string; split: Split }
export interface Dataset {
  name: string;
  licence: string;
  source: string;
  records: Row[];
  problems: Record<string, number>;
  dropped: number;
}
export interface Columns { text: string | null; label: string | null; split: string | null }
export type Cells = Record<string, unknown>;

export const MAX_BYTES = 32 * 1024 * 1024;
export const MAX_ROWS = 50_000;
const MAX_CHARACTERS = 2_000;
const MAX_CLASSES = 150;

const TEXT_NAMES = ["text", "sentence", "message", "question", "prompt", "content", "review", "query"];
const LABEL_NAMES = ["label", "category", "intent", "class", "target", "label_text", "sentiment"];
const SPLIT_NAMES = ["split", "fold", "subset"];
const SPLIT_VALUES: Record<string, Split> = {
  train: "train", training: "train", dev: "dev", validation: "dev", valid: "dev", val: "dev", test: "test", eval: "test",
};

/** A refusal with a message for the person who supplied the input. */
export class DatasetError extends Error {
  constructor(readonly code: string, message: string) {
    super(message);
  }
}

export const normalize = (text: string) => text.normalize("NFKC").toLowerCase().trim().split(/\s+/).join(" ");

const utf8 = new TextEncoder();

/** A stable number in [0, 1) for a text, so equal texts share a split. */
export function bucket(text: string, seed: number): number {
  let value = 0x811c9dc5;
  for (const byte of utf8.encode(`${seed}/${normalize(text)}`)) value = Math.imul(value ^ byte, 0x01000193);
  value ^= value >>> 16;
  value = Math.imul(value, 0x85ebca6b);
  value ^= value >>> 13;
  value = Math.imul(value, 0xc2b2ae35);
  value ^= value >>> 16;
  return (value >>> 0) / 2 ** 32;
}

/** UTF-16 order, as in Python's sort key. */
export const byCode = (a: string, b: string) => (a < b ? -1 : a > b ? 1 : 0);
export const labelsOf = (d: Dataset) => [...new Set(d.records.map((r) => r.label))].sort(byCode);

export async function fingerprint(d: Dataset): Promise<string> {
  const lines = d.records.map((r) => `${JSON.stringify([r.id, r.text, r.label, r.split])}\n`).join("");
  const digest = await crypto.subtle.digest("SHA-256", utf8.encode(lines));
  return [...new Uint8Array(digest)].map((b) => b.toString(16).padStart(2, "0")).join("");
}

function parseCsv(text: string): Cells[] {
  const first = text.split("\n", 1)[0]!;
  const count = (c: string) => first.split(c).length - 1;
  const delimiter = [",", ";", "\t"].reduce((best, c) => (count(c) > count(best) ? c : best));
  const table: string[][] = [];
  let row: string[] = [], cell = "", quoted = false;
  const endCell = () => { row.push(cell); cell = ""; };
  const endRow = () => { endCell(); if (row.length > 1 || row[0] !== "") table.push(row); row = []; };
  for (let i = 0; i < text.length; i++) {
    const c = text[i]!;
    if (quoted) {
      if (c !== '"') cell += c;
      else if (text[i + 1] === '"') { cell += '"'; i++; }
      else quoted = false;
    } else if (c === '"' && cell === "") quoted = true;
    else if (c === delimiter) endCell();
    else if (c === "\n") endRow();
    else if (c === "\r") { if (text[i + 1] !== "\n") endRow(); }
    else cell += c;
  }
  if (cell !== "" || row.length) endRow();
  const [header, ...body] = table;
  if (!header) return [];
  return body.map((cells) => Object.fromEntries(header.map((name, i) => [name, cells[i] ?? null])));
}

const isRow = (v: unknown): v is Cells => typeof v === "object" && v !== null && !Array.isArray(v);

function parseJson(text: string, where = "the file"): unknown {
  try {
    return JSON.parse(text);
  } catch {
    throw new DatasetError("MALFORMED_JSON", `${where} is not valid JSON`);
  }
}

export function readRows(text: string, kind: string): Cells[] {
  if (text.length > MAX_BYTES) throw new DatasetError("FILE_TOO_LARGE", "at most 32 MiB are accepted");
  const clean = text.replace(/^\uFEFF/, "");
  let rows: unknown[];
  if (kind === "csv" || kind === "tsv") rows = parseCsv(clean);
  else if (kind === "jsonl") {
    rows = [];
    clean.split(/\r?\n/).forEach((line, i) => { if (line.trim()) rows.push(parseJson(line, `line ${i + 1}`)); });
  } else if (kind === "json") {
    let value = parseJson(clean);
    if (isRow(value)) {
      const lists = Object.values(value).filter(Array.isArray);
      value = lists.length === 1 ? lists[0] : null;
    }
    if (!Array.isArray(value)) throw new DatasetError("NOT_A_TABLE", "expected a JSON list of objects");
    rows = value;
  } else throw new DatasetError("UNSUPPORTED_FORMAT", "use a CSV, TSV, JSON or JSONL file here; the workspace also reads Parquet");
  if (!rows.every(isRow)) throw new DatasetError("NOT_A_TABLE", "every row must be an object");
  if (rows.length > MAX_ROWS) throw new DatasetError("TOO_MANY_ROWS", `at most ${MAX_ROWS} rows are accepted`);
  if (!rows.length) throw new DatasetError("EMPTY", "the file has no data rows");
  return rows;
}

export function guessColumns(rows: Cells[]): Columns {
  const names = new Map(Object.keys(rows[0] ?? {}).map((k) => [k.trim().toLowerCase(), k]));
  const first = (options: string[]) => names.get(options.find((o) => names.has(o)) ?? "") ?? null;
  return { text: first(TEXT_NAMES), label: first(LABEL_NAMES), split: first(SPLIT_NAMES) };
}

const cellText = (v: unknown) =>
  typeof v === "string" ? v.trim() : typeof v === "number" || typeof v === "boolean" ? String(v) : "";

/** Rows to records. Rows without a stated split go 60/20/20 by a hash of their text. */
export function build(name: string, rows: Cells[], columns: Partial<Columns> = {}, about: { licence?: string; source?: string; seed?: number } = {}): Dataset {
  const guessed = guessColumns(rows);
  const text = columns.text ?? guessed.text;
  const label = columns.label ?? guessed.label;
  const split = columns.split === undefined ? guessed.split : columns.split;
  const present = new Set(rows.slice(0, 100).flatMap((r) => Object.keys(r)));
  if (text === null || !present.has(text)) throw new DatasetError("COLUMN_NOT_FOUND", "choose the text column");
  if (label === null || !present.has(label)) throw new DatasetError("COLUMN_NOT_FOUND", "choose the label column");
  const problems: Record<string, number> = {};
  let dropped = 0;
  const note = (code: string, lost: boolean) => { problems[code] = (problems[code] ?? 0) + 1; if (lost) dropped++; };
  const stated = (r: Cells) => (split === null ? undefined : SPLIT_VALUES[cellText(r[split]).toLowerCase()]);
  const hasDev = rows.some((r) => stated(r) === "dev");
  const records: Row[] = [];
  rows.forEach((row, i) => {
    let content = cellText(row[text]);
    const given = cellText(row[label]);
    if (!content || !given) return note(content ? "MISSING_LABEL" : "MISSING_TEXT", true);
    if (given.length > 100) return note("LABEL_TOO_LONG", true);
    if (content.length > MAX_CHARACTERS) { content = content.slice(0, MAX_CHARACTERS); note("TEXT_SHORTENED", false); }
    let place = stated(row);
    const share = bucket(content, about.seed ?? 0);
    if (!place) {
      if (split !== null) note("UNKNOWN_SPLIT", false);
      place = share < 0.6 ? "train" : share < 0.8 ? "dev" : "test";
    } else if (place === "train" && !hasDev && share >= 0.75) place = "dev";
    records.push({ id: `r${String(i + 1).padStart(5, "0")}`, text: content, label: given, split: place });
  });
  const found = { name, licence: about.licence ?? "not stated", source: about.source ?? "uploaded", records, problems, dropped };
  check(found);
  return found;
}

export function check(d: Dataset): void {
  const count = labelsOf(d).length;
  if (count > MAX_CLASSES) throw new DatasetError("TOO_MANY_LABELS", `${count} different labels; at most ${MAX_CLASSES} are supported. Is this the label column?`);
  const train = d.records.filter((r) => r.split === "train");
  const known = new Set(train.map((r) => r.label)).size;
  if (known < 2) throw new DatasetError("ONE_LABEL", "the training split needs at least two different labels");
  if (known * 2 > train.length) throw new DatasetError("TOO_FEW_ROWS", "most labels occur once; a classifier cannot learn them");
  for (const split of ["dev", "test"]) {
    if (!d.records.some((r) => r.split === split)) throw new DatasetError("EMPTY_SPLIT", `the ${split} split is empty; add more rows`);
  }
}

/** Replaces a share of the training labels by the next label. A control with known errors. */
export function plantErrors(d: Dataset, share: number, seed: number): { dataset: Dataset; planted: string[] } {
  const labels = labelsOf(d);
  const planted: string[] = [];
  const records = d.records.map((r) => {
    if (r.split !== "train" || bucket(`planted/${r.id}`, seed) >= share) return r;
    planted.push(r.id);
    return { ...r, label: labels[(labels.indexOf(r.label) + 1) % labels.length]! };
  });
  return { dataset: { ...d, records }, planted: planted.sort(byCode) };
}

export interface DatasetSummary {
  records: number;
  splits: Record<Split, number>;
  labels: [label: string, count: number][];
  duplicates: number;
  conflicts: Row[][];
  crossing: number;
  fingerprint: string;
}

export async function summarize(d: Dataset): Promise<DatasetSummary> {
  const groups = new Map<string, Row[]>();
  const labels = new Map<string, number>();
  const splits = { train: 0, dev: 0, test: 0 };
  for (const r of d.records) {
    const key = normalize(r.text);
    const group = groups.get(key);
    if (group) group.push(r);
    else groups.set(key, [r]);
    labels.set(r.label, (labels.get(r.label) ?? 0) + 1);
    splits[r.split]++;
  }
  const repeated = [...groups.values()].filter((g) => g.length > 1);
  return {
    records: d.records.length, splits, labels: [...labels].sort((a, b) => b[1] - a[1]),
    duplicates: repeated.reduce((n, g) => n + g.length - 1, 0),
    conflicts: repeated.filter((g) => new Set(g.map((r) => r.label)).size > 1),
    crossing: repeated.filter((g) => new Set(g.map((r) => r.split)).size > 1).length,
    fingerprint: await fingerprint(d),
  };
}
