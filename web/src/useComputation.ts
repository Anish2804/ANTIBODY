import { useEffect, useRef, useState } from "react";
import { compute, type Request, type Result } from "./compute";
import type { Evidence } from "./types";

/** Recomputes in a worker, or on the main thread where workers are unavailable. */
export function useComputation(evidence: Evidence, request: Request) {
  const worker = useRef<Worker | null>(null);
  const latest = useRef(0);
  const [state, setState] = useState<{ result: Result | null; where: string }>({
    result: null,
    where: "",
  });

  useEffect(() => {
    if (typeof Worker === "undefined") return;
    const created = new Worker(new URL("./worker.ts", import.meta.url), { type: "module" });
    created.postMessage({ id: 0, evidence });
    created.onmessage = (event: MessageEvent<{ id: number; result?: Result }>) => {
      // A slower, older answer must not replace a newer one.
      if (event.data.id === latest.current && event.data.result) {
        setState({ result: event.data.result, where: "Web Worker" });
      }
    };
    created.onerror = () => {
      created.terminate();
      worker.current = null;
    };
    worker.current = created;
    return () => {
      created.terminate();
      worker.current = null;
    };
  }, [evidence]);

  const key = JSON.stringify(request);
  useEffect(() => {
    latest.current += 1;
    const parsed = JSON.parse(key) as Request;
    if (worker.current) worker.current.postMessage({ id: latest.current, request: parsed });
    else setState({ result: compute(evidence, parsed), where: "main thread" });
  }, [evidence, key]);

  return state;
}
