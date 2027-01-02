export class ApiError extends Error {
  constructor(readonly status: number, readonly code: string, readonly detail?: string) {
    super(code);
  }
}

let csrf = sessionStorage.getItem("antibody-csrf") ?? "";

export function rememberCsrf(token: string) {
  csrf = token;
  sessionStorage.setItem("antibody-csrf", token);
}

async function request<T>(method: string, path: string, body?: unknown, headers: Record<string, string> = {}): Promise<T> {
  const file = body instanceof Blob;
  const mutation: Record<string, string> = method === "GET" ? {} : { "X-CSRF-Token": csrf, "Idempotency-Key": crypto.randomUUID() };
  const response = await fetch(path, {
    method,
    credentials: "same-origin",
    headers: { ...(body === undefined ? {} : { "Content-Type": file ? "application/octet-stream" : "application/json" }), ...mutation, ...headers },
    body: body === undefined || file ? body : JSON.stringify(body),
  });
  if (response.status === 204) return undefined as T;
  const content: unknown = await response.json().catch(() => ({}));
  if (!response.ok) {
    const { code, detail } = content as { code?: string; detail?: string };
    throw new ApiError(response.status, code ?? "UNEXPECTED_RESPONSE", detail);
  }
  return content as T;
}

export const get = <T>(path: string) => request<T>("GET", path);
export const post = <T>(path: string, body?: unknown, headers?: Record<string, string>) =>
  request<T>("POST", path, body, headers);
export const remove = (path: string) => request<void>("DELETE", path);

export interface Me {
  tenant: string;
  roles: string[];
}

export interface IncidentRow {
  incident_id: string;
  run_id: string;
  status: string;
  severity: string;
  created_at: string;
  task: string;
  final_answer: string | null;
  reports: number;
  bundle_digest: string;
  evidence: string[];
}

export interface Run {
  run_id: string;
  input: { text: string };
  trace: {
    retrieved: string[];
    prompt: string;
    raw: string;
    parsed: Record<string, unknown> | null;
    deadline: string | null;
    grounded: boolean | null;
    answer: string | null;
    error: string | null;
    milliseconds: Record<string, number>;
  };
}

export interface Deployment {
  generation: number;
  stable_digest: string;
  candidate_id: string | null;
  share: number;
  shadow: boolean;
  available: boolean;
  window: { events: number; errors: number; invalid: number; critical: number } | null;
  assignment: { cohort: string; people: number; answers: number; policy: number; extract: number; undecided: number; confirmed_errors: number }[];
  history: { generation: number; candidate_id: string | null; stage: string; reason: string; occurred_at: string }[];
  recoveries: {
    recovery_id: string;
    reason: string;
    triggered_at: string;
    routed_at: string;
    verified_at: string | null;
  }[];
}

export interface OwnReport {
  feedback_id: string;
  question: string;
  final_answer: string | null;
  status: string;
  created_at: string;
}

export interface Regression {
  case_id: string;
  task_version: number;
  question: string;
  status: string;
  incident_status: string;
  origin: "OBSERVED" | "SYNTHETIC";
  reference: { parsed: Record<string, unknown>; deadline: string | null };
  created_at: string;
}

export interface TrainingRun {
  train_run_id: string;
  method: "retrain" | "continue";
  incidents: number;
  status: string;
  created_at: string;
  steps: number | null;
  final_loss: number | null;
  tokens_per_second: number | null;
  worker_peak_mib: number | null;
  outcome: string | null;
  reasons: string[] | null;
  benefit_lower: number | null;
  breakage_upper: number | null;
  critical: number | null;
}

export interface Shadow {
  control: boolean;
  compared: number;
  different: number;
  cases: { run_id: string; question: string; served: string | null; candidate: string | null; candidate_error: string | null }[];
}

export interface Conduct {
  checked_at: string;
  compared: { decisions: number; reports: number; questions: number };
  findings: { person: string; sign: string; value: number; others: number | null; p_value: number | null; cases: number; author: string | null }[];
}

export interface Progress {
  done?: number;
  total?: number;
  unit?: string;
  loss?: number | null;
}

export interface Health {
  waiting: { jobs: number; oldest_seconds: number };
  running: { job_id: string; kind: string; status: string; attempts: number; progress: Progress; lease_seconds: number }[];
  failed: { job_id: string; kind: string; status: string; attempts: number; error: string | null; finished_at: string | null }[];
  traffic: { shifted: string[]; checked_at: string } | null;
  reports: {
    days: number; answers: number; reported: number; confirmed: number; not_an_error: number;
    disputed: number; waiting: number; median_seconds_to_verdict: number | null;
  };
  model: { bundle: string; seconds: number; at: string } | null;
}

export interface Job {
  progress: Progress;
  job_id: string;
  job_status: string;
  job_error: string | null;
  attempts: number;
  created_at: string;
  finished_at: string | null;
}

export interface CaseFile {
  incident: {
    incident_id: string;
    run_id: string;
    status: string;
    canonical_id: string | null;
    text_removed_at: string | null;
    task: string;
    bundle_digest: string;
    input: { text: string };
    trace: Run["trace"];
    reference: { parsed: Record<string, unknown> | null; deadline: string | null } | null;
  };
  reviews: { verdict: string; evidence_ref: string; rationale: string; created_at: string }[];
  diagnoses: (Job & {
    diagnosis_id: string;
    causes: string[] | null;
    verdict: string | null;
    reason: string | null;
    plan: { trusted: Record<string, string | number> };
  })[];
  attributions: (Job & { attribution_id: string; incidents: string[] })[];
  patches: {
    patch_id: string;
    kind: "dataset" | "configuration";
    status: string;
    digest: string;
    changes: { example_id: string; operation: string; new_answer: string | null }[] | Record<string, string | number>;
  }[];
  training: (Job & {
    train_run_id: string;
    patch_id: string;
    result: { steps: number; final_loss: number; resumed_from_step?: number } | null;
  })[];
  candidates: {
    candidate_id: string;
    status: string;
    evaluation_id: string | null;
    decision: { outcome: string; reasons: string[] } | null;
    job_status: string | null;
    job_error: string | null;
  }[];
  poolable: { diagnosis_id: string; incident_id: string; question: string }[];
  corpora: string[];
  control_choices: { run_id: string; question: string; final_answer: string }[];
}

export interface Diagnosis {
  reproduction: { failures: number; attempts: number; passage?: string | null; passage_rank?: { recorded: number | null; trusted: number | null } | null } | null;
  comparisons: {
    intervention: string;
    target_recovered: boolean;
    reverted_failure: boolean | null;
    controls_passed: number;
    controls_total: number;
    detail: { divergence: string | null };
  }[];
}

export interface Attribution {
  dataset_revision: string;
  candidates: {
    example_id: string;
    harm_rank: number;
    lexical_rank: number;
    dense_rank: number;
    suspected_harm: number;
    per_checkpoint: number[];
    prompt: string;
    answer: string;
    record_sha256: string;
    copies: { example_id: string; harm_rank: number; record_sha256: string }[];
  }[];
}

export interface PatchPreview {
  items?: { example_id: string; operation: string; prompt: string; old_answer: string | null; new_answer: string | null }[];
  conflicts?: { example_id: string; other: string; other_answer: string }[];
  also_changed_by?: string[];
  records?: number;
  retraining?: { seconds: number | null; measured_runs: number };
  before?: Record<string, string | number | null>;
  after?: Record<string, string | number>;
}

export interface Report {
  evaluation_id: string;
  policy_version: string;
  evidence: {
    benefit_lower: number | null;
    benefit_support: number;
    retention_regression_upper: number | null;
    retention_support: number;
    critical_failures: number | null;
    subgroups: { name: string; support: number; delta: number }[];
  } | null;
  decision: { outcome: string; reasons: string[] } | null;
  transitions: { suite: string; slice: string; baseline_pass: boolean; candidate_pass: boolean; cases: number }[];
}
