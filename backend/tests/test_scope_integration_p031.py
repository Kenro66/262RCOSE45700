"""Temporary integration check: scope gate must preserve PR97's missing-fact plan."""
import json

import pytest

from app.contracts import ChatStatus
from app.qa.agent import agent_answer
from test_agent_graph import MockLLM, condition_question, dependencies, no_network  # noqa: F401

QUESTION = "中国的进境行李超过规定免税总值时，是对全部物品征税，还是只对超出部分征税？不可分割的单件物品呢？"


@pytest.mark.asyncio
async def test_p031_direction_only_decision_collects_full_scope_before_resume():
    country = condition_question("destination_country", options=["CN", "KR"])
    direction = condition_question("direction", options=["INBOUND", "OUTBOUND"])
    llm = MockLLM(overrides={"check_conditions": json.dumps({"missing_conditions": [direction]})})
    deps = dependencies(llm)
    first = await agent_answer(QUESTION, "integration", question_id="P031", **deps)
    assert first.response.status == ChatStatus.NEEDS_CLARIFICATION
    assert {q.field for q in first.response.clarification.questions} == {"direction", "destination_country"}
    assert first.state.retrieval_count == 0 and first.state.clarification_count == 1
    saved = json.loads(first.state.model_dump_json())
    second_llm = MockLLM(overrides={"check_conditions": json.dumps({"missing_conditions": [country, direction]})})
    result = await agent_answer(QUESTION, "integration", question_id="P031", agent_state=saved,
        conditions={"destination_country": "CN", "direction": "INBOUND"}, **dependencies(second_llm))
    assert result.response.status == ChatStatus.ANSWERED
    assert result.state.retrieval_count == result.state.clarification_count == 1
    assert saved["conditions"] == {}
