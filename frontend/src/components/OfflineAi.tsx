import { useEffect, useState } from 'react';
import { formatBytes } from '@terrax/core/report.ts';
import { useToast } from '@terrax/ui/toast.tsx';
import { downloadModel, offlineAiStatus, removeModel, type OfflineAiStatus, type OfflineModel } from '../lib/offlineAi';

/** Settings → AI: the built-in assistant, and the optional AI model that runs beside TerraX without internet or key. */
export default function OfflineAi({ onAiChange }: { onAiChange: () => void }) {
  const notify = useToast();
  const [st, setSt] = useState<OfflineAiStatus | null>(null);
  const [failed, setFailed] = useState('');
  const downloading = Boolean(st?.models.some(m => m.state === 'downloading'));
  const ready = Boolean(st?.server === 'running' && st.models.some(m => m.state === 'ready'));

  useEffect(() => {
    let alive = true;
    let timer = 0;
    const poll = () =>
      offlineAiStatus()
        .then(s => {
          if (!alive) return;
          setSt(s);
          setFailed('');
          if (s.models.some(m => m.state === 'downloading')) timer = window.setTimeout(poll, 2000);
        })
        .catch(err => alive && setFailed(err instanceof Error ? err.message : String(err)));
    poll();
    return () => {
      alive = false;
      clearTimeout(timer);
    };
  }, [downloading]);

  useEffect(() => {
    if (st) onAiChange();
  }, [ready]);

  const act = (change: Promise<OfflineAiStatus>) => change.then(setSt).catch(err => notify(err instanceof Error ? err.message : String(err), 'error'));

  const line = (m: OfflineModel) => {
    if (m.state === 'ready') return `Downloaded (${formatBytes(m.bytes)}).`;
    if (m.state === 'downloading') return `Downloading: ${formatBytes(m.done)} of ${formatBytes(m.bytes)} (${Math.floor((m.done / m.bytes) * 100)} %).`;
    if (m.state === 'incomplete') return `Stopped at ${formatBytes(m.done)} of ${formatBytes(m.bytes)}.`;
    return `Not downloaded (${formatBytes(m.bytes)}).`;
  };

  return (
    <section id="offline-ai" aria-label="Assistant and offline AI">
      <h3>Assistant</h3>
      <p className="field-hint">
        The built-in assistant is always on. It answers from checked help text and from your computed results, without internet, account or key.
      </p>
      <h4>Offline AI (optional)</h4>
      <p className="field-hint">
        An AI model that runs on the same computer as TerraX and adds a short answer in its own words under the built-in one. It is free, needs no key and,
        once downloaded, no internet; your questions and results stay on that computer. It reads only TerraX’s help text or the report on screen, but it can
        still misunderstand, so trust the built-in answer and the report first. An analysis takes the memory back before it starts.
      </p>
      {failed && <p className="notice">{failed}</p>}
      {st?.server === 'off' && <p className="notice">This TerraX runs without an AI server, so the offline AI is not available here.</p>}
      {st?.server === 'stopped' && (
        <div className="notice" id="offline-ai-howto">
          The AI server is not running. On the computer that runs TerraX, open its folder in a terminal and run <code>docker compose --profile ai up -d</code>{' '}
          once, then open Settings again. To start it every time, add <code>COMPOSE_PROFILES=ai</code> to the <code>.env</code> file there.
        </div>
      )}
      {st && st.server !== 'off' && (
        <ul id="offline-ai-models" className="ai-keys">
          {st.models.map(m => (
            <li key={m.id} className="ai-key-row">
              <span className="ai-key-name">
                <strong>{m.label}</strong>{' '}
                <span className="field-hint">
                  {m.about} Needs about {(m.needsMb / 1024).toFixed(1)} GB of free memory while it answers. {line(m)}
                </span>
                {m.state === 'downloading' && <progress max={m.bytes} value={m.done} aria-label={`Download of ${m.label}`} />}
                {m.error && <span className="notice">{m.error}</span>}
              </span>
              {(m.state === 'missing' || m.state === 'incomplete') && (
                <button type="button" className="btn btn-small" aria-label={`Download ${m.label}`} onClick={() => act(downloadModel(m.id))}>
                  {m.state === 'missing' ? 'Download' : 'Continue the download'}
                </button>
              )}
              {(m.state === 'ready' || m.state === 'incomplete') && (
                <button type="button" className="btn btn-small" aria-label={`Remove ${m.label}`} onClick={() => act(removeModel(m.id))}>
                  Remove
                </button>
              )}
            </li>
          ))}
        </ul>
      )}
      {st && st.server !== 'off' && st.freeMemoryMb != null && (
        <p className="field-hint">
          Free memory for TerraX now: {(st.freeMemoryMb / 1024).toFixed(1)} GB. Docker does not see how much Windows or macOS itself has left, so close large
          programs before you use the offline AI on a computer with 16 GB or less.
        </p>
      )}
    </section>
  );
}
