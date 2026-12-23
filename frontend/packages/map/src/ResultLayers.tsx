import {
  useEffect,
  useRef,
  useState,
  type KeyboardEvent,
  type MouseEvent,
} from "react";
import { flushSync } from "react-dom";
import { resultGone, type ResultImage } from "@terrax/core/api.ts";
import {
  moveLayer,
  patchLayer,
  removeLayer,
  renameLayer,
  startCompare,
  zoomToLayer,
  type ComparePair,
  type LayerState,
  type ResultLayer,
} from "./layers";
import { usePrefs } from "@terrax/ui/prefs.tsx";
import { fmt } from "@terrax/core/stats.ts";
import { toolInfo } from "@terrax/ui/registry.ts";

type Change = (change: (s: LayerState) => LayerState) => void;

function Ramp({ ramp }: { ramp: NonNullable<ResultImage["ramp"]> }) {
  return (
    <div className="ramp-legend">
      <span className="num">{fmt(ramp.min, 3)}</span>
      <i className="ramp-bar viridis" />
      <span className="num">{fmt(ramp.max, 3)}</span>
    </div>
  );
}

function Legend({ image }: { image: ResultImage }) {
  const items = image.mapLegend ?? image.legend;
  return (
    <>
      {items.length > 0 && (
        <div className="map-legend">
          {items.map((l) => (
            <span key={l.label}>
              <i className="class-swatch" style={{ background: l.color }} />{" "}
              {l.label}
            </span>
          ))}
          {image.outline && (
            <span>
              <i className="class-swatch outline-swatch" /> Patch outline
            </span>
          )}
        </div>
      )}
      {image.ramp && <Ramp ramp={image.ramp} />}
      {!image.tiles && (
        <p className="field-hint">
          The overlay is stretched over the raster’s bounding box, not
          reprojected, so it is approximate at the edges.
        </p>
      )}
    </>
  );
}

function Row({
  layer: l,
  first,
  last,
  compare,
  onLayers,
}: {
  layer: ResultLayer;
  first: boolean;
  last: boolean;
  compare: ComparePair | null;
  onLayers: Change;
}) {
  const { t } = usePrefs();
  const [open, setOpen] = useState(false);
  const [name, setName] = useState<string | null>(null); // the text while renaming
  const [gone, setGone] = useState(false);
  const more = useRef<HTMLButtonElement>(null);
  // Compare shows its two results, whatever is switched on in the list.
  const side =
    compare?.left === l.key
      ? "Left side"
      : compare?.right === l.key
        ? "Right side"
        : null;
  const shown = compare ? side !== null : l.visible;
  // Asked when the menu opens (the row appears) and when the layer is shown.
  const url = shown && !l.lost ? l.image?.url : undefined;
  useEffect(() => {
    if (!url) return;
    let alive = true;
    resultGone(url).then((g) => alive && setGone(g));
    return () => {
      alive = false;
    };
  }, [url]);

  const save = () => {
    if (name !== null) onLayers((s) => renameLayer(s, l.key, name));
    setName(null);
  };
  const onKey = (e: KeyboardEvent) => {
    if (e.key !== "Enter" && e.key !== "Escape") return;
    e.preventDefault();
    e.stopPropagation(); // Escape ends the renaming only
    // Leaving the box saves, so a cancelled name is put back before the focus moves.
    if (e.key === "Escape") flushSync(() => setName(null));
    more.current?.focus();
  };
  const move = (e: MouseEvent<HTMLButtonElement>, by: -1 | 1) => {
    const button = e.currentTarget;
    onLayers((s) => moveLayer(s, l.key, by));
    // Moving the row drops the keyboard's place; at an end the pressed button is off, so go to the ⋮ button.
    requestAnimationFrame(() =>
      (button.disabled ? more.current : button)?.focus(),
    );
  };
  const remove = (e: MouseEvent<HTMLButtonElement>) => {
    const li = e.currentTarget.closest("li");
    const next = li?.nextElementSibling ?? li?.previousElementSibling;
    const to =
      next?.querySelector<HTMLElement>("input") ??
      li
        ?.closest(".map-layers")
        ?.querySelector<HTMLElement>(".map-layers-toggle");
    to?.focus();
    onLayers((s) => removeLayer(s, l.key));
  };

  return (
    <li className="result-layer" data-key={l.key}>
      <div className="result-head">
        {name === null ? (
          <label className="check">
            <input
              type="checkbox"
              checked={l.visible}
              disabled={compare !== null}
              onChange={() =>
                onLayers((s) => patchLayer(s, l.key, { visible: !l.visible }))
              }
            />{" "}
            <span>{l.name}</span>
          </label>
        ) : (
          <input
            type="text"
            autoFocus
            maxLength={80}
            aria-label={`New name for ${l.name}`}
            value={name}
            onChange={(e) => setName(e.target.value)}
            onKeyDown={onKey}
            onBlur={save}
          />
        )}
        <button
          type="button"
          ref={more}
          className="link-btn result-more"
          aria-expanded={open}
          aria-label={`More for ${l.name}`}
          onClick={() => setOpen((o) => !o)}
        >
          ⋮
        </button>
      </div>
      <div className="muted result-source">
        {t(`tool.${l.tool}.name`, toolInfo(l.tool).name)} · {l.source} ·{" "}
        {new Date(l.createdAt).toLocaleTimeString([], {
          hour: "2-digit",
          minute: "2-digit",
        })}
      </div>
      {side && <span className="compare-side-tag">{side}</span>}
      {(l.lost || (gone && shown)) && (
        <p className="caveat-text" role="status">
          {l.lost === "unavailable"
            ? "Its picture is not available: it has expired or belongs to someone else."
            : "No longer on the server. Run it again."}
        </p>
      )}
      {open && (
        <div className="result-actions">
          <button
            type="button"
            className="link-btn"
            onClick={() => onLayers((s) => zoomToLayer(s, l.key))}
          >
            Zoom to
          </button>
          <button
            type="button"
            className="link-btn"
            disabled={first}
            onClick={(e) => move(e, -1)}
          >
            Move up
          </button>
          <button
            type="button"
            className="link-btn"
            disabled={last}
            onClick={(e) => move(e, 1)}
          >
            Move down
          </button>
          <button
            type="button"
            className="link-btn"
            onClick={() => setName(l.name)}
          >
            Rename
          </button>
          <button type="button" className="link-btn" onClick={remove}>
            Remove
          </button>
        </div>
      )}
      {shown && (
        <>
          {l.image && (
            <label className="range-row">
              <span>Opacity</span>
              <input
                type="range"
                min="0.1"
                max="1"
                step="0.05"
                aria-label={`Opacity of ${l.name}`}
                value={l.opacity}
                onChange={(e) => {
                  const opacity = Number(e.target.value);
                  onLayers((s) => patchLayer(s, l.key, { opacity }));
                }}
              />
              <span className="num">{Math.round(l.opacity * 100)} %</span>
            </label>
          )}
          <label className="check">
            <input
              type="checkbox"
              checked={l.shapes}
              onChange={() =>
                onLayers((s) => patchLayer(s, l.key, { shapes: !l.shapes }))
              }
            />{" "}
            {l.geojson ? "Shapes" : "Raster footprint"}
          </label>
          {l.image && <Legend image={l.image} />}
        </>
      )}
    </li>
  );
}

/** The results kept on the map, the top one first. */
export default function ResultLayers({
  layers,
  compare,
  onLayers,
  onCompareStart,
  drawing = false,
}: {
  layers: ResultLayer[];
  compare: ComparePair | null;
  onLayers: Change;
  onCompareStart?: () => void;
  drawing?: boolean;
}) {
  if (!layers.length) return null;
  return (
    <section aria-labelledby="result-layers-title">
      <div className="result-layers-head">
        <h3 id="result-layers-title" className="result-layers-title">
          Results
        </h3>
        {!compare && layers.some((l) => l.image) && (
          <button
            type="button"
            id="compare-start"
            className="btn btn-small"
            disabled={drawing}
            title={drawing ? 'Finish or cancel the drawing first' : undefined}
            onClick={() => {
              onLayers(startCompare);
              onCompareStart?.();
            }}
          >
            Compare
          </button>
        )}
      </div>
      <ul id="result-layers">
        {layers.map((l, i) => (
          <Row
            key={l.key}
            layer={l}
            first={i === 0}
            last={i === layers.length - 1}
            compare={compare}
            onLayers={onLayers}
          />
        ))}
      </ul>
      {compare && (
        <p className="field-hint" id="result-layers-compare">
          Close Compare to switch results on and off.
        </p>
      )}
      {!compare && layers.filter((l) => l.visible && l.image).length > 1 && (
        <p className="field-hint" id="layers-overlap">
          Overlapping colours mix. Use Compare to read each one.
        </p>
      )}
    </section>
  );
}
