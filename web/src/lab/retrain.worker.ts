import { leaveOut, type LeaveOut } from "./attribution";
import { compiled } from "./kernel";
import { useKernel } from "./linear";
import type { Done, Task } from "./retrain";

let task: LeaveOut | undefined;
const ready = compiled().then(useKernel);

self.onmessage = async ({ data }: MessageEvent<Task>) => {
  await ready;
  task = data.task ?? task;
  try {
    self.postMessage({ index: data.index, change: leaveOut(task!, data.group!) } satisfies Done);
  } catch (error) {
    self.postMessage({ index: data.index, error: String(error) } satisfies Done);
  }
};
