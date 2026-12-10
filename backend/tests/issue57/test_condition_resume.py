"""Actual managed graph/store resume with fake providers; no PR #94 file edits."""

import asyncio
import json
from types import SimpleNamespace

import pytest
from sqlalchemy import select

from app.chat.persistent.managed import execute_managed
from app.chat.persistent.models import ChatQuestion, ChatSubmission
from app.chat.persistent.schemas import PersistentChatRequest
from app.chat.persistent.store import ChatStore
from .test_managed_flow import services as fake_services  # noqa: F401


@pytest.mark.asyncio
@pytest.mark.parametrize("question,expected_country,extra_known", [
    ("한국 여행자의 일반 휴대품 기본면세범위는 미화 얼마까지인가요?", None, {}),
    ("한국 세관 규정에 따라 특정 물품에 적용되는 통관 규정을 확인하고 싶습니다.", "KR", {}),
    ("按照中国税收办法，居民旅客带入物品免税总值是多少？", "CN", {"traveler_status": "居民旅客"}),
])
async def test_managed_conditions_survive_new_store_instance(database, fake_services, monkeypatch,  # noqa: F811
                                                           question, expected_country, extra_known):
    from app.adapters.generation import generate_text
    seen = []

    async def generate(messages):
        data = json.loads(messages[-1]["content"])
        if data["task"] in ("check_conditions", "check_applicability"):
            seen.append(data)
            fields = ["direction"] if not data["conditions"] else ["destination_country", "direction", *extra_known]
            options = {"destination_country": ["CN", "KR"], "direction": ["INBOUND", "OUTBOUND"]}
            return json.dumps({"missing_conditions": [dict(field=f, question="确认适用条件？",
                type="select" if f in options else "text", options=options.get(f, [])) for f in fields]})
        if data["task"] == "generate_answer" and "한국" in question:
            return json.dumps({"answer": "물품은 신고해야 합니다.[E1]", "insufficient_evidence": False})
        return await generate_text(messages)

    monkeypatch.setattr("app.adapters.generation.generate_text", generate)
    store = database.store
    row, started = await store.reserve(PersistentChatRequest(message=question, session_id="conditions"), "worker")
    assert started
    qid = row["question_id"]
    data = await store.execution_input(qid, "worker")
    await execute_managed(SimpleNamespace(store=store, worker_id="worker"), data, asyncio.Event())
    first = await store.get_execution(qid)
    assert first["response"]["status"] == "NEEDS_CLARIFICATION"
    expected_fields = {"direction"} if expected_country else {"direction", "destination_country"}
    assert {q["field"] for q in first["response"]["clarification"]["questions"]} == expected_fields
    assert fake_services.queries == []
    assert seen[0]["confirmed_conditions"] == {
        **({"destination_country": expected_country} if expected_country else {}), **extra_known}

    # A new store/runner has no memory of the first round's GraphState or known view.
    restored = ChatStore(database.factory, store.rag_settings)
    supplied = {f: "INBOUND" if f == "direction" else "KR" for f in expected_fields}
    row, started = await restored.reserve(PersistentChatRequest(
        message=question, session_id="conditions", question_id=qid, conditions=supplied), "worker2")
    assert started
    data = await restored.execution_input(qid, "worker2")
    assert data["question"] == question
    assert data["state"]["clarification_count"] == 1
    await execute_managed(SimpleNamespace(store=restored, worker_id="worker2"), data, asyncio.Event())
    final = await restored.get_execution(qid)
    assert final["response"]["status"] == "ANSWERED"
    assert len(fake_services.queries) == 1 and "single" not in fake_services.tasks
    async with database.factory() as session:
        saved = await session.get(ChatQuestion, qid)
        assert saved.state == {"conditions": supplied, "retrieval_count": 1, "clarification_count": 1}
        assert not (await session.get(ChatSubmission, qid)).fallback_started
        assert len(list(await session.scalars(select(ChatQuestion)))) == 1
