import { compute, type Request } from "./compute";
import type { Evidence } from "./types";

let evidence: Evidence | null = null;

self.onmessage = (event: MessageEvent<{ id: number; evidence?: Evidence; request?: Request }>) => {
  const { id, request } = event.data;
  if (event.data.evidence) evidence = event.data.evidence;
  if (!request || !evidence) return;
  try {
    self.postMessage({ id, result: compute(evidence, request) });
  } catch (error) {
    self.postMessage({ id, error: String(error) });
  }
};
