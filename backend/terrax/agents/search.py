"""Finds the help pages that fit a question by what it means, not only by its words.

A small sentence model (all-MiniLM-L6-v2, Reimers & Gurevych 2019; agents/meaning/source.json) turns a text into 384
numbers so that texts with a similar meaning lie close together. Every help page is stored that way sentence by sentence,
with its title and the everyday wordings listed under "asks" in knowledge.json; a question belongs to the page that holds
its nearest text. Keywords add to that when they cover the question,
which helps with abbreviations and names, and misspelt words are first set right from the words of the help pages.

Everything runs in the API process on the CPU: no internet, no key, no AI service. It takes about 75 MB, a second or two
the first time and a few milliseconds per question after that. If the model or onnxruntime is missing, or
TERRAX_HELP_SEARCH=keywords, keywords decide alone.
"""

from __future__ import annotations

import logging
import re
import threading
import unicodedata
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING, Any

import numpy as np

from .nlp import edit_distance, token_match, tokens

if TYPE_CHECKING:
    from .assistant import Topic

log = logging.getLogger("terrax.search")

FOLDER = Path(__file__).with_name("meaning")
MODEL = FOLDER / "model.onnx"
MAX_PIECES = 256  # the length the model was trained for
#: Scores are the cosine similarity of the nearest text, plus up to KEYWORD_SHARE when a page's keywords cover the whole
#: question. From SURE on the page is given; from MAYBE on the best three are offered. Chosen on 135 practice questions
#: and 18 on other subjects.
SURE = 0.55
#: From here on the question is nearly the page's own wording; below it the answer says that the page is only the closest one.
CERTAIN = 0.8
MAYBE = 0.45
KEYWORD_SHARE = 0.3
#: Added when meaning and keywords, each on its own, put the same page first.
AGREEMENT = 0.05


def pieces(text: str, vocab: dict[str, int]) -> list[int]:
    """The model's word pieces (WordPiece of BERT uncased): lower case, no accents, punctuation apart, longest known piece first."""
    plain = "".join(c for c in unicodedata.normalize("NFD", text.lower()) if unicodedata.category(c) != "Mn")
    out = [vocab["[CLS]"]]
    for word in re.findall(r"[^\W_]+|[^\w\s]|_", plain):
        if len(out) >= MAX_PIECES:
            break
        start, found = 0, []
        while start < len(word):
            end = min(len(word), start + 30)
            while end > start and ("##" if start else "") + word[start:end] not in vocab:
                end -= 1
            if end == start:
                found = [vocab["[UNK]"]]
                break
            found.append(vocab[("##" if start else "") + word[start:end]])
            start = end
        out += found
    return [*out[: MAX_PIECES - 1], vocab["[SEP]"]]


@dataclass
class _Model:
    session: Any
    vocab: dict[str, int]

    def embed(self, texts: list[str]) -> np.ndarray:
        """One unit vector per text. One text at a time: the 8-bit model rounds a little differently in every batch, and
        a question must not score differently because a help page was added."""
        out = []
        for text in texts:
            tokens = np.array([pieces(text, self.vocab)], dtype=np.int64)
            given = {"input_ids": tokens, "attention_mask": np.ones_like(tokens), "token_type_ids": np.zeros_like(tokens)}
            mean = self.session.run(None, given)[0][0].mean(axis=0)
            out.append(mean / np.linalg.norm(mean))
        return np.array(out)


@dataclass
class _Index:
    model: _Model
    vectors: np.ndarray  # one row per text
    owner: np.ndarray  # the page each text belongs to
    words: set[str]  # every word of the texts, to set misspelt ones right


_lock = threading.Lock()
_index: _Index | None = None
_tried = False


def _load() -> _Index | None:
    from ..config import settings
    from .assistant import knowledge

    if settings().help_search == "keywords":
        return None

    try:
        import onnxruntime as ort

        options = ort.SessionOptions()
        options.intra_op_num_threads = 2
        options.enable_cpu_mem_arena = False  # gives memory back after each question
        vocab = {w: i for i, w in enumerate((FOLDER / "vocab.txt").read_text(encoding="utf-8").split("\n")) if w}
        model = _Model(ort.InferenceSession(str(MODEL), options, providers=["CPUExecutionProvider"]), vocab)
        texts, owner = [], []
        for i, t in enumerate(knowledge()[0]):
            own = page_texts(t)
            texts += own
            owner += [i] * len(own)
        return _Index(model, model.embed(texts), np.array(owner), {w for w in re.findall(r"[a-z]+", " ".join(texts).lower()) if len(w) >= 5})
    except Exception as err:  # the assistant still works, by keywords
        log.warning("help is searched by keywords only: %s: %s", type(err).__name__, err)
        return None


def _ready() -> _Index | None:
    global _index, _tried
    if not _tried:
        with _lock:
            if not _tried:
                _index = _load()
                _tried = True
    return _index


def warm_up() -> None:
    """Loads the model in the background, so that the first question does not wait for it."""
    threading.Thread(target=_ready, name="terrax-help-search", daemon=True).start()


def reset() -> None:
    global _index, _tried
    with _lock:
        _index, _tried = None, False


def page_texts(t: Topic) -> list[str]:
    """What stands for a page: its title, its everyday wordings and its sentences (with the title, for context)."""
    plain = re.sub(r"[*_`]", "", f"{t.answer}\n{t.more or ''}")
    return [t.title, *t.asks, *(f"{t.title}: {s}" for s in re.split(r"(?<=[.!?])\s+|\n+", plain) if len(s) > 25)]


def embed(texts: list[str]) -> np.ndarray:
    index = _ready()
    if index is None:
        raise RuntimeError("the search model is not available")
    return index.model.embed(texts)


def _spelling(question: str, index: _Index) -> str:
    """The question with misspelt words ("calcualte") replaced by the word of the help pages they look most like."""
    def fix(m: re.Match) -> str:
        w = m.group(0).lower()
        if len(w) < 5 or w in index.words or w in index.model.vocab:
            return m.group(0)
        near = [k for k in index.words if k[0] == w[0] and token_match(w, k) == 0.8]  # 0.8: a likely typing mistake
        return min(near, key=lambda k: (edit_distance(w, k), k)) if near else m.group(0)

    return re.sub(r"[A-Za-z]+", fix, question)


def _coverage(question: str, topic: Topic) -> float:
    """The share of the question's content words that are keywords of the page."""
    qt = tokens(question)
    known = [tok for group in topic.compiled for tok, _ in group]
    return sum(any(token_match(t, k) for k in known) for t in qt) / len(qt) if qt else 0.0


def find(question: str) -> list[tuple[Topic, float]]:
    """Every page with its score, the best first (see SURE and MAYBE)."""
    from .assistant import knowledge, score_topics

    topics = knowledge()[0]
    words = {t.id: s for t, s in score_topics(question)}
    index = _ready()
    if index is None:
        # Two points are one good keyword: enough for an answer, as before there was a search by meaning.
        scores = [(SURE + min(w, 50) / 200 if w >= 2 else MAYBE if w >= 1 else 0.0) for w in (words.get(t.id, 0.0) for t in topics)]
    else:
        near = index.vectors @ index.model.embed([_spelling(question, index)])[0]
        best = np.full(len(topics), -1.0)
        np.maximum.at(best, index.owner, near)
        scores = []
        for t, b in zip(topics, best, strict=True):
            w = words.get(t.id, 0.0)
            scores.append(float(b) + (KEYWORD_SHARE * _coverage(question, t) ** 2 * w / (w + 3) if w else 0.0))
        first = int(np.argmax(best))
        if words and topics[first].id == max(words, key=lambda k: words[k]) and words[topics[first].id] >= 3:
            scores[first] += AGREEMENT
    return sorted(zip(topics, scores, strict=True), key=lambda f: -f[1])
