// Analyses that belong to an area which can change while they run: the analysis boundary.

/** Abort reason when the area changed: the job is stopped on the server, as with Cancel. */
const MOVED = new DOMException('The area changed', 'AbortError');

export interface AreaRuns<A> {
  /** The area from now on. Work still running for another one is stopped and started again. */
  change(area: A): void;
  /**
   * Runs `work` for the area of the moment, and again whenever that changes before it has ended, so that a result
   * never belongs to an earlier area. Aborting `signal` ends it for good, with the signal's reason.
   */
  run<T>(signal: AbortSignal, work: (area: A, signal: AbortSignal) => Promise<T>): Promise<T>;
}

export function areaRuns<A>(first: A): AreaRuns<A> {
  let now = first;
  const running = new Set<AbortController>();
  return {
    change(area) {
      if (area === now) return;
      now = area;
      running.forEach(c => c.abort(MOVED));
    },
    async run(signal, work) {
      for (;;) {
        const area = now;
        const c = new AbortController();
        const stop = () => c.abort(signal.reason);
        if (signal.aborted) stop();
        signal.addEventListener('abort', stop, { once: true });
        running.add(c);
        try {
          const out = await work(area, c.signal);
          if (area === now || signal.aborted) return out;
        } catch (err) {
          if (c.signal.reason !== MOVED || signal.aborted) throw err;
        } finally {
          running.delete(c);
          signal.removeEventListener('abort', stop);
        }
      }
    },
  };
}
