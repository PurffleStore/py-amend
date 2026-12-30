"""What words mean, as numbers: a neural language model (MiniLM, 6 transformer layers) computed with NumPy on this computer.

Nothing is sent anywhere and nothing is downloaded. The files are looked for in PATTERN_LANGUAGE_MODEL, in the project
folder `language_model`, and in the Hugging Face cache of this user. Without them the learner still works, but only
from the form of the text, its layout and its neighbours; `available()` tells the interface which of the two it is.
"""
import json
import os
import re
import unicodedata
from functools import lru_cache
from pathlib import Path

import numpy as np
from scipy.special import erf

NAME = "all-MiniLM-L6-v2"
FILES = ("model.safetensors", "vocab.txt", "config.json")
MOST_TOKENS = 256
BATCH_TOKENS = 4096
TYPES = {"F32": np.float32, "F16": np.float16}


def folder() -> Path | None:
    cache = Path(os.environ.get("HF_HOME", Path.home() / ".cache" / "huggingface")) / "hub" / f"models--sentence-transformers--{NAME}" / "snapshots"
    wanted = os.environ.get("PATTERN_LANGUAGE_MODEL")
    places = [Path(wanted)] if wanted else [Path(__file__).parent.parent / "language_model", *(sorted(cache.iterdir()) if cache.is_dir() else [])]
    return next((p for p in places if all((p / f).exists() for f in FILES)), None)


class Encoder:
    def __init__(self, path: Path):
        config = json.loads((path / "config.json").read_text("utf8"))
        self.heads, self.layers, self.size = config["num_attention_heads"], config["num_hidden_layers"], config["hidden_size"]
        self.vocabulary = {t: i for i, t in enumerate((path / "vocab.txt").read_text("utf8").splitlines())}
        self.w = _read_weights(path / "model.safetensors")
        self.known: dict[str, np.ndarray] = {}

    # -- text to tokens ----------------------------------------------------

    def _pieces(self, word: str) -> list[int]:
        """WordPiece: the longest known beginning, then the longest known continuation, and so on."""
        result, start = [], 0
        while start < len(word):
            end = len(word)
            while end > start and ("##" if start else "") + word[start:end] not in self.vocabulary:
                end -= 1
            if end == start:
                return [self.vocabulary["[UNK]"]]
            result.append(self.vocabulary[("##" if start else "") + word[start:end]])
            start = end
        return result

    def tokenize(self, words: list[str]) -> tuple[list[int], list[int]]:
        """Token ids with [CLS] and [SEP], and for every token the word it belongs to (-1: none)."""
        ids, owner = [self.vocabulary["[CLS]"]], [-1]
        for n, word in enumerate(words):
            plain = "".join(c for c in unicodedata.normalize("NFD", word.lower()) if unicodedata.category(c) != "Mn")
            for part in re.findall(r"\w+|[^\w\s]", plain.replace("_", " _ ")):
                pieces = self._pieces(part)
                ids += pieces
                owner += [n] * len(pieces)
        return ids[:MOST_TOKENS - 1] + [self.vocabulary["[SEP]"]], owner[:MOST_TOKENS - 1] + [-1]

    # -- the network -------------------------------------------------------

    def _run(self, batch: list[list[int]]) -> np.ndarray:
        w, length = self.w, max(map(len, batch))
        ids = np.zeros((len(batch), length), int)
        mask = np.zeros((len(batch), length), np.float32)
        for i, row in enumerate(batch):
            ids[i, :len(row)], mask[i, :len(row)] = row, 1
        def dense(x, name):                                     # one large product; a stack of small ones is many times slower
            return (x.reshape(-1, x.shape[-1]) @ w[f"{name}.weight"].T + w[f"{name}.bias"]).reshape(*x.shape[:-1], -1)

        x = w["embeddings.word_embeddings.weight"][ids] + w["embeddings.position_embeddings.weight"][:length] + w["embeddings.token_type_embeddings.weight"][0]
        x = self._norm(x, "embeddings.LayerNorm")
        hidden = (1 - mask)[:, None, None, :] * -1e9            # plain Python numbers keep everything in 32 bits
        split = lambda t: t.reshape(len(batch), length, self.heads, -1).transpose(0, 2, 1, 3)
        for n in range(self.layers):
            at = f"encoder.layer.{n}"
            q, k, v = (split(dense(x, f"{at}.attention.self.{p}")) for p in ("query", "key", "value"))
            scores = q @ k.transpose(0, 1, 3, 2) / float(np.sqrt(self.size / self.heads)) + hidden
            scores = np.exp(scores - scores.max(-1, keepdims=True))
            scores /= scores.sum(-1, keepdims=True)
            mixed = (scores @ v).transpose(0, 2, 1, 3).reshape(len(batch), length, self.size)
            x = self._norm(x + dense(mixed, f"{at}.attention.output.dense"), f"{at}.attention.output.LayerNorm")
            y = dense(x, f"{at}.intermediate.dense")
            y = y * 0.5 * (1 + erf(y * 0.70710678))
            x = self._norm(x + dense(y, f"{at}.output.dense"), f"{at}.output.LayerNorm")
        return x

    def _norm(self, x: np.ndarray, name: str) -> np.ndarray:
        x = x - x.mean(-1, keepdims=True)
        return x / np.sqrt((x ** 2).mean(-1, keepdims=True) + 1e-12) * self.w[f"{name}.weight"] + self.w[f"{name}.bias"]

    def _batches(self, tokens: list[list[int]]):
        """Texts of similar length together, so little is computed for padding."""
        order, start = sorted(range(len(tokens)), key=lambda i: len(tokens[i])), 0
        while start < len(order):
            end = start + 1
            while end < len(order) and (end - start + 1) * len(tokens[order[end]]) <= BATCH_TOKENS:
                end += 1
            chosen = order[start:end]
            yield chosen, self._run([tokens[i] for i in chosen])
            start = end

    def texts(self, texts: list[str]) -> np.ndarray:
        """One direction of length 1 per text: texts of similar meaning point the same way."""
        new = [t for t in dict.fromkeys(texts) if t not in self.known]
        if len(self.known) > 50_000:
            self.known.clear()
            new = list(dict.fromkeys(texts))
        tokens = [self.tokenize(t.split())[0] for t in new]
        for chosen, x in self._batches(tokens):
            for row, i in enumerate(chosen):
                v = x[row, :len(tokens[i])].mean(0)
                self.known[new[i]] = (v / max(np.linalg.norm(v), 1e-9)).astype(np.float32)
        return np.stack([self.known[t] for t in texts]) if texts else np.zeros((0, self.size), np.float32)


def _read_weights(path: Path) -> dict[str, np.ndarray]:
    data = path.read_bytes()
    size = int.from_bytes(data[:8], "little")
    result = {}
    for name, info in json.loads(data[8:8 + size]).items():
        if name != "__metadata__" and info["dtype"] in TYPES:
            start, end = info["data_offsets"]
            result[name.removeprefix("bert.")] = np.frombuffer(data[8 + size + start:8 + size + end], TYPES[info["dtype"]]).reshape(info["shape"]).astype(np.float32)
    return result


@lru_cache(maxsize=1)
def encoder() -> Encoder | None:
    path = folder()
    return Encoder(path) if path else None


def available() -> bool:
    return folder() is not None
