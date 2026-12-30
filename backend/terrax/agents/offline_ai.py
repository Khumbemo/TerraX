"""The optional offline AI: a small language model that runs beside TerraX, without internet, account or key.

It never replaces the built-in answer. After that has been given, the model reads the help pages nearest to the question
(agents/search.py), or the report of the results on screen, and may add a few sentences in reply to the exact wording.
An answer with a number that the text does not contain is thrown away, and so is "I don't know".

The model runs in llama.cpp's server (Compose service "ai", profile "ai"; TERRAX_OFFLINE_AI_URL). TerraX downloads the
model file itself, once, from Docker's model collection on Docker Hub, and checks its SHA-256. Analyses come first: the
model is loaded only for a question, only while no analysis runs and enough memory is free; a starting analysis unloads
it (make_room), and after a few idle minutes the server lets go of it by itself.
"""

from __future__ import annotations

import hashlib
import logging
import re
import shutil
import threading
import time
from dataclasses import dataclass
from decimal import Decimal
from pathlib import Path
from typing import Any

import httpx

from ..config import settings
from . import search

log = logging.getLogger("terrax.offline_ai")

TOKEN_URL = "https://auth.docker.io/token?service=registry.docker.io&scope=repository:{repo}:pull"
BLOB_URL = "https://registry-1.docker.io/v2/{repo}/blobs/sha256:{digest}"
CHUNK = 1 << 20
MAX_TEXT = 6000  # characters of a report the model reads (its context holds 8192 tokens; digits take one each)
MAX_TOKENS = 160
LOAD_S = 120  # reading the model from a slow disk
ANSWER_S = 180

PROMPT = """You help people use TerraX, a mapping and earth-observation app. People ask in everyday words, often about their own place, their own data or a number they see.
Answer only from the text below, in at most three short sentences. Copy numbers, ranges and class names exactly as the text gives them, and check which range a number falls in.
You cannot see their files or results: if the text names a tool or setting that would answer the question, say which one and how to use it.
TerraX's tools are: Forest loss, Carbon & biomass, Canopy height, Land survey, Residential plot, Weather & climate, Satellite imagery, Radar (Sentinel-1), Water & floods, Land cover, Terrain, Space & aerial photos. Call nothing else a tool.
If the text does not help with the question, reply exactly: I don't know.

Text:
"""
REPORT_PROMPT = """You explain a TerraX result to the person who made it.
Answer only from the report below, in at most three short sentences. Copy numbers and units exactly as the report gives them; do not calculate new ones.
If the report does not answer the question, reply exactly: I don't know.

Report ({tool}):
"""


class OfflineAIError(RuntimeError):
    """A request that cannot be carried out; the message says why."""


@dataclass(frozen=True)
class Model:
    id: str
    label: str
    repo: str  # on Docker Hub
    digest: str  # SHA-256 of the file, which is also its address there
    size: int
    needs_mb: int  # memory that must be free to load it: 3340 MB were measured with 8192 tokens of context, plus some 800
    about: str


#: Only models good enough to stand under a checked answer. On 37 unseen questions about 3 answers of the 4B model were
#: partly off; of the 2B model (1.3 GB) about 9 of 39 were wrong, so it is not offered.
MODELS = {
    "qwen3.5-4b": Model("qwen3.5-4b", "Qwen3.5 4B", "ai/qwen3.5", "00fe7986ff5f6b463e62455821146049db6f9313603938a70800d1fb69ef11a4", 2_740_937_888, 4300, "An open model by Alibaba (Apache-2.0)."),
}


def models_dir() -> Path:
    return settings().models_dir


def _file(m: Model) -> Path:
    return models_dir() / f"{m.id}.gguf"


def _part(m: Model) -> Path:
    return models_dir() / f"{m.id}.part"


def _known(model_id: str) -> Model:
    if model_id not in MODELS:
        raise OfflineAIError("TerraX does not know this model.")
    return MODELS[model_id]


def present() -> list[Model]:
    """The downloaded models, the largest first."""
    return sorted((m for m in MODELS.values() if _file(m).is_file()), key=lambda m: -m.size)


# ── The AI server (llama.cpp) ────────────────────────────────────────────────


def _call(method: str, path: str, body: dict[str, Any] | None = None, timeout: float = 5.0) -> dict[str, Any]:
    # trust_env=False: the server is next door, not behind the web proxy.
    with httpx.Client(base_url=settings().offline_ai_url, timeout=httpx.Timeout(timeout, connect=2.0), trust_env=False) as c:
        r = c.request(method, path, json=body)
        r.raise_for_status()
        return r.json()


def _states(reload: bool = False) -> dict[str, str]:
    """Each model the server knows and its state (unloaded, loading, loaded, sleeping, …)."""
    listed = _call("GET", "/models?reload=1" if reload else "/models").get("data", [])
    return {m["id"]: (m.get("status") or {}).get("value", "unloaded") for m in listed}


_seen: tuple[float, bool] = (0.0, False)  # when the server was last tried, and whether it answered


def _running(max_age_s: float = 15.0) -> bool:
    global _seen
    if not settings().offline_ai_url:
        return False
    if time.monotonic() - _seen[0] > max_age_s or not _seen[0]:
        try:
            _states()
            _seen = (time.monotonic(), True)
        except (httpx.HTTPError, ValueError):
            _seen = (time.monotonic(), False)
    return _seen[1]


def reset() -> None:
    """Forgets what was seen (tests)."""
    global _seen
    _seen = (0.0, False)
    with _job_lock:
        _jobs.clear()


def ready() -> bool:
    """Whether a question could be asked: a model is downloaded and its server runs."""
    return bool(settings().offline_ai_url) and bool(present()) and _running()


def _unload(keep: str = "") -> bool:
    """Unloads every model but this one and waits until its memory is free; whether there was any."""
    busy = [i for i, s in _states().items() if s != "unloaded" and i != keep]
    for i in busy:
        _call("POST", "/models/unload", {"model": i})
    until = time.monotonic() + 15
    while busy and time.monotonic() < until and any(s != "unloaded" for i, s in _states().items() if i in busy):
        time.sleep(0.2)
    return bool(busy)


def make_room() -> None:
    """Called when an analysis starts: gives the model's memory back. Never fails, and hardly waits unless the model is in
    the middle of an answer, which its server gives ten seconds to end."""
    if not settings().offline_ai_url or not _running():
        return
    try:
        if _unload():
            log.info("offline AI unloaded to make room for an analysis")
    except (httpx.HTTPError, ValueError) as err:
        log.warning("offline AI could not be unloaded: %s", err)


# ── Memory ───────────────────────────────────────────────────────────────────


def free_memory_mb() -> int | None:
    """What the machine (or Docker's virtual machine) could still give, MB; None where the system does not say."""
    try:
        for line in Path("/proc/meminfo").read_text().splitlines():
            if line.startswith("MemAvailable:"):
                return int(line.split()[1]) // 1024
    except (OSError, ValueError, IndexError):
        pass
    return None


def job_running() -> bool:
    from sqlalchemy import select

    from .. import db, storage

    with db.connect() as c:
        return c.execute(select(db.jobs.c.id).where(db.jobs.c.state == "running", db.jobs.c.updated > time.time() - storage.STALE_S).limit(1)).first() is not None


# ── Answers ──────────────────────────────────────────────────────────────────

_one_at_a_time = threading.Lock()


def _numbers(text: str) -> list[Decimal]:
    text = re.sub(r"(?m)^\s*\d+[.)]\s", " ", text)  # "1. Open the tool": a list, not a value
    out = []
    for raw in re.findall(r"\d+(?:,\d{3})+(?!\d)(?:\.\d+)?|\d+(?:\.\d+)?", text):
        out.append(Decimal(raw.replace(",", "")))
    return out


def numbers_are_from(text: str, source: str) -> bool:
    """Whether every number of the text stands in the source, as it is there or rounded. Signs are not compared, because
    a dash between two numbers looks the same."""
    known = _numbers(source)
    for n in _numbers(text):
        places = max(0, -int(n.as_tuple().exponent))
        if not any(round(k, places) == n for k in known):
            return False
    return True


def _plain(text: str) -> str:
    return re.sub(r"[*_`]", "", text)


def _pages(question: str) -> str:
    found = search.find(question)
    if not found or found[0][1] < search.MAYBE:
        return ""
    return "\n\n".join(f"{t.title}\n{_plain(t.answer)}{' ' + _plain(t.more) if t.more else ''}" for t, _ in found[:3])


def _shorten(report: str) -> str:
    """The report without its long lists: each table keeps its first rows, and the whole at most MAX_TEXT characters."""
    out, rows = [], 0
    for line in report.splitlines():
        rows = rows + 1 if line.lstrip().startswith("|") else 0
        if rows <= 22:
            out.append(line)
    return _plain("\n".join(out))[:MAX_TEXT]


def can_help(question: str, results: bool) -> bool:
    """Whether the model would get something to read for this question."""
    return results or search.find(question)[0][1] >= search.MAYBE


def _choose() -> tuple[Model | None, str]:
    """The model to ask: the largest one that fits now (a loaded one has its memory); else the reason why none can answer."""
    states = _states()
    models = present()
    if any(m.id not in states for m in models):
        states = _states(reload=True)
    models = [m for m in models if m.id in states]
    if job_running():
        return None, "An analysis is running and needs the memory; the offline AI answers again after it."
    free = free_memory_mb()
    given_back = sum(m.needs_mb for m in models if states[m.id] == "loaded")
    for m in models:
        if free is None or states[m.id] == "loaded" or free + given_back >= m.needs_mb:
            return m, ""
    if not models:
        return None, "The AI server does not see the downloaded model."
    return None, f"There is not enough free memory for the offline AI now ({(free or 0) / 1024:.1f} GB free, {models[-1].needs_mb / 1024:.1f} GB needed)."


def _load(m: Model) -> None:
    states = _states()
    if states.get(m.id) == "loaded":
        return
    _unload(keep=m.id)
    if states.get(m.id) != "loading":
        _call("POST", "/models/load", {"model": m.id}, timeout=30)
    until = time.monotonic() + LOAD_S
    while (state := _states().get(m.id)) != "loaded":
        if state == "unloaded" or time.monotonic() > until:  # it failed, or an analysis took the memory
            raise OfflineAIError("The offline AI could not start.")
        time.sleep(0.3)


def answer(question: str, report: str | None = None, tool: str = "") -> dict[str, Any]:
    """{"text", "model", "reason"}: the model's addition, or no text and why."""
    none: dict[str, Any] = {"text": None, "model": None, "reason": ""}
    source = _shorten(report) if report else _pages(question)
    if not source:
        return {**none, "reason": "No help page is near this question."}
    if not ready():
        return {**none, "reason": "The offline AI is not set up."}
    if not _one_at_a_time.acquire(timeout=ANSWER_S):
        return {**none, "reason": "The offline AI is busy."}
    try:
        m, why = _choose()
        if m is None:
            return {**none, "reason": why}
        _load(m)
        system = (REPORT_PROMPT.format(tool=tool or "result") if report else PROMPT) + source
        body = {"model": m.id, "messages": [{"role": "system", "content": system}, {"role": "user", "content": question[:1000]}],
                "temperature": 0, "seed": 0, "max_tokens": MAX_TOKENS, "chat_template_kwargs": {"enable_thinking": False}}
        choice = _call("POST", "/v1/chat/completions", body, timeout=ANSWER_S)["choices"][0]
        text = (choice["message"].get("content") or "").strip()
        if choice.get("finish_reason") == "length":  # cut off: keep the whole sentences
            text = text[: max(text.rfind(c) for c in ".!?") + 1]
        if not text or re.search(r"\bI (do not|don.?t) know\b", text, re.I):
            return {**none, "reason": "The offline AI found no answer in the text."}
        if not numbers_are_from(text, f"{source}\n{question}"):
            log.info("offline AI answer dropped: a number is not in the text")
            return {**none, "reason": "The offline AI's answer had a number that is not in the text, so it was dropped."}
        return {"text": text, "model": m.label, "reason": ""}
    except (httpx.HTTPError, OfflineAIError, ValueError, KeyError, IndexError) as err:
        log.warning("offline AI: %s: %s", type(err).__name__, err)
        return {**none, "reason": "The offline AI stopped before it had an answer."}
    finally:
        _one_at_a_time.release()


# ── Getting and removing models ──────────────────────────────────────────────

_job_lock = threading.Lock()
_jobs: dict[str, dict[str, Any]] = {}  # model id → {"state": "downloading" | "failed", "done", "error"}


def _model_status(m: Model) -> dict[str, Any]:
    out: dict[str, Any] = {"id": m.id, "label": m.label, "about": m.about, "bytes": m.size, "needsMb": m.needs_mb, "done": 0}
    with _job_lock:
        job = dict(_jobs.get(m.id, {}))
    if job.get("state") == "downloading":
        return {**out, "state": "downloading", "done": job["done"]}
    if job.get("error"):
        out["error"] = job["error"]
    if _file(m).is_file():
        return {**out, "state": "ready", "done": m.size}
    if _part(m).is_file() and (have := _part(m).stat().st_size):
        return {**out, "state": "incomplete", "done": have}
    return {**out, "state": "missing"}


def status() -> dict[str, Any]:
    """The server ("off": not part of this TerraX, "stopped" or "running"), every model, and the free memory."""
    server = "off" if not settings().offline_ai_url else "running" if _running(max_age_s=3) else "stopped"
    return {"server": server, "models": [_model_status(m) for m in MODELS.values()], "freeMemoryMb": free_memory_mb()}


def start_download(model_id: str) -> dict[str, Any]:
    """Starts (or resumes) a download in the background; returns the status at once."""
    m = _known(model_id)
    folder = models_dir()
    try:
        folder.mkdir(parents=True, exist_ok=True)
        have = _part(m).stat().st_size if _part(m).is_file() else 0
        free = shutil.disk_usage(folder).free
    except OSError as err:
        raise OfflineAIError(f"The folder for the model cannot be used: {err}") from err
    if _file(m).is_file():
        return status()
    if free < (m.size - have) * 1.05:
        raise OfflineAIError(f"Not enough free disk space: {(m.size - have) / 1e9:.1f} GB needed, {free / 1e9:.1f} GB free.")
    with _job_lock:
        started = _jobs.get(m.id, {}).get("state") == "downloading"
        if not started:
            _jobs[m.id] = {"state": "downloading", "done": have, "error": ""}
    if not started:
        threading.Thread(target=_download, args=(m,), name=f"offline-ai-{m.id}", daemon=True).start()
    return status()


def _download(m: Model) -> None:
    part, error = _part(m), ""
    try:
        digest = hashlib.sha256()
        have = 0
        if part.is_file():
            with part.open("rb") as f:
                while chunk := f.read(CHUNK):
                    digest.update(chunk)
                    have += len(chunk)
        with httpx.Client(timeout=60, follow_redirects=True) as c:
            r = c.get(TOKEN_URL.format(repo=m.repo))
            r.raise_for_status()
            headers = {"Authorization": f"Bearer {r.json()['token']}"}
            if have:
                headers["Range"] = f"bytes={have}-"
            with c.stream("GET", BLOB_URL.format(repo=m.repo, digest=m.digest), headers=headers) as r:
                r.raise_for_status()
                if have and r.status_code != 206:  # the whole file again
                    digest, have = hashlib.sha256(), 0
                with part.open("ab" if have else "wb") as f:
                    for chunk in r.iter_bytes():  # as it arrives, so that nothing is lost when it stops
                        f.write(chunk)
                        digest.update(chunk)
                        have += len(chunk)
                        with _job_lock:
                            _jobs[m.id]["done"] = have
        if have < m.size:
            raise OfflineAIError("the connection ended early")
        if digest.hexdigest() != m.digest:
            part.unlink()
            error = "What was downloaded is not the file TerraX expects, so it was deleted. Try again."
        else:
            part.replace(_file(m))
            if _running(max_age_s=0):
                _states(reload=True)
    except Exception as err:  # shown in Settings; starting again resumes
        log.warning("offline AI download: %s: %s", type(err).__name__, err)
        error = "The download stopped: " + (str(err) or type(err).__name__) + ". Start it again to go on where it stopped."
    with _job_lock:
        if error:
            _jobs[m.id] = {"state": "failed", "done": 0, "error": error}
        else:
            _jobs.pop(m.id, None)


def remove(model_id: str) -> dict[str, Any]:
    m = _known(model_id)
    with _job_lock:
        if _jobs.get(m.id, {}).get("state") == "downloading":
            raise OfflineAIError("Wait until the download has finished.")
        _jobs.pop(m.id, None)
    if _running(max_age_s=0):
        try:
            if _states().get(m.id, "unloaded") != "unloaded":
                _unload()
        except (httpx.HTTPError, ValueError) as err:
            log.warning("offline AI could not be unloaded: %s", err)
    _file(m).unlink(missing_ok=True)
    _part(m).unlink(missing_ok=True)
    return status()
