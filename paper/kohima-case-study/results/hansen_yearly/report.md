## Dataset

- Earlier image: kohima_district_s2_20180104_red_nir.tif
- Later image: kohima_district_s2_20250102_red_nir.tif

## Results

| Measure | Value |
|---|---|
| Forest at start (tree cover ≥ 30 %) | 72,191.9 ha (721.9 km²) |
| Forest loss (ΔNDVI ≤ -0.2 in any step) | 3,391.2 ha (33.91 km²) |
| Loss as share of starting forest | 4.70 % |
| Vegetation gain on non-forest | 582.36 ha (5.824 km²) |
| Mean ΔNDVI (all valid pixels) | 0.02443 |
| Valid pixels compared | 8,901,882 |
| Area compared | 102,409.8 ha (1,024.1 km²) |
| With data on both dates | 87.0 %: 89,063.6 ha (890.6 km²) |
| With data on the earlier / later image | 87.9 % / 95.3 % |

### Loss by step (first drop of each cell)

| From | To | Loss |
|---|---|---|
| kohima_district_s2_20180104_red_nir.tif | kohima_district_s2_20190124_red_nir.tif | 851.49 ha (8.515 km²) |
| kohima_district_s2_20190124_red_nir.tif | kohima_district_s2_20200114_red_nir.tif | 742.42 ha (7.424 km²) |
| kohima_district_s2_20200114_red_nir.tif | kohima_district_s2_20210103_red_nir.tif | 330.89 ha (3.309 km²) |
| kohima_district_s2_20210103_red_nir.tif | kohima_district_s2_20220108_red_nir.tif | 406.71 ha (4.067 km²) |
| kohima_district_s2_20220108_red_nir.tif | kohima_district_s2_20230103_red_nir.tif | 382.86 ha (3.829 km²) |
| kohima_district_s2_20230103_red_nir.tif | kohima_district_s2_20240123_red_nir.tif | 484.45 ha (4.845 km²) |
| kohima_district_s2_20240123_red_nir.tif | kohima_district_s2_20250102_red_nir.tif | 192.33 ha (1.923 km²) |

Loss patches (8-connected): 2,132; largest 45.11 ha. Minimum mapping unit 0.5 ha removed 55,603 patches (2,880.3 ha (28.8 km²)).

## Method and limits

- Only 87.0 % inside the boundary had data on both dates (earlier image 87.9 %, later image 95.3 %); forest, loss and gain are measured only there. The rest has no data on one or both images: clouds or cloud shadow masked out, or pixels outside the exported region (for example around a clipped polygon). Use dates with fewer clouds, a longer period for the composite, or a boundary that matches the exported area.
- Limited to the analysis boundary “Kohima district” (102409.67 ha; 10,235,837 grid cells inside).
- kohima_district_s2_20180104_red_nir.tif: NDVI from band 2 (NIR) and band 1 (red).
- kohima_district_s2_20250102_red_nir.tif: NDVI from band 2 (NIR) and band 1 (red).
- Forest at the start: tree cover ≥ 30 % in kohima_hansen_cover2000_minus_loss2001_2017.tif, averaged onto the image grid. A tree-cover map's own date (Hansen treecover2000 is the year 2000) may differ from the earlier image's.
- 2,317 forest patches smaller than 0.5 ha (the FAO minimum area) were not counted as forest.
- Loss is a drop in NDVI of 0.2 or more (ΔNDVI ≤ -0.2) on that forest; gain is a rise of at least 0.2 on non-forest. Seasonal leaf fall, clouds, haze or different sensors can look like loss, so compare images from the same season.
- Cell areas are WGS84 ellipsoid areas from the UTM grid (EPSG:32646), +0.050 % against grid areas here (the grid's scale varies across a zone); they vary by 2.2e-06 % across the raster. Distances use the grid spacing (within 0.1 %).
- kohima_district_s2_20190124_red_nir.tif: NDVI from band 2 (NIR) and band 1 (red).
- kohima_district_s2_20200114_red_nir.tif: NDVI from band 2 (NIR) and band 1 (red).
- kohima_district_s2_20210103_red_nir.tif: NDVI from band 2 (NIR) and band 1 (red).
- kohima_district_s2_20220108_red_nir.tif: NDVI from band 2 (NIR) and band 1 (red).
- kohima_district_s2_20230103_red_nir.tif: NDVI from band 2 (NIR) and band 1 (red).
- kohima_district_s2_20240123_red_nir.tif: NDVI from band 2 (NIR) and band 1 (red).
- Loss is a drop of 0.2 or more from any image to the next one with data at the pixel (7 steps through 6 images in between), so a clearing that regrew before the last image still counts, but a slow decline spread over several steps can be missed, and one hazy or cloud-edged image in the series can add false loss. Gain compares the first and last image only. The patch table's mean change is each cell's largest drop.
- Minimum mapping unit 0.5 ha: 55,603 loss patches smaller than this (8-connected pixels) were reclassified as stable forest (FAO’s forest definition uses 0.5 ha).