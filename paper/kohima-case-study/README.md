# Case study: forest change in Kohima district, Nagaland, January 2018 to January 2025

A real-data run of TerraX's Forest loss tool over Kohima district, compared with Hansen Global Forest Change, and a
stratified reference sample for an accuracy assessment (Olofsson et al. 2014). Everything can be rebuilt from public
data with the scripts here; the imagery is not committed (two GeoTIFFs of about 70 MB each).

## Data and choices

| Item | Value | Why |
| --- | --- | --- |
| Area | Kohima district, current boundary: 102,409.67 ha (1,024.1 km², measured on the WGS84 ellipsoid) | The owner chose the district; the current boundary excludes Tseminyü district, which the boundary data maps separately |
| Boundary source | Overture Maps release 2026-12-16.0, divisions theme (from OpenStreetMap, ODbL), id `df19c87c-9303-4ca4-899f-9c0b06d26ea1` | Open and reachable; `district/kohima_district.geojson` |
| Imagery | Sentinel-2 L2A, tiles 46REP and 46RFP, from the public `sentinel-cogs` archive on AWS, mosaicked on one 10 m UTM 46N grid | The district spans two tiles; same-day passes on both |
| Earlier date | 2018-01-04, Sentinel-2A, processing baseline 05.00 (ESA reprocessing; scenes `46REP_..._2`, `46RFP_..._1`) | See "Choosing the 2018 scene" |
| Later date | 2025-01-02, Sentinel-2B, processing baseline 05.11 | Clear; day 2 of the year against day 4, so the sun angle is almost the same |
| Mask | Kept only scene-classification classes 4, 5, 6 (vegetation, bare soil, water); cloud, cloud shadow, dark/terrain shadow and unclassified pixels are no-data | 87.0 % of the district has data on both dates |
| Reflectance | value ÷ 10,000 on both dates | The baseline-04.00 offset is already removed in this archive (checked on the pixels, below) |
| Forest at the start | ESA WorldCover 2020 v100, class 10 (Tree cover; read from the file's legend tag), patches of at least 0.5 ha | Independent of Hansen; the earliest WorldCover edition is 2020, two years after the start, so forest cleared in 2018–2019 is missing from the baseline |
| Loss | NDVI drop of 0.2 or more on that forest (TerraX default); loss patches under 0.5 ha removed | The FAO minimum forest area is 0.5 ha |
| Reference product | Hansen GFC v1.13 (2025 release), loss years 2018–2024, tile 30N_090E, warped to the 10 m grid (nearest) | Independent Landsat product; agreement, not accuracy |

### Choosing the 2018 scene

Most January 2018 L2A scenes in the archive carry processing baseline 00.01, not one of ESA's operational baselines
(the 2019 pilot scene is 02.11), so they come from a different processing run, and their values differ: on the 2018-01-24 scene the median
vegetation NDVI is 0.784, against 0.731 on 2025-01-22. ESA's own reprocessing (baseline 05.00, the same family as
2025's 05.11) exists for both tiles only on 2018-01-04 and 2018-01-19. 2018-01-04 is 91.6 % clear over the district
(by `score_district.py`, of pixels the scene classification labels clear, cloud or shadow), so it was chosen for
consistent processing over a slightly clearer but inconsistently processed date.

Haze matters too: within January 2025, with the same processing, the median vegetation NDVI falls from 0.802 (2
January) to 0.731 (22 January), likely haze early in the burning season. The early-January pair is the least hazy; its
remaining whole-scene shift (+0.037) is well below the 0.2 loss threshold.

### The baseline-04.00 offset

From processing baseline 04.00, Sentinel-2 L2A values carry a −1000 offset. The 2025 scene's metadata
declares an offset of −0.1 (`raster:bands`) and also says it was applied (`earthsearch:boa_offset_applied: true`). The
pixels settle it: 97.0 % of clear red values in 2025 are below 1000, which an unremoved −1000 offset would rule out.
The same held for the 2018 reprocessed scenes and for the pilot's 2024 scene.

## Results (TerraX Forest loss)

| | Value |
| --- | --- |
| District area | 102,409.67 ha |
| Area with data on both dates | 87.0 % |
| Forest at the start (WorldCover tree cover, ≥ 0.5 ha) | 80,958.8 ha |
| Forest loss | 815.6 ha in 527 patches; the largest 28.7 ha |
| Vegetation gain | 357.8 ha |
| Loss fragments under 0.5 ha removed | 17,046 |

All 527 loss patches lie inside the district boundary (checked).

### Agreement with Hansen GFC (loss years 2018–2024, on land with data on both dates: 89,018.7 ha)

| | Value |
| --- | --- |
| Hansen loss | 2,104.8 ha (1,610.9 ha of it in TerraX's forest at the start) |
| TerraX loss | 815.2 ha |
| TerraX loss pixels that Hansen also maps | 32.2 % |
| Hansen loss pixels that TerraX also maps | 12.5 % |
| 90 m blocks: TerraX loss blocks with Hansen loss | 45.3 % |
| 90 m blocks: Hansen loss blocks with TerraX loss | 17.6 % |

TerraX maps far less loss than Hansen here. A likely reason, to be tested with the reference sample: Hansen records
loss year by year, while a two-date comparison sees only what is still cleared in January 2025; jhum fields cut in
2018–2021 have often regrown by then. The 0.5 ha minimum also drops small clearings. Agreement is not accuracy: the
reference labels decide which map is closer to the ground.

## Reference sample

Drawn by TerraX's own API (`POST /api/jobs/{id}/validation/sample`) on the run above: 300 points, at least 75 per
class, so 75 in each of Stable forest (89.98 % of the mapped area), Forest loss (0.92 %), Non-forest (8.70 %) and
Vegetation gain (0.40 %). TerraX notes that about 1,600 points would be needed for ±2 % on overall accuracy; 300
gives wider intervals, which the paper must report.

- `sample/kohima_labelling_sheet.csv`: the sheet to fill in, blind (no map class) and shuffled.
- `sample/kohima_sample_points.kml`: the same points as pins for Google Earth Pro.
- `sample/key/`: the map class of each point and TerraX's own sample files. Not to be opened while labelling.
- `LABELLING.md`: the rules.
- Labelling aids (`labelling_aids.py`, not committed: 24 MB): for each point, 2018 and 2025 views in natural and false
  colour, 610 m across, with one fixed contrast for both dates. No map class and no NDVI change are shown, so labels
  stay blind to the map.
- Yearly views (`yearly_views.py`, not committed): the clearest January image of each year 2018-2025 per point
  (2019-01-24, 2020-01-14, 2021-01-03, 2022-01-08, 2023-01-03, 2024-01-23 between the two main dates; 89.6-97.1 %
  clear; all with the baseline-04.00 offset already removed, checked on the pixels), to see clearing and regrowth
  between the two dates.

## Rebuild

From a folder with `dl/`, `inputs/`, `district/` (the boundary file) and `sample/` subfolders, with the TerraX
backend installed:

```
python scripts/score_district.py 2018/1 2025/1                               # clear-sky share per date
python scripts/fetch_district.py 20180104 S2A dl/district_20180104.npz 2 1   # ESA-reprocessed versions per tile
python scripts/fetch_district.py 20250102 S2B dl/district_20250102.npz 0 0
python scripts/inputs_district.py                                            # the two reflectance GeoTIFFs
# ESA WorldCover 2020 v100 tile N24E093, cropped to the district: inputs/kohima_worldcover_2020_v100.tif
python scripts/run_terrax_district.py                                        # TerraX run -> out_district
python scripts/hansen.py inputs/kohima_district_s2_20180104_red_nir.tif dl/hansen_district.npz
python scripts/agree.py out_district kohima_district_s2_20180104_red_nir_forest_change.tif dl/hansen_district.npz 18-24
python scripts/sample_district.py                                            # TerraX's stratified sample
python scripts/labelling_sheet.py                                            # blind sheet, KML and key
python scripts/fetch_rgb.py 20180104 S2A dl/rgb_20180104.npz 2 1          # blue and green, for the aids
python scripts/fetch_rgb.py 20250102 S2B dl/rgb_20250102.npz 0 0
python scripts/labelling_aids.py                                             # aids/*.png and labelling_aids.pdf
for d in 20190124 20200114 20210103 20220108 20230103 20240123; do python scripts/fetch_yearly.py $d dl/year_$d.npz; done
python scripts/yearly_views.py                                               # yearly/*.png: January 2018-2025 per point
```

Rerunning the chain gives the identical sample and sheet (checked).

## Pilot: 20 × 20 km around Kohima, January 2019 to January 2024

A first run on a box centred on Kohima: results in `pilot_box_2019_2024/`, scripts `score.py`, `fetch.py`,
`inputs.py` and `run_terrax.py` in `scripts/`. Forest from NDVI ≥ 0.5; loss 864.77 ha without a minimum patch, 403.01 ha with
0.5 ha, against 412.4 ha of Hansen loss 2019–2023. With the 0.5 ha minimum the totals were close, but only 28 % of
either product's loss pixels overlapped: matching totals can hide spatial disagreement.
