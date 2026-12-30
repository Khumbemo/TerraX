"""The optional offline AI (agents/offline_ai.py), against stand-ins for its server (llama.cpp) and for Docker Hub."""

import hashlib
import json
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from types import SimpleNamespace

import pytest

from terrax import tasks
from terrax.agents import offline_ai as ai

MODEL_BYTES = b"GGUF" + bytes(range(256)) * 2000
DIGEST = hashlib.sha256(MODEL_BYTES).hexdigest()


def serve(handler):
    server = ThreadingHTTPServer(("127.0.0.1", 0), handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return server, f"http://127.0.0.1:{server.server_port}"


@pytest.fixture()
def box(monkeypatch, tmp_path):
    """A running AI server with nothing in it, enough memory, and a Docker Hub with one small 'model'."""
    b = SimpleNamespace(loaded=False, answer="Use Tools → Land survey.", asked=[], ranges=[], cut=0, bytes=MODEL_BYTES, slow=0.0, unloads=0)

    class Llama(BaseHTTPRequestHandler):
        def _send(self, body, code=200):
            data = json.dumps(body).encode()
            self.send_response(code)
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

        def do_GET(self):
            self._send({"data": [{"id": p.stem, "status": {"value": "loaded" if b.loaded else "unloaded"}} for p in ai.models_dir().glob("*.gguf")]})

        def do_POST(self):
            body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            if self.path == "/models/load":
                b.loaded = True
                return self._send({"success": True})
            if self.path == "/models/unload":
                b.loaded = False
                b.unloads += 1
                return self._send({"success": True})
            b.asked.append(body)
            time.sleep(b.slow)
            if not b.loaded:
                return self._send({"error": {"message": "model is not loaded"}}, 400)
            self._send({"choices": [{"message": {"content": b.answer}}]})

        def log_message(self, *a): pass

    class Hub(BaseHTTPRequestHandler):
        def do_GET(self):
            if self.path.startswith("/token"):
                data = b'{"token": "t0ken"}'
                self.send_response(200)
            else:
                assert self.headers["Authorization"] == "Bearer t0ken" and self.path == f"/v2/ai/test/blobs/sha256:{DIGEST}"
                r = self.headers.get("Range")
                b.ranges.append(r)
                start = int(r[6:-1]) if r else 0
                data = b.bytes[start:]
                self.send_response(206 if r else 200)
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data[: b.cut] if b.cut and not self.path.startswith("/token") else data)

        def log_message(self, *a): pass

    llama, url = serve(Llama)
    hub, hub_url = serve(Hub)
    monkeypatch.setenv("TERRAX_OFFLINE_AI_URL", url)
    monkeypatch.setenv("TERRAX_MODELS", str(tmp_path / "models"))
    monkeypatch.setattr(ai, "MODELS", {"tiny": ai.Model("tiny", "Tiny", "ai/test", DIGEST, len(MODEL_BYTES), 100, "for tests"),
                                       "large": ai.Model("large", "Large", "ai/test", "0" * 64, 10**7, 200, "for tests")})
    monkeypatch.setattr(ai, "TOKEN_URL", hub_url + "/token?repo={repo}")
    monkeypatch.setattr(ai, "BLOB_URL", hub_url + "/v2/{repo}/blobs/sha256:{digest}")
    b.free = 8000
    monkeypatch.setattr(ai, "free_memory_mb", lambda: b.free)
    b.jobs = False
    monkeypatch.setattr(ai, "job_running", lambda: b.jobs)
    ai.reset()
    b.url = url
    b.stop = lambda: (llama.shutdown(), llama.server_close())
    yield b
    ai.reset()
    llama.shutdown()
    hub.shutdown()


def install(name="tiny"):
    ai.models_dir().mkdir(parents=True, exist_ok=True)
    (ai.models_dir() / f"{name}.gguf").write_bytes(MODEL_BYTES)
    ai.reset()


def wait_for(state, name="tiny"):
    for _ in range(200):
        m = next(m for m in ai.status()["models"] if m["id"] == name)
        if m["state"] == state:
            return m
        time.sleep(0.02)
    raise AssertionError(m)


# ── Getting a model ──────────────────────────────────────────────────────────


def test_a_model_is_downloaded_checked_and_ready(box):
    assert ai.status()["server"] == "running" and not ai.ready()
    assert ai.start_download("tiny")["server"] == "running"
    m = wait_for("ready")
    assert m["bytes"] == len(MODEL_BYTES)
    assert (ai.models_dir() / "tiny.gguf").read_bytes() == MODEL_BYTES
    assert ai.ready() and [p.name for p in ai.models_dir().iterdir()] == ["tiny.gguf"]


def test_an_interrupted_download_goes_on_where_it_stopped(box):
    box.cut = 100_000
    ai.start_download("tiny")
    m = wait_for("incomplete")
    assert "stopped" in m["error"] and m["done"] == 100_000 and not ai.ready()
    box.cut = 0
    ai.start_download("tiny")
    wait_for("ready")
    assert box.ranges == [None, "bytes=100000-"]
    assert (ai.models_dir() / "tiny.gguf").read_bytes() == MODEL_BYTES


def test_a_wrong_file_is_thrown_away(box):
    box.bytes = MODEL_BYTES[:-1] + b"?"
    ai.start_download("tiny")
    m = wait_for("missing")
    assert "not the file" in m["error"] and not list(ai.models_dir().iterdir())


def test_too_little_disk_space_is_said_before_the_download(box, monkeypatch):
    monkeypatch.setattr(ai.shutil, "disk_usage", lambda p: SimpleNamespace(free=1000))
    with pytest.raises(ai.OfflineAIError, match="free disk space"):
        ai.start_download("tiny")
    assert not box.ranges


def test_a_model_can_be_removed(box):
    install()
    box.loaded = True
    ai.remove("tiny")
    assert not ai.ready() and box.unloads == 1 and wait_for("missing")
    with pytest.raises(ai.OfflineAIError):
        ai.remove("../../etc/passwd")


# ── Answers ──────────────────────────────────────────────────────────────────


def test_it_answers_from_the_help_pages_only(box):
    install()
    r = ai.answer("how big is my field")
    assert r["text"] == box.answer and r["model"] == "Tiny"
    system, user = box.asked[0]["messages"]
    assert "Measure a plot" in system["content"] or "acres" in system["content"]
    assert user == {"role": "user", "content": "how big is my field"}
    assert box.asked[0]["temperature"] == 0 and "**" not in system["content"]


def test_beside_results_it_reads_the_report(box):
    install()
    box.answer = "Loss was 12.3 ha."
    r = ai.answer("so how bad is it", report="| Loss | 12.34 ha |\n" + "| x | 1 |\n" * 5000, tool="Forest loss")
    assert r["text"] == "Loss was 12.3 ha."
    system = box.asked[0]["messages"][0]["content"]
    assert "12.34 ha" in system and len(system) < ai.MAX_TEXT + 2500


@pytest.mark.parametrize("text", ["I don't know.", "I don’t know", "  ", "Loss was 99.9 ha.", "The text does not say. I don't know."])
def test_no_answer_rather_than_a_made_up_one(box, text):
    install()
    box.answer = text
    assert ai.answer("so how bad is it", report="| Loss | 12.34 ha |", tool="Forest loss")["text"] is None


@pytest.mark.parametrize("text,source,ok", [
    ("Loss is 1,234 ha.", "1234.4 ha", True), ("About 12 %", "11.6 %", True), ("About 12 %", "12.6 %", False), ("0.4 to 0.6", "0.4–0.6", True),
    ("1. Open the tool\n2. Press Run", "Open the tool and press Run", True), ("Sentinel-2 has 13 bands", "Sentinel-2", False), ("-5 °C", "−5 °C", True), ("no numbers", "", True),
    ("5 ha", "0.5 ha", False), ("Use NDVI above 0.40.", "0.4", True), ("3 images", "three images", False),
])
def test_every_number_must_be_in_the_text(text, source, ok):
    assert ai.numbers_are_from(text, source) is ok


def test_only_questions_near_a_help_page_are_asked(box):
    install()
    assert ai.answer("write me a poem about the sea")["text"] is None and not box.asked


# ── Memory: analyses come first ──────────────────────────────────────────────


def test_it_does_not_load_while_an_analysis_runs_or_without_memory(box):
    install()
    box.jobs = True
    r = ai.answer("how big is my field")
    assert r["text"] is None and "analysis" in r["reason"] and not box.loaded
    box.jobs, box.free = False, 50
    r = ai.answer("how big is my field")
    assert r["text"] is None and "memory" in r["reason"] and not box.loaded
    box.loaded = True  # its memory is taken already
    assert ai.answer("how big is my field")["text"]


def test_the_larger_model_answers_when_it_fits(box):
    install("tiny")
    install("large")
    box.free = 250
    assert ai.answer("how big is my field")["model"] == "Large"
    box.loaded, box.free = False, 150
    assert ai.answer("how big is my field")["model"] == "Tiny"
    box.loaded, box.free = True, 100  # what the loaded one holds comes back when it makes way
    assert ai.answer("how big is my field")["model"] == "Large"


def test_an_analysis_takes_the_memory_back_first(box, monkeypatch):
    install()
    box.loaded = True
    seen = []
    monkeypatch.setattr(tasks, "_run", lambda job_id: seen.append(box.loaded) or {"id": job_id})
    monkeypatch.setattr(tasks.storage, "has_ended", lambda j: None)
    monkeypatch.setattr(tasks.storage, "stop_requested", lambda j: False)
    monkeypatch.setattr(tasks.storage, "fetch_job", lambda j: None)
    tasks.run_job("a" * 32)
    assert seen == [False] and box.unloads == 1


def test_an_answer_cut_off_by_an_analysis_is_just_missing(box):
    install()
    box.slow = 0.4
    out = []
    t = threading.Thread(target=lambda: out.append(ai.answer("how big is my field")))
    t.start()
    time.sleep(0.2)
    ai.make_room()
    t.join()
    assert out[0]["text"] is None and out[0]["reason"]


def test_without_an_ai_server_nothing_waits_or_fails(box, monkeypatch):
    install()
    box.stop()
    ai.reset()
    t = time.time()
    ai.make_room()
    assert ai.status()["server"] == "stopped" and not ai.ready() and ai.answer("how big is my field")["text"] is None
    monkeypatch.delenv("TERRAX_OFFLINE_AI_URL")
    ai.reset()
    ai.make_room()
    assert ai.status()["server"] == "off" and not ai.ready()
    assert time.time() - t < 3


def test_running_jobs_are_seen(client, monkeypatch):
    from terrax import db

    now = time.time()
    with db.connect() as c:
        for i, (state, age) in enumerate((("done", 0), ("running", 4000))):
            c.execute(db.jobs.insert().values(id=f"{i:032x}", state=state, created=now, updated=now - age, tool="forest", owner="u:1", inputs=[], params={}))
    assert not ai.job_running()
    with db.connect() as c:
        c.execute(db.jobs.insert().values(id="f" * 32, state="running", created=now, updated=now, tool="forest", owner="u:1", inputs=[], params={}))
    try:
        assert ai.job_running()
    finally:
        with db.connect() as c:
            c.execute(db.jobs.delete().where(db.jobs.c.id.in_([f"{0:032x}", f"{1:032x}", "f" * 32])))


# ── The API ──────────────────────────────────────────────────────────────────


def ask(client, q, **k):
    return client.post("/api/agents/chat", json={"question": q, "useAi": False, **k}).json()


def test_the_chat_says_when_the_offline_ai_can_add_something(client, box):
    assert ask(client, "did they log the hill near me")["followUp"] is False
    install()
    assert ask(client, "did they log the hill near me")["followUp"] is True
    assert ask(client, "convert 3 acres to hectares")["followUp"] is False
    assert ask(client, "p = 0.03")["followUp"] is False
    r = client.post("/api/agents/offline/answer", json={"question": "how big is my field"})
    assert r.status_code == 200 and r.json()["text"] == box.answer


def test_the_models_are_managed_through_the_api(client, box, monkeypatch):
    assert client.get("/api/agents/offline").json()["models"][0]["state"] == "missing"
    assert client.post("/api/agents/offline/models/tiny").status_code == 200
    wait_for("ready")
    assert client.delete("/api/agents/offline/models/tiny").json()["models"][0]["state"] == "missing"
    assert client.post("/api/agents/offline/models/nope").status_code == 404
    monkeypatch.setenv("TERRAX_AUTH", "required")
    assert client.post("/api/agents/offline/models/tiny").status_code in (401, 403)
    assert client.delete("/api/agents/offline/models/tiny").status_code in (401, 403)
