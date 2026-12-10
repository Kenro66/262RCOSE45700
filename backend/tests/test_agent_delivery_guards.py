"""Offline boundary checks for the frozen candidate's remaining delivery gates."""

import json
from unittest.mock import AsyncMock, Mock

import pytest
from pydantic import ValidationError

from app.qa.agent import AgentError, agent_answer
from app.qa.agent import generation
from app.qa.agent.nodes import Dependencies, Nodes, missing_declaration_list
from app.qa.agent.service import insufficiency_message
from app.qa.agent.state import AnswerDecision
from app.qa.citation import Evidence
from test_agent_graph import MockLLM, dependencies, document, hit, no_network  # noqa: F401


@pytest.mark.asyncio
@pytest.mark.parametrize('payload', [{}, {'missing_conditions': None}, {'missing_conditions': 'age'}])
async def test_format_recovery_never_turns_malformed_decisions_into_confirmed_facts(payload):
    llm = MockLLM(overrides={'check_conditions': json.dumps(payload)})
    deps = dependencies(llm)
    with pytest.raises(AgentError) as error:
        await agent_answer('旅客携带测试物品有什么规定？', **deps)
    assert error.value.failed_node == 'check_conditions'
    assert error.value.state.conditions == {}
    assert len(llm.calls) == 1
    deps['retrieve_fn'].assert_not_awaited()


def test_no_evidence_native_generation_disallows_any_cited_statement(monkeypatch):
    dispatch = Mock(return_value='{"statements":[],"insufficient_evidence":true}')
    monkeypatch.setattr(generation, 'generate_text', dispatch)
    default = Mock(side_effect=AssertionError('Must use the structured dispatch'))
    fn = generation.agent_generator({'AGENT_GENERATION_JSON_SCHEMA_ENABLED': 'true'}, default)
    result = fn([{'role': 'user', 'content': json.dumps({'task': 'generate_answer', 'evidence': []})}])
    schema = dispatch.call_args.kwargs['response_format']['json_schema']['schema']
    assert schema['properties']['statements']['maxItems'] == 0
    assert 'answer' not in schema['properties']
    assert set(schema['required']) == {'statements', 'insufficient_evidence'}
    assert AnswerDecision.model_validate_json(result).insufficient_evidence is True
    dispatch.assert_called_once()
    default.assert_not_called()


def test_shared_form_assessment_does_not_count_as_an_obligation_list_assessment():
    source = Evidence('E1', hit(text='出境人员有下列情形之一的，应当向海关书面申报：携带受限物品。'))
    audit = {'core_claim': '进境和出境使用同一个申报单。', 'complete_answer': {
        'reason': '两种方向共用申报单。', 'support': [{'chunk_id': 'chunk_1'}]}}
    assert missing_declaration_list('进境和出境的书面申报情形是否相同？', audit, [source])
    audit['complete_answer']['reason'] = '应当比较两个方向的申报清单与适用义务。'
    assert not missing_declaration_list('进境和出境的书面申报情形是否相同？', audit, [source])


@pytest.mark.asyncio
@pytest.mark.parametrize('question, gap_text', [
    ('中国进境与出境的书面申报情形是否相同？', '办结期限'),
    ('중국 입국과 출국의 신고대상은 같은가요?', '처리기한'),
])
async def test_supported_deadline_still_requires_the_actual_declaration_obligation(question, gap_text):
    text = '分离运输物品应在进境时申报，出境前办结手续。'
    evidence = [Evidence('E1', hit(text=text))]
    llm = MockLLM()
    deps = Dependencies(retrieve=AsyncMock(), documents=AsyncMock(return_value={'doc_1': document()}),
                        generate=llm)
    node = Nodes(deps)
    result = await node.check_evidence({'question': question, 'conditions': {}, 'current_query': question,
        'retrieval_count': 1, 'evidence': evidence, 'documents': {}, 'seen_queries': [question]})
    assert result['sufficient'] is False
    audit = result['evidence_check_result']
    assert audit['verdict'] == 'MISSING_CRITICAL' and audit['accepted_sufficient'] is False
    assert any(gap_text in gap for gap in audit['missing_evidence'])
    assert audit['trusted_support']['chunk_1']['quote'] == text
    assert len(llm.calls) == 1


def test_partial_refusal_is_bounded_to_two_trusted_original_excerpts():
    sources = [Evidence(f'E{i}', hit(i, text=f'第{i}份原文：物品适用独立规则。')) for i in range(1, 4)]
    state = {'question': '这些资料能证明所问结论吗？', 'answer': '被拒绝的模型结论', 'evidence': sources,
             'documents': {f'doc_{i}': {'filename': f'source-{i}.pdf', 'status': 'READY'} for i in range(1, 4)},
             'evidence_check_result': {'core_support': [{'chunk_id': e.hit.chunk_id} for e in sources],
                 'trusted_support': {e.hit.chunk_id: {'quote': e.hit.text} for e in sources}}}
    message = insufficiency_message(state)
    assert all(e.hit.text in message for e in sources[:2])
    assert sources[2].hit.text not in message
    assert '被拒绝的模型结论' not in message
    assert message.count('相关原文（不代表已证实所问结论）') == 2


@pytest.mark.parametrize('payload', [
    {'answer': '规则原文。', 'statements': [{'text': '规则原文。', 'evidence_ids': ['E1']}]},
    {'answer': '', 'statements': []},
])
def test_successful_answer_requires_one_unambiguous_representation(payload):
    with pytest.raises(ValidationError, match='exactly one answer representation'):
        AnswerDecision(**payload, insufficient_evidence=False)
