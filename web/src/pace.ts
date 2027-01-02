const PAUSE = 3000; // between two reloads, because each one asks the service for every panel

/** Calls ``run`` at once for a change after a quiet time, rarely while changes keep coming, and not at all while nobody can see the page. */
export function paced(run: () => void): { changed: () => void; stop: () => void } {
  let timer: number | undefined;
  let last = -Infinity;
  let missed = false;
  const fire = () => {
    timer = undefined;
    missed = document.hidden;
    if (missed) return;
    last = performance.now();
    run();
  };
  const changed = () => {
    timer ??= window.setTimeout(fire, Math.max(0, last + PAUSE - performance.now()));
  };
  const seen = () => { if (missed && !document.hidden) changed(); };
  document.addEventListener("visibilitychange", seen);
  return {
    changed,
    stop: () => {
      window.clearTimeout(timer);
      document.removeEventListener("visibilitychange", seen);
    },
  };
}
