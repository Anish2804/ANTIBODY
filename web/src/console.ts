import { ApiError, type Progress } from "./api";

const EXPLAIN: Record<string, string> = {
  BAD_CREDENTIALS: "Tenant, account or password is not correct.",
  TOO_MANY_ATTEMPTS: "Too many failed attempts for this account. Wait 15 minutes.",
  UNEXPECTED_RESPONSE: "No ANTIBODY service answers at this address.",
  FORBIDDEN: "Your role does not allow this.",
  DEPLOYMENT_CHANGED: "The deployment changed since you loaded it. Review the new state and try again.",
  NOTHING_TO_ROLL_BACK: "There is no candidate to roll back.",
  DATABASE_UNAVAILABLE: "The service cannot reach its database.",
  STAGE_HOLD: "This stage has not served enough answers yet.",
  STAGE_HALT: "This stage failed its health limits.",
  PARENT_NOT_CURRENT: "The training data or deployment changed since this page loaded. Start again from the new version.",
  SELF_REVIEW: "Another person must review a change you proposed.",
};
export const explain = (error: unknown) =>
  error instanceof ApiError ? (EXPLAIN[error.code] ?? error.code.toLowerCase().replaceAll("_", " ")) : "The service is not reachable.";

export const time = (iso: string) => new Date(iso).toLocaleString();
export const lower = (text: string) => text.toLowerCase().replaceAll("_", " ");

export function progressText({ done, total, unit, loss }: Progress): string {
  if (done === undefined || !total) return "";
  return `${done} of ${total} ${unit}${typeof loss === "number" ? `, loss ${loss.toFixed(3)}` : ""}`;
}

export function duration(seconds: number): string {
  if (seconds < 90) return `${Math.round(seconds)} s`;
  if (seconds < 5400) return `${Math.round(seconds / 60)} min`;
  return seconds < 172800 ? `${(seconds / 3600).toFixed(1)} h` : `${Math.round(seconds / 86400)} days`;
}
