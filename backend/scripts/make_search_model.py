"""Rebuilds terrax/agents/meaning/model.onnx, the sentence model that finds help pages by meaning.

    pip install onnx onnxruntime
    python scripts/make_search_model.py

Downloads the ONNX export of sentence-transformers/all-MiniLM-L6-v2 (Apache-2.0) named in meaning/source.json, checks it
against the recorded SHA-256, stores its weights as 8-bit whole numbers and records the new files' SHA-256.
"""

import hashlib
import io
import json
import tarfile
import tempfile
import urllib.request
from pathlib import Path

from onnxruntime.quantization import QuantType, quantize_dynamic

FOLDER = Path(__file__).parents[1] / "terrax/agents/meaning"


def main() -> None:
    source = json.loads((FOLDER / "source.json").read_text(encoding="utf-8"))
    with urllib.request.urlopen(source["downloaded_from"], timeout=300) as r:
        data = r.read()
    if hashlib.sha256(data).hexdigest() != source["downloaded_sha256"]:
        raise SystemExit("The downloaded file is not the recorded one; nothing was changed.")
    with tarfile.open(fileobj=io.BytesIO(data)) as tar, tempfile.TemporaryDirectory() as tmp:
        tar.extractall(tmp, filter="data")
        # reduce_range: 7-bit weights, which older processors (no VNNI) multiply without overflow.
        quantize_dynamic(Path(tmp, "onnx/model.onnx"), FOLDER / "model.onnx", weight_type=QuantType.QInt8, reduce_range=True)
        words = Path(tmp, "onnx/vocab.txt").read_text(encoding="utf-8").rstrip("\n")
    (FOLDER / "vocab.txt").write_text(words + "\n", encoding="utf-8")
    source["sha256"] = {n: hashlib.sha256((FOLDER / n).read_bytes()).hexdigest() for n in ("model.onnx", "vocab.txt")}
    (FOLDER / "source.json").write_text(json.dumps(source, indent=1) + "\n", encoding="utf-8")


if __name__ == "__main__":
    main()
