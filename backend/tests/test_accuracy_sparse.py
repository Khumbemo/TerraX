"""Rare-class area intervals that rest on 0–2 sample points in a large stratum (processing/accuracy.py)."""

import math

import numpy as np
import pytest

from terrax.processing.accuracy import allocate, assess, sparse_omission, stratified_sample


def test_zero_count_bound_is_the_exact_one_sided_95_percent_limit():
    """With x = 0 of n, the Clopper–Pearson one-sided 95 % upper bound is 1 − 0.05^(1/n) (≈ 3/n, the rule of three)."""
    n = np.array([[50, 0], [0, 300]])
    w = np.array([0.02, 0.98])
    out = sparse_omission(n, w, 1000.0, [0.001, 0.001], ["rare", "common"])
    assert out[0]["extraShare"] == pytest.approx(0.98 * (1 - 0.05 ** (1 / 300)), rel=1e-9)
    assert out[0]["stratum"] == "common" and out[0]["count"] == 0 and out[0]["points"] == 300
    assert out[0]["suggestedPoints"] == math.ceil(-math.log(0.05) * 0.98 / 0.001)


def test_warning_marks_the_intervals_that_miss():
    """Known truth: a map whose reference class is known everywhere, sampled 300 times as Olofsson et al. (2014)
    recommend (75 points minimum per class). Where the warning is given the rare-class intervals cover the truth far
    less than 95 % of the time; where it is not, they hold."""
    rng = np.random.default_rng(1)
    u = rng.random((300, 300))
    mapc = np.select([u < 0.02, u < 0.035, u < 0.355], [1, 2, 3], 4).astype(np.uint8)
    P = np.array([[0.88, 0, 0.07, 0.05], [0, 0.73, 0.11, 0.16], [0.006, 0, 0.93, 0.064], [0.006, 0.003, 0.028, 0.963]])
    ref = np.zeros_like(mapc)
    for i in range(4):
        m = mapc == i + 1
        ref[m] = rng.choice(4, size=int(m.sum()), p=P[i] / P[i].sum()) + 1
    truth = np.array([(ref == j + 1).sum() for j in range(4)], float)
    mapped = np.array([(mapc == i + 1).sum() for i in range(4)], float)
    sizes = allocate(mapped, 640, 75)
    hits = {True: [[0, 0] for _ in range(4)], False: [[0, 0] for _ in range(4)]}
    for s in range(300):
        cm = np.zeros((4, 4), int)
        for r, c, m in stratified_sample(mapc, [1, 2, 3, 4], sizes, seed=500 + s):
            cm[m - 1, ref[r, c] - 1] += 1
        a = assess(cm, mapped, ["loss", "gain", "forest", "other"])
        for j, cl in enumerate(a["classes"]):
            h = hits[bool(cl["sparse"])][j]
            h[0] += abs(cl["area"] - truth[j]) <= cl["areaCi"]
            h[1] += 1
        assert len(a["warnings"]) == sum(bool(cl["sparse"]) for cl in a["classes"])
    assert hits[True][2][1] == hits[True][3][1] == 0  # the common classes are never flagged
    assert hits[True][1][1] > 0.8 * 300  # gain: 0.3 % omission in the 64 % stratum, seen 0–2 times in most samples
    flagged = sum(h[0] for h in hits[True][:2]) / sum(h[1] for h in hits[True][:2])
    unflagged = sum(h[0] for h in hits[False]) / sum(h[1] for h in hits[False])
    assert flagged < 0.85 and unflagged > 0.93
