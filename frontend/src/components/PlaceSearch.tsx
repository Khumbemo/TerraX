import { useEffect, useMemo, useRef, useState } from 'react';
import { searchPlaces } from '../lib/geoWorker';
import type { PlaceHit } from '../lib/placeIndex';

interface Props {
  onSelect: (hit: PlaceHit) => void;
}

/**
 * Coordinates typed as decimal degrees ("25.674, 94.108", "-33.9 18.4") or degrees–minutes–seconds with hemisphere
 * letters ("25°40'26"N 94°6'29"E", "33 55 S 18 25 E"). Returns [lat, lon] or null.
 */
export function parseCoords(text: string): [number, number] | null {
  const s = text.trim().replace(/[′’']/g, "'").replace(/[″”"]/g, '"');
  const dec = s.match(/^([-+]?\d+(?:\.\d+)?)\s*[,;\s]\s*([-+]?\d+(?:\.\d+)?)$/);
  if (dec) {
    const lat = Number(dec[1]),
      lon = Number(dec[2]);
    return Math.abs(lat) <= 90 && Math.abs(lon) <= 180 ? [lat, lon] : null;
  }
  const part = String.raw`(\d+(?:\.\d+)?)\s*°?\s*(?:(\d+(?:\.\d+)?)\s*'?\s*)?(?:(\d+(?:\.\d+)?)\s*"?\s*)?([NSEW])`;
  const m = s.toUpperCase().match(new RegExp(`^${part}\\s*[,;]?\\s*${part}$`));
  if (!m) return null;
  const val = (d: string, mi?: string, se?: string) => Number(d) + Number(mi ?? 0) / 60 + Number(se ?? 0) / 3600;
  const a = { v: val(m[1], m[2], m[3]), h: m[4] },
    b = { v: val(m[5], m[6], m[7]), h: m[8] };
  if (Number(m[2] ?? 0) >= 60 || Number(m[3] ?? 0) >= 60 || Number(m[6] ?? 0) >= 60 || Number(m[7] ?? 0) >= 60) return null;
  const latP = 'NS'.includes(a.h) ? a : b,
    lonP = latP === a ? b : a;
  if (!'NS'.includes(latP.h) || !'EW'.includes(lonP.h)) return null;
  const lat = latP.h === 'S' ? -latP.v : latP.v,
    lon = lonP.h === 'W' ? -lonP.v : lonP.v;
  return Math.abs(lat) <= 90 && Math.abs(lon) <= 180 ? [lat, lon] : null;
}

/** Search box over the map: place names (Natural Earth, offline), countries, or typed coordinates. */
export default function PlaceSearch({ onSelect }: Props) {
  const [text, setText] = useState('');
  // The latest answer and the text it is for: while a newer text is being looked up, its list stays on screen.
  const [found, setFound] = useState<{ text: string; hits: PlaceHit[] } | null>(null);
  const [open, setOpen] = useState(false);
  const [active, setActive] = useState(0);
  // Enter pressed before the matches for the typed text are there: go to the first one once they are.
  const [pendingEnter, setPendingEnter] = useState(false);
  const box = useRef<HTMLDivElement>(null);

  const coords = useMemo(() => parseCoords(text), [text]);
  useEffect(() => {
    if (!open || coords) return;
    let current = true;
    searchPlaces(text)
      .catch(() => [] as PlaceHit[])
      .then(hits => current && setFound({ text, hits }));
    return () => {
      current = false;
    };
  }, [open, text, coords]);

  useEffect(() => {
    const away = (e: MouseEvent) => box.current && !box.current.contains(e.target as Node) && setOpen(false);
    document.addEventListener('mousedown', away);
    return () => document.removeEventListener('mousedown', away);
  }, []);

  const hits = useMemo((): PlaceHit[] => {
    if (coords) return [{ name: `${coords[0].toFixed(5)}°, ${coords[1].toFixed(5)}°`, detail: 'Coordinates', lat: coords[0], lon: coords[1], zoom: 11, kind: 'coords' }];
    return found?.hits ?? [];
  }, [coords, found]);
  const ready = coords !== null || found?.text === text;

  const choose = (h: PlaceHit) => {
    onSelect(h);
    setText(h.kind === 'coords' ? text : h.name);
    setOpen(false);
    setPendingEnter(false);
  };

  useEffect(() => {
    if (pendingEnter && ready) {
      if (hits[0]) choose(hits[0]);
      else setPendingEnter(false);
    }
    // choose is recreated each render; the pending Enter only needs the matches.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [pendingEnter, ready, hits]);

  return (
    <div className="place-search" ref={box}>
      <input
        id="place-search"
        type="search"
        placeholder="Search a place, country or coordinates"
        aria-label="Search a place, country or coordinates"
        autoComplete="off"
        value={text}
        role="combobox"
        aria-expanded={open && hits.length > 0}
        aria-controls="place-search-list"
        onFocus={() => setOpen(true)}
        onChange={e => {
          setText(e.target.value);
          setActive(0);
          setOpen(true);
        }}
        onKeyDown={e => {
          if (e.key === 'ArrowDown') setActive(a => Math.min(a + 1, hits.length - 1));
          else if (e.key === 'ArrowUp') setActive(a => Math.max(a - 1, 0));
          else if (e.key === 'Enter' && ready && hits[active]) choose(hits[active]);
          else if (e.key === 'Enter' && !ready && text.trim().length >= 2) setPendingEnter(true);
          else if (e.key === 'Escape') {
            // Close only the list: the place card (which also listens for Escape) stays open.
            e.stopPropagation();
            setOpen(false);
          } else return;
          e.preventDefault();
        }}
      />
      {open && text.trim().length >= 2 && (
        <ul id="place-search-list" role="listbox" className="place-search-list">
          {hits.length === 0 ? (
            <li className="muted">{ready ? 'No match among the 7,300 bundled places and countries. Try coordinates such as 25.67, 94.11.' : 'Loading places…'}</li>
          ) : (
            hits.map((h, i) => (
              <li key={`${h.kind}:${h.name}:${h.lat}`} role="option" aria-selected={i === active}>
                <button type="button" className={i === active ? 'active' : ''} onMouseEnter={() => setActive(i)} onClick={() => choose(h)}>
                  <span>{h.name}</span>
                  <span className="muted">{h.detail}</span>
                </button>
              </li>
            ))
          )}
        </ul>
      )}
    </div>
  );
}
