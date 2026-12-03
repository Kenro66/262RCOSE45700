"""Deterministic request boundaries; no real NPU or CPU model downloads."""
from concurrent.futures import ThreadPoolExecutor
from threading import Event, RLock
from unittest.mock import Mock

import httpx
import pytest

from app.adapters import embedding as e
from app.adapters.generation import generation_execution_limits

CFG = {"EMBEDDING_BACKEND": "furiosa", "EMBEDDING_PROVIDER_COMPATIBILITY_CONFIRMED": "true",
       "EMBEDDING_MODEL": "synthetic", "FURIOSA_EMBEDDING_URL": "https://npu.invalid/embeddings",
       "FURIOSA_EMBEDDING_MODEL": "synthetic", "EMBEDDING_BATCH_SIZE": "1",
       "EMBEDDING_TOTAL_TIMEOUT_SECONDS": "1", "FURIOSA_RETRIEVAL_TIMEOUT_SECONDS": ".1"}
VECTOR = [[1.] * 1024]


@pytest.mark.parametrize("mode", ["between", "late_batch", "cancel"])
def test_remote_batches_share_budget_and_stop_before_next(monkeypatch, mode):
    clock, stop, calls = [0.], Event(), []
    client = httpx.Client
    monkeypatch.setattr(e.time, "monotonic", lambda: clock[0])
    def respond(request):
        calls.append(request)
        if mode == "cancel": stop.set()
        elif mode == "late_batch": clock[0] = 2.
        return httpx.Response(200, json={"data": [{"index": 0, "embedding": VECTOR[0]}]})
    monkeypatch.setattr(e.httpx, "Client", lambda **kw: client(transport=httpx.MockTransport(respond), **kw))
    parse = e._remote_rows
    def parsed(*args):
        result = parse(*args)
        if mode == "between": clock[0] = 2.
        return result
    monkeypatch.setattr(e, "_remote_rows", parsed)
    with generation_execution_limits(deadline=1., cancelled=stop.is_set):
        with pytest.raises(e.EmbeddingError): e._remote_embed_texts(["a", "b"], CFG)
    assert len(calls) == 1


def test_npu_per_batch_http_timeout_decreases(monkeypatch):
    clock, seen = [0.], []
    client = httpx.Client
    monkeypatch.setattr(e.time, "monotonic", lambda: clock[0])
    def respond(request):
        seen.append(request.extensions["timeout"]["read"])
        clock[0] += .02
        return httpx.Response(200, json={"data": [{"index": 0, "embedding": VECTOR[0]}]})
    monkeypatch.setattr(e.httpx, "Client", lambda **kw: client(transport=httpx.MockTransport(respond), **kw))
    assert len(e._remote_embed_texts(["a", "b"], CFG)) == 2
    assert seen == pytest.approx([.1, .08])


@pytest.mark.parametrize("stop_kind", ["deadline", "cancel"])
def test_expired_cancelled_waiter_cannot_infer_and_releases_lock(monkeypatch, stop_kind):
    clock, stop = [0.], Event()
    class GrantAfterStop:
        def acquire(self, *, timeout):
            assert 0 < timeout <= .05
            if stop_kind == "deadline": clock[0] = 2.
            else: stop.set()
            return True
        release = Mock()
    lock, inference = GrantAfterStop(), Mock(return_value=VECTOR)
    monkeypatch.setattr(e, "_CPU_LOCK", lock)
    monkeypatch.setattr(e.time, "monotonic", lambda: clock[0])
    monkeypatch.setattr(e, "settings", lambda: {"EMBEDDING_BACKEND": "cpu"})
    monkeypatch.setattr(e, "_cpu_embed_texts", inference)
    with generation_execution_limits(deadline=1., cancelled=stop.is_set):
        with pytest.raises(e.EmbeddingError): e.embed_texts(["a"])
    inference.assert_not_called()
    lock.release.assert_called_once()


def test_expired_cpu_model_load_does_not_start_encode(monkeypatch):
    clock, model = [0.], Mock()
    def load(*args): clock[0] = 2.; return model
    monkeypatch.setattr(e.time, "monotonic", lambda: clock[0])
    monkeypatch.setattr(e, "_model", load)
    with generation_execution_limits(deadline=1.):
        with pytest.raises(e.EmbeddingError): e._cpu_embed_texts(["a"], CFG)
    model.encode.assert_not_called()


def test_timed_out_cpu_waiter_does_not_block_next_normal_request(monkeypatch):
    lock, acquired, release, attempted = RLock(), Event(), Event(), Event()
    class WatchedLock:
        def acquire(self, **kwargs): attempted.set(); return lock.acquire(**kwargs)
        def release(self): lock.release()
    monkeypatch.setattr(e, "_CPU_LOCK", WatchedLock())
    monkeypatch.setattr(e, "settings", lambda: CFG)
    monkeypatch.setattr(e, "_remote_embed_texts", Mock(side_effect=e.RemoteEmbeddingUnavailable("unavailable")))
    inference = Mock(return_value=VECTOR)
    monkeypatch.setattr(e, "_cpu_embed_texts", inference)
    def hold():
        with lock: acquired.set(); assert release.wait(3)
    def cpu():
        with e._cpu_slot(): return inference(["a"], CFG)
    def waiting():
        with generation_execution_limits(cancelled=lambda: False):
            return e._bounded_embedding(cpu, .05)
    with ThreadPoolExecutor(max_workers=2) as pool:
        holder = pool.submit(hold)
        assert acquired.wait(2)
        waiter = pool.submit(waiting)
        assert attempted.wait(2)
        try:
            with pytest.raises(e.EmbeddingError): waiter.result(timeout=2)
        finally: release.set(); holder.result(timeout=2)
    inference.assert_not_called()
    assert e.embed_texts(["normal"]) == VECTOR
    inference.assert_called_once()


@pytest.mark.parametrize("budget", ["remaining", "exhausted", "cancelled"])
def test_fallback_requires_remaining_budget(monkeypatch, budget):
    clock, stopped, cpu = [0.], Event(), Mock(return_value=VECTOR)
    def remote(*args):
        if budget == "exhausted": clock[0] = 2.
        if budget == "cancelled": stopped.set()
        raise e.RemoteEmbeddingUnavailable("unavailable")
    monkeypatch.setattr(e.time, "monotonic", lambda: clock[0])
    monkeypatch.setattr(e, "settings", lambda: CFG)
    monkeypatch.setattr(e, "_remote_embed_texts", remote)
    monkeypatch.setattr(e, "_cpu_embed_texts", cpu)
    with generation_execution_limits(cancelled=stopped.is_set):
        if budget == "remaining": assert e.embed_texts(["a"]) == VECTOR
        else:
            with pytest.raises(e.EmbeddingError): e.embed_texts(["a"])
    assert cpu.call_count == (1 if budget == "remaining" else 0)


@pytest.mark.parametrize("cancel", [False, True])
def test_stopped_worker_does_not_send_later_npu_batches(monkeypatch, cancel):
    entered, release, done, stop = Event(), Event(), Event(), Event()
    calls, client = [], httpx.Client
    monkeypatch.setattr(e, "settings", lambda: CFG)
    cpu = Mock(return_value=VECTOR * 2)
    monkeypatch.setattr(e, "_cpu_embed_texts", cpu)
    def respond(request):
        calls.append(request)
        entered.set()
        assert release.wait(3)
        return httpx.Response(200, json={"data": [{"index": 0, "embedding": VECTOR[0]}]})
    monkeypatch.setattr(e.httpx, "Client", lambda **kw: client(transport=httpx.MockTransport(respond), **kw))
    original = e._remote_embed_texts
    def observed(*args):
        try: return original(*args)
        finally: done.set()
    monkeypatch.setattr(e, "_remote_embed_texts", observed)
    def work():
        with generation_execution_limits(cancelled=stop.is_set): return e.embed_texts(["a", "b"])
    with ThreadPoolExecutor(max_workers=1) as pool:
        task = pool.submit(work)
        assert entered.wait(2)
        if cancel: stop.set()
        try:
            if cancel:
                with pytest.raises(e.EmbeddingError): task.result(timeout=2)
            else:
                assert task.result(timeout=2) == VECTOR * 2
        finally: release.set()
        assert done.wait(2)
    assert len(calls) == 1
    if cancel: cpu.assert_not_called()
    else: cpu.assert_called_once()  # The total request still has CPU budget.


def test_cpu_lock_busy_checks_cancellation_without_acquiring(monkeypatch):
    stop = Event()
    class BusyLock:
        def acquire(self, **kwargs):
            stop.set()
            return False
        release = Mock()
    lock, cpu = BusyLock(), Mock()
    monkeypatch.setattr(e, "_CPU_LOCK", lock)
    monkeypatch.setattr(e, "_cpu_embed_texts", cpu)
    monkeypatch.setattr(e, "settings", lambda: {"EMBEDDING_BACKEND": "cpu"})
    with generation_execution_limits(cancelled=stop.is_set):
        with pytest.raises(e.EmbeddingError, match="cancelled"): e.embed_texts(["a"])
    lock.release.assert_not_called()
    cpu.assert_not_called()


@pytest.mark.parametrize("phase", ["before_next_batch", "late_response"])
def test_remote_local_deadline_without_outer_context(monkeypatch, phase):
    """Direct adapter callers also share one timeout across all NPU batches."""
    clock, calls = [0.], []
    client = httpx.Client
    monkeypatch.setattr(e.time, "monotonic", lambda: clock[0])
    def respond(request):
        calls.append(request)
        if phase == "late_response": clock[0] = .2
        return httpx.Response(200, json={"data": [{"index": 0, "embedding": VECTOR[0]}]})
    monkeypatch.setattr(e.httpx, "Client", lambda **kw: client(transport=httpx.MockTransport(respond), **kw))
    original = e._remote_rows
    def parse(*args):
        result = original(*args)
        if phase == "before_next_batch": clock[0] = .2
        return result
    monkeypatch.setattr(e, "_remote_rows", parse)
    message = "before next NPU batch" if phase == "before_next_batch" else "late NPU batch discarded"
    with pytest.raises(e.RemoteEmbeddingUnavailable, match=message):
        e._remote_embed_texts(["a", "b"], CFG)
    assert len(calls) == 1
    assert e._execution_limits.get() == (None, None)


def test_external_deadline_caps_npu_and_valid_cpu_fallback(monkeypatch):
    clock, observed = [0.], []
    monkeypatch.setattr(e.time, "monotonic", lambda: clock[0])
    monkeypatch.setattr(e, "settings", lambda: {**CFG, "EMBEDDING_TOTAL_TIMEOUT_SECONDS": "10",
                                               "FURIOSA_RETRIEVAL_TIMEOUT_SECONDS": "5"})
    def remote(*args):
        observed.append(("npu", e._execution_limits.get()[0]))
        clock[0] = .25
        raise e.RemoteEmbeddingUnavailable("connection failed with remaining budget")
    def cpu(*args):
        observed.append(("cpu", e._execution_limits.get()[0]))
        clock[0] = .5
        return VECTOR
    monkeypatch.setattr(e, "_remote_embed_texts", remote)
    monkeypatch.setattr(e, "_cpu_embed_texts", cpu)
    with generation_execution_limits(deadline=1.):
        assert e.embed_texts(["a"]) == VECTOR
        assert e._execution_limits.get()[0] == 1.
    assert observed == [("npu", 1.), ("cpu", 1.)]
    assert e._execution_limits.get() == (None, None)
