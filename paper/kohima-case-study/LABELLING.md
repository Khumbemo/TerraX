# Labelling guide: reference sample for the Kohima case study

The reference labels decide the map's accuracy and the loss area with confidence intervals (Olofsson et al. 2014).
They must follow fixed rules, written here, so the paper can state them and others can repeat them.

## The map being checked

TerraX Forest loss, two-date NDVI, on `kohima_s2_20190119_red_nir.tif` (earlier) and `kohima_s2_20240118_red_nir.tif`
(later): red = band 1, NIR = band 2; forest if NDVI ≥ 0.5; loss if ΔNDVI ≤ −0.2; minimum patch 0.5 ha.

## Sample

Stratified random sample drawn by TerraX: 300 points, minimum 75 per class, so 75 in each of the four map classes.
Each point is one 10 m pixel, outlined in yellow in the labeller. The map's class is hidden while labelling.

## What to look at

Google Earth Pro, historical imagery (clock icon). For each point, paste its coordinates (shown under the labeller
map) into the search box, then compare:

- **Before:** the image closest to January 2019, from 2018 or 2019.
- **After:** the image closest to January 2024, from 2023 or 2024.

Judge the outlined pixel and its immediate surroundings, not the wider landscape.

## Classes

Forest here means trees, mostly closed canopy, over an area larger than a house plot. This follows the spirit of the
FAO definition (trees ≥ 5 m, ≥ 10 % canopy, ≥ 0.5 ha) as far as imagery allows.

| Label | Before (≈ 2019) | After (≈ 2024) |
| --- | --- | --- |
| Stable forest | Forest | Forest |
| Forest loss | Forest | Cleared, burnt, cut, built on, or jhum field (trees removed) |
| Non-forest | Not forest (field, grass, bare, built, water, young fallow) | Not forest, without a clear rise in vegetation |
| Vegetation gain | Not forest | Clearly more vegetation (regrowth, plantation, fallow closing in) |
| Can't tell | No usable image for either date, or cloud over the point | |

Rules:

- Label what the imagery shows, not what the map or the next point suggests.
- A pixel on an edge goes to the class covering most of it.
- Jhum (shifting cultivation): forest cut and burnt for cultivation counts as **forest loss**, even if it regrows later.
- Use "can't tell" sparingly; it is left out of the estimate and reduces its precision.
- Write down which points you also know on the ground (point id and what you know).

## Keep the results

Labels are kept only in your browser until you press **Compute accuracy from these labels**. Afterwards, download and send back:

1. The sample file (the download after **Create validation sample**).
2. The accuracy and area results (the table, and any download offered with it).
3. Your list of points known on the ground, if any.
