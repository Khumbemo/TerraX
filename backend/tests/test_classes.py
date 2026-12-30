"""Questions with a number on a scale TerraX knows (agents/classes.py): the class comes from the tools' own tables."""

import pytest

from terrax.agents import classes

from .test_agents import Bot


@pytest.mark.parametrize("q,words", [
    ("is a slope of 18 degrees steep?", "**steep** (15–30°)"),
    ("slope 15°", "**steep** (15–30°)"),
    ("my hill has a 14.9 degree slope", "**moderate** (5–15°)"),
    ("is 25 degrees too steep to build on", "**steep** (15–30°)"),
    ("a 100 % slope", "**extreme** (≥ 45°)"),  # atan(1) = 45°
    ("it rained 80 mm today, is that heavy", "**heavy** (64.5–115.5 mm)"),
    ("rainfall of 115.6 mm in 24 hours", "**very heavy** (115.6–204.4 mm)"),
    ("12 cm of rain in one day", "**very heavy** (115.6–204.4 mm)"),
    ("is 2.4 mm a rainy day", "**very light** (0.1–2.4 mm)"),
    ("what does SPI -1.7 mean", "**severely dry**"),
    ("SPI-3 of -1.0", "**moderately dry**"),
    ("spi 0.4", "**near normal**"),
    ("SPI-12 value is 2.1", "**extremely wet**"),
    ("spi is minus 2", "**extremely dry**"),
    ("spi of −1.7", "**severely dry**"),
    ("dNBR 0.44", "**moderate-high severity** (0.44 to 0.66)"),
    ("what is a dnbr of 0.3", "**moderate-low severity** (0.27 to 0.44)"),
    ("dNBR of 700", "**high severity** (≥ 0.66)"),  # USGS files hold dNBR × 1000
    ("kp 6", "**G2 moderate storm**"),
    ("is a k-index of 2 dangerous", "**quiet**"),
    ("ndvi 0.72", "**dense** (≥ 0.6)"),
    ("my NDVI is 0.35, is that good", "**sparse to moderate** (0.2–0.4)"),
    ("evi of 0.35", "**moderate** (0.2–0.4)"),
    ("soil moisture 0.08", "**very dry** (< 0.10 m³/m³)"),
    ("soil moisture of 35%", "**moist** (0.30–0.40)"),
    ("hypsometric integral 0.7", "**youthful**"),
    ("hypsometric integral of 0.45", "**mature**"),
    ("ndvi 0,45", "**moderate to dense** (0.4–0.6)"),
    ("kp7", "**G3 strong storm**"),
    ("p = 0.03", "**significant**"),
    ("the p value is 0.2", "**not significant**"),
    ("p-value 0.05", "**not significant**"),  # TerraX: p < 0.05
])
def test_a_number_is_classed_by_the_tools_own_table(q, words):
    r = classes.answer(q)
    assert r is not None, q
    assert words in r[0]


@pytest.mark.parametrize("q", [
    "what is ndvi", "convert 18 acres to hectares", "ndvi dropped by 0.2", "forest loss threshold 0.2 ndvi", "compare ndvi of 2019 and 2023", "spi 3", "what is SPI-6",
    "ndvi from 0.3 to 0.6", "slope between 5 and 15 degrees", "how much rain falls in kohima", "sentinel-2 ndvi", "top 10 rainy days", "rain in 2023", "my plot is 12 ha",
    "upload 3 images", "what p means", "2 dates of soil moisture", "is 25 degrees hot", "slope threshold 30", "average slope of 5 plots", "rain for 10 days", "rain since 1990",
    "what slope is too steep?", "hypsometric integral", "kp index last 24 hours", "photo 4", "temperature rose 2 degrees on the slope", "1 in 3 slope", "ndvi of the 7 plots",
    "slope of the trend is 0.5", "the slope is 0.03 per year", "what is evi 2", "ndvi for 2020", "slope class 3", "30 percent of the slope is forest", "dem 30 slope",
])
def test_other_questions_are_left_alone(q):
    assert classes.answer(q) is None


def test_impossible_values_are_called_impossible():
    assert "between −1 and 1" in classes.answer("ndvi of 4500")[0] and "0.45" in classes.answer("ndvi of 4500")[0]
    assert "0 to 9" in classes.answer("kp of 12")[0]
    assert "between 0 and 1" in classes.answer("hypsometric integral of 1.4")[0]


def test_monthly_rain_gets_no_daily_class():
    for q in ("300 mm of rain in a month", "annual rainfall of 2000 mm", "50 mm of rain in an hour", "rain of 120 mm per week"):
        text = classes.answer(q)[0]
        assert "24-hour" in text and "heavy" not in text and "light" not in text and "moderate" not in text, q


def test_the_assistant_gives_the_class_first_and_the_help_text_under_it():
    r = Bot().ask("is a slope of 18 degrees steep?")
    assert r["text"].startswith("A slope of 18°") and "descriptive" in r["text"] and r["topic"] == "slopeclass"
    assert r["sure"] is True


def test_a_class_answer_also_works_beside_results():
    results = {"toolName": "Terrain", "name": "dem.tif", "markdown": "## Results\n\n| Measure | Value |\n|---|---|\n| Mean slope | 22° |"}
    from .test_agents import ctx
    assert "**steep**" in Bot("results").ask("is a slope of 18 degrees steep", ctx(results=results))["text"]
    assert "22°" in Bot("results").ask("what is the mean slope", ctx(results=results))["text"]
