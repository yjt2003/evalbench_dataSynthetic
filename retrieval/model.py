"""Explicit one-time model download. Normal evaluation has no network path."""
import hashlib
import os
from pathlib import Path
from urllib.request import urlopen

MODEL = "Xenova/all-MiniLM-L6-v2"
REVISION = "751bff37182d3f1213fa05d7196b954e230abad9"
CACHE = Path("results/minilm")
FILES = {
    "tokenizer.json": "da0e79933b9ed51798a3ae27893d3c5fa4a201126cef75586296df9b4d2c62a0",
    "onnx/model_quantized.onnx": "afdb6f1a0e45b715d0bb9b11772f032c399babd23bfc31fed1c170afc848bdb1",
}


def verify(download=False):
    for name, digest in FILES.items():
        target = CACHE / Path(name).name
        if target.exists() and hashlib.sha256(target.read_bytes()).hexdigest() == digest:
            continue
        if os.environ.get("RETRIEVAL_OFFLINE") == "1":
            raise ValueError(f"Missing or invalid {target}. Offline mode prevents download.")
        if not download:
            raise ValueError(f"Missing or invalid {target}. Run python -m retrieval.model")
        url = f"https://huggingface.co/{MODEL}/resolve/{REVISION}/{name}"
        with urlopen(url, timeout=120) as response:
            data = response.read()
        if hashlib.sha256(data).hexdigest() != digest:
            raise ValueError(f"Invalid checksum: {name}")
        CACHE.mkdir(parents=True, exist_ok=True)
        target.write_bytes(data)


if __name__ == "__main__":
    verify(download=True)
    print("Verified", MODEL, REVISION)
