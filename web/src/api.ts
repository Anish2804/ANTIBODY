export class ApiError extends Error {
  constructor(readonly status: number, readonly code: string) {
    super(code);
  }
}

let csrf = sessionStorage.getItem("antibody-csrf") ?? "";

export function rememberCsrf(token: string) {
  csrf = token;
  sessionStorage.setItem("antibody-csrf", token);
}

async function request<T>(method: string, path: string, body?: unknown, headers: Record<string, string> = {}): Promise<T> {
  const mutation: Record<string, string> = method === "GET" ? {} : { "X-CSRF-Token": csrf, "Idempotency-Key": crypto.randomUUID() };
  const response = await fetch(path, {
    method,
    credentials: "same-origin",
    headers: { ...(body === undefined ? {} : { "Content-Type": "application/json" }), ...mutation, ...headers },
    body: body === undefined ? undefined : JSON.stringify(body),
  });
  if (response.status === 204) return undefined as T;
  const content: unknown = await response.json().catch(() => ({}));
  if (!response.ok) {
    throw new ApiError(response.status, (content as { code?: string }).code ?? "UNEXPECTED_RESPONSE");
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
  history: { generation: number; candidate_id: string | null; stage: string; reason: string; occurred_at: string }[];
  recoveries: {
    recovery_id: string;
    reason: string;
    triggered_at: string;
    routed_at: string;
    verified_at: string | null;
  }[];
}
