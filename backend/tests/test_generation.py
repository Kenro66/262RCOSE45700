import json
from unittest.mock import Mock

import httpx
import os
import socket
import tempfile
import threading
import unittest
import pytest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from unittest.mock import patch

from app.adapters import config
from app.adapters.generation import GenerationError, generate, generate_text


TOOL = {"type": "function", "function": {"name": "lookup_policy", "description": "Look up a policy", "parameters": {"type": "object", "properties": {}}}}


class GenerationTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.received = []

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *args):
                pass

            def do_POST(self):
                payload = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
                cls.received.append((self.path, payload))
                if payload["model"] == "http-error":
                    self.send_error(503)
                    return
                self.send_response(200)
                self.end_headers()
                if payload["model"] == "bad-json":
                    self.wfile.write(b"invalid")
                    return
                if payload["model"] == "tools-only":
                    message = {"content": None, "tool_calls": [{"id": "call-1", "type": "function", "function": {"name": "lookup_policy", "arguments": "{}"}}]}
                else:
                    message = {"content": "" if payload["model"] == "empty" else "Test transport response"}
                self.wfile.write(json.dumps({"choices": [{"message": message}]}).encode())

        cls.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        cls.thread = threading.Thread(target=cls.server.serve_forever, daemon=True)
        cls.thread.start()

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown()
        cls.server.server_close()
        cls.thread.join()

    def setUp(self):
        self.base = f"http://127.0.0.1:{self.server.server_port}/v1"
        env = patch.dict(os.environ, {"GENERATION_PROFILE": "legacy", "GENERATION_MODEL": "test", "GENERATION_BASE_URL": self.base, "GENERATION_API_KEY": "", "GENERATION_TIMEOUT_SECONDS": "3"})
        env.start()
        self.addCleanup(env.stop)

    def test_real_http_transport_and_tools(self):
        self.assertTrue(generate_text("Example question", tools=[TOOL]))
        path, payload = self.received[-1]
        self.assertEqual(path, "/v1/chat/completions")
        self.assertEqual(payload["tools"], [TOOL])

    def test_tool_calls_are_preserved(self):
        with patch.dict(os.environ, {"GENERATION_MODEL": "tools-only"}):
            self.assertEqual(generate("Question", tools=[TOOL]).tool_calls[0]["function"]["name"], "lookup_policy")
            with self.assertRaisesRegex(GenerationError, "tool calls only"):
                generate_text("Question", tools=[TOOL])

    def test_bad_responses_raise(self):
        for model in ("http-error", "empty", "bad-json"):
            with self.subTest(model=model), patch.dict(os.environ, {"GENERATION_MODEL": model}):
                with self.assertRaises(GenerationError):
                    generate_text("Question")

    def test_unavailable_endpoint_really_raises(self):
        # The port is bound but not listening, so no other service can claim it.
        with socket.socket() as blocked:
            blocked.bind(("127.0.0.1", 0))
            with patch.dict(os.environ, {"GENERATION_BASE_URL": f"http://127.0.0.1:{blocked.getsockname()[1]}/v1"}):
                with self.assertRaisesRegex(GenerationError, "connection failed"):
                    generate_text("Question")

    def test_only_env_edits_change_model_and_address(self):
        original = config.dotenv_values
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / ".env"
            with patch.dict(os.environ, {}, clear=True), patch.object(config, "dotenv_values", side_effect=lambda _: original(path)):
                for model, api_root in (("model-a", "/api-a"), ("model-b", "/api-b")):
                    base = f"http://127.0.0.1:{self.server.server_port}{api_root}"
                    path.write_text(f"GENERATION_MODEL={model}\nGENERATION_BASE_URL={base}\n", encoding="utf-8")
                    self.assertTrue(generate_text("Question"))
                    endpoint, body = self.received[-1]
                    self.assertEqual(body["model"], model)
                    self.assertEqual(endpoint, api_root + "/chat/completions")

    def test_configuration_errors(self):
        for values in ({"GENERATION_MODEL": ""}, {"GENERATION_BASE_URL": "file:///tmp"}, {"GENERATION_BASE_URL": "http://127.0.0.1:bad/v1"}, {"GENERATION_TIMEOUT_SECONDS": "nan"}):
            with self.subTest(values=values), patch.dict(os.environ, values):
                with self.assertRaises(GenerationError):
                    generate_text("Question")


# Mock transport only: no model Endpoint is contacted.
def test_optional_schema_parameters_and_explicit_provider(monkeypatch):
    import httpx
    from app.adapters import generation
    received = []
    client = httpx.Client
    def respond(request):
        received.append((str(request.url), json.loads(request.content), request.headers.get("Authorization")))
        return httpx.Response(200, json={"choices": [{"message": {"content": '{"answer":"ok","insufficient_evidence":false}'}}]})
    monkeypatch.setattr(generation.httpx, "Client", lambda **kw: client(transport=httpx.MockTransport(respond), **kw))
    monkeypatch.setattr(generation, "settings", lambda: {"GENERATION_MODEL": "school", "GENERATION_BASE_URL": "https://school.invalid/v1"})
    schema = {"type": "json_schema", "json_schema": {"name": "answer", "strict": True, "schema": {"type": "object"}}}
    provider = {"GENERATION_MODEL": "gemma", "GENERATION_BASE_URL": "https://gemma.invalid/v1", "GENERATION_API_KEY": "synthetic-key"}
    generate_text("test", response_format=schema, max_tokens=2048, temperature=0.6, provider_config=provider)
    url, body, auth = received[-1]
    assert url == "https://gemma.invalid/v1/chat/completions"
    assert body["model"] == "gemma" and body["response_format"] == schema
    assert body["max_tokens"] == 2048 and body["temperature"] == 0.6 and auth == "Bearer synthetic-key"
    generate_text("single")
    assert received[-1][1] == {"model": "school", "messages": [{"role": "user", "content": "single"}]}
    assert received[-1][2] is None


def test_optional_parameters_fail_before_network(monkeypatch):
    import pytest
    from app.adapters import generation
    monkeypatch.setattr(generation.httpx, "Client", lambda **kw: pytest.fail("must not send"))
    for options in ({"max_tokens": 0}, {"max_tokens": True}, {"temperature": float("nan")},
                    {"temperature": True}, {"temperature": 3}, {"response_format": []}):
        with pytest.raises(ValueError):
            generate_text("test", **options)


def test_schema_rejection_is_not_silently_retried_or_downgraded(monkeypatch):
    import httpx
    import pytest
    from app.adapters import generation
    calls = []
    client = httpx.Client
    def reject(request):
        calls.append(json.loads(request.content))
        return httpx.Response(400, json={"error": "unsupported schema"})
    monkeypatch.setattr(generation.httpx, "Client", lambda **kw: client(transport=httpx.MockTransport(reject), **kw))
    with pytest.raises(GenerationError, match="HTTP 400"):
        generate_text("test", response_format={"type": "json_schema"}, provider_config={
            "GENERATION_MODEL": "gemma", "GENERATION_BASE_URL": "https://gemma.invalid/v1"})
    assert len(calls) == 1 and calls[0]["response_format"] == {"type": "json_schema"}


def gemma_profile():
    return {"GENERATION_PROFILE": "furiosa_gemma", "FURIOSA_API_KEY": "synthetic-furiosa",
            "GENERATION_MODEL": "old-school", "GENERATION_BASE_URL": "https://school.invalid/v1",
            "GENERATION_API_KEY": "synthetic-school-must-not-be-used",
            "AGENT_GENERATION_MODEL": "old-agent", "AGENT_GENERATION_BASE_URL": "https://other.invalid/v1",
            "AGENT_GENERATION_API_KEY": "synthetic-other", "EMBEDDING_MODEL": "unchanged-bge",
            "RERANKER_ENABLED": "false"}


def test_shared_gemma_profile_is_atomic_and_generation_only():
    raw = gemma_profile()
    saved = dict(raw)
    value = config.generation_settings(raw)
    assert raw == saved
    for prefix in ("GENERATION_", "AGENT_GENERATION_"):
        assert value[prefix + "MODEL"] == config.GEMMA_MODEL
        assert value[prefix + "BASE_URL"] == config.GEMMA_BASE_URL
        assert value[prefix + "API_KEY"] == "synthetic-furiosa"
        assert value[prefix + "MAX_TOKENS"] == "2048"
    assert value["EMBEDDING_MODEL"] == raw["EMBEDDING_MODEL"]
    assert value["RERANKER_ENABLED"] == raw["RERANKER_ENABLED"]
    assert value["AGENT_GENERATION_JSON_SCHEMA_ENABLED"] == "true"
    legacy = {**raw, "GENERATION_PROFILE": "legacy"}
    assert config.generation_settings(legacy) == legacy


def test_gemma_profile_reads_local_key_without_overwriting_file(tmp_path):
    key = tmp_path / "furiosa.env"
    key.write_text("FURIOSA_API_KEY=synthetic-file-key\n", encoding="utf-8")
    raw = {**gemma_profile(), "FURIOSA_API_KEY": "", "FURIOSA_API_KEY_FILE": str(key)}
    assert config.generation_settings(raw)["GENERATION_API_KEY"] == "synthetic-file-key"
    assert key.read_text() == "FURIOSA_API_KEY=synthetic-file-key\n"


@pytest.mark.parametrize("values", [
    {"GENERATION_PROFILE": "unknown"},
    {"GENERATION_PROFILE": "furiosa_gemma", "FURIOSA_API_KEY": "bad key"},
    {"GENERATION_PROFILE": "furiosa_gemma", "FURIOSA_API_KEY": "非ASCII"},
])
def test_bad_profile_fails_before_network_without_exposing_key(monkeypatch, values):
    from app.adapters import generation
    monkeypatch.setattr(generation, "settings", lambda: values)
    monkeypatch.setattr(generation.httpx, "Client", lambda **kw: pytest.fail("must not dispatch"))
    with pytest.raises(GenerationError) as caught:
        generate_text("test")
    assert values.get("FURIOSA_API_KEY", "secret-not-present") not in str(caught.value)


def test_missing_furiosa_key_never_inherits_school_key(monkeypatch, tmp_path):
    from app.adapters import generation
    raw = {**gemma_profile(), "FURIOSA_API_KEY": "", "FURIOSA_API_KEY_FILE": str(tmp_path / "missing.env")}
    monkeypatch.setattr(generation, "settings", lambda: raw)
    monkeypatch.setattr(generation.httpx, "Client", lambda **kw: pytest.fail("must not dispatch"))
    with pytest.raises(GenerationError, match="legacy credentials are never reused") as caught:
        generate_text("test")
    assert raw["GENERATION_API_KEY"] not in str(caught.value)


@pytest.mark.parametrize("override", [
    {"GENERATION_MAX_TOKENS": "0"}, {"GENERATION_MAX_TOKENS": "invalid"},
    {"GENERATION_TEMPERATURE": "nan"}, {"GENERATION_TEMPERATURE": "3"},
    {"FURIOSA_GENERATION_TIMEOUT_SECONDS": "0"},
])
def test_unified_profile_invalid_parameters_do_not_dispatch(monkeypatch, override):
    from app.adapters import generation
    monkeypatch.setattr(generation, "settings", lambda: {**gemma_profile(), **override})
    monkeypatch.setattr(generation.httpx, "Client", lambda **kw: pytest.fail("must not dispatch"))
    with pytest.raises(GenerationError):
        generate_text("test")


@pytest.mark.parametrize("outcome", ["success", "timeout", "connection", "429", "503", "bad-json"])
def test_unified_profile_adapter_never_dispatches_another_model(monkeypatch, outcome):
    import httpx
    from app.adapters import generation
    calls = []
    client = httpx.Client
    def respond(request):
        body = json.loads(request.content)
        calls.append(body)
        assert str(request.url) == config.GEMMA_BASE_URL + "/chat/completions"
        assert request.headers["Authorization"] == "Bearer synthetic-furiosa"
        assert body["model"] == config.GEMMA_MODEL
        assert body["max_tokens"] == 2048 and body["temperature"] == 0.6
        assert "chat_template_kwargs" not in body  # No unverified Thinking parameter.
        if outcome == "timeout":
            raise httpx.ReadTimeout("synthetic", request=request)
        if outcome == "connection":
            raise httpx.ConnectError("synthetic", request=request)
        if outcome.isdigit():
            return httpx.Response(int(outcome), json={"error": "synthetic"})
        if outcome == "bad-json":
            return httpx.Response(200, content=b"invalid")
        return httpx.Response(200, json={"choices": [{"message": {"content": "ok"}}]})
    monkeypatch.setattr(generation, "settings", gemma_profile)
    monkeypatch.setattr(generation.httpx, "Client", lambda **kw: client(transport=httpx.MockTransport(respond), **kw))
    if outcome == "success":
        assert generate_text("test") == "ok"
    else:
        with pytest.raises(GenerationError):
            generate_text("test")
    assert len(calls) == 1  # No network retry or school fallback.


@pytest.mark.asyncio
async def test_single_rag_uses_shared_gemma_with_original_two_field_answer_contract(monkeypatch):
    import httpx
    from unittest.mock import AsyncMock
    from app.adapters import generation
    from app.qa.orchestrator import answer
    from tests.test_agent_graph import hit, document
    client = httpx.Client
    calls = []
    def respond(request):
        body = json.loads(request.content)
        calls.append(body)
        assert body["model"] == config.GEMMA_MODEL
        return httpx.Response(200, json={"choices": [{"message": {"content": json.dumps({
            "answer": "测试资料规定物品需要申报。[E1]", "insufficient_evidence": False})}}]})
    monkeypatch.setattr(generation, "settings", gemma_profile)
    monkeypatch.setattr("app.qa.orchestrator.settings", gemma_profile)
    monkeypatch.setattr(generation.httpx, "Client", lambda **kw: client(transport=httpx.MockTransport(respond), **kw))
    result = await answer("物品需要申报吗？", retrieve_fn=AsyncMock(return_value=[hit()]),
                          get_documents_fn=AsyncMock(return_value={"doc_1": document()}))
    assert result.status == "ANSWERED" and result.citations[0].evidence_id == "E1"
    assert len(calls) == 1
    schema = calls[0]["response_format"]["json_schema"]
    assert schema["strict"] is True and schema["name"] == "single_answer"
    assert schema["schema"]["required"] == ["answer", "insufficient_evidence"]
    assert schema["schema"]["additionalProperties"] is False

@pytest.mark.parametrize('returned,expected',[('actual-server','actual-server'),(None,'requested'),('','requested')])
def test_generation_preserves_response_model_or_actual_request(monkeypatch,returned,expected):
    import httpx
    from app.adapters import generation
    client=httpx.Client
    monkeypatch.setattr(generation,'settings',lambda:{'GENERATION_MODEL':'requested','GENERATION_BASE_URL':'https://synthetic.invalid/v1'})
    monkeypatch.setattr(generation.httpx,'Client',lambda **kw:client(transport=httpx.MockTransport(lambda request:httpx.Response(200,json={'model':returned,'choices':[{'message':{'content':'text'}}]})),**kw))
    assert generation.generate('test').model_name==expected


@pytest.mark.parametrize('raw', [{}, {'GENERATION_PROFILE': 'legacy'}])
def test_single_schema_legacy_preserves_original_callable(raw):
    from unittest.mock import Mock
    from app.qa.generation import single_generator
    default = Mock(return_value='unchanged')
    messages = [{'role': 'user', 'content': 'synthetic'}]
    generator = single_generator(raw, default)
    assert generator is default
    assert generator(messages) == 'unchanged'
    default.assert_called_once_with(messages)


def test_single_schema_is_fresh_and_does_not_mutate_messages_or_config():
    from copy import deepcopy
    from app.qa.generation import single_generator
    config = {'GENERATION_PROFILE': ' furiosa_gemma '}
    messages = [{'role': 'user', 'content': 'ordinary Single input, no task envelope'}]
    before = deepcopy(messages)
    formats = []
    def default(sent, **kwargs):
        assert sent is messages
        fmt = kwargs['response_format']
        schema = fmt['json_schema']['schema']
        assert fmt['type'] == 'json_schema' and fmt['json_schema']['strict'] is True
        assert schema['properties'] == {'answer': {'type': 'string'}, 'insufficient_evidence': {'type': 'boolean'}}
        assert schema['required'] == ['answer', 'insufficient_evidence']
        assert schema['additionalProperties'] is False
        formats.append(fmt)
        schema['properties']['answer']['type'] = 'invalid-for-next-request'
        return 'raw output remains unchanged'
    generator = single_generator(config, default)
    assert generator(messages) == generator(messages) == 'raw output remains unchanged'
    assert formats[0] is not formats[1]
    assert messages == before and config == {'GENERATION_PROFILE': ' furiosa_gemma '}


@pytest.mark.asyncio
@pytest.mark.parametrize('outcome', ['answer', 'refusal', 'fence', 'invalid_json', 'duplicate',
                                    'wrong_type', 'extra_field', 'unknown_citation', 'unsupported_number', 'http400'])
async def test_single_entry_native_schema_keeps_local_guards_and_model_name(monkeypatch, outcome):
    import httpx
    from unittest.mock import AsyncMock
    from app.adapters import generation
    from app.chat.runtime import answer_question
    from app.qa.orchestrator import AnswerError
    from tests.test_agent_graph import hit, document
    raw = gemma_profile()
    monkeypatch.setattr(generation, 'settings', lambda: raw)
    monkeypatch.setattr('app.qa.orchestrator.settings', lambda: raw)
    source = hit()
    source.text = '测试规则规定需要申报。'
    retrieve = AsyncMock(return_value=[source])
    monkeypatch.setattr('app.qa.retriever.retrieve', retrieve)
    monkeypatch.setattr('app.storage.repo.get_documents', AsyncMock(return_value={'doc_1': document()}))
    body = {'answer': '测试规则规定需要申报。[E1]', 'insufficient_evidence': False}
    if outcome == 'refusal': body['insufficient_evidence'] = True
    if outcome == 'wrong_type': body['insufficient_evidence'] = 'false'
    if outcome == 'extra_field': body['extra'] = 'forbidden'
    if outcome == 'unknown_citation': body['answer'] = '测试规则规定需要申报。[E99]'
    if outcome == 'unsupported_number': body['answer'] = '测试规则允许99999件。[E1]'
    text = json.dumps(body, ensure_ascii=False)
    if outcome == 'fence': text = '```json\n' + text + '\n```'
    if outcome == 'invalid_json': text = 'invalid'
    if outcome == 'duplicate': text = '{"answer":"first", "answer":"second", "insufficient_evidence":false}'
    calls = []
    client_type = httpx.Client
    def respond(request):
        payload = json.loads(request.content)
        calls.append(payload)
        assert payload['model'] == config.GEMMA_MODEL
        schema = payload['response_format']['json_schema']
        assert schema['strict'] is True and schema['name'] == 'single_answer'
        assert schema['schema']['additionalProperties'] is False
        assert payload['max_tokens'] == 2048 and payload['temperature'] == .6
        assert 'task' not in json.loads(payload['messages'][-1]['content'])
        return httpx.Response(400 if outcome == 'http400' else 200, json={
            'model': 'actual-provider-model', 'choices': [{'message': {'content': text}}]})
    monkeypatch.setattr(generation.httpx, 'Client', lambda **kw: client_type(transport=httpx.MockTransport(respond), **kw))
    if outcome == 'http400':
        with pytest.raises(GenerationError, match='HTTP 400'):
            await answer_question('测试规则需要申报吗？')
    elif outcome in ('fence', 'invalid_json', 'duplicate', 'wrong_type', 'extra_field'):
        with pytest.raises(AnswerError):
            await answer_question('测试规则需要申报吗？')
    else:
        result = await answer_question('测试规则需要申报吗？')
        if outcome == 'answer':
            assert result.status == 'ANSWERED' and result.model_name == 'actual-provider-model'
            assert result.citations[0].evidence_id == 'E1'
            assert result.citations[0].quote == source.text
        else:
            assert result.status == 'INSUFFICIENT_EVIDENCE'
            assert result.model_name is None and result.citations == []
    assert len(calls) == 1
    retrieve.assert_awaited_once()



@pytest.mark.parametrize('status',[200,429,503,400,401,403])
def test_model_fallback_http_policy_and_schema(monkeypatch,status):
    import httpx
    from app.adapters import generation
    raw={'GENERATION_MODEL':'primary','GENERATION_BASE_URL':'https://primary.invalid/v1','GENERATION_API_KEY':'primary-key','GENERATION_FALLBACK_ENABLED':'true','GENERATION_FALLBACK_MODEL':'school','GENERATION_FALLBACK_BASE_URL':'https://school.invalid/v1','GENERATION_FALLBACK_API_KEY':'school-key'}
    calls=[];client=httpx.Client;schema={'type':'json_schema'}
    def respond(request):
        body=json.loads(request.content);calls.append(request)
        assert body['response_format']==schema
        expected='primary-key' if len(calls)==1 else 'school-key'
        assert request.headers['authorization']=='Bearer '+expected
        code=status if len(calls)==1 else 200
        return httpx.Response(code,json={'model':'actual-'+body['model'],'choices':[{'message':{'content':'text'}}]})
    monkeypatch.setattr(generation,'settings',lambda:raw)
    monkeypatch.setattr(generation.httpx,'Client',lambda **kw:client(transport=httpx.MockTransport(respond),**kw))
    if status in (400,401,403):
        with pytest.raises(GenerationError):generation.generate('test',response_format=schema)
        assert len(calls)==1
    else:
        result=generation.generate('test',response_format=schema)
        assert result.model_name==('actual-primary' if status==200 else 'actual-school')
        assert len(calls)==(1 if status==200 else 2)

@pytest.mark.parametrize('kind',['timeout','connection','double','cancel','deadline','disabled','school'])
def test_fallback_limits_and_provider_failures(monkeypatch,kind):
    import time,httpx
    from app.adapters import generation as g
    raw={'GENERATION_MODEL':'primary','GENERATION_BASE_URL':'https://primary.invalid/v1','GENERATION_FALLBACK_ENABLED':'false' if kind=='disabled' else 'true','GENERATION_FALLBACK_MODEL':'school','GENERATION_FALLBACK_BASE_URL':'https://school.invalid/v1'}
    if kind=='school':raw.update(GENERATION_MODEL='school',GENERATION_FALLBACK_ENABLED='false')
    calls=[];client=httpx.Client;stopped=[False]
    def respond(request):
        calls.append(request)
        if kind=='cancel':stopped[0]=True
        if len(calls)==1 and kind!='school':
            if kind=='connection':raise httpx.ConnectError('synthetic',request=request)
            raise httpx.ReadTimeout('synthetic',request=request)
        if kind=='double':return httpx.Response(503)
        return httpx.Response(200,json={'model':'school','choices':[{'message':{'content':'answer'}}]})
    monkeypatch.setattr(g,'settings',lambda:raw)
    monkeypatch.setattr(g.httpx,'Client',lambda **kw:client(transport=httpx.MockTransport(respond),**kw))
    with g.generation_execution_limits(deadline=time.monotonic()-1 if kind=='deadline' else None,cancelled=lambda:stopped[0]):
        if kind in ('double','cancel','deadline','disabled'):
            with pytest.raises(GenerationError) as caught:g.generate_text('test')
            assert len(calls)==(0 if kind=='deadline' else 2 if kind=='double' else 1)
            if kind=='double':assert caught.value.primary_error and caught.value.fallback_error
        else:
            with g.capture_generation_models() as records:assert g.generate_text('test')=='answer'
            assert records==['school'] and len(calls)==(1 if kind=='school' else 2)

@pytest.mark.parametrize('cancel',[False,True])
def test_wall_deadline_or_cancel_discards_late_primary_without_fallback(monkeypatch,cancel):
    import threading,time
    from app.adapters import generation as g
    entered=threading.Event();release=threading.Event();stopped=threading.Event();calls=[]
    raw={'GENERATION_MODEL':'primary','GENERATION_BASE_URL':'https://primary.invalid/v1','GENERATION_FALLBACK_ENABLED':'true','GENERATION_FALLBACK_MODEL':'school','GENERATION_FALLBACK_BASE_URL':'https://school.invalid/v1','GENERATION_TOTAL_TIMEOUT_SECONDS':'0.1'}
    def slow(*a,**kw):
        calls.append(kw);entered.set();release.wait(2)
        return g.GenerationResult('late',[],'primary')
    monkeypatch.setattr(g,'settings',lambda:raw);monkeypatch.setattr(g,'_generate_once',slow)
    timer=threading.Timer(.03,stopped.set) if cancel else None
    if timer:timer.start()
    try:
        with g.capture_generation_models() as records,g.generation_execution_limits(cancelled=stopped.is_set):
            start=time.monotonic()
            with pytest.raises(GenerationError) as caught:g.generate_text('test')
            assert caught.value.error_type==(g.GenerationErrorType.CANCELLED if cancel else g.GenerationErrorType.DEADLINE)
            assert time.monotonic()-start<.7 and records==[] and len(calls)==1
    finally:
        release.set()
        if timer:timer.join()

@pytest.mark.asyncio
async def test_single_stop_signal_reaches_generation_and_is_request_isolated():
    import asyncio
    from app.adapters.generation import _execution_limits,generation_execution_limits
    from app.chat.persistent.cancellation import call_until_stopped,AgentStopped
    stopped=asyncio.Event();entered=asyncio.Event();release=asyncio.Event()
    async def work():
        _,check=_execution_limits.get();assert check and not check()
        entered.set();await release.wait();assert check()
    task=asyncio.create_task(call_until_stopped(work,stopped))
    await entered.wait();stopped.set();release.set()
    with pytest.raises(AgentStopped):await task
    assert _execution_limits.get()==(None,None)
    with generation_execution_limits(deadline=10):
        with generation_execution_limits(deadline=20):assert _execution_limits.get()[0]==10

@pytest.mark.parametrize('outcome', ['cancelled', 'expired'])
def test_completed_result_rechecks_execution_limits(monkeypatch, outcome):
    from app.adapters import generation as g
    clock = [10.0]
    stopped = [False]
    future = Mock()
    def completed(**kwargs):
        assert kwargs['timeout'] > 0
        stopped[0] = outcome == 'cancelled'
        clock[0] = 12.0
        return g.GenerationResult('late', [], 'primary')
    future.result.side_effect = completed
    executor = Mock()
    executor.submit.return_value = future
    monkeypatch.setattr(g, 'ThreadPoolExecutor', Mock(return_value=executor))
    monkeypatch.setattr(g.time, 'monotonic', lambda: clock[0])
    with pytest.raises(GenerationError) as caught:
        g._bounded_generation(lambda: None, 11.0, lambda: stopped[0])
    expected = g.GenerationErrorType.CANCELLED if outcome == 'cancelled' else g.GenerationErrorType.DEADLINE
    assert caught.value.error_type == expected
    future.result.assert_called_once()
    executor.shutdown.assert_called_once_with(wait=False, cancel_futures=True)


@pytest.mark.parametrize('config,message', [
    ({'GENERATION_FALLBACK_ENABLED': 'sometimes'}, 'Invalid fallback switch'),
    ({'GENERATION_TOTAL_TIMEOUT_SECONDS': '60', 'GENERATION_TIMEOUT_SECONDS': 'invalid'}, 'Invalid provider timeout'),
])
def test_invalid_fallback_configuration_never_dispatches(monkeypatch, config, message):
    from app.adapters import generation as g
    bounded = Mock()
    monkeypatch.setattr(g, '_bounded_generation', bounded)
    with pytest.raises(GenerationError, match=message) as caught:
        g.generate('test', provider_config=config)
    assert caught.value.error_type == g.GenerationErrorType.CONFIGURATION
    bounded.assert_not_called()


@pytest.mark.parametrize('missing', ['MODEL', 'BASE_URL'])
def test_missing_fallback_provider_preserves_primary_cause(monkeypatch, missing):
    from app.adapters import generation as g
    primary = GenerationError('connection failed', error_type=g.GenerationErrorType.CONNECTION)
    dispatch = Mock(side_effect=primary)
    monkeypatch.setattr(g, '_generate_once', dispatch)
    raw = {'GENERATION_FALLBACK_ENABLED': 'true', 'GENERATION_FALLBACK_MODEL': 'school',
           'GENERATION_FALLBACK_BASE_URL': 'https://school.invalid/v1'}
    raw.pop('GENERATION_FALLBACK_' + missing)
    with pytest.raises(GenerationError, match='Missing fallback provider configuration') as caught:
        g.generate('test', provider_config=raw)
    assert caught.value.error_type == g.GenerationErrorType.CONFIGURATION
    assert caught.value.__cause__ is primary
    dispatch.assert_called_once()


@pytest.mark.parametrize('phase', ['before_primary', 'before_fallback', 'deadline_before_fallback'])
def test_stop_between_providers_prevents_next_dispatch(monkeypatch, phase):
    from app.adapters import generation as g
    clock = [10.0]
    stopped = [phase == 'before_primary']
    def fail_primary(*args, **kwargs):
        if phase == 'deadline_before_fallback':
            clock[0] = 12.0
        else:
            stopped[0] = True
        raise GenerationError('connection failed', error_type=g.GenerationErrorType.CONNECTION)
    dispatch = Mock(side_effect=fail_primary)
    monkeypatch.setattr(g, '_generate_once', dispatch)
    monkeypatch.setattr(g.time, 'monotonic', lambda: clock[0])
    raw = {'GENERATION_TOTAL_TIMEOUT_SECONDS': '1', 'GENERATION_FALLBACK_ENABLED': 'true',
           'GENERATION_FALLBACK_MODEL': 'school', 'GENERATION_FALLBACK_BASE_URL': 'https://school.invalid/v1'}
    with g.generation_execution_limits(cancelled=lambda: stopped[0]), g.capture_generation_models() as records:
        with pytest.raises(GenerationError) as caught:
            g.generate_text('test', provider_config=raw)
        assert records == []
    expected = g.GenerationErrorType.DEADLINE if phase == 'deadline_before_fallback' else g.GenerationErrorType.CANCELLED
    assert caught.value.error_type == expected
    assert dispatch.call_count == (0 if phase == 'before_primary' else 1)
    assert g._execution_limits.get() == (None, None)


def test_fallback_preserves_configured_parameters_and_schema(monkeypatch):
    from app.adapters import generation as g
    calls = []
    client = httpx.Client
    schema = {'type': 'json_schema', 'json_schema': {'name': 'synthetic', 'strict': True,
              'schema': {'type': 'object', 'properties': {}, 'additionalProperties': False}}}
    tools = [{'type': 'function', 'function': {'name': 'synthetic', 'parameters': {'type': 'object'}}}]
    messages = [{'role': 'user', 'content': 'synthetic request'}]
    def respond(request):
        body = json.loads(request.content)
        calls.append(body)
        assert body['messages'] == messages and body['tools'] == tools
        assert body['response_format'] == schema
        assert body['max_tokens'] == 321 and body['temperature'] == .2
        if len(calls) == 1:
            return httpx.Response(503)
        return httpx.Response(200, json={'model': 'actual-school', 'choices': [{'message': {'content': 'accepted'}}]})
    monkeypatch.setattr(g.httpx, 'Client', lambda **kw: client(transport=httpx.MockTransport(respond), **kw))
    raw = {'GENERATION_MODEL': 'primary', 'GENERATION_BASE_URL': 'https://primary.invalid/v1',
           'GENERATION_FALLBACK_ENABLED': 'true', 'GENERATION_FALLBACK_MODEL': 'school',
           'GENERATION_FALLBACK_BASE_URL': 'https://school.invalid/v1',
           'GENERATION_MAX_TOKENS': '321', 'GENERATION_TEMPERATURE': '.2'}
    result = g.generate(messages, tools, response_format=schema, provider_config=raw)
    assert result.text == 'accepted' and result.model_name == 'actual-school'
    assert [c['model'] for c in calls] == ['primary', 'school']

@pytest.mark.parametrize('stop', ['cancel', 'deadline'])
def test_fallback_stop_is_propagated_without_wrapping_as_both_failed(monkeypatch, stop):
    from app.adapters import generation as g
    stopped = [False]
    clock = [10.0]
    def dispatch(*args, **kwargs):
        if kwargs['provider_config']['GENERATION_MODEL'] == 'primary':
            raise GenerationError('primary unavailable', error_type=g.GenerationErrorType.CONNECTION)
        if stop == 'cancel':
            stopped[0] = True
        else:
            clock[0] = 12.0
        return g.GenerationResult('late fallback', [], 'school')
    mocked = Mock(side_effect=dispatch)
    monkeypatch.setattr(g, '_generate_once', mocked)
    monkeypatch.setattr(g.time, 'monotonic', lambda: clock[0])
    raw = {'GENERATION_MODEL': 'primary', 'GENERATION_TOTAL_TIMEOUT_SECONDS': '1',
           'GENERATION_FALLBACK_ENABLED': 'true', 'GENERATION_FALLBACK_MODEL': 'school',
           'GENERATION_FALLBACK_BASE_URL': 'https://school.invalid/v1'}
    with g.generation_execution_limits(cancelled=lambda: stopped[0]), g.capture_generation_models() as records:
        with pytest.raises(GenerationError) as caught:
            g.generate_text('test', provider_config=raw)
        assert records == []
    expected = g.GenerationErrorType.CANCELLED if stop == 'cancel' else g.GenerationErrorType.DEADLINE
    assert caught.value.error_type == expected
    assert caught.value.primary_error is None and caught.value.fallback_error is None
    assert [c.kwargs['provider_config']['GENERATION_MODEL'] for c in mocked.call_args_list] == ['primary', 'school']



@pytest.mark.asyncio
@pytest.mark.parametrize("primary_failure", [False, True])
@pytest.mark.parametrize("output", ["valid", "fence", "wrong_type", "citation"])
async def test_single_schema_model_fallback_integration(monkeypatch, primary_failure, output):
    from unittest.mock import AsyncMock
    from app.adapters import generation as g
    from app.chat.runtime import answer_question
    from app.qa.orchestrator import AnswerError
    from tests.test_agent_graph import hit, document
    raw = {**gemma_profile(), "GENERATION_FALLBACK_ENABLED": "true",
           "GENERATION_FALLBACK_MODEL": "school", "GENERATION_FALLBACK_BASE_URL": "https://school.invalid/v1",
           "GENERATION_FALLBACK_API_KEY": "synthetic-school"}
    monkeypatch.setattr(g, "settings", lambda: raw)
    monkeypatch.setattr("app.qa.orchestrator.settings", lambda: raw)
    monkeypatch.setattr("app.qa.retriever.retrieve", AsyncMock(return_value=[hit()]))
    monkeypatch.setattr("app.storage.repo.get_documents", AsyncMock(return_value={"doc_1": document()}))
    requests = []
    client = httpx.Client
    def respond(request):
        body = json.loads(request.content)
        requests.append(body)
        schema = body["response_format"]["json_schema"]
        assert schema["strict"] and schema["name"] == "single_answer"
        assert schema["schema"]["required"] == ["answer", "insufficient_evidence"]
        assert schema["schema"]["additionalProperties"] is False
        if primary_failure and len(requests) == 1:
            raise httpx.ConnectError("synthetic", request=request)
        data = {"answer": "测试资料：物品需要申报。[E1]", "insufficient_evidence": False}
        if output == "wrong_type": data["insufficient_evidence"] = "false"
        if output == "citation": data["answer"] = "测试资料：物品需要申报。[E99]"
        text = json.dumps(data)
        if output == "fence": text = "```json\n" + text + "\n```"
        return httpx.Response(200, json={"model": body["model"], "choices": [{"message": {"content": text}}]})
    monkeypatch.setattr(g.httpx, "Client", lambda **kw: client(transport=httpx.MockTransport(respond), **kw))
    if output in ("fence", "wrong_type"):
        with pytest.raises(AnswerError): await answer_question("物品需要申报吗？")
    else:
        result = await answer_question("物品需要申报吗？")
        assert result.status == ("ANSWERED" if output == "valid" else "INSUFFICIENT_EVIDENCE")
        if output == "valid": assert result.model_name == ("school" if primary_failure else config.GEMMA_MODEL)
        else: assert result.citations == [] and result.model_name is None
    assert len(requests) == (2 if primary_failure else 1)
    if primary_failure:
        assert requests[0]["response_format"] == requests[1]["response_format"]
        assert requests[0]["messages"] == requests[1]["messages"]
