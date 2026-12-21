# Case study: forest change in Kohima district, Nagaland, January 2018 to January 2025

A real-data run of TerraX's Forest loss tool over Kohima district, compared with Hansen Global Forest Change, and a
stratified reference sample for an accuracy assessment (Olofsson et al. 2014). Everything can be rebuilt from public
data with the scripts here; the imagery is not committed (two GeoTIFFs of about 70 MB each).

There are two rounds. The first (sections "Data and choices" to "Haze") uses ESA WorldCover 2020 as the forest at
the start and compares two dates. The second ("Rerun: Hansen 2000 baseline and yearly loss") uses forest from before
2018 and also counts drops between the January images of the years in between, with a new 300-point sample.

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

## Accuracy and area from AI labels (provisional)

**The labels are not a human interpretation.** All 300 points were labelled by an AI assistant (Claude, in this
session) from the yearly Sentinel-2 views above, without the key (it was joined only after the last label), but not
fully blind to the map class: each view showed the point id, and TerraX numbers points class by class (S0001–S0075
Stable forest, S0076–S0150 Forest loss, S0151–S0225 Non-forest, S0226–S0300 Vegetation gain),
following `LABELLING.md`, with a confidence and a note for each point (`sample/ai_labels.csv`). They come from the same
10 m sensor as the map, not from finer imagery, so they cannot see what the map cannot, and an AI reading of image
chips has not been validated for this task. Until a person has checked at least a random subset, treat every number
below as provisional; any paper must say how the labels were made. Confidence: 102 high, 119 medium, 79 low. Two
points were "Can't tell" (S0090, S0241: 2018 unusable at the point) and are left out.

`sample/spot_check_50.csv` is a blind sheet of 50 of the points drawn at random (Python `random.sample`, seed
20251218) for a person to label in Google Earth Pro the same way. Comparing those labels with `sample/ai_labels.csv`
gives the agreement between the AI and a person; if it is poor, the whole sample should be labelled by a person.

Estimated with TerraX's own estimator (`terrax.processing.accuracy.assess`, Olofsson et al. 2014) by
`scripts/accuracy_district.py`; full output in `results/accuracy_ai_labels.{txt,json}`. Rows are the map class,
columns the label:

| Map \ label | Stable forest | Forest loss | Non-forest | Vegetation gain |
| --- | ---: | ---: | ---: | ---: |
| Stable forest | 58 | 2 | 14 | 1 |
| Forest loss | 6 | 54 | 14 | 0 |
| Non-forest | 4 | 11 | 59 | 1 |
| Vegetation gain | 4 | 1 | 48 | 21 |

| Class | User's accuracy | Producer's accuracy | Mapped (ha) | Estimated (ha, 95 % CI) |
| --- | --- | --- | ---: | ---: |
| Stable forest | 77.3 ± 9.5 % | 99.2 ± 0.6 % | 80,143 | 62,476 ± 7,656 |
| Forest loss | 73.0 ± 10.2 % | 15.4 ± 12.1 % | 816 | 3,873 ± 3,009 |
| Non-forest | 78.7 ± 9.3 % | 28.4 ± 9.7 % | 7,747 | 21,441 ± 7,152 |
| Vegetation gain | 28.4 ± 10.3 % | 8.0 ± 13.4 % | 358 | 1,273 ± 2,105 |

Overall accuracy 77.2 ± 8.6 %. TerraX warns that the loss interval is too narrow: only 2 of 75 Stable-forest points
were labelled loss, and that stratum alone could hide up to about 4,400 ha more; about 80 more points there would be
needed. What the labels suggest, if they hold up:

- **Most mapped loss is real, but most loss is not mapped.** 54 of 74 loss points were labelled loss; the estimated
  loss (3,873 ± 3,009 ha) is several times the mapped 816 ha. This is closer to Hansen's 2,104.8 ha (2018–2024)
  than to the map, but the interval is wide.
- **Jhum cleared in 2019–2020 is missed because of the forest baseline year.** Of the 14 points labelled loss outside
  the loss stratum, 7 were jhum clearings in 2019 or 2020 that had regrown by 2025 (S0155, S0157, S0159, S0160,
  S0163, S0165, S0237); the rest are 4 roads, 2 clearings built on in 2024 and one small 2025 clearing. All 7 jhum
  points are Shrubland (20) or Grassland (30) in ESA WorldCover 2020, so the forest mask, made after they were
  cleared, left them out. None of the 54 loss points the map caught had regrown; they were cleared in 2021–2025.
  *Correction:* an earlier version said a baseline from before the first date would be enough to count these. It
  would not: these plots had regrown by January 2025, so a two-date comparison sees no drop there whatever the
  baseline. The rerun below confirms it (Hansen baseline, two dates: 732.5 ha of loss, less than here); only
  comparing the years in between catches them.
- **The tree-cover map is wider than "forest" as labelled.** 14 of 75 Stable-forest points were labelled Non-forest
  (scrub, fallow, gardens and tree clusters in village mosaics), which lowers the estimated stable forest by about
  17,700 ha. This is partly a definition question (WorldCover's Tree cover against the stricter
  reading in `LABELLING.md`) and should be settled before reporting forest area.
- **Mapped gain is mostly not gain.** 48 of 74 gain points were labelled Non-forest (fields, grass, scrub with a
  greener January 2025).
- Treating the two fallow points noted "loss if 2018 was forest" as loss changes little (loss 4,080 ± 3,018 ha).

### A south–north NDVI gap against 2018 (cause unknown)

`scripts/haze_bands.py` (output in `results/haze_bands.txt`) compares NDVI change over 2018 forest in 4 km bands.
North of about 25.63° N the median change is +0.031 to +0.042; south of it, +0.009 to 0.000. In the sample, 46
of 56 mapped-loss points north of 25.65° N were labelled loss but only 8 of 19 south of it; 5 of the southern ones
were labelled Stable forest with a teal cast noted. Mapped loss south of 25.627° N is 120.5 ha (15 % of the total);
part of it is likely false. The labels used the yearly views, so the estimates above already allow for it.

*Correction:* an earlier version blamed haze in the 2025 image. Measured the same way against 2018-01-04 (median
NDVI change over stable forest, south minus north of 25.63° N, at 40 m), the gap is not peculiar to 2025:

| Date | North | South | South − north |
| --- | ---: | ---: | ---: |
| 2019-01-24 | −0.028 | −0.019 | +0.008 |
| 2020-01-14 | +0.021 | −0.011 | −0.032 |
| 2021-01-03 | +0.052 | +0.008 | −0.043 |
| 2022-01-08 | +0.028 | −0.006 | −0.034 |
| 2023-01-03 | +0.018 | +0.003 | −0.015 |
| 2024-01-23 | +0.002 | −0.010 | −0.012 |
| 2025-01-02 | +0.031 | −0.001 | −0.032 |

Among the other clear dates from 13 December 2024 to 11 February 2025 the gap was −0.036 to −0.055 up to 12 January;
on 22 January and 11 February it turned positive, but only because the whole scene dropped (north −0.050 and −0.132).
So no nearby 2025 date removes it, and the 2025 image was kept. The gap recurs against 2018 in most later years; its
cause (haze or illumination in the 2018 scene's south, a real difference, or something else) is not known.
`scripts/haze_dates.py` reproduces the table (checked again for 2025-01-02).

## Rerun: Hansen 2000 baseline and yearly loss

The first round missed most loss (producer's accuracy 15.4 %), largely jhum cleared and regrown between the two dates.
This round changes two things and draws a new sample.

| Item | Value | Why |
| --- | --- | --- |
| Forest at the start | Hansen GFC v1.13 tree cover in 2000 ≥ 30 %, set to 0 where Hansen maps loss in 2001–2017 (`hansen_baseline.py`), patches of at least 0.5 ha: 72,191.9 ha | Forest from before 2018, independent of the Sentinel-2 images; 30 % was the owner's choice. Hansen's 2000–2012 gain layer is not used, so forest grown since 2000 is missing |
| Images in between | 2019-01-24, 2020-01-14, 2021-01-03, 2022-01-08, 2023-01-03, 2024-01-23 (the yearly views' dates, same grid and mask as the main images) | Clearings that regrow before 2025 show up only between the two dates |
| Loss | NDVI drop of 0.2 or more from any January to the next ("count every drop", the owner's choice), patches under 0.5 ha removed | Needs TerraX with images in between, Khumbemo/TerraX#105 |

| | Two dates | Yearly |
| --- | ---: | ---: |
| Forest loss | 732.5 ha, 499 patches, largest 23.5 ha | 3,391.2 ha, 2,132 patches, largest 45.1 ha |
| Vegetation gain | 582.4 ha | 582.4 ha |
| TerraX loss pixels that Hansen also maps (2018–2024) | 34.5 % | 26.6 % |
| Hansen loss pixels that TerraX also maps | 12.0 % | 42.9 % |
| 90 m blocks: TerraX loss blocks with Hansen loss | 46.1 % | 36.5 % |
| 90 m blocks: Hansen loss blocks with TerraX loss | 16.1 % | 55.9 % |

Loss by step in the yearly run (first drop of each cell), in hectares: 2018→2019 851.5, 2019→2020 742.4, 2020→2021
330.9, 2021→2022 406.7, 2022→2023 382.9, 2023→2024 484.5, 2024→2025 192.3. Reports and agreement in
`results/hansen_baseline/` and `results/hansen_yearly/`.

### New sample and AI labels

Drawn by the same API call on the yearly run: 300 points, 75 per class (shares of the mapped area: Stable forest
77.25 %, Forest loss 3.81 %, Non-forest 18.29 %, Vegetation gain 0.65 %). Files in `sample_hansen_yearly/`, laid out
like `sample/`. **These are different points from the first sample**: TerraX numbers each sample from S0001, so
S0155 here is not S0155 there.

Labelled the same way as the first sample, with the same caveat: **an AI assistant labelled all 300 points from the
10 m yearly views; no person has checked them**. The views were meant to be blind to the map class but were not
fully: they showed the point id, and TerraX numbers its points class by class (S0001–S0075 Stable forest, S0076–S0150
Forest loss, S0151–S0225 Non-forest, S0226–S0300 Vegetation gain), so the id gave the class away. The same holds for
the first sample. See the lasting-drops round below, which hides the ids (`sample_hansen_yearly/ai_labels.csv`, with
the years of clearing and regrowth where seen). Confidence: 87 high, 117 medium, 96 low. Two "Can't tell" (S0054,
S0297) are left out. Conventions used where the protocol is silent: a cloudy 2018 view was read from 2019; grey-mauve
secondary growth was labelled Stable forest (low confidence); a cell teal in 2018 and mauve or red by 2025 was
labelled Vegetation gain.

| Map \ label | Stable forest | Forest loss | Non-forest | Vegetation gain |
| --- | ---: | ---: | ---: | ---: |
| Stable forest | 62 | 0 | 12 | 0 |
| Forest loss | 22 | 45 | 8 | 0 |
| Non-forest | 27 | 8 | 38 | 2 |
| Vegetation gain | 14 | 2 | 39 | 19 |

| Class | User's accuracy | Producer's accuracy | Mapped (ha) | Estimated (ha, 95 % CI) |
| --- | --- | --- | ---: | ---: |
| Stable forest | 83.8 ± 8.5 % | 89.2 ± 2.7 % | 68,801 | 64,613 ± 6,095 |
| Forest loss | 60.0 ± 11.2 % | 53.7 ± 16.9 % | 3,391 | 3,788 ± 1,207 |
| Non-forest | 50.7 ± 11.4 % | 41.1 ± 13.1 % | 16,289 | 20,079 ± 6,111 |
| Vegetation gain | 25.7 ± 10.0 % | 25.6 ± 27.3 % | 582 | 584 ± 601 |

Overall accuracy 76.4 ± 6.9 %. Full output in `results/hansen_yearly/accuracy_ai_labels.{txt,json}`. TerraX warns
again that the loss interval is too narrow: none of 74 Stable-forest points was labelled loss, and that stratum could
hide up to about 2,760 ha more; about 171 points there would be needed. What the labels suggest, if they hold up:

- **Yearly steps catch most loss.** Producer's accuracy for loss rose from 15.4 % to 53.7 %. The estimated loss
  barely moved (3,788 ± 1,207 ha against 3,873 ± 3,009 ha), but far more of it is now on the map. Both are above
  Hansen's 2,104.8 ha for 2018–2024. Of the 45 mapped-loss points labelled loss, 15 had regrown by 2025 (jhum), and
  13 were first cleared in 2019.
- **Clouds the mask missed make false loss.** 22 of 75 mapped-loss points were labelled Stable forest. At 16 of them
  the NDVI in the input images falls by 0.2 or more between 2019-01-24 and 2020-01-14 and is back at 0.77–0.90 in
  2021 (S0143: 0.81, 0.82, 0.14, 0.83 from 2018 to 2021); the 2020 views show cloud over or next to most of them. Two more dip for one
  year in 2024 (S0078 has an unmasked cloud). Forest does not clear and regrow to its old NDVI in a year, so these
  are cloud or haze that the scene classification did not mask, and "count every drop" counts them. The 2019→2020
  step (742.4 ha) is likely inflated. Requiring a drop to last to the next image, or a stricter cloud mask, would
  remove most of them; the lasting-drops round below does the first.
- **Hansen's 2000 tree cover misses forest.** 27 of 75 Non-forest points were labelled Stable forest (14 with low
  confidence, partly the grey-mauve convention above), and 8 were labelled loss. Forest that grew after 2000 is not
  in the baseline.
- **The south again.** 38 of 54 mapped-loss points north of 25.65° N were labelled loss, 7 of 21 south of it.
- **Mapped gain is still mostly not gain**: 39 of 74 gain points were labelled Non-forest.
- Seen while labelling: the 2019-01-24 views often have a teal-green cast over the whole frame, which can look like
  clearing (labels compared structure, not colour alone); 2020-01-14 and 2024-01-23 have clouds the mask missed.

## Rerun: lasting drops

The yearly run counted every drop, so a one-image dip from cloud or haze the mask missed became loss. TerraX now has a
setting, on by default, that counts a drop only if it lasts: the next image with data must still be 0.2 or more below
the value before the drop (Khumbemo/TerraX#106, not yet merged). A drop into the last image (2024→2025) cannot be
checked and counts; that was the owner's choice. Everything else is as in the yearly run.

| | Yearly, every drop | Yearly, lasting drops |
| --- | ---: | ---: |
| Forest loss | 3,391.2 ha, 2,132 patches, largest 45.1 ha | 875.0 ha, 615 patches, largest 31.5 ha |
| Loss removed by the 0.5 ha minimum | 2,880.3 ha in 55,603 patches | 1,188.5 ha in 25,036 patches |
| Vegetation gain | 582.4 ha | 582.4 ha |
| TerraX loss pixels that Hansen also maps (2018–2024) | 26.6 % | 41.2 % |
| Hansen loss pixels that TerraX also maps | 42.9 % | 17.1 % |
| 90 m blocks: TerraX loss blocks with Hansen loss | 36.5 % | 53.7 % |
| 90 m blocks: Hansen loss blocks with TerraX loss | 55.9 % | 22.8 % |

Loss by step (first counted drop of each cell), in hectares: 2018→2019 94.1, 2019→2020 80.1, 2020→2021 84.3,
2021→2022 107.9, 2022→2023 206.2, 2023→2024 121.4, 2024→2025 181.0. The 2019→2020 step that cloud had inflated fell
from 742.4 to 80.1 ha. The rule also drops jhum whose NDVI was back within 0.2 of its old value by the next January,
which is part of why the map lost three quarters of its loss. Report and agreement in `results/hansen_lasting/`.

### New sample, partly blind

Drawn by the same API call on this run: 300 points, 75 per class (shares of the mapped area: Stable forest 80.07 %,
Forest loss 0.98 %, Non-forest 18.29 %, Vegetation gain 0.65 %). Files in `sample_hansen_lasting/`.

- **Non-forest and Vegetation gain (150 points) are the same points as in the yearly sample.** These two classes do not
  change between the runs, and TerraX drew the same ids at the same places. Their labels were copied from
  `sample_hansen_yearly/ai_labels.csv` (matched by id and checked by latitude and longitude) and are marked "reused" in
  the notes. They carry the id caveat above.
- **Stable forest and Forest loss (150 points) were labelled blind.** `yearly_views.py --blind` shows each point under a
  new number in a random order (seed 20261220) with no id; the key from number to id, `key/blind_order.csv`, was joined
  only after all 150 were labelled. Same labeller (an AI assistant), same views and conventions as before; no person has
  checked them. Confidence of the blind labels: 37 high, 76 medium, 37 low. One "Can't tell" (S0061, cloud in every
  year) and the reused S0297 are left out.

| Map \ label | Stable forest | Forest loss | Non-forest | Vegetation gain |
| --- | ---: | ---: | ---: | ---: |
| Stable forest | 56 | 9 | 8 | 1 |
| Forest loss | 2 | 69 | 4 | 0 |
| Non-forest | 27 | 8 | 38 | 2 |
| Vegetation gain | 14 | 2 | 39 | 19 |

| Class | User's accuracy | Producer's accuracy | Mapped (ha) | Estimated (ha, 95 % CI) |
| --- | --- | --- | ---: | ---: |
| Stable forest | 75.7 ± 9.8 % | 90.0 ± 2.9 % | 71,317 | 59,967 ± 7,242 |
| Forest loss | 92.0 ± 6.2 % | 7.2 ± 3.5 % | 875 | 11,232 ± 5,469 |
| Non-forest | 50.7 ± 11.4 % | 50.6 ± 16.7 % | 16,289 | 16,317 ± 5,409 |
| Vegetation gain | 25.7 ± 10.0 % | 9.7 ± 12.8 % | 582 | 1,548 ± 1,982 |

Overall accuracy 70.9 ± 8.2 %. Full output in `results/hansen_lasting/accuracy_ai_labels.{txt,json}`. What the labels
suggest, if they hold up:

- **What is mapped as loss is loss.** 69 of 75 mapped-loss points were labelled loss (yearly run: 45 of 75). Only 2
  were labelled Stable forest, against 22 before, so the rule removed the cloud dips. 12 of the 69 had regrown by 2025.
- **Most loss is now off the map.** Producer's accuracy for loss fell to 7.2 %. 9 of 74 Stable-forest points were
  labelled loss (7 low confidence, 2 medium); with Stable forest weighing 80 % of the area, those 9 points carry the
  estimate of 11,232 ± 5,469 ha. All 9 are pixels that the every-drop run had also mapped as stable, so the rule did
  not move them there.
- **The blind labels found loss the earlier labels did not.** In the yearly sample, 0 of 74 Stable-forest points were
  labelled loss; here 9 of 74 (Fisher's exact test, p = 0.003). The two strata are not the same pixels, and only 3.5 %
  of this stratum was loss in the every-drop map, so a different map does not explain it. Seeing the map class in
  the earlier rounds may have pulled labels toward the map, or the blind labeller may over-call faint clearings; this
  sample cannot tell which. Counting the 21 low-confidence loss labels as Stable forest (a sensitivity check, not a
  result) gives loss 3,710 ± 2,811 ha, user's accuracy 78.7 % and producer's accuracy 18.6 %.
- **The rule trades one error for another.** Every drop: more loss mapped, a third of it false. Lasting drops: almost
  none false, most missed. Neither run's loss estimate is tight; both sit above Hansen's 2,104.8 ha for 2018–2024.
- The Non-forest and gain rows are the reused labels, so they repeat the yearly round's findings.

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
python scripts/accuracy_district.py sample/ai_labels.csv sample/key/kohima_sample_key.csv sample/key/sample_meta.json results/accuracy_ai_labels.json
python scripts/haze_bands.py out_district/kohima_district_s2_20180104_red_nir_forest_change.tif inputs/kohima_district_s2_20180104_red_nir.tif inputs/kohima_district_s2_20250102_red_nir.tif
python scripts/haze_dates.py 20190124 20200114 20210103 20220108 20230103 20240123 20250102
# Rerun: Hansen 2000 baseline and yearly loss (needs TerraX with images in between, Khumbemo/TerraX#105)
python scripts/hansen_baseline.py district/kohima_district.geojson inputs/kohima_hansen_cover2000_minus_loss2001_2017.tif
python scripts/inputs_district.py 20190124 20200114 20210103 20220108 20230103 20240123   # from dl/year_*.npz above
python scripts/run_terrax_district.py hansen                                 # -> out_district_hansen
python scripts/run_terrax_district.py hansen-yearly                          # -> out_district_hansen_yearly
python scripts/agree.py out_district_hansen kohima_district_s2_20180104_red_nir_forest_change.tif dl/hansen_district.npz 18-24
python scripts/agree.py out_district_hansen_yearly kohima_district_s2_20180104_red_nir_forest_change.tif dl/hansen_district.npz 18-24
python scripts/sample_district.py hansen-yearly
python scripts/labelling_sheet.py sample_hansen_yearly
python scripts/yearly_views.py sample_hansen_yearly yearly_hy
python scripts/accuracy_district.py sample_hansen_yearly/ai_labels.csv sample_hansen_yearly/key/kohima_sample_key.csv sample_hansen_yearly/key/sample_meta.json results/hansen_yearly/accuracy_ai_labels.json
# Rerun: lasting drops (needs TerraX with the lasting-drop setting, Khumbemo/TerraX#106)
python scripts/run_terrax_district.py hansen-lasting                         # -> out_district_hansen_lasting
python scripts/agree.py out_district_hansen_lasting kohima_district_s2_20180104_red_nir_forest_change.tif dl/hansen_district.npz 18-24
python scripts/sample_district.py hansen-lasting
python scripts/labelling_sheet.py sample_hansen_lasting
python scripts/yearly_views.py sample_hansen_lasting yearly_hl --blind --skip sample_hansen_yearly/kohima_labelling_sheet.csv
python scripts/accuracy_district.py sample_hansen_lasting/ai_labels.csv sample_hansen_lasting/key/kohima_sample_key.csv sample_hansen_lasting/key/sample_meta.json results/hansen_lasting/accuracy_ai_labels.json
```

Rerunning the chain gives the identical sample and sheet (checked).

## Pilot: 20 × 20 km around Kohima, January 2019 to January 2024

A first run on a box centred on Kohima: results in `pilot_box_2019_2024/`, scripts `score.py`, `fetch.py`,
`inputs.py` and `run_terrax.py` in `scripts/`. Forest from NDVI ≥ 0.5; loss 864.77 ha without a minimum patch, 403.01 ha with
0.5 ha, against 412.4 ha of Hansen loss 2019–2023. With the 0.5 ha minimum the totals were close, but only 28 % of
either product's loss pixels overlapped: matching totals can hide spatial disagreement.
