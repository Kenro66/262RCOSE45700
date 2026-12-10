"""Temporary integration check: scope gate must preserve PR97's missing-fact plan."""
import json

import pytest

from app.contracts import ChatStatus
from app.qa.agent import agent_answer
from test_agent_graph import MockLLM, condition_question, dependencies, no_network  # noqa: F401

QUESTION = "中国的进境行李超过规定免税总值时，是对全部物品征税，还是只对超出部分征税？不可分割的单件物品呢？"


@pytest.mark.asyncio
async def test_p031_policy_scope_survives_alternative_tax_treatment():
    country = condition_question("destination_country", options=["CN", "KR"])
    direction = condition_question("direction", options=["INBOUND", "OUTBOUND"])
    llm = MockLLM(overrides={"check_conditions": json.dumps({"missing_conditions": [direction]})})
    deps = dependencies(llm)
    first = await agent_answer(QUESTION, "integration", question_id="P031", **deps)
    assert first.response.status == ChatStatus.ANSWERED
    assert first.response.clarification is None
    assert first.state.retrieval_count == 1 and first.state.clarification_count == 0
    assert first.state.conditions == {}
    assert llm.calls[0]['confirmed_conditions'] == {'destination_country': 'CN', 'direction': 'INBOUND'}
