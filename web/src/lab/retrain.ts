/** Spreads retraining over a few threads. Groups are independent, so results do not depend on timing. */
import type { LeaveOut } from "./attribution";
import type { Retrain } from "./experiment";

/** Half of the reported threads are usually real cores; more than four rarely helps and costs memory. */
const THREADS = Math.min(4, Math.max(1, Math.floor((navigator.hardwareConcurrency || 2) / 2)));

export interface Task { task?: LeaveOut; group?: number[]; index: number }
export type Done = { index: number; change: number } | { index: number; error: string };

export const inThreads: Retrain = (task, groups, onDone) => new Promise((resolve, reject) => {
  const changes: number[] = [];
  let next = 0, done = 0;
  const workers = Array.from({ length: Math.min(THREADS, groups.length) }, () =>
    new Worker(new URL("./retrain.worker.ts", import.meta.url), { type: "module" }));
  const end = () => workers.forEach((w) => w.terminate());
  const give = (worker: Worker, first?: LeaveOut) => {
    if (next < groups.length) worker.postMessage({ task: first, group: groups[next], index: next++ } satisfies Task);
  };
  for (const worker of workers) {
    worker.onmessage = ({ data }: MessageEvent<Done>) => {
      if ("error" in data) {
        end();
        return reject(new Error(data.error));
      }
      changes[data.index] = data.change;
      onDone(++done);
      if (done === groups.length) {
        end();
        return resolve(changes);
      }
      give(worker);
    };
    worker.onerror = () => {
      end();
      reject(new Error("a retraining thread stopped; the device may be out of memory"));
    };
    give(worker, task);
  }
});
