export type Split = "lockbox" | "retention";
export type Selector = "gradient" | "gradient_cosine" | "bm25" | "dense" | "fusion" | "random";

export interface Case {
  group: string;
  cohort: string;
  target: boolean;
}

export interface Comparison {
  baseline_accuracy: number;
  candidate_accuracy: number;
  gain: number;
  gain_ci95: [number, number];
  gain_by_seed: number[];
  transitions: Transitions;
  fix_rate: number | null;
  regression_rate: number | null;
  cases: number;
  groups: number;
  seeds: number;
}

export interface Transitions {
  pass_pass: number;
  fail_to_pass: number;
  pass_to_fail: number;
  fail_fail: number;
}

export interface ShownRecord {
  id: string;
  prompt: string;
  label: string;
  label_correct: boolean;
  rank: { gradient: number; bm25: number; dense: number };
  harm_by_checkpoint: number[];
}

export interface Evidence {
  provenance: { code: string; data_origin: string; execution: string; base_model: string; host: string };
  plan: { review_budget: number; seeds: number[] };
  cases: Record<Split, Case[]>;
  runs: Record<string, Record<string, Record<Split, string>>>;
  showcase: {
    seed: number;
    incident_id: string;
    prompt: string;
    expected: string;
    observed: string;
    records: ShownRecord[];
    universe: number;
  };
  /** For each ranking and seed, one string per incident: is each of the first 20 records a matching fault? */
  top_hits: Record<Selector, Record<string, string[]>>;
  analysis: {
    seeds: number[];
    planned_seeds: number[];
    primary: Comparison;
    minimum_useful_gain: number;
    against_faulty: Record<string, Comparison>;
    gradient_against: Record<string, Comparison>;
    retention: Record<string, Comparison>;
    accuracy: Record<string, { target: number; lockbox: number; retention: number }>;
    slices: Record<string, Record<string, number>>;
    ranking_by_seed: Record<Selector, Record<string, number[]>>;
    review_yield: Record<Selector, { relabelled: number[]; inspected: number }>;
    planted: number;
  };
}
