"""The district runs: (forest map, TerraX forestMap settings, output folder); hansen-yearly and hansen-lasting add the
January images in between."""

BASELINES = {
    "worldcover": ("inputs/kohima_worldcover_2020_v100.tif", {"kind": "classes", "classes": [10], "minHa": 0.5}, "out_district"),
    "hansen": ("inputs/kohima_hansen_cover2000_minus_loss2001_2017.tif", {"kind": "cover", "minCover": 30, "minHa": 0.5}, "out_district_hansen"),
    "hansen-yearly": ("inputs/kohima_hansen_cover2000_minus_loss2001_2017.tif", {"kind": "cover", "minCover": 30, "minHa": 0.5}, "out_district_hansen_yearly"),
    "hansen-lasting": ("inputs/kohima_hansen_cover2000_minus_loss2001_2017.tif", {"kind": "cover", "minCover": 30, "minHa": 0.5}, "out_district_hansen_lasting"),
}
#: January images between the two dates (fetch_yearly.py, inputs_district.py), for yearly loss.
YEARLY = [f"inputs/kohima_district_s2_{d}_red_nir.tif" for d in ("20190124", "20200114", "20210103", "20220108", "20230103", "20240123")]
#: Which runs use the yearly images in between.
WITH_YEARLY = {"hansen-yearly", "hansen-lasting"}
#: Extra Forest loss settings per run: hansen-yearly counts every drop (as when it was run, before TerraX#106);
#: hansen-lasting counts a drop only if it lasts to the next image (TerraX#106).
EXTRA = {"hansen-yearly": {"lastingDrops": False}, "hansen-lasting": {"lastingDrops": True}}
SAMPLE_DIRS = {"worldcover": "sample", "hansen": "sample_hansen", "hansen-yearly": "sample_hansen_yearly", "hansen-lasting": "sample_hansen_lasting"}
