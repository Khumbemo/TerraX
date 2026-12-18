## Dataset

- Earlier image: kohima_s2_20190119_red_nir.tif
- Later image: kohima_s2_20240118_red_nir.tif

## Results

| Measure | Value |
|---|---|
| Forest at start (NDVI ≥ 0.5) | 32,611.7 ha (326.1 km²) |
| Forest loss (ΔNDVI ≤ -0.2) | 403.01 ha (4.03 km²) |
| Loss as share of starting forest | 1.24 % |
| Vegetation gain on non-forest | 801.47 ha (8.015 km²) |
| Mean ΔNDVI (all valid pixels) | 0.009376 |
| Valid pixels compared | 3,732,010 |

Loss patches (8-connected): 269; largest 29.93 ha. Minimum mapping unit 0.5 ha removed 9,011 patches (461.76 ha (4.618 km²)).

## Method and limits

- kohima_s2_20190119_red_nir.tif: NDVI from band 2 (NIR) and band 1 (red).
- kohima_s2_20240118_red_nir.tif: NDVI from band 2 (NIR) and band 1 (red).
- Forest is NDVI ≥ 0.5 on the earlier image; loss is a drop of 0.2 or more (ΔNDVI ≤ -0.2); gain is a rise of at least 0.2 on non-forest.
- NDVI thresholds are a proxy for forest: they do not apply the FAO definition (≥ 10 % canopy cover, trees ≥ 5 m, ≥ 0.5 ha). A tree-cover, canopy height or class map gives a better start. Seasonal leaf fall, clouds, haze or different sensors can look like loss, so compare images from the same season and check hotspots against high-resolution imagery.
- Pixel sizes are in metres (EPSG:32646); UTM scale error is below 0.1 % within a zone.
- Minimum mapping unit 0.5 ha: 9,011 loss patches smaller than this (8-connected pixels) were reclassified as stable forest (FAO’s forest definition uses 0.5 ha).