"""Finding the right help page by meaning (agents/search.py), without internet and without an AI service."""

import json
import os
import re
import subprocess
import sys
import threading
from pathlib import Path

import numpy as np
import pytest

from terrax.agents import assistant, search

from .test_agents import Bot


def test_words_are_cut_into_the_pieces_the_model_knows():
    vocab = {"[UNK]": 100, "[CLS]": 101, "[SEP]": 102, "hello": 1, "un": 2, "##aff": 3, "##able": 4, ",": 5, "cafe": 6}
    assert search.pieces("Hello, unaffable CAFÉ zzz", vocab) == [101, 1, 5, 2, 3, 4, 6, 100, 102]
    assert len(search.pieces("hello " * 1000, vocab)) == search.MAX_PIECES


def test_sentences_with_the_same_meaning_are_close():
    a, b, c = search.embed(["a man is eating food", "someone eats a meal", "the stock market fell"])
    assert a @ b > 0.5 > a @ c
    assert np.allclose(np.linalg.norm([a, b, c], axis=1), 1, atol=1e-5)
    # A sentence means the same whatever else is embedded with it.
    assert np.allclose(search.embed(["a man is eating food"])[0], a)


@pytest.mark.parametrize("q,topic", [
    ("my neighbour's new wall seems to stand on my side", "encroachment"), ("could a fire spread because everything is so parched", "ndmi"),
    ("the picture is hidden by white stuff in the sky", "cloudmask"), ("how much heavier would the timber be for oak", "wooddensity"),
    ("where can i find what i saved yesterday as a pdf", "reports"), ("was last summer unusually dry", "spi"), ("which direction does this mountain side look", "terrain"),
    ("i want to see the river network of my district", "hydrology"), ("ping me once new cutting starts", "monitoring"),
])
def test_everyday_words_find_the_page(q, topic):
    found = search.find(q)
    assert topic in [t.id for t, _ in found[:3]], [(t.id, round(s, 2)) for t, s in found[:4]]
    assert found == sorted(found, key=lambda f: -f[1])


@pytest.mark.parametrize("q", ["who won the football match", "tell me a joke", "what should i cook tonight", "write a poem about the sea", "how do i fix my car engine"])
def test_other_subjects_get_no_page(q):
    r = Bot().ask(q)
    assert "topic" not in r and r["sure"] is False


def test_typing_mistakes_are_set_right_but_names_are_kept():
    index = search._ready()
    assert search._spelling("how do i calcualte the slpoe of my vilage near Kohima", index) == "how do i calculate the slope of my village near Kohima"


def test_the_assistant_answers_by_meaning_and_says_when_it_is_not_certain():
    r = Bot().ask("did someone build over my property line")
    assert r["topic"] == "encroachment" and r["sure"] is True  # nearly the wording listed with the page
    assert "Closest help page" not in r["text"]
    likely = Bot().ask("is my neighbour taking some of my garden")
    assert likely["sure"] is False and likely["text"].startswith("_Closest help page: ") and len(likely["suggestions"]) >= 2
    maybe = Bot().ask("how tall is Mount Everest?")
    assert "Did you mean" in maybe["text"] and len(maybe["suggestions"]) == 3 and maybe["sure"] is False


def test_without_the_model_file_the_words_still_find_pages(monkeypatch):
    monkeypatch.setattr(search, "MODEL", Path("/nowhere/model.onnx"))
    search.reset()
    try:
        assert search.find("what is ndvi")[0][0].id == "ndvi"
        assert Bot().ask("how do i calcualte forest los")["topic"] == "forest"
        assert "topic" not in Bot().ask("asdfgh")
    finally:
        monkeypatch.undo()
        search.reset()


def test_the_model_can_be_left_out_to_save_memory(monkeypatch):
    monkeypatch.setenv("TERRAX_HELP_SEARCH", "keywords")
    search.reset()
    try:
        assert search.find("what is ndvi")[0][0].id == "ndvi" and search._index is None
    finally:
        monkeypatch.undo()
        search.reset()


def test_many_questions_at_once_load_the_model_once(monkeypatch):
    search.reset()
    loads = []
    real = search._load
    monkeypatch.setattr(search, "_load", lambda: loads.append(1) or real())
    ts = [threading.Thread(target=search.find, args=("what is ndvi",)) for _ in range(6)]
    [t.start() for t in ts]
    [t.join() for t in ts]
    assert len(loads) == 1


def test_every_page_has_everyday_wordings_and_no_two_pages_share_one():
    asks = [a.lower() for t in assistant.knowledge()[0] for a in t.asks]
    assert len(asks) == len(set(asks)) and all(len(t.asks) >= 3 for t in assistant.knowledge()[0])
    assert not [a for a in asks if re.search(r"\s{2}|^\s|\s$", a)]


def test_each_wording_finds_its_own_page():
    wrong = [(a, t.id, search.find(a)[0][0].id) for t in assistant.knowledge()[0] for a in t.asks if search.find(a)[0][0].id != t.id]
    assert not wrong


def test_the_model_file_is_the_one_whose_source_and_licence_are_recorded():
    import hashlib

    source = json.loads((search.FOLDER / "source.json").read_text(encoding="utf-8"))
    assert source["licence"] == "Apache-2.0"
    for name, digest in source["sha256"].items():
        assert hashlib.sha256((search.FOLDER / name).read_bytes()).hexdigest() == digest, name


def test_the_server_starts_and_loads_the_search_in_the_background(tmp_path):
    code = "import time; import terrax.api.main; from terrax.agents import search\nfor _ in range(200):\n  if search._tried: break\n  time.sleep(.1)\nassert search._index is not None"
    env = {**os.environ, "TERRAX_EAGER": "0", "TERRAX_STORAGE": str(tmp_path), "DATABASE_URL": f"sqlite:///{tmp_path}/t.db"}
    env.pop("REDIS_URL", None)
    done = subprocess.run([sys.executable, "-c", code], check=False, env=env, cwd=Path(__file__).parents[1], capture_output=True, text=True, timeout=120)
    assert done.returncode == 0, done.stderr[-2000:]
