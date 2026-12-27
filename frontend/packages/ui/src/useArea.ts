// The analysis boundary in a tool: results and running work follow it when it is changed or cleared.
import { useEffect, useRef, useState } from 'react';
import { areaRuns, type AreaRuns } from '@terrax/core/area.ts';
import type { Boundary } from '@terrax/core/zonal.ts';

/**
 * Runs a tool's analyses for the current boundary (`run`; see areaRuns). When the boundary changes, `again` is called to
 * repeat what is on show. Give null while an analysis is running: that one starts again by itself.
 */
export function useArea(boundary: Boundary | null, again: (() => void) | null): AreaRuns<Boundary | null>['run'] {
  const [area] = useState(() => areaRuns(boundary));
  const last = useRef(boundary);
  useEffect(() => {
    if (last.current === boundary) return;
    last.current = boundary;
    area.change(boundary);
    again?.();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [boundary]);
  return area.run;
}
