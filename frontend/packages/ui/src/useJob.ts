// React state for one tool's server work: uploads and jobs, with progress,
// cancellation and readable errors. Leaving the tool stops the waiting, not the job.
import { useCallback, useEffect, useRef, useState } from 'react';
import { LEFT, type JobProgress } from '@terrax/core/api.ts';

export interface JobState {
  /** What is running ('a', 'run', 'sample' …), or null when idle: the latest of `active`. */
  busy: string | null;
  progress: JobProgress | null;
  /** Labels of all work still running (several when uploads run in their own lanes). */
  active: string[];
}

interface Running {
  label: string;
  lane: string | null;
  ctrl: AbortController;
}

export interface RunOptions {
  /**
   * Work in a lane replaces only earlier work in the same lane (and laneless work, such as a run, whose inputs it
   * changes); work in other lanes goes on. Uploads into different slots use different lanes, so picking the second
   * image while the first is uploading does not silently cancel the first. Laneless work replaces everything.
   */
  lane?: string;
}

export function useJob() {
  const [state, setState] = useState<JobState>({ busy: null, progress: null, active: [] });
  const running = useRef<Running[]>([]);

  const publish = (progress: JobProgress | null = null) => {
    const list = running.current;
    setState({ busy: list.length ? list[list.length - 1].label : null, progress, active: list.map(r => r.label) });
  };

  useEffect(() => () => running.current.forEach(r => r.ctrl.abort(LEFT)), []);

  /**
   * Runs `work` under a label. Resolves with its value, or with null when it
   * failed (onError gets the message and the error) or was replaced by newer work.
   */
  const run = useCallback(
    async <T,>(label: string, work: (signal: AbortSignal, onProgress: (p: JobProgress) => void) => Promise<T>, onError?: (message: string, err: unknown) => void, opts: RunOptions = {}): Promise<T | null> => {
      const lane = opts.lane ?? null;
      const replaced = running.current.filter(r => lane === null || r.lane === null || r.lane === lane);
      replaced.forEach(r => r.ctrl.abort());
      const me: Running = { label, lane, ctrl: new AbortController() };
      running.current = [...running.current.filter(r => !replaced.includes(r)), me];
      publish();
      const c = me.ctrl;
      try {
        const out = await work(c.signal, p => !c.signal.aborted && running.current[running.current.length - 1] === me && publish(p));
        return c.signal.aborted ? null : out;
      } catch (err) {
        if (!c.signal.aborted && (err as Error)?.name !== 'AbortError') onError?.(err instanceof Error ? err.message : String(err), err);
        return null;
      } finally {
        if (running.current.includes(me)) {
          running.current = running.current.filter(r => r !== me);
          publish();
        }
      }
    },
    [],
  );

  const cancel = useCallback(() => {
    running.current.forEach(r => r.ctrl.abort());
    running.current = [];
    setState({ busy: null, progress: null, active: [] });
  }, []);

  return { ...state, run, cancel };
}
