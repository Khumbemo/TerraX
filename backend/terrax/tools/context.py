"""What a running tool can use: inputs, progress reporting and result artifacts."""

from __future__ import annotations

import json
from collections.abc import Callable, Iterable
from concurrent.futures import ThreadPoolExecutor
from contextvars import ContextVar
from pathlib import Path
from typing import Any, overload

import numpy as np

from .. import storage
from ..config import settings
from ..processing.render import save_png

#: Called with (fraction, message) at each progress report of a tool, when set (terrax.local's runs on local files).
PROGRESS_HOOK: ContextVar[Callable[[float, str], None] | None] = ContextVar("terrax_progress_hook", default=None)


class ToolError(ValueError):
    """A problem with the user's data or settings, shown to them as is."""


class ToolContext:
    def __init__(self, job_id: str):
        self.job_id = job_id
        #: Who ran the job; files the tool stores (for example a downloaded Sentinel scene) belong to them.
        self.owner = storage.job_owner(job_id)
        self.dir = storage.job_dir(job_id) / "artifacts"
        self.dir.mkdir(parents=True, exist_ok=True)

    # Inputs
    @overload
    def file(self, file_id: str) -> storage.StoredFile: ...
    @overload
    def file(self, file_id: None) -> None: ...
    def file(self, file_id: str | None) -> storage.StoredFile | None:
        """The stored upload for an id; an empty id (an unused input slot) gives None."""
        if not file_id:
            return None
        if not isinstance(file_id, str):
            raise ToolError("Name each input by the id of one uploaded file.")
        try:
            return storage.get_file(file_id)
        except KeyError:
            raise ToolError("An input file is no longer on the server (uploads are kept for a limited time). Upload it again.") from None

    def path(self, file_id: str) -> Path:
        f = self.file(file_id)
        if f is None:
            raise ToolError("Choose an input file.")
        return f.path

    # Progress
    def progress(self, fraction: float, message: str) -> None:
        f = round(max(0.0, min(1.0, fraction)), 3)
        storage.update_job(self.job_id, progress=f, message=message)
        hook = PROGRESS_HOOK.get()
        if hook is not None:
            hook(f, message)

    # Artifacts
    def url(self, name: str) -> str:
        return f"/api/jobs/{self.job_id}/artifacts/{storage.safe_name(name)}"

    def png(self, name: str, rgba: np.ndarray) -> str:
        save_png(rgba, self.dir / storage.safe_name(name))
        return self.url(name)

    def pngs(self, pictures: Iterable[tuple[str, np.ndarray]]) -> list[str]:
        """Saves several pictures side by side. Given a generator, each is drawn only when the one before is on its way to
        disk: drawing takes far more memory than saving, so the drawings do not overlap."""
        with ThreadPoolExecutor(settings().tile_threads, thread_name_prefix="terrax-png") as pool:
            return [f.result() for f in [pool.submit(self.png, name, rgba) for name, rgba in pictures]]

    def geotiff(self, name: str, data: np.ndarray, transform, crs, nodata: float | None = None, colormap: dict[int, tuple[int, int, int]] | None = None,
                description: str | None = None) -> str:
        """A single-band GeoTIFF (deflate-compressed, tiled) for download and use in other GIS software. A class map can
        carry its colour table, which QGIS and ArcGIS draw as given."""
        import rasterio

        h, w = data.shape
        profile = {"driver": "GTiff", "width": w, "height": h, "count": 1, "dtype": data.dtype.name, "crs": crs, "transform": transform,
                   "compress": "deflate", "tiled": w >= 256 and h >= 256, "nodata": nodata}
        with rasterio.open(self.dir / storage.safe_name(name), "w", **profile) as d:
            d.write(data, 1)
            if colormap:
                d.write_colormap(1, {k: (*v, 255) for k, v in colormap.items()})
            if description:
                d.set_band_description(1, description)
        return self.url(name)

    def json(self, name: str, data: Any) -> str:
        (self.dir / storage.safe_name(name)).write_text(json.dumps(data, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
        return self.url(name)

    def text(self, name: str, text: str) -> str:
        (self.dir / storage.safe_name(name)).write_text(text, encoding="utf-8")
        return self.url(name)

    def download(self, label: str, name: str, url: str, media: str) -> dict:
        return {"label": label, "filename": storage.safe_name(name), "url": url, "mediaType": media}
