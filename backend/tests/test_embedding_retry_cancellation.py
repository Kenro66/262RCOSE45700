"""Cancellation at the CPU result boundary and bounded provider retry waits."""
from datetime import datetime, timedelta, timezone
from email.utils import format_datetime
from threading import Event
from unittest.mock import AsyncMock, Mock

import httpx
import pytest

from app.adapters import embedding as e
from app.adapters.generation import generation_execution_limits
from app.qa.retriever import RetrievalError, retrieve

VECTOR = [[1.] * 1024]
CFG = {"EMBEDDING_BACKEND": "furiosa", "EMBEDDING_PROVIDER_COMPATIBILITY_CONFIRMED": "true",
       "EMBEDDING_TOTAL_TIMEOUT_SECONDS": "3", "EMBEDDING_NPU_RETRIES": "1",
       "FURIOSA_EMBEDDING_URL": "https://synthetic.invalid/embeddings", "FURIOSA_EMBEDDING_MODEL": "test"}


@pytest.mark.asyncio
@pytest.mark.parametrize("stopped", ["cancel", "deadline", "normal"])
async def test_cpu_result_stopped_during_inference_never_reaches_database(monkeypatch, stopped):
    stop = Event()
    deadline = [None]
    # This real CPU adapter calls an injected model, so output validation still runs.
    class Dense:
        def tolist(self): return VECTOR
    def encode(*args, **kwargs):
        if stopped == "cancel": stop.set()
        if stopped == "deadline": deadline[0] = 0.
        return {"dense_vecs": Dense()}
    model = Mock(); model.encode.side_effect = encode
    monkeypatch.setattr(e, "settings", lambda: {"EMBEDDING_MODEL": "synthetic"})
    monkeypatch.setattr(e, "_model", lambda *args: model)
    original = e._remaining
    def remaining():
        if deadline[0] is not None: raise e.RemoteEmbeddingUnavailable("deadline exhausted")
        return original()
    monkeypatch.setattr(e, "_remaining", remaining)
    search = AsyncMock(return_value=[])
    with generation_execution_limits(cancelled=stop.is_set):
        if stopped == "normal":
            assert await retrieve("question", search_similar=search, embedder=e.embed_texts) == []
            search.assert_awaited_once()
        else:
            with pytest.raises(RetrievalError) as caught:
                await retrieve("question", search_similar=search, embedder=e.embed_texts)
            assert isinstance(caught.value.__cause__, e.EmbeddingError)
            search.assert_not_awaited()
    model.encode.assert_called_once()
    assert e._CPU_LOCK.acquire(timeout=.1)
    e._CPU_LOCK.release()


@pytest.mark.parametrize("header,expected", [(None,None),("",None),("bad",None),("NaN",None),
    ("inf",None),("-1",None),("0",None),("2",2.),("0.75",.75),
    ("Thu, 01 Jan 1970 00:00:00 GMT",None),("Fri, 99 Foo 9999 00:00:00 GMT",None)])
def test_retry_after_values(header, expected):
    assert e._retry_after(header) == expected


@pytest.mark.parametrize("aware", [False, True])
def test_retry_after_http_date(aware):
    date = datetime.now(timezone.utc) + timedelta(seconds=30)
    if not aware: date = date.replace(tzinfo=None)
    assert 28 <= e._retry_after(format_datetime(date)) <= 30


@pytest.mark.parametrize("retry_after", [None, "1.25", "invalid"])
def test_429_retry_actually_waits_and_obeys_retry_after(monkeypatch, retry_after):
    clock, dispatches = [0.], []
    monkeypatch.setattr(e.time, "monotonic", lambda: clock[0])
    monkeypatch.setattr(e.time, "sleep", lambda seconds: clock.__setitem__(0, clock[0] + seconds))
    monkeypatch.setattr(e, "settings", lambda: CFG)
    # Keep HTTP parsing and retry policy real; replace only timeout thread transport.
    monkeypatch.setattr(e, "_bounded_embedding", lambda function, timeout: function())
    client = httpx.Client
    def respond(request):
        dispatches.append(clock[0])
        if len(dispatches) == 1:
            return httpx.Response(429, headers={"Retry-After": retry_after} if retry_after else {})
        return httpx.Response(200, json={"data": [{"index": 0, "embedding": VECTOR[0]}]})
    monkeypatch.setattr(e.httpx, "Client", lambda **kwargs: client(transport=httpx.MockTransport(respond), **kwargs))
    assert e.embed_texts(["text"]) == VECTOR
    assert dispatches == pytest.approx([0., 1.25 if retry_after == "1.25" else .5])


@pytest.mark.parametrize("mode", ["cancel", "deadline", "cannot_fit"])
def test_wait_never_dispatches_retry_after_stop_or_without_budget(monkeypatch, mode):
    clock, stop = [0.], Event()
    monkeypatch.setattr(e.time, "monotonic", lambda: clock[0])
    def sleep(seconds):
        if mode == "cancel": stop.set()
        else: clock[0] = 4.
    monkeypatch.setattr(e.time, "sleep", sleep)
    monkeypatch.setattr(e, "settings", lambda: CFG)
    monkeypatch.setattr(e, "_bounded_embedding", lambda function, timeout: function())
    remote = Mock(side_effect=e.RemoteEmbeddingUnavailable("429", retry_after=10 if mode == "cannot_fit" else None))
    cpu = Mock(return_value=VECTOR)
    monkeypatch.setattr(e, "_remote_embed_texts", remote)
    monkeypatch.setattr(e, "_cpu_embed_texts", cpu)
    with generation_execution_limits(cancelled=stop.is_set):
        if mode == "cannot_fit": assert e.embed_texts(["a"]) == VECTOR
        else:
            with pytest.raises(e.EmbeddingError): e.embed_texts(["a"])
    assert remote.call_count == 1
    assert cpu.call_count == (1 if mode == "cannot_fit" else 0)


def test_no_retry_keeps_immediate_whole_batch_cpu_fallback(monkeypatch):
    monkeypatch.setattr(e, "settings", lambda: {**CFG, "EMBEDDING_NPU_RETRIES": "0"})
    remote = Mock(side_effect=e.RemoteEmbeddingUnavailable("429"))
    cpu = Mock(return_value=VECTOR)
    monkeypatch.setattr(e, "_remote_embed_texts", remote)
    monkeypatch.setattr(e, "_cpu_embed_texts", cpu)
    wait = Mock(side_effect=AssertionError("default must not wait for a retry"))
    monkeypatch.setattr(e, "_wait_before_retry", wait)
    assert e.embed_texts(["a"]) == VECTOR
    remote.assert_called_once();cpu.assert_called_once();wait.assert_not_called()


def test_default_cpu_discards_result_after_real_context_deadline(monkeypatch):
    clock = [10.]
    monkeypatch.setattr(e.time, "monotonic", lambda: clock[0])
    monkeypatch.setattr(e, "settings", lambda: {"EMBEDDING_BACKEND": "cpu"})
    def cpu(*args):
        clock[0] = 11.
        return VECTOR
    monkeypatch.setattr(e, "_cpu_embed_texts", cpu)
    with generation_execution_limits(deadline=11.):
        with pytest.raises(e.RemoteEmbeddingUnavailable, match="late results discarded"):
            e.embed_texts(["a"])
