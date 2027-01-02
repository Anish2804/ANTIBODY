import { expect, test } from "@playwright/test";
import { readFileSync } from "node:fs";
import * as ort from "onnxruntime-web/wasm";
import { BytePairs, LanguageModel, halves, type ModelFile, type TokenizerFile } from "../src/lab/language";

// A tokenizer of the same construction as the model's, trained on five sentences; the numbers come from the original library.
const fixture = JSON.parse(readFileSync(new URL("./fixtures/byte-pairs.json", import.meta.url), "utf8")) as {
  tokenizer: TokenizerFile; cases: { text: string; ids: number[] }[];
};
const tokenizer = new BytePairs(fixture.tokenizer);

test("texts are cut into the same tokens as by the original library, and back", () => {
  for (const { text, ids } of fixture.cases) {
    expect(tokenizer.encode(text), text).toEqual(ids);
    expect(tokenizer.decode(ids)).toBe(text);
  }
});

test("half precision numbers are read exactly", () => {
  const bits = Uint16Array.from([0x0000, 0x3c00, 0xc000, 0x3555, 0x0001, 0x7bff, 0x8400]);
  expect([...halves(bits.buffer)]).toEqual([0, 1, -2, 0.333251953125, 2 ** -24, 65504, -(2 ** -14)]);
});

/** Stands for the runtime: always continues a fixed answer, and records what it was given. */
function scripted(ids: number[]) {
  const given: { tokens: number[]; seen: number; first: number; remembered: number }[] = [];
  const width = 420;
  const session = {
    inputNames: ["input_ids", "attention_mask", "position_ids", "past_key_values.0.key", "0.q_proj.A"],
    run: async (feeds: Record<string, ort.Tensor>) => {
      const tokens = Array.from(feeds.input_ids!.data as BigInt64Array, Number);
      const remembered = feeds["past_key_values.0.key"]!.dims[2]!;
      given.push({ tokens, seen: feeds.attention_mask!.dims[1]!, first: Number((feeds.position_ids!.data as BigInt64Array)[0]), remembered });
      const logits = new Float32Array(tokens.length * width);
      logits[(tokens.length - 1) * width + ids[given.length - 1]!] = 1;
      const length = remembered + tokens.length;
      return {
        logits: new ort.Tensor("float32", logits, [1, tokens.length, width]),
        "present.0.key": new ort.Tensor("float32", new Float32Array(3 * length * 64), [1, 3, length, 64]),
      };
    },
  };
  return { given, session: session as unknown as ort.InferenceSession };
}
const about = { inputs: ["0.q_proj.A"], adapters: { faulty: { trained_as: "", weights_sha256: "", shapes: [[2, 1]] } } } as unknown as ModelFile;

test("an answer is written token by token, from memory, until the model ends it", async () => {
  const wanted = tokenizer.encode('{"item":"green mugs"}');
  const { given, session } = scripted([...wanted, tokenizer.end]);
  const model = new LanguageModel(ort, session, tokenizer, about);
  const prompt = "Mujhe 15 small shirts order karna hai.";
  const length = tokenizer.encode(prompt).length;
  const counts: number[] = [];
  const answer = await model.answer(prompt, model.adapter("faulty", new Uint16Array([0x3c00, 0x3c00]).buffer), (n) => counts.push(n));
  expect(answer.text).toBe('{"item":"green mugs"}');
  expect([answer.read, answer.tokens]).toEqual([length, wanted.length]);
  expect(counts).toEqual(wanted.map((_, i) => i + 1));
  expect(given[0]).toMatchObject({ seen: length, first: 0, remembered: 0 });
  // Later steps send one token only, at its own position.
  given.slice(1).forEach((g, i) => expect(g).toEqual({ tokens: [wanted[i]], seen: length + i + 1, first: length + i, remembered: length + i }));
});

test("an endless answer is cut and a foreign adapter is refused", async () => {
  const model = new LanguageModel(ort, scripted(Array<number>(100).fill(5)).session, tokenizer, about);
  const answer = await model.answer("hai", model.adapter("faulty", new Uint16Array(2).buffer));
  expect(answer.tokens).toBe(64);
  expect(() => model.adapter("faulty", new Uint16Array(3).buffer)).toThrow("unexpected size");
});
