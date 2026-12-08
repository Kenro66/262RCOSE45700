"""PR104 review cases 7–15, independent development inputs only."""
import pytest

from app.contracts import Citation, ChatStatus
from app.qa.agent import agent_answer
from app.qa.agent.completeness import missing_limits, rule_checks
from app.qa.agent.policy_scope import policy_scope_action
from app.qa.citation import Evidence, has_unsupported_numbers
from test_agent_graph import hit, document
from test_agent_graph import dependencies, no_network  # noqa: F401
from test_agent_completeness import LimitLLM, run_rule, generated


@pytest.mark.parametrize('source,bad,good,question', [
    ('设备严禁超过3个。', '设备可以超过3个。[E1]', '设备最多3个。[E1]', '设备限量？'),
    ('향수는 100mL를 초과하면 안 됩니다.', '향수100mL 초과 반입 가능.[E1]', '향수100mL 이하.[E1]', '향수 한도는?'),
    ('향수는 초과금지 100mL.', '향수100mL 초과 가능.[E1]', '향수100mL 이하.[E1]', '향수 한도는?'),
])
def test_prohibition_is_not_permission(source, bad, good, question):
    checks = rule_checks(question, {}, [Evidence('E1', hit(text=source))], {})
    assert checks and missing_limits(bad, checks, {'E1'})
    assert not missing_limits(good, checks, {'E1'})


def test_uncited_contradictory_tail_cannot_hide_after_valid_reference():
    checks = rule_checks('设备限量？', {}, [Evidence('E1', hit(text='设备最多3个。'))], {})
    assert missing_limits('设备最多3个[E1]，但设备也可以超过3个', checks, {'E1'})
    assert not missing_limits('设备最多3个[E1]，请遵守规定。', checks, {'E1'})


def test_outside_mainland_shorthand_overrides_saved_supported_destination():
    assert policy_scope_action('미국 본토 입국 시 휴대품 한도는?', {'destination_country': 'CN'}) == 'refuse'
    assert policy_scope_action('미국 본토 출국 규정은?', {'destination_country': 'CN'}) == 'refuse'
    assert policy_scope_action('미국 본토에서 한국에 입국할 때 한도는?', {'destination_country': 'KR'}) == 'continue'


@pytest.mark.parametrize('source', [
    '设备最多3个且每天最多2次。', '设备最多3个；每周不得超过2次。',
    '设备最多3个；上述限量仅限每天一次。',
])
def test_common_frequency_forms_cannot_be_omitted(source):
    checks = rule_checks('设备限量？', {}, [Evidence('E1', hit(text=source))], {})
    assert any(a['kind']=='frequency' for c in checks for a in c['required_limits'])
    assert missing_limits('设备最多3个。[E1]', checks, {'E1'})


def test_hong_kong_frequency_replaces_only_its_item_frequency():
    source = '设备最多3个；每周2次。其中，自香港进境设备最多3个；每周1次。'
    checks = rule_checks('从香港入境，设备限量？', {}, [Evidence('E1', hit(text=source))], {})
    frequencies = [a['count'] for c in checks for a in c['required_limits'] if a['kind']=='frequency']
    assert frequencies == ['1']
    assert not missing_limits('设备最多3个，每周1次。[E1]', checks, {'E1'})


def test_metric_conversion_cannot_borrow_other_reference_or_drop_negative_sign():
    cites = [Citation(evidence_id='E1', filename='perfume.pdf', page=1, quote='香水50mL。'),
             Citation(evidence_id='E2', filename='liquid.pdf', page=1, quote='烟液100mL。')]
    assert has_unsupported_numbers('香水0.1L[E1]，烟液100mL[E2]。', cites)
    assert not has_unsupported_numbers('香水0.05L[E1]，烟液0.1L[E2]。', cites)
    assert has_unsupported_numbers('烟液-0.1L[E2]。', cites)
    assert has_unsupported_numbers('烟液−0.1L[E2]。', cites)


@pytest.mark.parametrize('answer', ['设备至少3个，设备最多3个。[E1]', '장비3개 이상 3개 이하.[E1]'])
def test_equal_closed_bounds_are_compatible(answer):
    checks = rule_checks('设备장비限量？', {}, [Evidence('E1', hit(text='设备至少3个；设备最多3个。'))], {})
    assert checks and not missing_limits(answer, checks, {'E1'})


def test_bilateral_country_and_direction_scope_does_not_drop_accepted_rule():
    question = '比较中国入境和韩国出境的设备限量。'
    ev = [Evidence('E1', hit(text='设备2个。')), Evidence('E2', hit(2, text='设备3个。'))]
    docs = {'doc_1': document(country='CN', direction='INBOUND'), 'doc_2': document(2, country='KR', direction='OUTBOUND')}
    checks = rule_checks(question, {'destination_country': 'CN', 'direction': 'INBOUND'}, ev,
                         {'core_support': [{'chunk_id':'chunk_1'}, {'chunk_id':'chunk_2'}]}, docs)
    assert {c['chunk_id'] for c in checks} == {'chunk_1', 'chunk_2'}
    assert missing_limits('中国设备2个。[E1] 韩国可以携带设备。[E2]', checks, {'E1', 'E2'})
    assert not missing_limits('中国设备2个。[E1] 韩国设备3个。[E2]', checks, {'E1', 'E2'})


@pytest.mark.parametrize('age,expected', [('成年', '2'), ('未成年', '1')])
def test_age_supplement_selects_same_rule_as_explicit_question(age, expected):
    source = '（1）成年旅客设备2个。\n（2）未成年旅客设备1个。'
    ev = [Evidence('E1', hit(text=source))]
    checks = rule_checks('设备限量？', {'age': age}, ev, {})
    direct = rule_checks(age+'旅客设备限量？', {}, ev, {})
    assert [c['required_limits'] for c in checks] == [c['required_limits'] for c in direct]
    assert checks and not missing_limits(f'设备{expected}个。[E1]', checks, {'E1'})


@pytest.mark.asyncio
async def test_saved_china_cannot_override_outside_shorthand_in_agent():
    deps = dependencies()
    result = await agent_answer('미국 본토 입국 시 휴대품 한도는?', 'outside-review',
                               conditions={'destination_country': 'CN'}, **deps)
    assert result.response.status == ChatStatus.INSUFFICIENT_EVIDENCE
    assert not deps['generate_fn'].calls
    deps['retrieve_fn'].assert_not_awaited()


@pytest.mark.parametrize('bad', ['设备可以超过3个。[E1]', '设备最多3个[E1]，但设备也可以超过3个'])
@pytest.mark.asyncio
async def test_prohibition_and_uncited_conflict_repair_only_once(bad):
    good = '设备最多3个。[E1]'
    llm = LimitLLM('设备最多3个。', bad, good)
    result, _ = await run_rule('中国入境设备限量？', '设备严禁超过3个。', llm)
    assert result.response.status == ChatStatus.ANSWERED
    assert result.response.answer == good and len(generated(llm)) == 2


@pytest.mark.asyncio
async def test_supplemented_adult_condition_reaches_answer_without_new_clarification():
    llm = LimitLLM('设备2个。', '设备2个。[E1]')
    result, _ = await run_rule('中国入境设备限量？',
                               '（1）成年旅客设备2个。\n（2）未成年旅客设备1个。', llm,
                               conditions={'age':'成年'})
    assert result.response.status == ChatStatus.ANSWERED
    assert len(generated(llm)) == 1 and result.state.clarification_count == 0
