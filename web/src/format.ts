export const percent = (value: number | null, digits = 1) =>
  value === null ? "none" : `${(value * 100).toFixed(digits)}%`;

/** Percentage points with a true minus sign. */
export const points = (value: number, digits = 1) =>
  `${value > 0 ? "+" : value < 0 ? "\u2212" : ""}${Math.abs(value * 100).toFixed(digits)} pts`;

export const mean = (values: number[]) => values.reduce((a, b) => a + b, 0) / values.length;

export const ARM_NAMES: Record<string, string> = {
  faulty: "Faulty adapter",
  clean: "Clean labels (upper reference)",
  "repair-gradient": "Repair picked by gradient",
  "repair-bm25": "Repair picked by keywords (BM25)",
  "repair-dense": "Repair picked by embeddings",
  "repair-random": "Repair picked at random",
};

export const SELECTOR_NAMES: Record<string, string> = {
  gradient: "Gradient alignment",
  gradient_cosine: "Gradient cosine",
  bm25: "Keywords (BM25)",
  dense: "Embeddings",
  fusion: "Keywords + embeddings",
  random: "Random",
};

/** Field-by-field reading of a structured answer. Unparseable text is kept as is. */
export function fields(raw: string): [string, string][] {
  try {
    const value: unknown = JSON.parse(raw);
    if (value && typeof value === "object") {
      return Object.entries(value).map(([k, v]) => [k, v === null ? "not stated" : String(v)]);
    }
  } catch {
    // Falls through to the raw text.
  }
  return [["output", raw]];
}

export const passage = (prompt: string) =>
  prompt
    .split("\n")
    .filter((line) => !line.startsWith("Task:") && line !== "JSON:")
    .map((line) => line.replace(/^User: /, ""));
