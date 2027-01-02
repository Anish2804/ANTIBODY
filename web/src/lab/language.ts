/** A small language model in the page: byte-level BPE, a cached greedy decoder and an adapter that is an input of the graph. */
import type { InferenceSession, Tensor } from "onnxruntime-web/wasm";

const MOST_TOKENS = 64;
const HEADS = 3;
const HEAD_WIDTH = 64;

export interface TokenizerFile { model: { vocab: Record<string, number>; merges: (string | [string, string])[] } }
export interface ModelFile {
  sha256: string;
  bytes: number;
  inputs: string[];
  adapters: Record<string, { trained_as: string; weights_sha256: string; shapes: [number, number][] }>;
  files: Record<string, { bytes: number; sha256: string }>;
  examples: Example[];
}
export interface Example { kind: string; prompt: string; answer: string }
export type Ort = Pick<typeof import("onnxruntime-web/wasm"), "Tensor">;

/** GPT-2's reversible map from bytes to printable characters. */
function byteLetters(): string[] {
  const printable = (b: number) => (b >= 33 && b <= 126) || (b >= 161 && b <= 172) || b >= 174;
  let next = 256;
  return Array.from({ length: 256 }, (_, b) => String.fromCharCode(printable(b) ? b : next++));
}

export class BytePairs {
  private readonly ids: Map<string, number>;
  private readonly pieces: string[] = [];
  private readonly ranks: Map<string, number>;
  private readonly letters = byteLetters();
  private readonly bytes = new Map(this.letters.map((c, b) => [c, b]));
  readonly end: number;

  constructor(file: TokenizerFile) {
    this.ids = new Map(Object.entries(file.model.vocab));
    for (const [piece, id] of this.ids) this.pieces[id] = piece;
    this.ranks = new Map(file.model.merges.map((m, i) => [typeof m === "string" ? m : m.join(" "), i]));
    const end = this.ids.get("<|im_end|>");
    if (end === undefined) throw new Error("the vocabulary lacks <|im_end|>");
    this.end = end;
  }

  encode(text: string): number[] {
    const found: number[] = [];
    // Digits stand alone in this model's vocabulary; the rest is split as GPT-2 does.
    for (const part of text.match(/\p{Nd}|\P{Nd}+/gu) ?? []) {
      for (const word of part.match(/'s|'t|'re|'ve|'m|'ll|'d| ?\p{L}+| ?\p{N}+| ?[^\s\p{L}\p{N}]+|\s+(?!\S)|\s+/gu) ?? []) {
        let units = [...new TextEncoder().encode(word)].map((b) => this.letters[b]!);
        while (units.length > 1) {
          let best = Infinity;
          for (let i = 0; i + 1 < units.length; i++) best = Math.min(best, this.ranks.get(`${units[i]} ${units[i + 1]}`) ?? Infinity);
          if (best === Infinity) break;
          const merged: string[] = [];
          for (let i = 0; i < units.length; i++) {
            if (i + 1 < units.length && this.ranks.get(`${units[i]} ${units[i + 1]}`) === best) merged.push(units[i]! + units[++i]!);
            else merged.push(units[i]!);
          }
          units = merged;
        }
        for (const unit of units) {
          const id = this.ids.get(unit);
          if (id !== undefined) found.push(id);
        }
      }
    }
    return found;
  }

  decode(ids: number[]): string {
    return new TextDecoder().decode(Uint8Array.from(ids.flatMap((id) => [...this.pieces[id]!]), (c) => this.bytes.get(c)!));
  }
}

/** IEEE half precision, in which the adapters are stored. */
export function halves(data: ArrayBuffer): Float32Array {
  return Float32Array.from(new Uint16Array(data), (h) => {
    const sign = h & 0x8000 ? -1 : 1;
    const exponent = (h >> 10) & 31;
    const fraction = h & 1023;
    return exponent ? sign * 2 ** (exponent - 15) * (1 + fraction / 1024) : sign * 2 ** -14 * (fraction / 1024);
  });
}

/** `read` counts the tokens of the prompt, `tokens` those of the answer. */
export interface Answer { text: string; tokens: number; read: number; milliseconds: number }
export type Name = "faulty" | "repaired";

export const sha256 = async (data: BufferSource) =>
  [...new Uint8Array(await crypto.subtle.digest("SHA-256", data))].map((b) => b.toString(16).padStart(2, "0")).join("");

/**
 * Downloads every file of the model and compares it with its digest. Files are kept in the browser's cache storage, so
 * a second visit needs no download; where storage is refused or full, the model still works for this visit.
 */
export async function fetchModel(address: (name: string) => string, about: ModelFile, progress: (done: number, total: number) => void) {
  const shelf = await caches.open("antibody-language").catch(() => null);
  const total = Object.values(about.files).reduce((sum, f) => sum + f.bytes, 0);
  const found: Record<string, Uint8Array<ArrayBuffer>> = {};
  let done = 0;
  for (const [name, { bytes, sha256: digest }] of Object.entries(about.files)) {
    const key = `${address(name)}?${digest}`;
    const kept = await shelf?.match(key);
    const response = kept ?? await fetch(address(name));
    if (!response.ok) throw new Error(`${name} could not be loaded (${response.status})`);
    const data = new Uint8Array(bytes);
    const reader = response.body!.getReader();
    let at = 0;
    for (;;) {
      const { done: ended, value } = await reader.read();
      if (ended) break;
      if (at + value.length > bytes) throw new Error(`${name} is larger than expected`);
      data.set(value, at);
      at += value.length;
      progress(done + at, total);
    }
    if (at !== bytes || await sha256(data) !== digest) {
      await shelf?.delete(key);
      throw new Error(`${name} arrived damaged; load the model again`);
    }
    if (!kept) await shelf?.put(key, new Response(data)).catch(() => {});
    found[name] = data;
    done += bytes;
  }
  return found;
}

export const isKept = async () => typeof caches !== "undefined" && await caches.has("antibody-language").catch(() => false);
export const forget = () => caches.delete("antibody-language");

export class LanguageModel {
  private readonly past: string[];

  constructor(
    private readonly ort: Ort, private readonly session: InferenceSession,
    private readonly tokenizer: BytePairs, readonly about: ModelFile,
  ) {
    this.past = session.inputNames.filter((n) => n.startsWith("past_"));
  }

  adapter(name: Name, data: ArrayBuffer): Record<string, Tensor> {
    const values = halves(data);
    let from = 0;
    const tensors = Object.fromEntries(this.about.inputs.map((key, i) => {
      const [rows, columns] = this.about.adapters[name]!.shapes[i]!;
      const tensor = new this.ort.Tensor("float32", values.slice(from, from += rows * columns), [rows, columns]);
      return [key, tensor];
    }));
    if (from !== values.length) throw new Error(`the adapter ${name} has an unexpected size`);
    return tensors;
  }

  async answer(prompt: string, adapter: Record<string, Tensor>, onToken?: (count: number) => void): Promise<Answer> {
    const started = performance.now();
    const ids = this.tokenizer.encode(prompt);
    const made: number[] = [];
    const whole = (values: number[]) => new this.ort.Tensor("int64", BigInt64Array.from(values, BigInt), [1, values.length]);
    let memory: Record<string, Tensor> = Object.fromEntries(this.past.map((n) => [n, new this.ort.Tensor("float32", new Float32Array(0), [1, HEADS, 0, HEAD_WIDTH])]));
    let given = ids;
    while (made.length < MOST_TOKENS) {
      const seen = ids.length + made.length;
      const feeds: Record<string, Tensor> = {
        input_ids: whole(given), attention_mask: whole(Array<number>(seen).fill(1)),
        position_ids: whole(given.map((_, i) => seen - given.length + i)), ...memory, ...adapter,
      };
      const out = await this.session.run(Object.fromEntries(this.session.inputNames.map((n) => [n, feeds[n]!])));
      const logits = out.logits!;
      const values = logits.data as Float32Array;
      const width = logits.dims[2]!;
      const row = values.subarray(values.length - width);
      let best = 0;
      for (let i = 1; i < width; i++) if (row[i]! > row[best]!) best = i;
      if (best === this.tokenizer.end) break;
      made.push(best);
      onToken?.(made.length);
      memory = Object.fromEntries(this.past.map((n) => [n, out[n.replace("past_key_values", "present")]!]));
      given = [best];
    }
    return { text: this.tokenizer.decode(made).trim(), tokens: made.length, read: ids.length, milliseconds: performance.now() - started };
  }
}
