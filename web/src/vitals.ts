/** How fast this visit was, in the three measures that browsers define. Kept in memory and sent nowhere. */
interface LayoutShift extends PerformanceEntry { value: number; hadRecentInput: boolean }
interface Interaction extends PerformanceEntry { interactionId?: number }

export interface Vitals { paint?: number; shift?: number; interaction?: number }

const interactions = new Map<number, number>();
const vitals: Vitals = {};

function observe(type: string, each: (entry: PerformanceEntry) => void, start: () => void, options: PerformanceObserverInit = {}) {
  // Firefox and Safari do not offer every measure; what is missing stays undefined rather than zero.
  if (typeof PerformanceObserver === "undefined" || !PerformanceObserver.supportedEntryTypes.includes(type)) return;
  start();
  new PerformanceObserver((list) => list.getEntries().forEach(each)).observe({ type, buffered: true, ...options });
}

/** Largest burst of layout shifts: at most a second apart and five seconds long, as the measure is defined. */
export function burst(shifts: { at: number; value: number }[]): number {
  let worst = 0, sum = 0, first = -Infinity, last = -Infinity;
  for (const { at, value } of shifts) {
    if (at - last >= 1000 || at - first >= 5000) { sum = 0; first = at; }
    last = at;
    worst = Math.max(worst, sum += value);
  }
  return worst;
}

/** The slowest interaction, leaving out one for every fifty, as the measure is defined. */
export const slowest = (times: number[]) => times.toSorted((a, b) => b - a)[Math.floor(times.length / 50)];

export function watch() {
  const shifts: { at: number; value: number }[] = [];
  observe("largest-contentful-paint", (e) => { vitals.paint = e.startTime; }, () => {});
  observe("layout-shift", (entry) => {
    const { value, hadRecentInput, startTime } = entry as LayoutShift;
    if (hadRecentInput) return;
    shifts.push({ at: startTime, value });
    vitals.shift = burst(shifts);
  }, () => { vitals.shift = 0; });
  observe("event", (entry) => {
    const { interactionId, duration } = entry as Interaction;
    if (!interactionId) return;
    interactions.set(interactionId, Math.max(interactions.get(interactionId) ?? 0, duration));
    vitals.interaction = slowest([...interactions.values()]);
  }, () => {}, { durationThreshold: 16 } as PerformanceObserverInit);
}

export const measured = (): Vitals => ({ ...vitals });

/** Browser and version without the rest of the user agent, which could single a visitor out. */
export function browserName(agent: string): string {
  const found = /(Edg|Firefox|Chrome|Version)\/(\d+)/.exec(agent.includes("Edg/") ? agent.slice(agent.indexOf("Edg/")) : agent);
  if (!found) return "unknown";
  const name = { Edg: "Edge", Version: "Safari" }[found[1]!] ?? found[1]!;
  return `${name} ${found[2]}${/Mobi/.test(agent) ? " mobile" : ""}`;
}
