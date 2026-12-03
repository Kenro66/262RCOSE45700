"""Temporary real-HTTP/store checks, with only external services replaced."""
import pytest

from app.chat.persistent.models import ChatQuestion

P031 = "中国的进境行李超过规定免税总值时，是对全部物品征税，还是只对超出部分征税？不可分割的单件物品呢？"


@pytest.mark.asyncio
async def test_p031_http_complete_scope_preserves_budget_and_original_question(web):
    web.control.extra_questions = [{"field": "direction", "question": "方向？", "type": "select", "options": ["INBOUND", "OUTBOUND"]}]
    first = await web.client.post("/api/chat", json={"message": P031})
    assert first.status_code == 200
    body = first.json()
    assert body["status"] == "NEEDS_CLARIFICATION"
    assert {q["field"] for q in body["clarification"]["questions"]} == {"direction", "destination_country"}
    supplied = {"destination_country": "CN", "direction": "INBOUND"}
    second = await web.client.post("/api/chat", json={"message": P031, "session_id": body["session_id"],
        "question_id": body["question_id"], "conditions": supplied})
    assert second.status_code == 200
    # FakeRAG deliberately has no hits; verify that retrieval actually ran.
    assert second.json()["status"] == "INSUFFICIENT_EVIDENCE" and second.json()["clarification"] is None
    assert len(web.control.retrievals) == 1
    async with web.db.factory() as session:
        saved = await session.get(ChatQuestion, body["question_id"])
        assert saved.question == P031 and saved.state["conditions"] == supplied
        assert saved.state["clarification_count"] == saved.state["retrieval_count"] == 1


@pytest.mark.asyncio
@pytest.mark.parametrize("policy_country,retrievals", [("SG", 0), ("KR", 1)])
async def test_ambiguous_nationality_http_scope_uses_explicit_supplement(web, policy_country, retrievals):
    question = "新加坡旅客入境时可以免税携带多少支香烟？"
    first = await web.client.post("/api/chat", json={"message": question})
    body = first.json()
    assert first.status_code == 200 and body["status"] == "NEEDS_CLARIFICATION"
    questions = body["clarification"]["questions"]
    assert {q["field"] for q in questions} == {"destination_country", "direction"}
    q = next(q for q in questions if q["field"] == "destination_country")
    assert q["type"] == "text" and q["options"] == []
    second = await web.client.post("/api/chat", json={"message": question, "session_id": body["session_id"],
        "question_id": body["question_id"], "conditions": {"destination_country": policy_country, "direction": "INBOUND"}})
    assert second.status_code == 200 and second.json()["status"] == "INSUFFICIENT_EVIDENCE"
    assert second.json()["clarification"] is None
    assert len(web.control.retrievals) == retrievals


@pytest.mark.asyncio
@pytest.mark.parametrize("question", [
    "日本旅客入境时携带香水，可以免税吗？",
    "无需进入日本，携带香水须申报吗？",
    "无须入境日本，携带香水须申报吗？",
    "不必进入日本，携带香水须申报吗？",
])
@pytest.mark.parametrize("country,retrievals", [("CN", 1), ("KR", 1), ("JP", 0)])
async def test_ambiguous_scope_collects_quantity_in_only_clarification(web, question, country, retrievals):
    web.control.extra_questions = [
        {"field": "quantity", "question": "数量？", "type": "text", "options": []},
        {"field": "destination_country", "question": "国家？", "type": "select", "options": ["CN", "KR"]},
    ]
    first = await web.client.post("/api/chat", json={"message": question})
    assert first.status_code == 200
    body = first.json()
    assert body["status"] == "NEEDS_CLARIFICATION"
    questions = body["clarification"]["questions"]
    expected = ["destination_country", "quantity"]
    # Only the nationality example clearly establishes an inbound direction.
    if question != "日本旅客入境时携带香水，可以免税吗？":
        expected.append("direction")
    assert [q["field"] for q in questions] == expected
    assert questions[0]["type"] == "text" and questions[0]["options"] == []
    supplied = {"destination_country": country, "quantity": "100 mL"}
    if "direction" in expected:
        supplied["direction"] = "INBOUND"
    async with web.db.factory() as session:
        saved = await session.get(ChatQuestion, body["question_id"])
        assert saved.question == question
        assert saved.state["clarification_count"] == 1
        assert saved.state["retrieval_count"] == 0
    second = await web.client.post("/api/chat", json={
        "message": question, "session_id": body["session_id"],
        "question_id": body["question_id"], "conditions": supplied,
    })
    assert second.status_code == 200
    assert second.json()["status"] == "INSUFFICIENT_EVIDENCE"  # FakeRAG has no hits.
    assert second.json()["clarification"] is None
    assert len(web.control.retrievals) == retrievals
    async with web.db.factory() as session:
        saved = await session.get(ChatQuestion, body["question_id"])
        assert saved.question == question and saved.state["conditions"] == supplied
        assert saved.state["clarification_count"] == 1
        assert saved.state["retrieval_count"] == retrievals


@pytest.mark.asyncio
@pytest.mark.parametrize("question", [
    "进入日本，携带香水须申报吗？", "入境日本，携带香水须申报吗？",
])
async def test_explicit_outside_policy_http_still_refuses_without_model_or_retrieval(web, question):
    response = await web.client.post("/api/chat", json={"message": question})
    assert response.status_code == 200
    assert response.json()["status"] == "INSUFFICIENT_EVIDENCE"
    assert response.json()["clarification"] is None
    assert web.control.generations == web.control.retrievals == []
    async with web.db.factory() as session:
        saved = await session.get(ChatQuestion, response.json()["question_id"])
        assert saved.state["retrieval_count"] == saved.state["clarification_count"] == 0


@pytest.mark.asyncio
@pytest.mark.parametrize("country", ["CN", "KR"])
async def test_complete_scope_http_resumes_to_cited_answer(web, monkeypatch, country):
    import json

    import app.chat.persistent.runner as runner_module
    from test_agent_graph import MockLLM, condition_question, dependencies, document

    llm = MockLLM(overrides={"check_conditions": json.dumps({"missing_conditions": [
        condition_question("destination_country", options=["CN", "KR"]),
        condition_question("quantity"),
    ]})})
    deps = dependencies(llm, docs={"doc_1": document(country=country)})
    monkeypatch.setattr(runner_module.RealRAG, "dependencies", lambda self: deps)
    question = "无需进入日本，携带香水须申报吗？"
    first = await web.client.post("/api/chat", json={"message": question})
    assert first.status_code == 200
    body = first.json()
    assert body["status"] == "NEEDS_CLARIFICATION"
    assert {q["field"] for q in body["clarification"]["questions"]} == {
        "destination_country", "direction", "quantity"}
    supplied = {"destination_country": country, "direction": "INBOUND", "quantity": "100 mL"}
    second = await web.client.post("/api/chat", json={"message": question,
        "session_id": body["session_id"], "question_id": body["question_id"], "conditions": supplied})
    assert second.status_code == 200
    assert second.json()["status"] == "ANSWERED"
    assert second.json()["answer"] and second.json()["citations"]
    assert second.json()["clarification"] is None
    deps["retrieve_fn"].assert_awaited_once()
    async with web.db.factory() as session:
        saved = await session.get(ChatQuestion, body["question_id"])
        assert saved.question == question and saved.state["conditions"] == supplied
        assert saved.state["clarification_count"] == saved.state["retrieval_count"] == 1
