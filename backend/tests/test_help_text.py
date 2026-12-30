"""The checked help text (agents/knowledge.json): in step with what TerraX does, and complete."""

import json
import re
from pathlib import Path

import pytest

from terrax.agents import assistant, prompts

from .test_agents import Bot

TEXT = json.dumps([[t.answer, t.more or ""] for t in assistant.knowledge()[0]], ensure_ascii=False)


def test_no_topic_tells_what_terrax_no_longer_does():
    assert "save as .xlsx" not in TEXT  # .xls files open since terrax/processing/table.py reads them
    for text in (TEXT, prompts.APP_GUIDE):
        assert "27 %" not in text and "pixel edges" not in text  # perimeters are Cauchy–Crofton estimates


@pytest.mark.parametrize("title", ["Forest loss", "Carbon & biomass", "Land survey", "Residential plot", "Weather & climate", "Satellite imagery",
                                   "Land cover", "Radar (Sentinel-1)", "Water & floods", "Canopy height", "Terrain", "Space & aerial photos"])
def test_every_tool_has_a_topic_that_says_where_it_is(title):
    assert f"Tools → {title}" in TEXT


@pytest.mark.parametrize("q,topic", [
    ("how do i use the radar tool", "radar"), ("search sentinel-1 scenes", "radar"), ("map a flood", "floods"), ("how tall are the trees from lidar", "canopy"),
    ("how accurate is my map, can i validate it", "validation"), ("co2 emissions from the lost forest", "emissions"),
    ("email me when new forest loss happens", "monitoring"), ("save my work as a project", "projects"), ("compare two results with a slider", "layers"),
    ("when did the disturbance happen", "disturbance"), ("does it work on my phone", "phone"), ("does the chat work without internet", "ai"),
])
def test_new_topics_are_found(q, topic):
    assert Bot().ask(q).get("topic") == topic


def test_every_suggestion_leads_to_an_answer():
    topics, starter = assistant.knowledge()
    for q in {s for t in topics for s in t.suggestions or []} | set(starter):
        r = Bot().ask(q)
        assert "didn’t catch" not in r["text"] and "not completely sure" not in r["text"], q


def test_help_never_asks_for_a_key():
    """The assistant works without a key; one is only ever mentioned as an option in the topic about AI."""
    for q in ("hi", "who are you", "what can you do", "you are dumb", "asdfgh", "qwerty zxcvb"):
        assert "key" not in Bot().ask(q)["text"].lower(), q
    for t in assistant.knowledge()[0]:
        if t.id not in ("ai", "privacy"):
            assert not re.search(r"API key|AI key", t.answer + (t.more or "")), t.id
    assert "No key is needed" in assistant.topic_by_id("ai").answer


def test_the_water_screen_agrees():
    tool = Path(__file__).parents[2] / "frontend/packages/tool-water/src/WaterTool.tsx"
    assert "27 %" not in tool.read_text(encoding="utf-8") and "pixel edges" not in tool.read_text(encoding="utf-8")
