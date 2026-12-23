import { useEffect, useState } from 'react';
import { formatBytes } from '@terrax/core/report.ts';
import { offlineStatus, startOfflineDownload, type OfflineStatus } from '@terrax/map/offlineMaps.ts';
import { useToast } from '@terrax/ui/toast.tsx';

/** Settings → Map: download NASA Blue Marble once, then use it without internet. */
export default function OfflineImagery() {
  const notify = useToast();
  const [st, setSt] = useState<OfflineStatus | null>(null);
  const [failed, setFailed] = useState('');

  useEffect(() => {
    let alive = true;
    let timer = 0;
    const poll = () =>
      offlineStatus()
        .then(s => {
          if (!alive) return;
          setSt(s);
          setFailed('');
          if (s.state === 'downloading') timer = window.setTimeout(poll, 2000);
        })
        .catch(err => alive && setFailed(err instanceof Error ? err.message : String(err)));
    poll();
    return () => {
      alive = false;
      clearTimeout(timer);
    };
  }, [st?.state === 'downloading']);

  const start = () =>
    startOfflineDownload()
      .then(setSt)
      .catch(err => notify(err instanceof Error ? err.message : String(err), 'error'));

  const pct = st?.total ? Math.floor(((st.done ?? 0) / st.total) * 100) : 0;
  return (
    <section id="offline-imagery">
      <h3>Offline world imagery (NASA Blue Marble)</h3>
      <p className="field-hint">
        The whole world at about 500 m per pixel, cloud-free (NASA Blue Marble Next Generation, public domain). TerraX downloads it once from NASA, a few
        gigabytes, and then shows it without internet: choose “NASA Blue Marble, full resolution (offline)” as the base map. A stopped download continues where
        it left off.
      </p>
      {failed && <p className="notice">{failed}</p>}
      {st && (
        <div className="param-row">
          <span id="offline-imagery-state" className="muted">
            {st.state === 'missing' && 'Not downloaded yet.'}
            {st.state === 'downloading' &&
              (st.total
                ? `Downloading: ${(st.done ?? 0).toLocaleString()} of ${st.total.toLocaleString()} pieces (${pct} %), ${formatBytes(st.bytes ?? 0)}.`
                : `${st.phase ?? 'Starting'}…`)}
            {st.state === 'incomplete' && `Stopped at ${(st.done ?? 0).toLocaleString()} of ${(st.total ?? 0).toLocaleString()} pieces.`}
            {st.state === 'ready' && `Ready: ${(st.total ?? 0).toLocaleString()} pieces to zoom level ${st.maxzoom}, ${formatBytes(st.bytes ?? 0)}.`}
            {st.state === 'error' && 'The download did not start.'}
          </span>
          {st.state !== 'downloading' && st.state !== 'ready' && (
            <button type="button" id="offline-imagery-download" className="btn btn-small" onClick={start}>
              {st.state === 'missing' || st.state === 'error' ? 'Download' : 'Continue the download'}
            </button>
          )}
        </div>
      )}
      {st?.state === 'downloading' && st.total ? <progress max={100} value={pct} aria-label="Download progress" /> : null}
      {st?.error && <p className="notice">{st.error}</p>}
    </section>
  );
}
