import { lazy, type ComponentType } from 'react';

/**
 * Parts of the app (each tool, dialogs) are separate files loaded when first opened. A load can fail when the server
 * is briefly unreachable (restarting) or was updated while the page was open, so the page asks for files of the
 * previous version, which no longer exist. These helpers retry, then reload the page once to get the current version.
 */

const RELOADED = 'terrax_chunk_reload';

/** Whether an error is a failed load of one of the app's own files (wording differs by browser). */
export function isChunkError(e: unknown): boolean {
  const m = e instanceof Error ? `${e.name} ${e.message}` : String(e);
  return /Failed to fetch dynamically imported module|Importing a module script failed|error loading dynamically imported module|ChunkLoadError|Unable to preload CSS/i.test(m);
}

/** Reloads the page unless it already did so in the last minute (no reload loops). Returns whether it reloads. */
export function reloadOnce(): boolean {
  try {
    const last = Number(sessionStorage.getItem(RELOADED) ?? 0);
    if (Date.now() - last < 60_000) return false;
    sessionStorage.setItem(RELOADED, String(Date.now()));
  } catch {
    return false;
  }
  window.location.reload();
  return true;
}

const wait = (ms: number) => new Promise(r => setTimeout(r, ms));

/**
 * Loads a module, retrying once after a second; on a final load failure, reloads the page once. (Chrome remembers a
 * failed module load and does not ask the server again, so there the reload is what helps; other browsers retry.)
 */
export async function retryImport<T>(load: () => Promise<T>, delays = [1000]): Promise<T> {
  for (let i = 0; ; i++) {
    try {
      return await load();
    } catch (e) {
      if (!isChunkError(e)) throw e;
      if (i >= delays.length) {
        // Never resolves while the page reloads, so no error screen flashes first.
        if (reloadOnce()) return new Promise<T>(() => undefined);
        throw e;
      }
      await wait(delays[i]);
    }
  }
}

/** React.lazy with retries (see retryImport). */
export function lazyRetry<P extends object>(load: () => Promise<{ default: ComponentType<P> }>) {
  return lazy(() => retryImport(load));
}

/** Vite reports a failed preload of a file the page needs; get the current version instead of breaking. */
export function installChunkRecovery() {
  window.addEventListener('vite:preloadError', e => {
    if (reloadOnce()) e.preventDefault();
  });
}
