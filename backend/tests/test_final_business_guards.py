"""Independent development cases, never the Formal30 evaluation corpus."""

import json
from pathlib import Path

import pytest

from app.contracts import ChatStatus, Citation, Chunk, SearchHit
from app.qa.agent import agent_answer
from app.qa.agent.conditions import ConditionConflict, confirmed_conditions
from app.qa.agent.policy_scope import policy_scope_action
from app.qa.agent.completeness import rule_checks, missing_limits
from app.qa.citation import Evidence, has_unsupported_numbers
from test_agent_graph import dependencies, document, hit, MockLLM, no_network  # noqa: F401
from test_agent_completeness import LimitLLM, run_rule, generated


@pytest.mark.parametrize('question,country,direction', [
    ('중국 본토에 입국할 때 휴대품 신고 규정은?', 'CN', 'INBOUND'),
    ('중국 본토에서 출국할 때 신고 규정은?', 'CN', 'OUTBOUND'),
    ('중국 대륙으로 입국할 때 신고 규정은?', 'CN', 'INBOUND'),
    ('한국 본토에 입국할 때 신고 규정은?', 'KR', 'INBOUND'),
])
def test_explicit_korean_mainland_border(question, country, direction):
    raw = {}
    assert confirmed_conditions(question, raw) == {'destination_country': country, 'direction': direction}
    assert raw == {}
    with pytest.raises(ConditionConflict):
        confirmed_conditions(question, {'direction': 'OUTBOUND' if direction == 'INBOUND' else 'INBOUND'})


@pytest.mark.parametrize('question', [
    '중국 본토 여행자의 면세 한도는?',
    '중국 본토에 입국하지 않습니다. 신고 규정은?',
    '중국 본토에 입국할지 한국에 입국할지 모릅니다.',
    '중국 본토로 여행합니다. 면세 한도는?',
])
def test_mainland_qualifier_does_not_create_ambiguous_or_negated_scope(question):
    assert not confirmed_conditions(question, {})


@pytest.mark.parametrize('question', [
    '일본 본토에 입국할 때 전자담배 통관 규정은?',
    '미국 본토로 입국할 때 주류 한도는?',
])
@pytest.mark.asyncio
async def test_explicit_outside_mainland_refuses_without_model_or_retrieval(question):
    deps = dependencies()
    result = await agent_answer(question, 'outside-development', **deps)
    assert result.response.status == ChatStatus.INSUFFICIENT_EVIDENCE
    assert result.response.clarification is None
    assert not deps['generate_fn'].calls
    deps['retrieve_fn'].assert_not_awaited()


def test_outside_origin_and_negated_outside_target_are_not_refused():
    assert policy_scope_action('일본 본토에서 한국에 입국할 때 신고 규정은?', {}) == 'continue'
    assert policy_scope_action('미국 본토에 입국하지 않고 한국에 입국할 때 신고 규정은?', {}) == 'continue'


@pytest.mark.parametrize('source,answer', [
    ('烟液最多1升。', '烟液最多1000毫升。[E1]'),
    ('烟液最多1500毫升。', '烟液最多1.5升。[E1]'),
    ('烟液最多2毫升。', '烟液最多0.002升。[E1]'),
    ('액상 최대 1리터.', '액상 최대 1000밀리리터.[E1]'),
    ('设备最多1千克。', '设备最多1000克。[E1]'),
])
@pytest.mark.asyncio
async def test_exact_metric_conversion_survives_both_guards_and_agent(source, answer):
    question = '액상 한도는?' if '액상' in source else ('设备限量？' if '设备' in source else '烟液限量？')
    quote = Citation(evidence_id='E1', filename='development.pdf', page=1, quote=source)
    assert not has_unsupported_numbers(answer, [quote])
    checks = rule_checks(question, {}, [Evidence('E1', hit(text=source))], {})
    assert checks and not missing_limits(answer, checks, {'E1'})
    llm = LimitLLM(source, answer)
    result, _ = await run_rule(question, source, llm)
    assert result.response.status == ChatStatus.ANSWERED
    assert len(generated(llm)) == 1


@pytest.mark.parametrize('answer', [
    '烟液100毫升。[E1]', '烟液1000克。[E1]', '烟液1000毫升。[E2]',
    '烟液1000毫升，年龄1000岁。[E1]', '现金1000美元。[E1]',
])
def test_conversion_never_licenses_wrong_value_dimension_reference_or_other_number(answer):
    quote = Citation(evidence_id='E1', filename='development.pdf', page=1, quote='烟液1升。')
    assert has_unsupported_numbers(answer, [quote])


@pytest.mark.parametrize('answer', [
    '장비3개, 하루 한 번 제한이 없습니다.[E1]',
    '장비3개, 하루 한 번 제한은 없습니다.[E1]',
    '장비3개, 하루 한 번.[E1] 장비는 하루 한 번 제한이 없습니다.[E1]',
])
def test_korean_frequency_denial_and_contradiction_are_rejected(answer):
    checks = rule_checks('장비 한도는?', {}, [Evidence('E1', hit(text='장비3개; 하루 한 번.'))], {})
    assert missing_limits(answer, checks, {'E1'})


@pytest.mark.asyncio
async def test_known_korean_scope_cannot_be_requested_again():
    question = '중국 본토에 입국할 때 휴대품 신고 규정은?'
    repeated = {'missing_conditions': [
        {'field': 'destination_country', 'question': '국가?', 'type': 'select', 'options': ['CN', 'KR']},
        {'field': 'direction', 'question': '방향?', 'type': 'select', 'options': ['INBOUND', 'OUTBOUND']},
    ]}
    llm = MockLLM(answer='물품은 신고해야 합니다.[E1]', overrides={
        'check_conditions': json.dumps(repeated), 'check_applicability': json.dumps(repeated)})
    result = await agent_answer(question, 'known-scope-development', **dependencies(llm))
    assert result.response.status == ChatStatus.ANSWERED
    assert result.state.clarification_count == 0 and result.state.retrieval_count == 1
    assert result.state.question == question


DEVELOPMENT_ANSWERS = json.loads((Path(__file__).parent / 'fixtures/pr99_final_development_answers.json').read_text(encoding='utf8'))


@pytest.mark.parametrize('row', DEVELOPMENT_ANSWERS, ids=['ko-frequency-initial', 'ko-frequency-repair', 'ko-perfume'])
def test_exact_final_development_outputs_do_not_require_irrelevant_limits(row):
    evidence = [Evidence(e['evidence_id'], (SearchHit if 'score' in e['hit'] else Chunk).model_validate(e['hit']))
                for e in row['evidence']]
    checks = rule_checks(row['question'], row['known'], evidence, row['audit'], row['documents'])
    assert checks
    assert not missing_limits(row['answer'], checks, {e.evidence_id for e in evidence})
    if row['label'].startswith('DEV-KO-RESUME'):
        assert all(a['unit'] != 'usd' for c in checks for a in c['required_limits'])


@pytest.mark.parametrize('question', ['여행자가 휴대하는 향수의 면세 한도는 몇 mL인가요?', '旅客携带香水的免税限量？'])
def test_perfume_limit_is_required_without_borrowing_general_allowance(question):
    evidence = [Evidence('E1', hit(text='향수100밀리리터.')), Evidence('E2', hit(2, text='여행자 휴대품 미화800달러.'))]
    checks = rule_checks(question, {}, evidence, {})
    assert checks and {c['evidence_id'] for c in checks} == {'E1'}
    assert missing_limits('향수 면세 가능.[E1]', checks, {'E1'})
    assert not missing_limits('향수100밀리리터.[E1]', checks, {'E1'})


def test_generic_allowance_query_still_requires_its_amount():
    checks = rule_checks('여행자 휴대품 기본 면세 한도는?', {}, [Evidence('E1', hit(text='여행자 휴대품 기본 면세 한도 미화800달러.'))], {})
    assert checks and missing_limits('면세 가능.[E1]', checks, {'E1'})


@pytest.mark.parametrize('tail', [
    '해당 면세 한도의 이용 횟수는 1일 1회로 제한되지 않습니다',
    '해당 면세 한도는 1일 1회 제한이 없습니다',
])
def test_frequency_usage_count_denial_cannot_pass(tail):
    checks = rule_checks('장비 한도는?', {}, [Evidence('E1', hit(text='장비1개; 하루 한 번.'))], {})
    assert missing_limits('장비1개[E1]. ' + tail + '[E1].', checks, {'E1'})


def test_korean_subitems_do_not_let_alcohol_exception_hide_perfume():
    source = '가. 술: 전체 용량 2리터. 다만, 별도 제한.\n나. 향수: 100밀리리터.\n'
    checks = rule_checks('향수 한도는?', {}, [Evidence('E1', hit(text=source))], {})
    assert checks and missing_limits('향수 면세 가능.[E1]', checks, {'E1'})
    assert not missing_limits('향수: 100밀리리터.[E1]', checks, {'E1'})


def test_colon_label_cannot_transfer_different_item_amount():
    checks = rule_checks('장비 한도는?', {}, [Evidence('E1', hit(text='장비: 2개.'))], {})
    assert checks and missing_limits('장비 한도: 카트리지 2개.[E1]', checks, {'E1'})
