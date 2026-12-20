# Labelling guide: reference sample for the Kohima district case study

The reference labels decide the map's accuracy and the loss area with confidence intervals (Olofsson et al. 2014).
They must follow fixed rules, written here, so the paper can state them and others can repeat them.

## What you get

- `sample/kohima_labelling_sheet.csv`: 300 points in a shuffled order. Open it in Excel, LibreOffice or Google Sheets.
- `sample/kohima_sample_points.kml`: the same points as pins. In Google Earth Pro: File → Open, choose this file.

The sheet does not show the map's class for any point, on purpose: labels must be made without knowing what the map
says. Do not open `sample/key/` until all points are labelled.

## For each point

1. In Google Earth Pro, paste the `paste_into_google_earth` value (for example `25.647587, 94.122403`) into the
   search box, or double-click the point's pin.
2. Zoom in until the area around the point is about 50–100 m across. The point stands for one 10 m square.
3. Open historical imagery (the clock icon) and look at:
   - **Before:** the image closest to January 2018, from 2017 or 2018.
   - **After:** the image closest to January 2025, from 2024 or 2025.
4. Fill in `before_image_date` and `after_image_date` with the dates Google Earth shows, then `reference_class`.
5. If you know the place on the ground, write `yes` in `known_on_ground` and what you know in `notes`.

## Classes

Write exactly one of these in `reference_class`:

| reference_class | Before (≈ 2018) | After (≈ 2025) |
| --- | --- | --- |
| Stable forest | Forest | Forest |
| Forest loss | Forest | Cleared, burnt, cut, built on, or jhum field (trees removed) |
| Non-forest | Not forest (field, grass, bare, built, water, young fallow) | Not forest, without a clear rise in vegetation |
| Vegetation gain | Not forest | Clearly more vegetation (regrowth, plantation, fallow closing in) |
| Can't tell | No usable image for either date, or cloud over the point | |

Forest here means trees, mostly closed canopy, over an area larger than a house plot. This follows the spirit of the
FAO definition (trees ≥ 5 m, ≥ 10 % canopy, ≥ 0.5 ha) as far as imagery allows.

Rules:

- Label what the imagery shows, not what you expect or what nearby points showed.
- A point on an edge goes to the class covering most of its 10 m square.
- Jhum (shifting cultivation): forest cut and burnt between the two dates counts as **Forest loss**, even if it has
  partly regrown by 2025. If you can see from the in-between images that it was cleared and regrew, say so in `notes`.
- Use "Can't tell" sparingly; those points are left out and reduce the estimate's precision.

## When you are done

Send back the filled `kohima_labelling_sheet.csv`. I then join it with the key and compute the accuracy and the
loss area with 95 % confidence intervals using TerraX's own accuracy code.
