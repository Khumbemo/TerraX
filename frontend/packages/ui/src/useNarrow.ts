import { useSyncExternalStore } from 'react';

/** Whether a media query holds, following changes such as turning a tablet. */
export function useMedia(query: string): boolean {
  return useSyncExternalStore(
    onChange => {
      const m = window.matchMedia(query);
      m.addEventListener('change', onChange);
      return () => m.removeEventListener('change', onChange);
    },
    () => window.matchMedia(query).matches,
  );
}

/** Windows where the tool and the layers are sheets over the map; the same width as in index.css. */
export const useNarrow = () => useMedia('(max-width: 900px)');
