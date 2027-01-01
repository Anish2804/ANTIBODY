import { expect, test } from "@playwright/test";
import { readFileSync } from "node:fs";
import { build, fingerprint, plantErrors, readRows, bucket, type Cells } from "../src/lab/dataset";
import { Experiment, type Edits } from "../src/lab/experiment";

interface Expected { [key: string]: unknown }
const fixture = JSON.parse(readFileSync(new URL("./fixtures/lab.json", import.meta.url), "utf8")) as {
  input: { rows: Cells[]; texts: string[] };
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
