import re

import numpy as np
from rank_bm25 import BM25Okapi

from . import model


def words(text):
    return re.findall(r"\w+", text.casefold())


class BM25:
    def __init__(self, texts):
        self.index = BM25Okapi([words(t) for t in texts])

    def scores(self, query):
        return self.index.get_scores(words(query))


class MiniLM:
    def __init__(self, texts):
        import onnxruntime as ort
        from tokenizers import Tokenizer

        model.verify()
        self.tokenizer = Tokenizer.from_file(str(model.CACHE / "tokenizer.json"))
        self.tokenizer.enable_truncation(max_length=256)
        self.session = ort.InferenceSession(
            str(model.CACHE / "model_quantized.onnx"), providers=["CPUExecutionProvider"]
        )
        self.index = np.stack([self.encode(t) for t in texts])

    def encode(self, text):
        tokens = self.tokenizer.encode(text)
        inputs = {
            "input_ids": [tokens.ids],
            "attention_mask": [tokens.attention_mask],
            "token_type_ids": [tokens.type_ids],
        }
        # Single unpadded sequence, so every token participates in mean pooling.
        hidden = self.session.run(None, {k: np.array(v, dtype=np.int64)
                                         for k, v in inputs.items()})[0]
        vector = hidden[0].mean(axis=0)
        return vector / np.linalg.norm(vector)

    def scores(self, query):
        return self.index @ self.encode(query)


def mean_ranks(scores):
    """Descending, one-based ranks. Equal scores share their average position."""
    _, inverse, counts = np.unique(-np.asarray(scores), return_inverse=True, return_counts=True)
    return (np.cumsum(counts) - (counts - 1) / 2)[inverse]


class Hybrid:
    OFFSET = 60

    def __init__(self, texts):
        self.engines = BM25(texts), MiniLM(texts)

    def scores(self, query):
        return sum(1 / (self.OFFSET + mean_ranks(engine.scores(query))) for engine in self.engines)
