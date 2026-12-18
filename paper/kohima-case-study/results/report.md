## Dataset

- Earlier image: kohima_district_s2_20180104_red_nir.tif
- Later image: kohima_district_s2_20250102_red_nir.tif

## Results

| Measure | Value |
|---|---|
| Forest at start (class 10 in the class map) | 80,958.8 ha (809.6 km²) |
| Forest loss (ΔNDVI ≤ -0.2) | 815.57 ha (8.156 km²) |
| Loss as share of starting forest | 1.01 % |
| Vegetation gain on non-forest | 357.78 ha (3.578 km²) |
| Mean ΔNDVI (all valid pixels) | 0.02443 |
| Valid pixels compared | 8,901,886 |
| Area compared | 102,409.8 ha (1,024.1 km²) |
| With data on both dates | 87.0 %: 89,063.6 ha (890.6 km²) |
| With data on the earlier / later image | 87.9 % / 95.3 % |

Loss patches (8-connected): 527; largest 28.7 ha. Minimum mapping unit 0.5 ha removed 17,046 patches (926.16 ha (9.262 km²)).

## Method and limits

- Only 87.0 % inside the boundary had data on both dates (earlier image 87.9 %, later image 95.3 %); forest, loss and gain are measured only there. The rest has no data on one or both images: clouds or cloud shadow masked out, or pixels outside the exported region (for example around a clipped polygon). Use dates with fewer clouds, a longer period for the composite, or a boundary that matches the exported area.
- Limited to the analysis boundary “Kohima district” (102409.67 ha; 10,235,837 grid cells inside).
- kohima_district_s2_20180104_red_nir.tif: NDVI from band 2 (NIR) and band 1 (red).
- kohima_district_s2_20250102_red_nir.tif: NDVI from band 2 (NIR) and band 1 (red).
- Forest at the start: class value 10 of kohima_worldcover_2020_v100.tif (the most common class within each image pixel). A class map is only as good as its own accuracy; its date may differ from the earlier image's.
- 1,622 forest patches smaller than 0.5 ha (the FAO minimum area) were not counted as forest.
- Loss is a drop in NDVI of 0.2 or more (ΔNDVI ≤ -0.2) on that forest; gain is a rise of at least 0.2 on non-forest. Seasonal leaf fall, clouds, haze or different sensors can look like loss, so compare images from the same season.
- Cell areas are WGS84 ellipsoid areas from the UTM grid (EPSG:32646), +0.050 % against grid areas here (the grid's scale varies across a zone); they vary by 2.2e-06 % across the raster. Distances use the grid spacing (within 0.1 %).
- Minimum mapping unit 0.5 ha: 17,046 loss patches smaller than this (8-connected pixels) were reclassified as stable forest (FAO’s forest definition uses 0.5 ha).