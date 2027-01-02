// The setting for uploaded Sentinel-2 images: whether 1000 was added to their stored numbers, or whether they are Landsat's after all
// (backend: processing/indices.py, S2_SAID).
// TerraX works it out from the image; a tool that cannot stops and asks, and the images it asks about are marked here.
import { useEffect, useState } from "react";
import {
  JobError,
  type RasterMeta,
  type StoredFile,
} from "@terrax/core/api.ts";
import type { S2Said } from "@terrax/core/types.ts";

const CHOICES: readonly (readonly [S2Said, string])[] = [
  ["auto", "Work it out"],
  ["added", "+1000 added"],
  ["none", "Not added"],
  ["landsat", "Landsat numbers"],
];
const HELP =
  "Only for Sentinel-2 images stored as whole numbers. Straight from ESA or Copernicus with processing baseline 04.00 or later (N0400 or higher in the product name): +1000 added. From Earth Engine’s harmonized collection (S2_SR_HARMONIZED): not added. The image date alone does not tell, because ESA has processed older images again with the 1000 added. Landsat numbers: for a Landsat Collection 2 image of water, burnt or other dark ground, whose numbers look like a very bright Sentinel-2 image.";

type Files = readonly (StoredFile<RasterMeta> | null | undefined)[];
const multiBand = (files: Files) =>
  files.filter((f): f is StoredFile<RasterMeta> =>
    Boolean(f && f.meta.bands > 1),
  );

/** What was said about each image (by file id), and the question a tool stopped with. */
export function useS2Offsets() {
  const [said, setSaid] = useState<Record<string, S2Said>>({});
  const [question, setQuestion] = useState<{
    message: string;
    images: string[];
  } | null>(null);
  const of = (id: string): S2Said => said[id] ?? "auto";
  return {
    of,
    message: question?.message ?? "",
    /** Whether the tool stopped over this image and nothing has been said about it since. */
    asked: (id: string) =>
      of(id) === "auto" && Boolean(question?.images.includes(id)),
    say: (ids: string[], word: S2Said) =>
      setSaid((s) => ({
        ...s,
        ...Object.fromEntries(ids.map((id) => [id, word])),
      })),
    /** The `s2Offset` parameter for a run with these images. */
    params: (files: Files) =>
      Object.fromEntries(
        multiBand(files)
          .filter((f) => of(f.id) !== "auto")
          .map((f) => [f.id, of(f.id)]),
      ),
    /** After a run: keeps its question, if it stopped with one. */
    settle: (err?: unknown) =>
      setQuestion(
        err instanceof JobError && err.ask?.setting === "s2Offset"
          ? { message: err.message, images: err.ask.images }
          : null,
      ),
  };
}
export type S2Offsets = ReturnType<typeof useS2Offsets>;

function Choice({
  id,
  value,
  asked,
  onChange,
}: {
  id?: string;
  value: S2Said | "";
  asked: boolean;
  onChange: (word: S2Said) => void;
}) {
  return (
    <select
      id={id}
      className={asked ? "s2-asked" : undefined}
      aria-invalid={asked || undefined}
      value={value}
      onChange={(e) => onChange(e.target.value as S2Said)}
    >
      {value === "" && (
        <option value="" disabled>
          Different
        </option>
      )}
      {CHOICES.map(([word, label]) => (
        <option key={word} value={word}>
          {label}
        </option>
      ))}
    </select>
  );
}

/** The setting of one multi-band image, given by its file id. */
export function S2Select({
  id,
  image,
  s2,
}: {
  id: string;
  image: string;
  s2: S2Offsets;
}) {
  return (
    <label className="inline-select" title={HELP}>
      <span>Sentinel-2 numbers</span>
      <Choice
        id={id}
        value={s2.of(image)}
        asked={s2.asked(image)}
        onChange={(word) => s2.say([image], word)}
      />
    </label>
  );
}

/** The setting of a series: one choice for all its images, or one for each. */
export function S2List({
  id,
  files,
  s2,
}: {
  id: string;
  files: Files;
  s2: S2Offsets;
}) {
  const images = multiBand(files);
  const asked = images.some((f) => s2.asked(f.id));
  const [open, setOpen] = useState(false);
  useEffect(() => {
    if (asked) setOpen(true);
  }, [asked]);
  if (!images.length) return null;
  const words = [...new Set(images.map((f) => s2.of(f.id)))];
  return (
    <div id={id} className="s2-list">
      <label className="inline-select" title={HELP}>
        <span>Sentinel-2 numbers, all images</span>
        <Choice
          value={words.length === 1 ? words[0] : ""}
          asked={false}
          onChange={(word) =>
            s2.say(
              images.map((f) => f.id),
              word,
            )
          }
        />
      </label>
      <details open={open} onToggle={(e) => setOpen(e.currentTarget.open)}>
        <summary>Set each image</summary>
        <div className="s2-files">
          {images.map((f) => (
            <label key={f.id}>
              <span>{f.name}</span>
              <Choice
                value={s2.of(f.id)}
                asked={s2.asked(f.id)}
                onChange={(word) => s2.say([f.id], word)}
              />
            </label>
          ))}
        </div>
      </details>
    </div>
  );
}

/** Why the tool stopped, for as long as one of these images (file ids) still has no answer. */
export function S2Question({
  s2,
  images,
}: {
  s2: S2Offsets;
  images: readonly (string | undefined)[];
}) {
  if (!images.some((id) => id !== undefined && s2.asked(id))) return null;
  return (
    <div className="notice s2-question" role="alert">
      <p>{s2.message}</p>
      <p className="field-hint">{HELP}</p>
    </div>
  );
}
