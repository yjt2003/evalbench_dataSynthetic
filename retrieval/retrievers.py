import re

import numpy as np
from rank_bm25 import BM25Okapi, BM25Plus

from . import model


def words(text):
    return re.findall(r"\w+", text.casefold())


class BM25:
    def __init__(self, texts):
        self.index = BM25Okapi([words(t) for t in texts])

    def scores(self, query):
        return self.index.get_scores(words(query))


class MiniLM:
    def __init__(self, texts, *, single_thread=False):
        import onnxruntime as ort
        from tokenizers import Tokenizer

        model.verify()
        self.tokenizer = Tokenizer.from_file(str(model.CACHE / "tokenizer.json"))
        self.tokenizer.enable_truncation(max_length=256)
        options = None
        if single_thread:
            options = ort.SessionOptions()
            options.intra_op_num_threads = options.inter_op_num_threads = 1
        self.session = ort.InferenceSession(
            str(model.CACHE / "model_quantized.onnx"), sess_options=options,
            providers=["CPUExecutionProvider"]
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


def period(text):
    text = text.casefold()
    am = bool(re.search(r"\b(?:morning|before noon)\b", text))
    pm = bool(re.search(r"\b(?:afternoon|after noon)\b", text))
    return ("am" if am else "pm") if am != pm else None


def normalise(values):
    span = np.ptp(values)
    return (values - values.min()) / span if span else np.zeros_like(values)


SCOPED_WEIGHTS = {"bm25_scoped": 0.0, "minilm_scoped": 1.0, "hybrid_scoped": 0.9}


class Scoped:
    """Campus text only. Never consult IDs, generator fields, labels or split names."""
    def __init__(self, texts, *, dense_weight):
        self.weight = dense_weight
        self.lexical = BM25Plus([words(t) for t in texts], delta=0) if dense_weight < 1 else None
        self.dense = MiniLM(texts) if dense_weight > 0 else None
        self.sites = []
        for text in texts:
            match = re.search(r"\b(\w+)\s+campus\b", text.casefold())
            self.sites.append(match[1] if match else None)
        self.vocabulary = set(self.sites) - {None}
        self.periods = [period(t) for t in texts]

    def candidates(self, query):
        sites = self.vocabulary.intersection(words(query))
        slot = period(query)
        eligible = np.array([(len(sites) != 1 or site in sites) and (not slot or when == slot)
                             for site, when in zip(self.sites, self.periods)])
        if not eligible.any():
            eligible[:] = True
        return eligible

    def scores(self, query):
        allowed = self.candidates(query)
        scores = np.zeros(len(allowed))
        if self.lexical is not None:
            scores += (1 - self.weight) * normalise(self.lexical.get_scores(words(query)))
        if self.dense is not None:
            scores += self.weight * normalise(self.dense.scores(query))
        # Keep a complete ordering, including when fewer than K items match.
        return scores + 2 * allowed
