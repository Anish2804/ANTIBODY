/** Browser counterpart of antibody.workbench.features. */
import type { Matrix } from "./linear";

const MAX_VOCABULARY = 8192;
export const ENCODER_TOKENS = 128;

export interface Featurizer {
  fit(texts: string[]): void;
  transform(texts: string[], progress?: (done: number, total: number) => void): Promise<Matrix>;
  describe(): Record<string, unknown>;
}

export const words = (text: string) => text.normalize("NFKC").toLowerCase().match(/[\p{L}\p{N}\p{M}]+/gu) ?? [];

/** Single words and neighbouring pairs. */
export function terms(text: string): string[] {
  const found: string[] = [...words(text)];
  return [...found, ...found.slice(1).map((w, i) => `${found[i]} ${w}`)];
}

export class WordStatistics implements Featurizer {
  vocabulary: string[] = [];
  idf = new Float64Array();
  private index = new Map<string, number>();

  load(vocabulary: string[], idf: number[]) {
    this.vocabulary = vocabulary;
    this.idf = Float64Array.from(idf);
    this.index = new Map(vocabulary.map((t, i) => [t, i]));
  }

  fit(texts: string[]) {
    const documents = new Map<string, number>();
    for (const text of texts) for (const t of new Set(terms(text))) documents.set(t, (documents.get(t) ?? 0) + 1);
    const kept = [...documents].filter(([, n]) => n >= 2)
      .sort(([a, n], [b, m]) => m - n || (a < b ? -1 : 1)).slice(0, MAX_VOCABULARY);
    this.load(kept.map(([t]) => t), kept.map(([, n]) => Math.log((1 + texts.length) / (1 + n)) + 1));
  }

  async transform(texts: string[], progress?: (done: number, total: number) => void): Promise<Matrix> {
    const start = new Int32Array(texts.length + 1);
    const index: number[] = [];
    const values: number[] = [];
    texts.forEach((text, r) => {
      const counts = new Map<number, number>();
      for (const t of terms(text)) {
        const i = this.index.get(t);
        if (i !== undefined) counts.set(i, (counts.get(i) ?? 0) + 1);
      }
      const row = [...counts].sort(([a], [b]) => a - b).map(([i, n]) => [i, (1 + Math.log(n)) * this.idf[i]!] as const);
      const norm = Math.sqrt(row.reduce((s, [, v]) => s + v * v, 0)) || 1;
      for (const [i, v] of row) { index.push(i); values.push(v / norm); }
      start[r + 1] = index.length;
    });
    progress?.(texts.length, texts.length);
    return { rows: texts.length, columns: this.vocabulary.length, values: Float64Array.from(values), start, index: Int32Array.from(index) };
  }

  describe() {
    return { kind: "words", terms: this.vocabulary.length };
  }
}

/** Uncased WordPiece, as the encoder was trained with. Compared with the original tokenizer in tests. */
export class WordPiece {
  private readonly ids: Map<string, number>;

  constructor(vocabulary: string[]) {
    this.ids = new Map(vocabulary.map((t, i) => [t, i]));
    for (const t of ["[CLS]", "[SEP]", "[UNK]"]) if (!this.ids.has(t)) throw new Error(`the vocabulary lacks ${t}`);
  }

  encode(text: string): number[] {
    const clean = text
      .replace(/[\t\n\r]/g, " ")
      .replace(/[\0\uFFFD\p{Cc}\p{Cf}\p{Co}\p{Cs}]/gu, "")
      .replace(/[\u4E00-\u9FFF\u3400-\u4DBF\u{20000}-\u{2A6DF}\uF900-\uFAFF]/gu, " $& ")
      .normalize("NFD").replace(/\p{Mn}/gu, "").toLowerCase();
    const pieces: number[] = [];
    const unknown = this.ids.get("[UNK]")!;
    for (const word of clean.match(/[\p{P}$+<=>^`|~]|[^\s\p{P}$+<=>^`|~]+/gu) ?? []) {
      const letters = [...word];
      if (letters.length > 100) { pieces.push(unknown); continue; }
      const found: number[] = [];
      let from = 0;
      while (from < letters.length) {
        let to = letters.length;
        let id: number | undefined;
        for (; to > from; to--) {
          id = this.ids.get((from ? "##" : "") + letters.slice(from, to).join(""));
          if (id !== undefined) break;
        }
        if (id === undefined) break;
        found.push(id);
        from = to;
      }
      if (from < letters.length) pieces.push(unknown);
      else pieces.push(...found);
    }
    return [this.ids.get("[CLS]")!, ...pieces.slice(0, ENCODER_TOKENS - 2), this.ids.get("[SEP]")!];
  }
}

/** Runs the encoder for one token sequence and returns its token vectors, row by row. */
export type RunEncoder = (ids: number[]) => Promise<Float32Array>;

/** Vectors computed earlier by the same model file, shipped to save the visitor minutes. */
export interface VectorCache { texts: Map<string, number>; values: Float32Array; width: number }

export class Encoder implements Featurizer {
  /** Rows answered from the shipped vectors and rows computed here. Reports state both. */
  cached = 0;
  computed = 0;

  constructor(
    private readonly tokenizer: WordPiece, private readonly run: RunEncoder, private readonly digest: string,
    private readonly width: number, private readonly cache?: VectorCache,
  ) {}

  fit() {}

  async vector(text: string): Promise<Float64Array> {
    const ids = this.tokenizer.encode(text);
    const states = await this.run(ids);
    const mean = new Float64Array(this.width);
    for (let i = 0; i < states.length; i++) mean[i % this.width]! += states[i]!;
    let norm = 0;
    for (const v of mean) norm += v * v;
    norm = Math.sqrt(norm) || 1;
    return mean.map((v) => v / norm);
  }

  async transform(texts: string[], progress?: (done: number, total: number) => void): Promise<Matrix> {
    const values = new Float64Array(texts.length * this.width);
    for (let r = 0; r < texts.length; r++) {
      const known = this.cache?.texts.get(texts[r]!);
      if (known !== undefined) {
        values.set(this.cache!.values.subarray(known * this.width, (known + 1) * this.width), r * this.width);
        this.cached++;
        continue;
      }
      values.set(await this.vector(texts[r]!), r * this.width);
      this.computed++;
      progress?.(r + 1, texts.length);
    }
    return { rows: texts.length, columns: this.width, values };
  }

  describe() {
    return { kind: "encoder", format: "onnx", sha256: this.digest, vectors_shipped: this.cached, vectors_computed: this.computed };
  }
}
