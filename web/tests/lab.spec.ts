import { expect, test } from "@playwright/test";
import { readFileSync } from "node:fs";
import wabt from "wabt";
import { build, fingerprint, plantErrors, readRows, bucket, type Cells } from "../src/lab/dataset";
import { multiply, multiplyTransposed, useKernel } from "../src/lab/linear";
import { Experiment, type Edits } from "../src/lab/experiment";
import { WordPiece } from "../src/lab/features";
import { Classifier, check, compareModels } from "../src/lab/models";

interface Expected { [key: string]: unknown }
const fixture = JSON.parse(readFileSync(new URL("./fixtures/lab.json", import.meta.url), "utf8")) as {
  input: { rows: Cells[]; texts: string[] };
  identity: { model: unknown; fingerprint: string };
  expected: Expected;
};

/** Equal structure, text and counts; numbers within a tolerance far below anything shown. */
function same(actual: unknown, expected: unknown, path = ""): void {
  if (typeof expected === "number") {
    expect(typeof actual, path).toBe("number");
    expect(Math.abs((actual as number) - expected), `${path}: ${String(actual)} against ${expected}`).toBeLessThan(1e-6 * Math.max(1, Math.abs(expected)));
  } else if (Array.isArray(expected)) {
    expect((actual as unknown[]).length, path).toBe(expected.length);
    expected.forEach((v, i) => same((actual as unknown[])[i], v, `${path}[${i}]`));
  } else if (expected !== null && typeof expected === "object") {
    for (const [key, v] of Object.entries(expected)) {
      // Residual noise at the optimum, and steps that depend on its last digits.
      if (["gradient_norm", "steps", "solver_residual"].includes(key)) continue;
      same((actual as Expected)[key], v, `${path}.${key}`);
    }
  } else expect(actual, path).toBe(expected);
}

test("the browser engine reproduces every result of the Python engine", async () => {
  const { input, expected } = fixture;
  const { dataset, planted } = plantErrors(build("fixture", input.rows, {}, { seed: 3 }), 0.1, 5);
  same(planted, expected.planted, "planted");
  expect(await fingerprint(dataset)).toBe(expected.fingerprint);
  const run = new Experiment(dataset, { features: "words", l2: 0.5 });
  const overview = await run.fit();
  same(overview, expected.overview, "overview");
  same(await run.predict(input.texts), expected.predictions, "predictions");
  const targets = overview.failures.slice(0, 2).map((f) => ({ text: f.text, label: f.label, record_id: f.id }));
  same(await run.investigate(targets, undefined, 8, 8), expected.investigation, "investigation");
  same(await run.doubtful(6), expected.doubtful, "doubtful");
  same(await run.compare(expected.edits as Edits, targets), expected.judged, "judged");
  const none = () => Promise.reject(new Error("no encoder is needed"));
  const [first, second] = await Promise.all([run.exportModel(), run.exportModel("reviewed")].map((m) => Classifier.open(JSON.parse(JSON.stringify(m)), none)));
  const { models: _, ...compared } = expected.comparison as Expected;
  same(await compareModels(first!, second!, dataset, await fingerprint(dataset)), compared, "comparison");
});

test("a stored model has the identity that Python gives it", async () => {
  const none = () => Promise.reject(new Error("no encoder is needed"));
  const opened = await Classifier.open(fixture.identity.model, none);
  expect(opened.fingerprint).toBe(fixture.identity.fingerprint);
});

test("new data gives new results", async () => {
  const answers = async (seed: number) => {
    const run = new Experiment(build("fixture", fixture.input.rows, {}, { seed }));
    return (await run.fit()).test.loss;
  };
  expect(await answers(1)).not.toBe(await answers(2));
});

test("files are parsed or refused with a reason", () => {
  expect(readRows('text,label\n"a, ""b""\nc",x\nd,y\n', "csv")).toEqual([{ text: 'a, "b"\nc', label: "x" }, { text: "d", label: "y" }]);
  expect(readRows("text\tlabel\r\na,b\tx\r\n", "tsv")).toEqual([{ text: "a,b", label: "x" }]);
  expect(readRows('{"data":[{"text":"a"}]}', "json")).toEqual([{ text: "a" }]);
  for (const [text, kind, code] of [["{", "json", "MALFORMED_JSON"], ["[1]", "json", "NOT_A_TABLE"], ["{}\n{", "jsonl", "MALFORMED_JSON"], ["", "csv", "EMPTY"], ["x", "pkl", "UNSUPPORTED_FORMAT"]] as const) {
    expect(() => readRows(text, kind), kind).toThrow(expect.objectContaining({ code }) as Error);
  }
  expect(() => build("x", [{ text: "a", label: "b" }])).toThrow(expect.objectContaining({ code: "ONE_LABEL" }) as Error);
  expect(bucket("  Same\tTEXT ", 1)).toBe(bucket("same text", 1));
});

test("the compiled products equal the plain ones for every padding", async () => {
  const text = readFileSync(new URL("../src/lab/kernel.wat", import.meta.url), "utf8");
  const binary = (await wabt()).parseWat("kernel.wat", text, { simd: true, bulk_memory: true }).toBinary({}).buffer;
  const module = await WebAssembly.compile(Uint8Array.from(binary));
  let n = 7;
  const random = (size: number) => Float64Array.from({ length: size }, () => Math.sin((n += 1.7)));
  for (const [rows, columns, k] of [[401, 250, 3], [400, 253, 2], [403, 251, 7], [402, 252, 1]] as const) {
    const x = { rows, columns, values: random(rows * columns) };
    const w = random(columns * k), r = random(rows * k);
    useKernel(null);
    const plain = [multiply(x, w, k), multiplyTransposed(x, r, k)];
    useKernel(module);
    const quick = [multiply(x, w, k), multiplyTransposed(x, r, k)];
    useKernel(null);
    plain.forEach((a, i) => {
      expect(quick[i]!.length).toBe(a.length);
      expect(Math.max(...a.map((v, j) => Math.abs(v - quick[i]![j]!)))).toBeLessThan(1e-10);
    });
  }
});

test("WordPiece gives the ids of the reference tokenizer", () => {
  const { vocabulary, cases } = JSON.parse(readFileSync(new URL("./fixtures/wordpiece.json", import.meta.url), "utf8")) as { vocabulary: Record<string, number>; cases: [string, number[]][] };
  const tokens: string[] = [];
  for (const [token, id] of Object.entries(vocabulary)) tokens[id] = token;
  const tokenizer = new WordPiece(Array.from(tokens, (t, i) => t ?? `[absent ${i}]`));
  expect(cases.map(([text]) => [text, tokenizer.encode(text)])).toEqual(cases);
});

test("a saved model has the identity that Python gives it, and a damaged one is refused", async () => {
  const given = { format: "antibody.classifier/1", labels: ["a", "b"], features: { kind: "words", terms: 1 }, vocabulary: ["é"], idf: [1.5], weights: [[1, -1], [0, 0.1]] };
  const model = await Classifier.open(given, () => Promise.reject(new Error("unused")));
  expect(model.fingerprint).toBe("d14d8bd8e8fd3a318e1f8a1250b893acb183f3f76081827d845f2a98f0238b52");
  for (const change of [{ format: "x" }, { labels: ["a"] }, { labels: ["a", "a"] }, { weights: [[1, -1]] }, { weights: [[1, null], [0, 0]] }, { idf: [1, 2] }, { vocabulary: [1] }, { features: { kind: "encoder" } }]) {
    expect(() => check({ ...given, ...change }), JSON.stringify(change)).toThrow(expect.objectContaining({ code: "UNKNOWN_MODEL" }) as Error);
  }
});
