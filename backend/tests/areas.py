"""Expected ground areas on UTM grids, for tests written with grid areas (cells × cell size²).

UTM's grid scale k runs from 0.9996 on a zone's central meridian to about 1.001 at its edge, so a grid area is
k² × the ground area. The expectation divides by the areal scale that pyproj reports for the projection at the
raster's centre: independent of the code under test, which measures geodesic cell sides on the ellipsoid.
"""

from __future__ import annotations

#: Relative tolerance for these expectations: the areal scale changes by about 1e-5 per kilometre 100 km from the
#: central meridian, and a class may lie a kilometre or two from the raster's centre.
REL = 3e-5


def ground(grid_ha: float, src) -> float:
    """`grid_ha` hectares of UTM grid near the centre of raster `src` (a path or a Raster), as hectares of ground."""
    import rasterio
    from pyproj import Proj, Transformer

    with rasterio.open(getattr(src, "path", src)) as d:
        b, crs = d.bounds, d.crs
    lon, lat = Transformer.from_crs(crs, "EPSG:4326", always_xy=True).transform((b.left + b.right) / 2, (b.bottom + b.top) / 2)
    return grid_ha / Proj(crs.to_wkt()).get_factors(lon, lat).areal_scale


def ground_at(grid_ha: float, epsg: int, e: float, n: float) -> float:
    """`grid_ha` hectares of the UTM grid `epsg` near easting `e`, northing `n`, as hectares of ground."""
    from pyproj import Proj, Transformer

    lon, lat = Transformer.from_crs(epsg, 4326, always_xy=True).transform(e, n)
    return grid_ha / Proj(f"EPSG:{epsg}").get_factors(lon, lat).areal_scale
