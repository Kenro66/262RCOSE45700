"""Further independent review cases; no formal evaluation questions."""
import pytest

from app.qa.agent.completeness import missing_limits, rule_checks
from app.qa.agent.policy_scope import policy_scope_action
from app.qa.citation import Evidence
from test_agent_graph import hit
from app.contracts import ChatStatus
from test_agent_completeness import LimitLLM, run_rule, generated
from test_agent_graph import no_network  # noqa: F401


def test_direct_korean_outside_entry_overrides_saved_china():
    assert policy_scope_action('미국 본토에 직접 입국할 때 면세 한도는?', {'destination_country':'CN'}) == 'refuse'
    assert policy_scope_action('미국 본토에서 한국에 직접 입국할 때 면세 한도는?', {}) == 'continue'


@pytest.mark.parametrize('special', ['其中，自香港进境烟具1个。', '其中，从香港入境烟具1个。'])
def test_regional_quantity_alias_retains_general_frequency(special):
    checks = rule_checks('从香港入境，烟具限量？', {}, [Evidence('E1',hit(text='烟具2个；每周2次。'+special))], {})
    assert not missing_limits('烟具1个，每周2次。[E1]', checks, {'E1'})
    assert missing_limits('烟具2个，每周2次。[E1]', checks, {'E1'})
    assert missing_limits('烟具1个。[E1]', checks, {'E1'})


@pytest.mark.parametrize('question,source,bad,good', [
    ('现金限量？','现金最多5万元。','现金最多一万元。[E1]','现金最多5万元。[E1]'),
    ('현금 한도는?','현금500만 원.','현금 반입 가능.[E1]','현금500만 원.[E1]'),
])
def test_mixed_script_multipliers_are_preserved(question, source, bad, good):
    checks = rule_checks(question, {}, [Evidence('E1',hit(text=source))], {})
    assert checks and missing_limits(bad, checks, {'E1'})
    assert not missing_limits(good, checks, {'E1'})


@pytest.mark.parametrize('source,answer,question', [
    ('设备最多3个。','设备最多3个[E1]，但实际可以超过3个。','设备限量？'),
    ('设备最多3个。','设备最多3个[E1]，没有数量限制[E1]。','设备限量？'),
    ('香水最多1L。','香水最多1L[E1]，香水最多1kg[E1]。','香水限量？'),
    ('设备3个；每周一次。','设备3个，每周一次[E1]，设备每月一次[E1]。','设备限量？'),
])
def test_extra_conflict_cannot_hide_behind_correct_sentence(source, answer, question):
    checks = rule_checks(question, {}, [Evidence('E1',hit(text=source))], {})
    assert checks and missing_limits(answer, checks, {'E1'})


@pytest.mark.parametrize('dash', ['-', '–', '至', '到'])
def test_general_range_question_requires_both_bounds(dash):
    checks = rule_checks('设备免税数量？', {}, [Evidence('E1',hit(text=f'设备免税数量为2{dash}3个。'))], {})
    assert missing_limits('设备最多3个。[E1]', checks, {'E1'})
    assert not missing_limits('设备至少2个，设备最多3个。[E1]', checks, {'E1'})


@pytest.mark.parametrize('source,bad,good', [
    ('设备至少1个且不得超过3个。','设备至少1个。[E1]','设备至少1个，设备最多3个。[E1]'),
    ('设备最少3个。','设备最多3个。[E1]','设备至少3个。[E1]'),
    ('设备不得达到3个。','设备最多3个。[E1]','设备少于3个。[E1]'),
])
def test_explicit_bound_forms(source, bad, good):
    checks = rule_checks('设备数量限制？', {}, [Evidence('E1',hit(text=source))], {})
    assert missing_limits(bad, checks, {'E1'})
    assert not missing_limits(good, checks, {'E1'})


def test_frequency_usage_phrase_is_required():
    checks = rule_checks('设备限量？', {}, [Evidence('E1',hit(text='设备3个；每天只可使用一次。'))], {})
    assert missing_limits('设备3个。[E1]', checks, {'E1'})
    assert not missing_limits('设备3个，每天一次。[E1]', checks, {'E1'})


def test_untrusted_regional_rule_does_not_require_departure():
    ev=[Evidence('E1',hit(text='烟具最多2个。')),Evidence('E2',hit(2,text='烟具3个。其中，自香港进境烟具1个。'))]
    checks=rule_checks('烟具限量？',{},ev,{'core_support':[{'chunk_id':'chunk_1'}]})
    assert checks and not missing_limits('烟具最多2个。[E1]',checks,{'E1'})


def test_definition_question_is_not_a_personal_age_assertion():
    checks=rule_checks('海关如何判断旅客是否成年？',{},[Evidence('E1',hit(text='年满18岁为成年旅客。'))],{})
    assert not missing_limits('年满18岁为成年旅客。[E1]',checks,{'E1'})


@pytest.mark.parametrize('age', ['30岁','30周岁'])
def test_source_and_user_age_in_full_years(age):
    source='年满18周岁为成年旅客。\n（1）成年旅客设备2个。\n（2）未成年旅客设备1个。'
    checks=rule_checks('设备限量？',{'age':age},[Evidence('E1',hit(text=source))],{})
    assert checks and not missing_limits('设备2个。[E1]',checks,{'E1'})


def test_nonadult_supplement_is_not_adulthood():
    checks=rule_checks('设备限量？',{'age':'非成年人'},[Evidence('E1',hit(text='成年旅客设备2个。'))],{})
    assert missing_limits('设备2个。[E1]',checks,{'E1'})


def test_both_age_categories_require_separate_labelled_limits():
    ev=[Evidence('E1',hit(text='（1）成年旅客设备2个。\n（2）未成年旅客设备1个。'))]
    checks=rule_checks('成年和未成年旅客的设备数量分别是多少？',{},ev,{})
    assert missing_limits('未成年旅客设备1个。[E1]',checks,{'E1'})
    assert not missing_limits('成年旅客设备2个，未成年旅客设备1个。[E1]',checks,{'E1'})


def test_age_categories_cannot_borrow_each_others_quantity():
    ev=[Evidence('E1',hit(text='（1）成年旅客设备2个。\n（2）未成年旅客设备1个。'))]
    checks=rule_checks('成年和未成年旅客的设备数量分别是多少？',{},ev,{})
    assert missing_limits('成年旅客设备1个，未成年旅客设备2个。[E1]',checks,{'E1'})
    assert missing_limits('设备1个或2个。[E1]',checks,{'E1'})


def test_explicit_upper_bound_question_and_unrelated_item_are_not_overexpanded():
    ev=[Evidence('E1',hit(text='设备数量为2-3个，现金500元。'))]
    checks=rule_checks('设备上限？',{},ev,{})
    assert checks and not missing_limits('设备最多3个。[E1]',checks,{'E1'})
    assert missing_limits('设备至少3个。[E1]',checks,{'E1'})


def test_negated_direct_us_entry_does_not_become_outside_target():
    assert policy_scope_action('미국 본토에 직접 입국하지 않고 한국에 입국할 때 규정은?',{}) == 'continue'


@pytest.mark.parametrize('question,source,answer', [
    ('海关如何判断旅客是否成年？','年满18岁为成年旅客。','年满18岁为成年旅客。[E1]'),
    ('中国入境，成年和未成年旅客设备数量分别是多少？',
     '（1）成年旅客设备2个。\n（2）未成年旅客设备1个。',
     '成年旅客设备2个，未成年旅客设备1个。[E1]'),
])
@pytest.mark.asyncio
async def test_definition_and_dual_category_answers_pass_without_extra_generation(question, source, answer):
    llm=LimitLLM(answer,answer)
    result,_=await run_rule(question,source,llm)
    assert result.response.status == ChatStatus.ANSWERED
    assert result.response.answer == answer and len(generated(llm)) == 1
