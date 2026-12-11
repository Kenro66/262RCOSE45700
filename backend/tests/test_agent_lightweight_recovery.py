"""Independent variants of observed format/intent failures; no live services."""

import json

import pytest
from pydantic import ValidationError

from app.contracts import ChatStatus
from app.qa.agent import AgentError, agent_answer
from app.qa.agent.nodes import missing_declaration_comparison
from app.qa.agent.state import ClarificationQuestion
from test_agent_graph import MockLLM, dependencies, no_network  # noqa: F401


@pytest.mark.asyncio
@pytest.mark.parametrize('field', ['is_shift_worker', 'requires_authorization'])
async def test_empty_dynamic_select_becomes_text_and_false_survives_resume(field):
    malformed = {'field': field, 'question': 'Does this factual condition apply?',
                 'type': 'select', 'options': []}
    llm = MockLLM(overrides={task: json.dumps({'missing_conditions': [malformed]})
                             for task in ('check_conditions', 'check_applicability')})
    question = '测试资料中的物品应如何申报？'
    first_deps = dependencies(llm)
    first = await agent_answer(question, 'format-session', question_id='format-question', **first_deps)
    assert first.response.status == ChatStatus.NEEDS_CLARIFICATION
    assert first.response.clarification.questions[0].model_dump() == {**malformed, 'type': 'text'}
    assert len(llm.calls) == 1  # No repair model invocation or invented choices.
    first_deps['retrieve_fn'].assert_not_awaited()
    second_deps = dependencies(llm)
    second = await agent_answer(question, 'format-session', question_id='format-question',
                                agent_state=first.state, conditions={field: 'false'}, **second_deps)
    assert second.response.status == ChatStatus.ANSWERED
    assert second.state.conditions[field] == 'false'
    assert second.state.clarification_count == 1
    second_deps['retrieve_fn'].assert_awaited_once()


@pytest.mark.asyncio
@pytest.mark.parametrize('field', ['destination_country', 'direction'])
async def test_empty_core_select_still_fails_instead_of_bypassing_canonical_options(field):
    llm = MockLLM(overrides={'check_conditions': json.dumps({'missing_conditions': [
        {'field': field, 'question': 'Which scope?', 'type': 'select', 'options': []}]})})
    with pytest.raises(AgentError):
        await agent_answer('测试资料中的物品应如何申报？', **dependencies(llm))
    assert len(llm.calls) == 1


def test_public_select_contract_still_rejects_missing_options():
    with pytest.raises(ValidationError):
        ClarificationQuestion(field='is_shift_worker', question='Occupation?', type='select', options=[])


@pytest.mark.parametrize('answer', [
    '进境人员须填报申报单的情形包括分离运输物品，出境应填报申报单的情形清单不同。[E1]',
    '入境须填写申报单的情形包括携带动植物，出境须填写申报单的情形清单另有规定。[E1]',
])
def test_declaration_comparison_accepts_filing_form_wording(answer):
    assert not missing_declaration_comparison('进境与出境的申报情形清单是否相同？', answer)


@pytest.mark.parametrize('answer', [
    '进境和出境均应填写同一份申报单。[E1]',
    '入境时填报申报单，出境前办结手续。[E1]',
    '进境物品的办结期限不同于出境物品。[E1]',
])
def test_shared_form_and_timing_still_do_not_answer_declaration_list_comparison(answer):
    assert missing_declaration_comparison('进境与出境的申报情形清单是否相同？', answer)
