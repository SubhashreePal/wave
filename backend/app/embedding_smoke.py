"""Measure real CPU inference separately from the optional model download."""
import argparse
import asyncio
import math
from time import perf_counter

import psutil

from .core.config import EmbeddingSettings
from .providers.base import ProviderError
from .providers.local import FastEmbedProvider, snapshot


def cosine(a: list[float], b: list[float]) -> float:
    return math.sumprod(a, b) / (math.hypot(*a) * math.hypot(*b))


async def check(settings: EmbeddingSettings) -> bool:
    process = psutil.Process()
    provider = FastEmbedProvider(settings)
    before = process.memory_info().rss
    start = perf_counter()
    await asyncio.to_thread(provider.load)
    print(f"Cached load including imports: {(perf_counter()-start)*1000:.1f} ms")
    loaded = process.memory_info().rss
    document = "The function divides the sum by the list length. An empty list causes division by zero."
    query = "Why does calculating the average of an empty list fail?"
    other = "The gardener planted roses and watered the flowers."
    vectors = []
    for label, text, task in [
        ("document", document, "RETRIEVAL_DOCUMENT"),
        ("query", query, "RETRIEVAL_QUERY"),
        ("unrelated", other, "RETRIEVAL_DOCUMENT"),
        ("repeat document", document, "RETRIEVAL_DOCUMENT"),
        ("repeat query", query, "RETRIEVAL_QUERY"),
    ]:
        start = perf_counter()
        vector = (await provider.embed(text, task)).value
        print(f"{label}: {len(vector)} finite values, {(perf_counter()-start)*1000:.2f} ms")
        vectors.append(vector)
    doc, question, control, doc2, question2 = vectors
    related, unrelated = cosine(question, doc), cosine(question, control)
    delta = max(abs(x-y) for x, y in zip(doc + question, doc2 + question2, strict=True))
    print(f"Cosine related={related:.6f} unrelated={unrelated:.6f} max repeat delta={delta:.3g}")
    info = process.memory_info()
    print(f"RSS MiB before={before/2**20:.1f} loaded={loaded/2**20:.1f} final={info.rss/2**20:.1f}")
    if hasattr(info, "peak_wset"):
        print(f"Peak working set={info.peak_wset/2**20:.1f} MiB")
    return related > unrelated and delta <= 1e-6


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--download", action="store_true", help="Fetch pinned public files first")
    args = parser.parse_args()
    settings = EmbeddingSettings()
    if settings.embedding_provider != "fastembed":
        parser.error("Select fastembed in .env for local verification")
    if args.download:
        snapshot(download=True)
    try:
        passed = asyncio.run(check(settings))
    except ProviderError as exc:
        raise SystemExit(f"{exc}. Check the model cache or rerun with --download.") from None
    print("PASS" if passed else "FAIL")
    raise SystemExit(int(not passed))
