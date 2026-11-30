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
    q, = body["clarification"]["questions"]
    assert q["field"] == "destination_country" and q["type"] == "text" and q["options"] == []
    second = await web.client.post("/api/chat", json={"message": question, "session_id": body["session_id"],
        "question_id": body["question_id"], "conditions": {"destination_country": policy_country}})
    assert second.status_code == 200 and second.json()["status"] == "INSUFFICIENT_EVIDENCE"
    assert second.json()["clarification"] is None
    assert len(web.control.retrievals) == retrievals
