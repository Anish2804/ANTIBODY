import { readFileSync } from "node:fs";
import { expect, test } from "@playwright/test";
import { compute } from "../src/compute";
import { binomialUpperBound, decide, fixRate, netGain, precisionAt, regressionRate, transitions } from "../src/metrics";
import type { Evidence } from "../src/types";

const evidence = JSON.parse(readFileSync("public/evidence.json", "utf8")) as Evidence;
const seeds = evidence.analysis.seeds.map(String);

test("the 72/8/15/5 example", () => {
  const before = "1".repeat(80) + "0".repeat(20);
  const after = "1".repeat(72) + "0".repeat(8) + "1".repeat(15) + "0".repeat(5);
  const t = transitions(before, after);
  expect([fixRate(t), regressionRate(t), netGain(t)]).toEqual([0.75, 0.1, 0.07]);
  expect(() => transitions("1", "11")).toThrow("unpaired");
});

test("zero-failure bound matches its closed form", () => {
  for (const n of [299, 598]) {
    expect(binomialUpperBound(0, n)).toBeCloseTo(1 - 0.05 ** (1 / n), 9);
  }
  // scipy.stats.beta.ppf(0.95, 8, 113)
  expect(binomialUpperBound(7, 120)).toBeCloseTo(0.1067717254, 9);
});

for (const [arm, expected] of Object.entries(evidence.analysis.against_faulty)) {
  test(`browser and Python agree on ${arm}`, () => {
    const { benefit } = compute(evidence, { baseline: "faulty", candidate: arm, seeds, targetOnly: true });
    expect(benefit.transitions).toEqual(expected.transitions);
    expect(benefit.fixRate).toBeCloseTo(expected.fix_rate!, 12);
    expect(benefit.gain).toBeCloseTo(expected.gain, 12);
    // Generators differ between the two languages, so the intervals agree only statistically.
    expect(Math.abs(benefit.interval[0] - expected.gain_ci95[0])).toBeLessThan(0.02);
    expect(Math.abs(benefit.interval[1] - expected.gain_ci95[1])).toBeLessThan(0.02);
  });
}

test("browser and Python agree on how many bad records each ranking finds", () => {
  for (const [name, bySeed] of Object.entries(evidence.top_hits)) {
    for (const depth of [1, 5, 10, 20]) {
      const found = seeds.map((seed) => precisionAt(bySeed[seed]!, depth));
      const expected = evidence.analysis.ranking_by_seed[name as keyof typeof evidence.top_hits][`precision@${depth}`]!;
      found.forEach((value, i) => expect(value, `${name}, first ${depth}, seed ${seeds[i]}`).toBeCloseTo(expected[i]!, 12));
    }
  }
});

test("gate precedence", () => {
  const good = { benefitLower: 0.2, minBenefit: 0.1, retentionFailures: 0, retentionSupport: 320, minSupport: 299, maxRegression: 0.01 };
  expect(decide(good).outcome).toBe("ELIGIBLE");
  expect(decide({ ...good, retentionSupport: 298 }).outcome).toBe("HOLD");
  expect(decide({ ...good, benefitLower: 0.05 }).outcome).toBe("HOLD");
  expect(decide({ ...good, benefitLower: 0.05, retentionFailures: 5 }).outcome).toBe("REJECT");
});
