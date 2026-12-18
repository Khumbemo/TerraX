# Case study: forest change near Kohima, Nagaland, January 2019 to January 2024

A real-data run of TerraX's Forest loss tool, compared with Hansen Global Forest Change. Everything here can be
rebuilt from public data with the scripts; the imagery itself is not committed (two 16 MB GeoTIFFs).

## Data and choices

| Item | Value | Why |
| --- | --- | --- |
| Area | 20 × 20 km (40,000 ha) centred on Kohima (25.674° N, 94.108° E), UTM 46N, snapped to the 10 m grid | The owner chose the area; the size was an assumption, stated here |
| Imagery | Sentinel-2 L2A, tile 46RFP, from the public `sentinel-cogs` archive on AWS | Free, 10 m |
| Earlier date | 2019-01-19, Sentinel-2A, processing baseline 02.11, 94.5 % clear in the box | Clearest January 2019 scene with data over the box (`score.py`) |
| Later date | 2024-01-18, Sentinel-2B, processing baseline 05.10, 97.4 % clear in the box | Clearest January 2024 scene; same day of year, so similar sun angle over steep terrain |
| Mask | Kept only scene-classification classes 4, 5, 6 (vegetation, bare soil, water); cloud, cloud shadow, dark/terrain shadow and unclassified pixels are no-data | Conservative; 93.3 % of the box has data on both dates |
| Reflectance | value ÷ 10,000 on both dates | See the offset check below |
| Reference | Hansen GFC v1.13 (2025 release), loss years 2019–2023, tile 30N_090E, warped to the 10 m grid (nearest) | Independent Landsat product; agreement, not accuracy |

### The baseline-04.00 offset: metadata and pixels disagree

From processing baseline 04.00 (January 2022), Sentinel-2 L2A values carry a −1000 offset. The 2024 scene's
metadata both declares an offset of −0.1 (`raster:bands`) and says it was already applied
(`earthsearch:boa_offset_applied: true`). The pixels settle it: 95.5 % of clear red values in 2024 are below 1000,
and median vegetation values match 2019 (red 340 vs 321, NIR 2342 vs 2186). Applying the declared offset would make
95 % of 2024 reflectances negative, so the offset is already removed and the declared −0.1 is stale.

## Results

TerraX defaults: forest where NDVI ≥ 0.5 on the earlier image; loss where NDVI falls by 0.2 or more.

| | No minimum patch | 0.5 ha minimum patch (FAO minimum area) |
| --- | --- | --- |
| Forest at the start | 32,611.67 ha | 32,611.67 ha |
| Loss | 864.77 ha in 9,280 patches | 403.01 ha in 269 patches |
| Hansen loss 2019–2023 (same land with data) | 412.4 ha | 412.4 ha |
| TerraX loss that Hansen also maps (10 m pixels) | 16.9 % | 28.2 % |
| Hansen loss that TerraX also maps (10 m pixels) | 35.4 % | 27.6 % |
| 90 m blocks: TerraX loss blocks with Hansen loss | 14.7 % | 41.5 % |
| 90 m blocks: Hansen loss blocks with TerraX loss | 63.5 % | 33.8 % |

53.4 % of the loss area without a minimum patch (461.8 ha) is in 9,011 patches under 0.5 ha.

What this shows, and does not show:

- With the 0.5 ha minimum the two totals are close (403 vs 412 ha), but they mostly mark different places: matching
  totals hide spatial disagreement.
- Agreement is not accuracy. The two products measure different things: Hansen maps stand-replacement loss of trees
  over 5 m; an NDVI drop also catches clearing of young fallow (jhum) and can pick up noise. Which is closer to the
  ground here needs reference labels (Olofsson et al. 2014), the next step.

## Rebuild

From a folder with `dl/` and `inputs/` subfolders, with the TerraX backend installed:

```
python scripts/score.py $(scene list)     # clear-sky share per scene (scene names listed in the README table)
python scripts/fetch.py S2A_46RFP_20190119_0_L2A dl/S2A_46RFP_20190119_0_L2A.npz
python scripts/fetch.py S2B_46RFP_20240118_0_L2A dl/S2B_46RFP_20240118_0_L2A.npz
python scripts/inputs.py                  # the two reflectance GeoTIFFs
python scripts/run_terrax.py              # TerraX runs: out_ndvi, out_mmu05
python scripts/hansen.py                  # Hansen loss year on the 10 m grid
python scripts/agree.py out_ndvi
python scripts/agree.py out_mmu05
```

`results/` holds each run's `result.json` and `report.md`, and the agreement output.
