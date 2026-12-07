"""Explicit legal references must survive an omitted LLM audit annotation."""
import json
from unittest.mock import AsyncMock

import pytest

from app.contracts import ChatStatus
from app.qa.agent import agent_answer
from app.qa.evidence_completion import complete_evidence
from tests.test_agent_graph import MockLLM, dependencies, no_network  # noqa: F401
from tests.test_evidence_completion import source_hit
from tests.test_evidence_completion_references import pair

ZH = "非居民旅客入境中国内地，拟留在境内的行李物品一般免税总值是多少人民币以内？"
KO = "비거주 여행자가 중국 본토에 입국할 때 중국 내에 남겨 둘 휴대품의 일반 면세 총액은 인민폐 얼마 이내인가요?"
INCOMPLETE = "非居民旅客行李物品总值两千元人民币以内免税。[E1]"
COMPLETE = INCOMPLETE + "仅限于个人自用，不得用于商业用途。[E2]"
KO_COMPLETE = "비거주 여행자의 휴대품 면세 총액은 2,000위안 이내입니다.[E1]개인 자가 사용으로 제한되며 상업적 용도로 사용할 수 없습니다.[E2]"


@pytest.mark.parametrize("question", [ZH, KO, "면세 총가액은 얼마인가요?"])
@pytest.mark.asyncio
async def test_total_value_wording_loads_only_the_explicitly_linked_source(question):
    source, restriction = pair()
    load = AsyncMock(return_value=[source, restriction])
    result = await complete_evidence([source_hit(source)], question=question, load_chunks_fn=load)
    assert len(result) == 1 and result[0].chunk == restriction
    assert result[0].related_chunk_id == source.chunk_id
    assert result[0].chunk.text == restriction.text
    load.assert_awaited_once_with([source.document_id])


@pytest.mark.parametrize("question", ["총액은 얼마인가요?", "일반 물품에 대해 알려 주세요."])
@pytest.mark.asyncio
async def test_total_value_does_not_load_unrelated_policy_topics(question):
    source, restriction = pair()
    load = AsyncMock(return_value=[source, restriction])
    assert await complete_evidence([source_hit(source)], question=question, load_chunks_fn=load) == []
    load.assert_not_awaited()


class AuditOmissionLLM(MockLLM):
    def __init__(self, first, repaired):
        super().__init__()
        self.first, self.repaired = first, repaired

    def __call__(self, messages):
        data = json.loads(messages[-1]["content"])
        result = json.loads(super().__call__(messages))
        if data["task"] == "check_evidence":
            result["core_claim"] = "非居民旅客行李物品总值两千元人民币以内免税。"
            # The mock intentionally mentions only E1 in all audit supports.
        if data["task"] == "generate_answer":
            result["answer"] = self.repaired if data.get("validation_feedback") else self.first
        return json.dumps(result, ensure_ascii=False)


@pytest.mark.parametrize("question,good", [(ZH, COMPLETE), (KO, KO_COMPLETE)])
@pytest.mark.parametrize("scenario,expected,calls", [
    ("complete", ChatStatus.ANSWERED, 1),
    ("repair", ChatStatus.ANSWERED, 2),
    ("still_missing", ChatStatus.INSUFFICIENT_EVIDENCE, 2),
])
@pytest.mark.asyncio
async def test_audit_omission_repairs_or_refuses_without_extra_retrieval(question, good, scenario, expected, calls):
    source, restriction = pair()
    incomplete = INCOMPLETE if question == ZH else "비거주 여행자의 휴대품 면세 총액은 2,000위안 이내입니다.[E1]"
    llm = AuditOmissionLLM(good if scenario == "complete" else incomplete,
                           incomplete if scenario == "still_missing" else good)
    deps = dependencies(llm, [[source_hit(source)]])

    async def complete(hits):
        return await complete_evidence(hits, question=question,
                                       load_chunks_fn=AsyncMock(return_value=[source, restriction]))

    result = await agent_answer(question, "explicit-reference-test",
                                conditions={"destination_country": "CN", "direction": "INBOUND"},
                                complete_evidence_fn=complete, **deps)
    assert result.response.status == expected
    generations = [c for c in llm.calls if c["task"] == "generate_answer"]
    assert len(generations) == calls
    assert {a["name"] for c in generations[0]["rule_checks"] for a in c["required_limits"]
            if a["kind"] == "condition"} == {"personal_use", "noncommercial"}
    assert result.state.retrieval_count == 1 and result.state.clarification_count == 0
    deps["retrieve_fn"].assert_awaited_once()
    if expected == ChatStatus.ANSWERED:
        assert result.response.answer == good
        assert result.response.citations[-1].quote == restriction.text
    else:
        assert result.response.answer is None and result.response.citations == []
