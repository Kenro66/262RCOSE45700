"""PR97 bilateral scope regressions: synthetic providers, no real network IO."""
from copy import deepcopy
import json
from unittest.mock import AsyncMock, Mock

import pytest

from app.contracts import DocumentRecord
from app.qa.agent.conditions import (
    ConditionConflict, comparison_policy_countries, confirmed_conditions,
    explicit_question_facts, explicit_question_scope, retrieval_policy_scope,
)
from app.qa.agent.runtime import RealRAG
from app.qa.agent.service import agent_answer
from app.qa.agent.state import AgentState
from test_agent_graph import MockLLM, dependencies, document, hit, no_network  # noqa: F401


COMPARISONS = [
    "中国和韩国的免税额度分别是多少？",
    "中国海关和韩国的免税额度分别是多少？",
    "中国和韩国海关的免税额度分别是多少？",
    "중국 세관과 한국의 면세 한도는 각각 얼마인가요?",
    "중국과 한국 세관의 면세 한도는 각각 얼마인가요?",
]


@pytest.mark.parametrize("question", COMPARISONS)
@pytest.mark.parametrize("saved_country", [None, "KR"])
def test_bilateral_facts_preserve_stored_conditions_without_false_conflict(question, saved_country):
    raw = {"direction": "INBOUND", "item_name": "香水", "traveler_status": "GENERAL_TRAVELER"}
    if saved_country:
        raw["destination_country"] = saved_country
    before = deepcopy(raw)
    assert comparison_policy_countries(question) == ("CN", "KR")
    assert "destination_country" not in explicit_question_scope(question)
    assert "destination_country" not in explicit_question_facts(question)
    assert confirmed_conditions(question, raw) == {**raw, 'traveler_status': '一般旅客'}
    assert retrieval_policy_scope(question, raw) is None
    assert raw == before


@pytest.mark.parametrize("question", [
    "中国海关和韩国入境时的免税额度分别是多少？",
    "중국 세관과 한국 입국 시 면세 한도는 각각 얼마인가요?",
])
def test_comparison_retains_explicit_direction_and_real_direction_conflict(question):
    assert explicit_question_scope(question) == {"direction": "INBOUND"}
    assert explicit_question_facts(question) == {"direction": "INBOUND"}
    assert confirmed_conditions(question, {"destination_country": "KR"}) == {
        "destination_country": "KR", "direction": "INBOUND"}
    with pytest.raises(ConditionConflict):
        confirmed_conditions(question, {"direction": "OUTBOUND"})


@pytest.mark.parametrize("question,expected", [
    ("中国海关的免税额度是多少？", "CN"),
    ("韩国海关的免税额度是多少？", "KR"),
    ("韩国籍旅客入境中国，免税额度是多少？", "CN"),
    ("中国籍旅客入境韩国，免税额度是多少？", "KR"),
    ("从中国出发入境韩国，免税额度是多少？", "KR"),
    ("从韩国入境中国，携带香烟的规定是什么？", "CN"),
    ("중국에서 한국으로 입국할 때 면세 한도는 얼마인가요?", "KR"),
])
def test_single_country_nationality_and_journey_controls(question, expected):
    assert comparison_policy_countries(question) == ()
    assert explicit_question_facts(question)["destination_country"] == expected
    assert retrieval_policy_scope(question, {})["destination_country"] == expected


@pytest.mark.parametrize("question", [
    "中国出境和韩国入境，携带规定分别是什么？",
    "从韩国入境中国，香烟和香水的额度分别是多少？",
    "중국에서 출국하여 한국에 입국할 때 각각 어떤 신고가 필요한가요?",
    "中国籍和韩国籍旅客分别入境日本，免税限额是多少？",
    "중국인과 한국인 여행자의 면세 한도는 각각 얼마인가요?",
])
def test_distinct_legs_or_nationalities_are_not_bilateral_policy_comparisons(question):
    assert comparison_policy_countries(question) == ()


@pytest.mark.asyncio
@pytest.mark.parametrize("question", COMPARISONS)
@pytest.mark.parametrize("saved_country", [None, "KR"])
async def test_graph_enters_bilateral_evidence_and_answer_route(question, saved_country):
    raw = {"direction": "INBOUND", "item_name": "香水"}
    if saved_country:
        raw["destination_country"] = saved_country
    before = deepcopy(raw)
    llm = MockLLM(answer=("중국 규정은 신고가 필요합니다.[E1]한국 규정은 신고가 필요합니다.[E2]"
                         if "중국" in question else "中国规定需要申报。[E1]韩国规定需要申报。[E2]"))

    def generate(messages):
        data = json.loads(messages[-1]["content"])
        result = json.loads(llm(messages))
        assert data["conditions"] == raw
        if data["task"] in ("check_evidence", "check_applicability", "generate_answer"):
            assert data["comparison_requirements"]["countries"] == ["CN", "KR"]
        if data["task"] == "check_evidence":
            support = [{"chunk_id": e["source"]["chunk_id"]} for e in data["evidence"]]
            result["applicability"]["support"] = support
            result["complete_answer"]["support"] = support
        return json.dumps(result, ensure_ascii=False)

    deps = dependencies(generate, [[hit(), hit(2)]], {"doc_1": document(), "doc_2": document(2, country="KR")})
    result = await agent_answer(question, "bilateral-review", agent_state=AgentState(conditions=raw), **deps)
    assert result.response.status == "ANSWERED"
    assert result.state.conditions == raw == before
    assert result.state.retrieval_count == 1 and result.state.clarification_count == 0
    assert [c.evidence_id for c in result.response.citations] == ["E1", "E2"]
    assert result.response.clarification is None
    deps["retrieve_fn"].assert_awaited_once()


@pytest.mark.asyncio
@pytest.mark.parametrize("question", COMPARISONS)
async def test_real_retrieval_adapter_keeps_both_countries_with_saved_kr(monkeypatch, question):
    import app.storage.repo as repo
    docs = {f"doc_{i}": DocumentRecord(document_id=f"doc_{i}", filename=f"synthetic_{i}.pdf",
        status="READY", country=country, direction="INBOUND", uploaded_at="2026-01-01T00:00:00Z")
        for i, country in [(1, "CN"), (2, "KR")]}
    monkeypatch.setattr(repo, "get_documents", AsyncMock(return_value=docs))

    async def search(vector, *, document_ids, **kwargs):
        return [hit(i) for i in (1, 2) if f"doc_{i}" in document_ids]

    search_mock = AsyncMock(side_effect=search)
    monkeypatch.setattr(repo, "search_similar", search_mock)
    embed = Mock(return_value=[[.1] * 1024])
    raw = {"destination_country": "KR", "direction": "INBOUND"}
    runtime = RealRAG(question, conditions=raw, document_ids=list(docs), embedder=embed,
                      session_factory=object(), top_k=5)
    hits = await runtime.retrieve(question)
    assert {h.document_id for h in hits} == set(docs)
    assert runtime._effective_document_ids == ("doc_1", "doc_2")
    assert runtime._comparison_document_ids == {"CN": ("doc_1",), "KR": ("doc_2",)}
    assert {call.kwargs["document_ids"] for call in search_mock.await_args_list} == {
        ("doc_1", "doc_2"), ("doc_1",), ("doc_2",)}
    embed.assert_called_once_with([question])
    assert raw == {"destination_country": "KR", "direction": "INBOUND"}


@pytest.mark.asyncio
@pytest.mark.parametrize("question,raw", [
    ("中国海关免税额度是多少？", {"destination_country": "KR"}),
    ("韩国海关免税额度是多少？", {"destination_country": "CN"}),
    ("中国入境政策是什么？", {"direction": "OUTBOUND"}),
])
async def test_real_single_scope_conflicts_still_refuse_before_generation_or_retrieval(question, raw):
    deps = dependencies()
    with pytest.raises(ConditionConflict):
        confirmed_conditions(question, raw)
    result = await agent_answer(question, "single-conflict", agent_state=AgentState(conditions=raw), **deps)
    assert result.response.status == "INSUFFICIENT_EVIDENCE"
    assert result.state.conditions == raw
    deps["retrieve_fn"].assert_not_awaited()
    assert deps["generate_fn"].calls == []
