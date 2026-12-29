"""Text embeddings on this machine: no text leaves it, and there is no cost for each call."""
import os

MODELS = {"sentence-transformers/paraphrase-multilingual-MiniLM-L12-v2": 384}
DEFAULT = "sentence-transformers/paraphrase-multilingual-MiniLM-L12-v2"


class LocalEmbedder:
    def __init__(self, model: str = DEFAULT):
        from fastembed import TextEmbedding
        if model not in MODELS:
            raise SystemExit(f"Unknown embedding model {model}")
        self.name, self.dimensions = f"fastembed:{model.rsplit('/', 1)[-1]}:1", MODELS[model]
        self._model = TextEmbedding(model, cache_dir=os.environ.get("MODEL_DIR") or None, threads=int(os.environ.get("MODEL_THREADS", 2)))

    def embed(self, text):
        return [float(value) for value in next(iter(self._model.embed([text])))]
