import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

import numpy as np
import httpx

from app.adapters.embedding import EmbeddingError, embed_chunks, embed_texts
from app.contracts import Chunk


class EmbeddingTests(unittest.TestCase):
    def setUp(self):
        env = patch.dict(os.environ, {"EMBEDDING_BACKEND": "cpu", "EMBEDDING_MODEL": "test-model", "EMBEDDING_BASE_URL": "", "EMBEDDING_DIMENSION": "1024", "EMBEDDING_BATCH_SIZE": "1", "EMBEDDING_MAX_LENGTH": "8192"})
        env.start()
        self.addCleanup(env.stop)

    def model(self, rows):
        model = Mock()
        model.encode.return_value = {"dense_vecs": np.asarray(rows)}
        return model

    def test_bilingual_order(self):
        model = self.model([[1.] * 1024, [2.] * 1024])
        with patch("app.adapters.embedding._model", return_value=model):
            result = embed_texts(["\u4e2d\u6587", "\ud55c\uad6d\uc5b4"])
        self.assertEqual([v[0] for v in result], [1., 2.])
        self.assertEqual([len(v) for v in result], [1024, 1024])
        self.assertFalse(model.encode.call_args.kwargs["return_sparse"])

    def test_bad_vectors(self):
        for rows in ([[1.]], [[float("nan")] * 1024], [[0.] * 1024], [[1.] * 1024] * 2):
            with self.subTest(rows=len(rows)), patch("app.adapters.embedding._model", return_value=self.model(rows)):
                with self.assertRaises(EmbeddingError):
                    embed_texts(["hello"])

    def test_invalid_input(self):
        for texts in ("hello", [""], ["  "], [None]):
            with self.subTest(texts=texts), self.assertRaises(ValueError):
                embed_texts(texts)
        with patch("app.adapters.embedding._model") as model:
            self.assertEqual(embed_texts([]), [])
            model.assert_not_called()

    def test_failure_is_not_silenced(self):
        with patch("app.adapters.embedding._model", side_effect=OSError("load failed")):
            with self.assertRaisesRegex(EmbeddingError, "inference failed") as error:
                embed_texts(["hello"])
            self.assertIsInstance(error.exception.__cause__, OSError)

    def test_remote_is_not_silently_ignored(self):
        with patch.dict(os.environ, {"EMBEDDING_BASE_URL": "http://127.0.0.1:1/v1"}):
            with self.assertRaisesRegex(EmbeddingError, "CPU mode"):
                embed_texts(["hello"])

    def remote(self, body=None, failure=None):
        config = {"EMBEDDING_BACKEND": "furiosa", "EMBEDDING_PROVIDER_COMPATIBILITY_CONFIRMED":"true", "FURIOSA_EMBEDDING_URL": "http://synthetic.invalid/v1/embeddings",
                  "FURIOSA_EMBEDDING_MODEL": "synthetic-bge", "EMBEDDING_BATCH_SIZE": "2"}
        env = patch.dict(os.environ, config)
        env.start()
        self.addCleanup(env.stop)
        client = patch("app.adapters.embedding.httpx.Client")
        factory = client.start()
        self.addCleanup(client.stop)
        post = factory.return_value.__enter__.return_value.post
        if failure is not None:
            post.side_effect = failure
        else:
            post.return_value.json.return_value = body
        return post

    def test_remote_batches_restore_order_without_loading_cpu(self):
        post = self.remote()
        post.side_effect = [Mock(json=Mock(return_value={"data": [
            {"index": 1, "embedding": [2.] * 1024}, {"index": 0, "embedding": [1.] * 1024}]})),
            Mock(json=Mock(return_value={"data": [{"index": 0, "embedding": [3.] * 1024}]}))]
        with patch("app.adapters.embedding._model") as cpu:
            vectors = embed_texts(["中文", "한국어", "third"])
        self.assertEqual([v[0] for v in vectors], [1., 2., 3.])
        self.assertEqual([c.kwargs["json"]["input"] for c in post.call_args_list], [["中文", "한국어"], ["third"]])
        self.assertTrue(all(set(c.kwargs) == {"json", "timeout"} for c in post.call_args_list))
        self.assertTrue(all(0 < c.kwargs["timeout"].read <= 10 for c in post.call_args_list))
        cpu.assert_not_called()

    def test_remote_rejects_invalid_indices_vectors_and_models(self):
        valid = {"index": 0, "embedding": [1.] * 1024}
        bodies = [None, {}, {"data": []}, {"data": [None]},
                  {"model": "wrong", "data": [valid]},
                  *[{"data": [{**valid, "index": index}]} for index in (True, -1, 1, "0")],
                  *[{"data": [{"index": 0, "embedding": vector}]} for vector in
                    ([1.], [0.] * 1024, [float('nan')] * 1024, [float('inf')] * 1024,
                     [True] * 1024, ['1'] * 1024)]]
        post = self.remote()
        for body in bodies:
            with self.subTest(body_type=type(body).__name__):
                post.return_value.json.return_value = body
                with self.assertRaises(EmbeddingError):
                    embed_texts(["text"])
        post.return_value.json.return_value = {"data": [valid, valid]}
        with self.assertRaisesRegex(EmbeddingError, "index"):
            embed_texts(["a", "b"])

    def test_remote_technical_failures_use_cpu_without_retry(self):
        post = self.remote()
        request = httpx.Request("POST", "http://synthetic.invalid")
        failures = [httpx.ConnectError("sensitive-detail"), httpx.ReadTimeout("sensitive-detail"),
                    httpx.HTTPStatusError("sensitive-detail", request=request,
                                          response=httpx.Response(429, request=request))]
        with patch("app.adapters.embedding._cpu_embed_texts", return_value=[[1.] * 1024]) as cpu:
            for failure in failures:
                post.reset_mock(); post.side_effect = failure
                self.assertEqual(embed_texts(["text"]), [[1.] * 1024])
                self.assertEqual(post.call_count, 1)
        self.assertEqual(cpu.call_count, 3)

    def test_remote_bad_json_config_and_explicit_cpu_switch(self):
        post = self.remote()
        post.return_value.json.side_effect = ValueError("sensitive-response")
        with self.assertRaisesRegex(EmbeddingError, "invalid JSON"):
            embed_texts(["text"])
        for update in ({"FURIOSA_EMBEDDING_URL": "http://u:secret@host/v1/embeddings"},
                       {"FURIOSA_EMBEDDING_MODEL": ""}, {"EMBEDDING_DIMENSION": "768"},
                       {"FURIOSA_RETRIEVAL_TIMEOUT_SECONDS": "nan"}, {"EMBEDDING_BATCH_SIZE": "0"},
                       {"EMBEDDING_BACKEND": "unknown"}):
            with self.subTest(update=list(update)), patch.dict(os.environ, update):
                post.reset_mock()
                with self.assertRaises(EmbeddingError):
                    embed_texts(["text"])
                post.assert_not_called()
        with patch.dict(os.environ, {"EMBEDDING_BACKEND": "cpu"}), patch("app.adapters.embedding._model", return_value=self.model([[1.] * 1024])) as cpu:
            self.assertEqual(len(embed_texts(["text"])[0]), 1024)
            cpu.assert_called_once()

    def test_remote_chunk_preprocessing_and_ids_unchanged(self):
        post = self.remote({"data": [{"index": 0, "embedding": [1.] * 1024}]})
        chunk = Chunk(chunk_id="synthetic", document_id="doc", chunk_index=0, page_index=0,
                      page_number=1, text="正文", section_title="标题", token_count=0,
                      char_count=2, language="zh", content_hash=None)
        before = chunk.model_dump()
        records = embed_chunks([chunk])
        self.assertEqual(post.call_args.kwargs["json"]["input"], ["标题\n\n正文"])
        self.assertEqual(records[0].chunk_id, "synthetic")
        self.assertEqual(chunk.model_dump(), before)

    def test_chunk_mapping_and_input(self):
        chunk = Chunk(chunk_id="c1", document_id="d1", chunk_index=0, page_index=0, page_number=1,
                      text="body", section_title="title", language="en", token_count=1, char_count=4, content_hash=None)
        with patch("app.adapters.embedding.embed_texts", return_value=[[1.] * 1024]) as embed:
            result = embed_chunks([chunk])
            embed.assert_called_once_with(["title\n\nbody"])
            self.assertEqual(result[0].chunk_id, "c1")
            self.assertEqual(chunk.text, "body")
        chunk.text = " "
        with self.assertRaises(ValueError):
            embed_chunks([chunk])

    def test_env_file_changes_model_without_code_changes(self):
        from app.adapters import config

        # Use the real dotenv parser while redirecting only the config file path.
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / ".env"
            model = self.model([[1.] * 1024])
            original = config.dotenv_values
            with patch.dict(os.environ, {}, clear=True), patch.object(config, "dotenv_values", side_effect=lambda _: original(path)), patch("app.adapters.embedding._model", return_value=model) as load:
                for name in ("model-a", "model-b"):
                    path.write_text(f"EMBEDDING_MODEL={name}\n", encoding="utf-8")
                    embed_texts(["hello"])
                    self.assertEqual(load.call_args.args[0], name)


if __name__ == "__main__":
    unittest.main()

import pytest


def test_unverified_provider_switch_never_calls_any_model(monkeypatch):
    from app.adapters import embedding as e
    monkeypatch.setattr(e,'settings',lambda:{'EMBEDDING_BACKEND':'furiosa'})
    monkeypatch.setattr(e,'_remote_embed_texts',lambda *a:pytest.fail('network forbidden'))
    with pytest.raises(EmbeddingError,match='provenance'):embed_texts(['a'])


def test_partial_batch_discard_and_retry_limit(monkeypatch):
    from app.adapters import embedding as e
    cfg={'EMBEDDING_BACKEND':'furiosa','EMBEDDING_PROVIDER_COMPATIBILITY_CONFIRMED':'true','EMBEDDING_NPU_RETRIES':'1'}
    monkeypatch.setattr(e,'settings',lambda:cfg)
    remote=Mock(side_effect=e.RemoteEmbeddingUnavailable('synthetic failure after partial result'))
    cpu=Mock(return_value=[[2.]*1024,[3.]*1024])
    monkeypatch.setattr(e,'_remote_embed_texts',remote);monkeypatch.setattr(e,'_cpu_embed_texts',cpu)
    assert [v[0] for v in embed_texts(['a','b'])]==[2.,3.]
    assert remote.call_count==2
    cpu.assert_called_once_with(['a','b'],{**cfg,'EMBEDDING_BASE_URL':''})


def test_cpu_inference_is_serialized_between_callers(monkeypatch):
    import threading,time
    from concurrent.futures import ThreadPoolExecutor
    from app.adapters import embedding as e
    active=0;peak=0;lock=threading.Lock()
    monkeypatch.setattr(e,'settings',lambda:{'EMBEDDING_BACKEND':'cpu'})
    def cpu(texts,config):
        nonlocal active,peak
        with lock:active+=1;peak=max(peak,active)
        time.sleep(.02)
        with lock:active-=1
        return [[1.]*1024]
    monkeypatch.setattr(e,'_cpu_embed_texts',cpu)
    with ThreadPoolExecutor(max_workers=3) as pool:assert len(list(pool.map(embed_texts,[['a'],['b'],['c']])))==3
    assert peak==1


@pytest.mark.parametrize('status',[400,401,403,503])
def test_http_status_fallback_policy(monkeypatch,status):
    from app.adapters import embedding as e
    cfg={'EMBEDDING_BACKEND':'furiosa','EMBEDDING_PROVIDER_COMPATIBILITY_CONFIRMED':'true','FURIOSA_EMBEDDING_URL':'http://synthetic.invalid/v1/embeddings','FURIOSA_EMBEDDING_MODEL':'synthetic'}
    monkeypatch.setattr(e,'settings',lambda:cfg)
    client=httpx.Client
    monkeypatch.setattr(e.httpx,'Client',lambda **kw:client(transport=httpx.MockTransport(lambda r:httpx.Response(status)),**kw))
    cpu=Mock(return_value=[[1.]*1024]);monkeypatch.setattr(e,'_cpu_embed_texts',cpu)
    if status==503:assert embed_texts(['a'])==[[1.]*1024]
    else:
        with pytest.raises(EmbeddingError):embed_texts(['a'])
        cpu.assert_not_called()


def test_total_deadline_does_not_start_cpu_after_budget_exhaustion(monkeypatch):
    import threading
    from app.adapters import embedding as e
    released=threading.Event();cpu=Mock()
    cfg={'EMBEDDING_BACKEND':'furiosa','EMBEDDING_PROVIDER_COMPATIBILITY_CONFIRMED':'true','EMBEDDING_TOTAL_TIMEOUT_SECONDS':'.03','FURIOSA_RETRIEVAL_TIMEOUT_SECONDS':'1'}
    monkeypatch.setattr(e,'settings',lambda:cfg)
    monkeypatch.setattr(e,'_remote_embed_texts',lambda *a:released.wait(2))
    monkeypatch.setattr(e,'_cpu_embed_texts',cpu)
    try:
        with pytest.raises(EmbeddingError,match='remaining'):embed_texts(['a'])
        cpu.assert_not_called()
    finally:released.set()


def test_completed_embedding_result_after_deadline_is_rejected(monkeypatch):
    from app.adapters import embedding as e
    clock = [10.0]
    future = Mock()
    def completed(**kwargs):
        assert kwargs['timeout'] == 1.0
        clock[0] = 11.0
        return [[1.] * 1024]
    future.result.side_effect = completed
    executor = Mock()
    executor.submit.return_value = future
    monkeypatch.setattr(e, 'ThreadPoolExecutor', Mock(return_value=executor))
    monkeypatch.setattr(e.time, 'monotonic', lambda: clock[0])
    with pytest.raises(e.RemoteEmbeddingUnavailable, match='late results discarded'):
        e._bounded_embedding(lambda: None, 1.0)
    future.result.assert_called_once()
    executor.shutdown.assert_called_once_with(wait=False, cancel_futures=True)


@pytest.mark.parametrize('invalid', [
    {'EMBEDDING_PROVIDER_COMPATIBILITY_CONFIRMED': 'yes'},
    {'EMBEDDING_INDEX_PROVIDER': 'unknown'},
])
def test_invalid_provenance_never_starts_either_provider(monkeypatch, invalid):
    from app.adapters import embedding as e
    monkeypatch.setattr(e, 'settings', lambda: {'EMBEDDING_BACKEND': 'cpu', **invalid})
    remote = Mock()
    cpu = Mock()
    monkeypatch.setattr(e, '_remote_embed_texts', remote)
    monkeypatch.setattr(e, '_cpu_embed_texts', cpu)
    with pytest.raises(EmbeddingError, match='Invalid embedding provenance configuration'):
        embed_texts(['synthetic'])
    remote.assert_not_called()
    cpu.assert_not_called()


@pytest.mark.parametrize('after_first_attempt', [False, True])
def test_expired_total_budget_prevents_initial_or_retry_dispatch(monkeypatch, after_first_attempt):
    from app.adapters import embedding as e
    clock = [10.0]
    times = iter([10.0, 12.0])
    monkeypatch.setattr(e.time, 'monotonic', lambda: clock[0] if after_first_attempt else next(times))
    monkeypatch.setattr(e, 'settings', lambda: {
        'EMBEDDING_BACKEND': 'furiosa', 'EMBEDDING_PROVIDER_COMPATIBILITY_CONFIRMED': 'true',
        'EMBEDDING_TOTAL_TIMEOUT_SECONDS': '1', 'EMBEDDING_NPU_RETRIES': '1'})
    def first_attempt(*args):
        clock[0] = 12.0
        raise e.RemoteEmbeddingUnavailable('first attempt exhausted budget')
    bounded = Mock(side_effect=first_attempt)
    cpu = Mock()
    remote = Mock()
    monkeypatch.setattr(e, '_bounded_embedding', bounded)
    monkeypatch.setattr(e, '_cpu_embed_texts', cpu)
    monkeypatch.setattr(e, '_remote_embed_texts', remote)
    with pytest.raises(EmbeddingError, match='Embedding total deadline exhausted'):
        embed_texts(['synthetic'])
    assert bounded.call_count == (1 if after_first_attempt else 0)
    cpu.assert_not_called()
    remote.assert_not_called()
