"""Issue #57: shared workspaces through the real HTTP routes and database."""
from datetime import datetime, timezone
import json

import httpx
import pytest

from app import main
from app.chat.persistent.models import ChatSession, ChatSubmission
from app.contracts import ChatStatus
from app.qa.agent.state import AgentChatResponse, AgentResult, AgentState
from app.storage.models import Document
from app.storage.repo import list_documents, mark_document_ready
from app.documents import service

A = {"X-Workspace-Code": "test1"}
B = {"X-Workspace-Code": "test2"}
DEMO = {"X-Workspace-Code": "demo"}


def client(app):
    return httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test")


@pytest.fixture
def set_rag_mode(monkeypatch):
    def configure(mode):
        monkeypatch.setattr(main, "settings", lambda: {"RAG_MODE": mode})
    return configure


@pytest.mark.asyncio
@pytest.mark.parametrize("method,path", [
    ("GET", "/api/documents"), ("POST", "/api/documents"),
    ("DELETE", "/api/documents/d1"), ("POST", "/api/chat"),
    ("GET", "/api/chat/sessions"), ("GET", "/api/chat/sessions/s1"),
    ("DELETE", "/api/chat/sessions/s1"),
    ("POST", "/api/chat/sessions/s1/questions/q1/cancel"),
    ("GET", "/api/chat/sessions/s1/questions/q1/execution"),
])
async def test_requires_valid_code(monkeypatch, method, path):
    monkeypatch.setattr(main, "settings", lambda: {})
    app = main.create_app()
    async with client(app) as http:
        missing = await http.request(method, path)
        invalid = await http.request(method, path, headers={"X-Workspace-Code": "bad code"})
    assert missing.status_code == 400
    assert missing.json()["error_code"] == "WORKSPACE_CODE_REQUIRED"
    assert invalid.status_code == 400
    assert invalid.json()["error_code"] == "INVALID_WORKSPACE_CODE"
    assert missing.headers["cache-control"] == "no-store"


@pytest.mark.asyncio
async def test_documents_are_shared_and_scoped_at_every_step(db, monkeypatch, tmp_path):
    async with db() as session, session.begin():
        session.add(Document(document_id="legacy", filename="demo.pdf", status="READY"))
    document_ids = iter(["d1", "d2"])

    async def next_id():
        return next(document_ids)

    async def process(document_id, path, filename):
        await mark_document_ready(document_id)
        return service.ProcessingResult(status="READY")

    monkeypatch.setattr(service, "UPLOAD_DIR", tmp_path)
    monkeypatch.setattr(main, "build_documents_router", lambda *_: service.create_documents_router(
        process, generate_document_id=next_id
    ))
    app = main.create_app()
    async with client(app) as first, client(app) as teammate, client(app) as second:
        for http, headers in [(first, {"X-Workspace-Code": " Test1 "}), (second, B)]:
            response = await http.post("/api/documents", headers=headers,
                                       files={"file": ("same.pdf", b"%PDF-1.4\n", "application/pdf")})
            assert response.status_code == 201, response.text
        shared = (await teammate.get("/api/documents", headers=A)).json()
        assert [(item["document_id"], item["status"]) for item in shared] == [("d1", "READY")]
        assert [item["document_id"] for item in (await second.get("/api/documents", headers=B)).json()] == ["d2"]
        assert [item["document_id"] for item in (await first.get("/api/documents", headers=DEMO)).json()] == ["legacy"]
        assert (await second.delete("/api/documents/d1", headers=B)).status_code == 404
        assert (await second.delete("/api/documents/d2", headers=B)).status_code == 204
        assert (tmp_path / "d1.pdf").exists()
        assert not (tmp_path / "d2.pdf").exists()
        assert [item["document_id"] for item in (await first.get("/api/documents", headers=A)).json()] == ["d1"]


@pytest.mark.asyncio
async def test_chat_is_shared_scoped_and_readable_after_restart(db):
    timestamp = datetime.now(timezone.utc)
    async with db() as session, session.begin():
        session.add(ChatSession(session_id="legacy", title="old chat", created_at=timestamp, updated_at=timestamp))
        session.add(Document(document_id="d1", filename="a.pdf", status="READY", workspace_code="test1"))
        session.add(Document(document_id="d2", filename="b.pdf", status="READY", workspace_code="test2"))

    async def executor(data, _checkpoint):
        assert [doc.document_id for doc in await list_documents()] == ["d1"]
        state = AgentState.model_validate(data["state"])
        return AgentResult(state=state, response=AgentChatResponse(
            status=ChatStatus.INSUFFICIENT_EVIDENCE, question_id=state.question_id, message="No source"
        ))

    app = main.create_app(chat_executor=executor)
    try:
        async with client(app) as first, client(app) as second:
            body = {"message": "shared question", "session_id": "s1"}
            result = await first.post("/api/chat", headers=A, json=body)
            assert result.status_code == 200, result.text
            question = result.json()["question_id"]
            assert (await second.post("/api/chat", headers=B, json=body)).status_code == 404
            assert (await second.post("/api/chat", headers=B, json={**body, "question_id": question})).status_code == 404
            assert (await second.get("/api/chat/sessions", headers=B)).json() == {"sessions": []}
            path = f"/api/chat/sessions/s1/questions/{question}"
            for method, url in [("GET", "/api/chat/sessions/s1"), ("DELETE", "/api/chat/sessions/s1"),
                                ("GET", path + "/execution"), ("POST", path + "/cancel")]:
                assert (await second.request(method, url, headers=B)).status_code == 404
            assert (await second.get("/api/chat/sessions", headers=DEMO)).json() == {"sessions": []}
            assert (await second.get("/api/chat/sessions/legacy", headers=DEMO)).status_code == 404
    finally:
        await app.state.chat_runner.close()

    restarted = main.create_app()
    try:
        async with client(restarted) as teammate:
            sessions = (await teammate.get("/api/chat/sessions", headers=A)).json()["sessions"]
            assert [row["session_id"] for row in sessions] == ["s1"]
            detail = (await teammate.get("/api/chat/sessions/s1", headers=A)).json()
            assert detail["questions"][0]["message"] == "shared question"
            execution = (await teammate.get(path + "/execution", headers=A)).json()
            assert execution["response"]["message"] == "No source"
            assert (await teammate.delete("/api/chat/sessions/s1", headers=A)).status_code == 200
            assert (await teammate.get("/api/chat/sessions/s1", headers=A)).status_code == 404
    finally:
        await restarted.state.chat_runner.close()


@pytest.mark.asyncio
@pytest.mark.parametrize("mode", ["single", "agent"])
async def test_other_workspace_documents_do_not_make_chat_ready(db, set_rag_mode, mode):
    set_rag_mode(mode)
    async with db() as session, session.begin():
        session.add(Document(document_id="d1", filename="a.pdf", status="READY", workspace_code="test1"))
    app = main.create_app()
    async with client(app) as http:
        result = await http.post("/api/chat", headers=B, json={"message": "Ask about a.pdf"})
        assert result.status_code == 200, result.text
        assert result.json()["status"] == "NO_READY_DOCUMENTS"
        assert result.json()["citations"] == []
        assert len((await http.get("/api/chat/sessions", headers=B)).json()["sessions"]) == 1
    await app.state.chat_runner.close()

@pytest.mark.asyncio
async def test_mounted_routes_require_scope_but_openapi_remains_public():
    app = main.create_app()
    transport = httpx.ASGITransport(app=app, root_path="/mounted")
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as http:
        schema = await http.get("/mounted/openapi.json")
        assert schema.status_code == 200
        missing = await http.get("/mounted/api/documents")
        assert missing.status_code == 400
        assert missing.json()["error_code"] == "WORKSPACE_CODE_REQUIRED"
    await app.state.chat_runner.close()


@pytest.mark.asyncio
async def test_invalid_header_values_are_rejected():
    app = main.create_app()
    async with client(app) as http:
        for headers in [
            {"X-Workspace-Code": " "},
            {"X-Workspace-Code": "-test1"},
            {"X-Workspace-Code": "a" * 33},
            [("X-Workspace-Code", "test1"), ("X-Workspace-Code", "test2")],
        ]:
            response = await http.get("/api/documents", headers=headers)
            assert response.status_code == 400


@pytest.mark.asyncio
async def test_agent_snapshot_keeps_only_its_workspace_documents(db):
    from app.chat.config import RagSettings
    from app.chat.persistent.schemas import PersistentChatRequest
    from app.chat.persistent.store import ChatStore
    from app.workspace import workspace_scope

    async with db() as session, session.begin():
        session.add_all([
            Document(document_id="a-ready", filename="a.pdf", status="READY", workspace_code="test1"),
            Document(document_id="a-processing", filename="pending.pdf", status="PROCESSING", workspace_code="test1"),
            Document(document_id="b-ready", filename="b.pdf", status="READY", workspace_code="test2"),
        ])
    store = ChatStore(db, RagSettings("agent", 120))
    with workspace_scope("test1"):
        record, should_start = await store.reserve(PersistentChatRequest(message="question"), "worker")
    assert should_start
    work = await store.execution_input(record["question_id"], "worker")
    assert work["workspace_code"] == "test1"
    assert work["document_ids"] == ["a-ready"]


@pytest.mark.asyncio
@pytest.mark.parametrize("mode", ["single", "agent-fallback"])
async def test_pgvector_retrieval_and_citations_are_scoped(db, set_rag_mode, monkeypatch, mode):
    from app.adapters import config, embedding, generation
    from app.qa import orchestrator
    from app.storage.models import Chunk
    from app.storage.repo import get_documents, get_ready_chunk_sources, search_similar
    from app.workspace import workspace_scope

    set_rag_mode("single" if mode == "single" else "agent")
    query_vector = [1.0] + [0.0] * 1023
    local_text = "本区规定允许携带纪念品。"
    other_text = "另一个工作区的专属内容。"
    async with db() as session, session.begin():
        if session.bind.dialect.name != "postgresql":
            pytest.skip("requires a dedicated PostgreSQL/pgvector test database")
        session.add_all([
            Document(document_id="a", filename="a.pdf", status="READY", page_count=1, country="CN", workspace_code="test1"),
            Document(document_id="b", filename="b.pdf", status="READY", page_count=1, country="KR", workspace_code="test2"),
        ])
        await session.flush()
        for document_id, text, vector in [
            ("a", local_text, [0.6, 0.8] + [0.0] * 1022),
            ("b", other_text, query_vector),
        ]:
            session.add(Chunk(document_id=document_id, chunk_id=document_id + "1", schema_version="1",
                              chunk_index=0, page_index=0, page_number=1, text=text,
                              token_count=10, language="zh", embedding=vector))

    with workspace_scope("test1"):
        assert [hit.document_id for hit in await search_similar(query_vector, 1, db)] == ["a"]
        assert await search_similar(query_vector, 5, db, document_ids=["b"]) == []
        assert set(await get_documents(["a", "b"], db)) == {"a"}
        assert [source.document_id for source in await get_ready_chunk_sources(["a", "b"], db)] == ["a"]

    monkeypatch.setattr(embedding, "embed_texts", lambda _questions: [query_vector])

    def generate(messages):
        prompt = "\n".join(message["content"] for message in messages)
        assert local_text in prompt and other_text not in prompt
        return '{"answer":"本区规定允许携带纪念品。[E1]","insufficient_evidence":false}'

    monkeypatch.setattr(orchestrator, "generate_text", generate)
    if mode == "agent-fallback":
        def agent_generate(messages):
            try:
                task = json.loads(messages[-1]["content"])["task"]
            except (ValueError, KeyError):
                return generate(messages)
            if task in {"check_conditions", "check_applicability"}:
                return '{"missing_conditions":[]}'
            assert task == "check_evidence"
            # Trigger an eligible workflow failure after real retrieval.
            return "invalid JSON"

        monkeypatch.setattr(config, "settings", lambda: {})
        monkeypatch.setattr(generation, "generate_text", agent_generate)
    app = main.create_app()
    try:
        async with client(app) as first, client(app) as teammate:
            result = await first.post("/api/chat", headers=A,
                                      json={"message": "中韩规定允许携带纪念品吗？", "session_id": "rag"})
            assert result.status_code == 200, result.text
            body = result.json()
            assert body["status"] == "ANSWERED", body
            assert [item["filename"] for item in body["citations"]] == ["a.pdf"]
            path = f"/api/chat/sessions/rag/questions/{body['question_id']}/execution"
            history = await teammate.get(path, headers=A)
            assert history.json()["response"]["citations"] == body["citations"]
            assert (await teammate.get(path, headers=B)).status_code == 404
            async with db() as session:
                submission = await session.get(ChatSubmission, body["question_id"])
                assert submission.fallback_started == (mode == "agent-fallback")
    finally:
        await app.state.chat_runner.close()


@pytest.mark.asyncio
async def test_workspace_lookup_and_explicit_registration(db):
    app = main.create_app()
    async with db() as session, session.begin():
        session.add(Document(document_id="legacy_lookup", filename="old.pdf",
                             status="READY", workspace_code="old-team"))
    path = "/api/workspaces/current"
    async with client(app) as http:
        assert (await http.get(path)).status_code == 400
        assert (await http.get(path, headers=DEMO)).json() == {"exists": True}
        assert (await http.get(path, headers={"X-Workspace-Code": "old-team"})).json() == {"exists": True}
        assert (await http.get(path, headers=A)).json() == {"exists": False}
        assert (await http.get(path, headers=A)).json() == {"exists": False}
        assert (await http.post(path, headers=A)).json() == {"exists": True}
        assert (await http.post(path, headers=A)).json() == {"exists": True}
        assert (await http.get(path, headers=A)).json() == {"exists": True}
        assert (await http.get(path, headers=B)).json() == {"exists": False}
