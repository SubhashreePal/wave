"""CPU-only FastEmbed adapter. No model imports or network work at startup."""
import asyncio
from pathlib import Path
from threading import Lock

from ..core.config import EmbeddingSettings
from .base import ProviderError, Result, Task, validate_vector

CACHE = Path(__file__).resolve().parents[3] / ".fastembed-cache"
REPO = "Qdrant/bge-small-en-v1.5-onnx-Q"
REVISION = "aa8f8b060edb00e03bfdd08813a2949946c8ba55"
FILES = ["config.json", "tokenizer.json", "tokenizer_config.json",
         "special_tokens_map.json", "model_optimized.onnx"]


def snapshot(*, download: bool = False) -> str:
    from huggingface_hub import snapshot_download

    path = snapshot_download(REPO, revision=REVISION, cache_dir=CACHE, token=False,
                             allow_patterns=FILES, local_files_only=not download)
    if not all((Path(path) / name).is_file() for name in FILES):
        raise ProviderError("incomplete_model_cache")
    return path


def load_model(name: str):
    from fastembed import TextEmbedding

    return TextEmbedding(model_name=name, specific_model_path=snapshot(),
                         cache_dir=str(CACHE), providers=["CPUExecutionProvider"],
                         threads=1, cuda=False, local_files_only=True)


class FastEmbedProvider:
    def __init__(self, settings: EmbeddingSettings):
        if settings.embedding_provider != "fastembed":
            raise ProviderError("wrong_provider")
        self.name = settings.embedding_model
        self.dimension = settings.embedding_dimension
        self._model = None
        self._lock = Lock()

    def load(self) -> None:
        with self._lock:
            if self._model is None:
                try:
                    self._model = load_model(self.name)
                except Exception:
                    raise ProviderError("model_load_failed") from None

    def _encode(self, text: str, task: Task) -> list[float]:
        self.load()
        with self._lock:
            try:
                encode = (self._model.passage_embed if task == "RETRIEVAL_DOCUMENT"
                          else self._model.query_embed)
                vector, = encode([text], batch_size=1)
                values = vector.tolist()
            except Exception:
                raise ProviderError("local_inference_failed") from None
        return validate_vector(values, self.dimension)

    def embed_documents(self, texts: list[str]) -> list[list[float]]:
        """One bounded CPU batch. Call in a worker thread."""
        from ..services.chunking import LIMIT, count_tokens

        if not 1 <= len(texts) <= 16 or any(not t.strip() or count_tokens(t) > LIMIT for t in texts):
            raise ProviderError("invalid_input")
        self.load()
        with self._lock:
            try:
                vectors = [v.tolist() for v in self._model.passage_embed(texts, batch_size=len(texts))]
            except Exception:
                raise ProviderError("local_inference_failed") from None
        if len(vectors) != len(texts):
            raise ProviderError("invalid_response")
        return [validate_vector(v, self.dimension) for v in vectors]

    async def embed(self, text: str, task: Task) -> Result[list[float]]:
        if task not in ("RETRIEVAL_DOCUMENT", "RETRIEVAL_QUERY") or not text.strip():
            raise ProviderError("invalid_input")
        vector = await asyncio.to_thread(self._encode, text, task)
        return Result(vector, tokens=None, attempts=1)
