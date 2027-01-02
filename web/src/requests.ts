// Generated from src/antibody/api/schemas.py by `make reference`.

export interface AdvanceRelease {
  candidate_id: string;
  evaluation_id: string;
}

export interface Answer {
  parsed: Record<string, string | number | boolean | null>;
  deadline: string | null;
}

export interface CloseIncident {
  rationale: string;
}

export interface Compare {
  kind: "compare";
  edits: LabEdits;
  targets: (LabTarget)[];
  limits?: LabLimits;
}

export interface CompareModels {
  first: string;
  second: string;
  dataset_id: string;
  limits?: LabLimits;
}

export interface CreateAttribution {
  diagnosis_id: string;
  pooled_with?: (string)[];
  retrieval_budget?: number;
  top_k?: number;
  algorithm?: "dot" | "cosine";
  checkpoints?: "informative" | "last" | "all";
}

export interface CreateDiagnosis {
  incident_id: string;
  baseline_digest: string;
  trusted: Record<string, string | number>;
  control_runs: (string)[];
}

export interface CreateEvaluation {
  candidate_id: string;
}

export interface CreateExperiment {
  dataset_id: string;
  settings?: LabSettings;
  planted?: number;
}

export interface CreateFeedback {
  run_id: string;
  reason: "FORBIDDEN_ACTION" | "WRONG_DEADLINE" | "WRONG_FIELD" | "UNCLEAR";
  proposed_correction?: Record<string, string | number | boolean | null> | null;
  evidence_ref?: string | null;
  personal?: boolean;
}

export interface CreatePatch {
  incident_id: string;
  pooled_with?: (string)[];
  teach_answers?: boolean;
  parent_revision: string;
  items?: (PatchItem)[] | null;
  changes?: Record<string, string | number> | null;
}

export interface CreateRun {
  input: RunInput;
  task_time: string;
  profile?: "released" | "stable";
}

export interface CreateTraining {
  patch_id: string;
  method?: "retrain" | "continue";
  config?: TrainSettings;
  seed?: number;
}

export interface Doubtful {
  kind: "doubtful";
  shown?: number;
}

export interface ImportDataset {
  name: string;
  config?: string | null;
  text?: string | null;
  label?: string | null;
  split?: string | null;
}

export interface Investigate {
  kind: "investigate";
  targets: (LabTarget)[];
  methods?: ("influence" | "gradient" | "checkpoints" | "neighbours" | "random")[];
  shown?: number;
  verify?: number;
}

export interface JoinIncident {
  canonical_id: string;
}

export interface KeepModel {
  name: string;
  stage_id: string;
}

export interface LabEdits {
  remove?: (string)[];
  relabel?: Record<string, unknown>;
  weight?: Record<string, unknown>;
  add?: ([string, string])[];
}

export interface LabLimits {
  min_cases?: number;
  max_broken?: number;
  max_accuracy_loss?: number;
  max_label_drop?: number;
  min_label_cases?: number;
  max_calibration_increase?: number;
  protected_label?: string | null;
}

export interface LabSettings {
  features?: "words" | "encoder" | "language";
  l2?: number;
  language?: LanguageTraining;
}

export interface LabTarget {
  text: string;
  label: string;
  record_id?: string | null;
}

export interface LanguageTraining {
  rank?: number;
  learning_rate?: number;
  epochs?: number;
}

export interface Login {
  tenant: string;
  login: string;
  password: string;
}

export interface PatchItem {
  operation: "ADD" | "EXCLUDE" | "REPLACE";
  example_id: string;
  original_sha256?: string | null;
  new_prompt?: string | null;
  new_answer?: string | null;
  evidence: string;
}

export interface Predict {
  kind: "predict";
  texts: (string)[];
}

export interface ReviewPatch {
  digest: string;
  decision: "APPROVE" | "REJECT";
  statement: string;
}

export interface Rollback {
  reason: string;
}

export interface RunInput {
  task: "policy" | "extract";
  text: string;
  start_date?: string | null;
}

export interface TrainSettings {
  rank?: 8;
  alpha?: 16;
  learning_rate?: number;
  epochs?: number;
  batch_size?: number;
}

export interface TruthReview {
  verdict: "CONFIRMED" | "INVALID_FEEDBACK" | "DISPUTED";
  reference?: Answer | null;
  evidence_ref: string;
  rationale: string;
}
