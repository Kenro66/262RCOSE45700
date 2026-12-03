"""BGE-M3 dense CPU embeddings. Remote protocol is not yet specified."""

from functools import lru_cache
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime
from threading import RLock, Event
from contextvars import copy_context
from contextlib import contextmanager

from .generation import _execution_limits, generation_execution_limits
import time
from concurrent.futures import ThreadPoolExecutor, TimeoutError as FutureTimeout
from urllib.parse import urlsplit
import httpx
from math import isfinite
from typing import TYPE_CHECKING

from .config import required, settings

if TYPE_CHECKING:
    from ..contracts import Chunk, EmbeddingRecord


class EmbeddingError(RuntimeError):
    """Embedding configuration, model loading or inference failed."""


class RemoteEmbeddingUnavailable(EmbeddingError):
    def __init__(self, message: str, *, retry_after: float | None = None):
        super().__init__(message)
        self.retry_after = retry_after


def _retry_after(value: str | None) -> float | None:
    if value is None:
        return None
    try:
        seconds = float(value)
    except ValueError:
        try:
            date = parsedate_to_datetime(value)
            if date.tzinfo is None:
                date = date.replace(tzinfo=timezone.utc)
            seconds = (date - datetime.now(timezone.utc)).total_seconds()
        except (ValueError, TypeError, OverflowError):
            return None
    return seconds if isfinite(seconds) and seconds > 0 else None


def _wait_before_retry(error: RemoteEmbeddingUnavailable, deadline: float) -> bool:
    # A retry is optional; preserve remaining CPU fallback budget if it cannot fit.
    delay = max(.5, error.retry_after or 0.)
    _remaining()
    remaining = deadline - time.monotonic()
    if remaining <= 0:
        raise EmbeddingError("Embedding total deadline exhausted")
    if delay >= remaining:
        return False
    until = time.monotonic() + delay
    while True:
        _remaining()
        now = time.monotonic()
        if now >= deadline:
            raise EmbeddingError("Embedding total deadline exhausted")
        if now >= until:
            return True
        time.sleep(min(.05, until - now, deadline - now))


_CPU_LOCK = RLock()


def _remaining():
    deadline, cancelled = _execution_limits.get()
    if cancelled is not None and cancelled():
        raise EmbeddingError("Embedding cancelled; no new provider work allowed")
    remaining = deadline - time.monotonic() if deadline is not None else None
    if remaining is not None and remaining <= 0:
        raise RemoteEmbeddingUnavailable("Embedding deadline exhausted; late results discarded")
    return remaining


@contextmanager
def _cpu_slot():
    while True:
        remaining = _remaining()
        if _CPU_LOCK.acquire(timeout=min(remaining, .05) if remaining is not None else .05):
            break
    try:
        _remaining()  # A waiter can expire or be cancelled as the lock is granted.
        yield
    finally:
        _CPU_LOCK.release()



def _remote_rows(body: object, count: int, model: str) -> list[list[float]]:
    if not isinstance(body, dict) or body.get("model", model) != model:
        raise EmbeddingError("Remote embedding response model mismatch")
    rows = body.get("data")
    if not isinstance(rows, list) or len(rows) != count:
        raise EmbeddingError("Remote embedding response count mismatch")
    ordered: dict[int, list[float]] = {}
    for row in rows:
        if not isinstance(row, dict):
            raise EmbeddingError("Invalid remote embedding row")
        index = row.get("index")
        if type(index) is not int or not 0 <= index < count or index in ordered:
            raise EmbeddingError("Invalid, duplicate or out-of-range embedding index")
        vector = row.get("embedding")
        try:
            if (not isinstance(vector, list) or len(vector) != 1024
                    or any(type(x) not in (int, float) or not isfinite(x) for x in vector)
                    or not any(vector)):
                raise ValueError
            ordered[index] = [float(x) for x in vector]
        except (TypeError, ValueError, OverflowError):
            raise EmbeddingError("Expected finite nonzero remote vectors with dimension 1024") from None
    return [ordered[index] for index in range(count)]


def _remote_embed_texts(texts: list[str], config: dict[str, str]) -> list[list[float]]:
    try:
        url = required(config, "FURIOSA_EMBEDDING_URL")
        model = required(config, "FURIOSA_EMBEDDING_MODEL")
        parsed = urlsplit(url)
        _ = parsed.port
        timeout = float(config.get("FURIOSA_RETRIEVAL_TIMEOUT_SECONDS", "30"))
        batch_size = int(config.get("EMBEDDING_BATCH_SIZE", "1"))
        dimension = int(config.get("EMBEDDING_DIMENSION", "1024"))
        if (parsed.scheme not in ("http", "https") or not parsed.hostname
                or parsed.username or parsed.password or parsed.query or parsed.fragment
                or not isfinite(timeout) or timeout <= 0 or batch_size <= 0 or dimension != 1024):
            raise ValueError
    except ValueError:
        raise EmbeddingError("Invalid remote embedding URL, model, timeout, batch size or dimension") from None
    vectors: list[list[float]] = []
    deadline = time.monotonic() + timeout
    try:
        # No credentials, redirects, retries, normalization or implicit CPU fallback.
        with httpx.Client(timeout=httpx.Timeout(timeout, connect=min(timeout, 10)), follow_redirects=False) as client:
            for start in range(0, len(texts), batch_size):
                remaining = _remaining()
                remaining = min(deadline - time.monotonic(), remaining) if remaining is not None else deadline - time.monotonic()
                if remaining <= 0:
                    raise RemoteEmbeddingUnavailable("Embedding deadline exhausted before next NPU batch")
                batch = texts[start:start + batch_size]
                response = client.post(url, json={"model": model, "input": batch},
                                       timeout=httpx.Timeout(remaining, connect=min(remaining, 10)))
                _remaining()
                if time.monotonic() >= deadline:
                    raise RemoteEmbeddingUnavailable("Embedding deadline exhausted; late NPU batch discarded")
                response.raise_for_status()
                vectors.extend(_remote_rows(response.json(), len(batch), model))
    except httpx.TimeoutException:
        raise RemoteEmbeddingUnavailable("Remote embedding request timed out") from None
    except httpx.HTTPStatusError as exc:
        message = f"Remote embedding service returned HTTP {exc.response.status_code}"
        if exc.response.status_code == 429 or 500 <= exc.response.status_code <= 599:
            raise RemoteEmbeddingUnavailable(message, retry_after=_retry_after(exc.response.headers.get("Retry-After"))) from None
        raise EmbeddingError(message) from None
    except httpx.RequestError:
        raise RemoteEmbeddingUnavailable("Remote embedding connection failed") from None
    except ValueError:
        raise EmbeddingError("Remote embedding service returned invalid JSON") from None
    return vectors


@lru_cache(maxsize=1)
def _model(name: str, cache_dir: str | None, cpu_threads: int):
    try:
        import torch
        from FlagEmbedding import BGEM3FlagModel

        torch.set_num_threads(cpu_threads)
        return BGEM3FlagModel(name, devices="cpu", use_fp16=False,
                              cache_dir=cache_dir, trust_remote_code=False)
    except Exception as exc:
        raise EmbeddingError("CPU embedding model could not load; check EMBEDDING_MODEL, dependencies and download access") from exc


def _cpu_embed_texts(texts: list[str], config: dict[str, str]) -> list[list[float]]:
    if not isinstance(texts, list) or any(not isinstance(t, str) or not t.strip() for t in texts):
        raise ValueError("texts must be a list of non-empty strings")
    if not texts:
        return []
    try:
        name = required(config, "EMBEDDING_MODEL")
    except ValueError as exc:
        raise EmbeddingError(str(exc)) from exc
    try:
        dimension = int(config.get("EMBEDDING_DIMENSION", "1024"))
        batch = int(config.get("EMBEDDING_BATCH_SIZE", "1"))
        max_length = int(config.get("EMBEDDING_MAX_LENGTH", "8192"))
        cpu_threads = int(config.get("EMBEDDING_CPU_THREADS", "1"))
        if dimension != 1024 or batch <= 0 or cpu_threads <= 0 or not 1 <= max_length <= 8192:
            raise ValueError
    except ValueError:
        raise EmbeddingError("MVP dimension must be 1024; batch size and CPU threads must be positive; max length must be 1..8192") from None
    if config.get("EMBEDDING_BASE_URL", "").strip():
        raise EmbeddingError("Remote embedding service is not configured: NPU API protocol is pending; leave EMBEDDING_BASE_URL blank for CPU")
    try:
        cache_dir = config.get("EMBEDDING_CACHE_DIR", "").strip() or None
        _remaining()
        model = _model(name, cache_dir, cpu_threads)
        _remaining()  # Loading is synchronous too: never encode after an expired load.
        output = model.encode(texts, batch_size=batch, max_length=max_length,
                                     return_dense=True, return_sparse=False, return_colbert_vecs=False)
        vectors = output["dense_vecs"].tolist()
    except EmbeddingError:
        raise
    except Exception as exc:
        raise EmbeddingError("CPU embedding inference failed") from exc
    try:
        if len(vectors) != len(texts) or any(len(v) != dimension for v in vectors):
            raise ValueError
        if any(isinstance(x, bool) or not isinstance(x, (int, float)) or not isfinite(x) for v in vectors for x in v):
            raise ValueError
        if any(not any(x != 0 for x in v) for v in vectors):
            raise ValueError
        return [[float(x) for x in vector] for vector in vectors]
    except (TypeError, ValueError):
        raise EmbeddingError(f"Expected {len(texts)} finite nonzero embedding vectors with dimension {dimension}") from None


def _bounded_embedding(function, timeout):
    deadline = time.monotonic() + timeout
    outer, cancelled = _execution_limits.get()
    if outer is not None:
        deadline = min(deadline, outer)
    stopped = Event()
    context = copy_context()
    def work():
        with generation_execution_limits(deadline=deadline, cancelled=stopped.is_set):
            _remaining()
            return function()
    executor = ThreadPoolExecutor(max_workers=1)
    future = executor.submit(context.run, work)
    try:
        while True:
            _remaining()
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise RemoteEmbeddingUnavailable("Embedding deadline exhausted; late results discarded")
            try:
                result = future.result(timeout=min(remaining, .05) if cancelled is not None else remaining)
                break
            except FutureTimeout:
                if cancelled is None:
                    raise
        _remaining()
        if time.monotonic() >= deadline:
            raise RemoteEmbeddingUnavailable("Embedding deadline exhausted; late results discarded")
        return result
    except FutureTimeout:
        raise RemoteEmbeddingUnavailable("Embedding deadline exhausted; late results discarded") from None
    finally:
        stopped.set()  # Running sync work cannot be killed, but must not start another batch/inference.
        executor.shutdown(wait=False, cancel_futures=True)


def embed_texts(texts: list[str]) -> list[list[float]]:
    if not isinstance(texts, list) or any(not isinstance(t, str) or not t.strip() for t in texts):
        raise ValueError("texts must be a list of non-empty strings")
    if not texts:
        return []
    config = settings()
    backend = config.get("EMBEDDING_BACKEND", "cpu").strip().lower()
    if backend not in ("cpu", "furiosa"):
        raise EmbeddingError("EMBEDDING_BACKEND must be cpu or furiosa")
    confirmed = config.get("EMBEDDING_PROVIDER_COMPATIBILITY_CONFIRMED", "false").strip().lower()
    index = config.get("EMBEDDING_INDEX_PROVIDER", "cpu").strip().lower()
    if confirmed not in ("true", "false") or index not in ("cpu", "furiosa"):
        raise EmbeddingError("Invalid embedding provenance configuration")
    if (backend == "furiosa" or index != backend) and confirmed != "true":
        raise EmbeddingError("Index provenance and CPU/NPU compatibility must be confirmed before provider switching")
    def cpu():
        with _cpu_slot():
            _remaining()
            result = _cpu_embed_texts(texts, {**config, "EMBEDDING_BASE_URL": ""})
            _remaining()  # Synchronous inference may finish after cancellation/deadline.
            return result
    if backend == "cpu":
        # Keep legacy CPU configuration checks and avoid network calls.
        if config.get("EMBEDDING_BASE_URL", "").strip():
            raise EmbeddingError("CPU mode requires an empty EMBEDDING_BASE_URL")
        return cpu()
    try:
        total = float(config.get("EMBEDDING_TOTAL_TIMEOUT_SECONDS", "90"))
        remote_timeout = float(config.get("FURIOSA_RETRIEVAL_TIMEOUT_SECONDS", "10"))
        retries = int(config.get("EMBEDDING_NPU_RETRIES", "0"))
        if not isfinite(total) or total <= 0 or not isfinite(remote_timeout) or remote_timeout <= 0 or retries not in (0, 1):
            raise ValueError
    except ValueError:
        raise EmbeddingError("Invalid embedding timeout or retry budget") from None
    deadline = time.monotonic() + total
    outer, _ = _execution_limits.get()
    if outer is not None:
        deadline = min(deadline, outer)
    for attempt in range(retries + 1):
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            raise EmbeddingError("Embedding total deadline exhausted")
        _remaining()
        try:
            return _bounded_embedding(lambda: _remote_embed_texts(texts, config), min(remaining, remote_timeout))
        except RemoteEmbeddingUnavailable as error:
            if attempt < retries and _wait_before_retry(error, deadline):
                continue
            break
    remaining = deadline - time.monotonic()
    if remaining <= 0:
        raise EmbeddingError("No time remaining for CPU fallback")
    _remaining()
    # Discard all remote partial batches; recompute the entire original input.
    return _bounded_embedding(cpu, remaining)


def embed_chunks(chunks: list["Chunk"]) -> list["EmbeddingRecord"]:
    from ..contracts import EmbeddingRecord

    if not isinstance(chunks, list):
        raise ValueError("chunks must be a list of Chunk objects")
    if any(not c.text.strip() for c in chunks):
        raise ValueError("Chunk text must not be empty or whitespace")
    texts = [f"{c.section_title}\n\n{c.text}" if c.section_title else c.text for c in chunks]
    return [EmbeddingRecord(chunk_id=c.chunk_id, vector=v) for c, v in zip(chunks, embed_texts(texts), strict=True)]
