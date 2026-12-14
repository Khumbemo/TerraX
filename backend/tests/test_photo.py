"""Known-answer tests for the Space & aerial photos tool: ExG + Otsu cover and its single-class warnings."""

from __future__ import annotations

import numpy as np
import pytest
from PIL import Image
from scipy import integrate, stats

from terrax.processing.photo import SEPARATION_MIN, analyze_photo, photo_markdown

LEAF, SOIL = (60, 120, 40), (140, 110, 80)  # ExG (2G − R − B)/(R + G + B): 140/220 = 0.636 for the leaf, exactly 0 for the soil


def _png(tmp_path, arr, name="p.png"):
    path = tmp_path / name
    Image.fromarray(np.clip(arr, 0, 255).astype(np.uint8)).save(path)
    return path


def _scene(frac, n=200, noise=8.0, seed=1, a=LEAF, b=SOIL):
    rng = np.random.default_rng(seed)
    img = np.empty((n, n, 3))
    k = round(frac * n)
    img[:, :k], img[:, k:] = a, b
    return img + rng.normal(0, noise, img.shape)


def test_separation_boundary_is_two_equal_classes_two_sd_apart():
    # Two N(0,1) and N(2,1) classes in equal shares: the mixture has one peak below 2 SD apart, two above.
    f = lambda x: 0.5 * stats.norm.pdf(x) + 0.5 * stats.norm.pdf(x, 2)
    hi = integrate.quad(lambda x: x * f(x), 1, np.inf)[0] / 0.5
    var = integrate.quad(lambda x: x * x * f(x), 1, np.inf)[0] / 0.5 - hi * hi
    assert (hi - (2 - hi)) / np.sqrt(var) == pytest.approx(SEPARATION_MIN, abs=1e-3)


@pytest.mark.parametrize("frac", [0.05, 0.25, 0.5, 0.75, 0.95])
def test_mixed_scenes_are_exact_and_not_flagged(tmp_path, frac):
    p = analyze_photo(_png(tmp_path, _scene(frac)), "mixed.png")
    assert p["vegetationFraction"] == pytest.approx(frac, abs=0.005)
    assert p["coverWarning"] is None and p["separation"] > SEPARATION_MIN


def test_all_vegetation_is_flagged(tmp_path):
    p = analyze_photo(_png(tmp_path, _scene(1.0)), "leaves.png")
    assert p["vegetationFraction"] < 0.7  # Otsu still splits it: the reason for the warning
    assert "may be all vegetation" in p["coverWarning"]
    assert p["coverWarning"] in photo_markdown(p, None).split("## Method")[0]


def test_light_and_dark_leaves_are_flagged(tmp_path):
    p = analyze_photo(_png(tmp_path, _scene(0.5, a=(40, 90, 30), b=(90, 160, 60), noise=6)), "canopy.png")
    assert "may be all vegetation" in p["coverWarning"]


@pytest.mark.parametrize("second", [SOIL, (120, 120, 125)])
def test_bare_ground_is_flagged(tmp_path, second):
    p = analyze_photo(_png(tmp_path, _scene(0.5, a=SOIL, b=second, noise=6)), "ground.png")
    assert "no clear green class" in p["coverWarning"] and "near 0 %" in p["coverWarning"]


def test_one_class_of_weak_green_is_flagged(tmp_path):
    # Dry grass: one class whose colour index is a little above grey. Neither of the rules above applies; the separation does.
    rng = np.random.default_rng(3)
    img = np.empty((200, 200, 3))
    img[:] = (120, 130, 110)
    p = analyze_photo(_png(tmp_path, img + rng.normal(0, 8, img.shape)), "grass.png")
    assert p["separation"] < SEPARATION_MIN and "no clear two-class structure" in p["coverWarning"]


def test_uniform_photo_is_flagged(tmp_path):
    p = analyze_photo(_png(tmp_path, np.zeros((20, 20, 3)) + LEAF), "flat.png")
    assert p["separation"] is None and "nothing to split" in p["coverWarning"]


def test_comparison_names_the_flagged_photo(tmp_path):
    p = analyze_photo(_png(tmp_path, _scene(0.5), "a.png"), "a.png")
    q = analyze_photo(_png(tmp_path, _scene(1.0), "b.png"), "b.png")
    md = photo_markdown(p, q)
    assert f"- b.png: {q['coverWarning']}" in md and md.count("may be all vegetation") == 1
