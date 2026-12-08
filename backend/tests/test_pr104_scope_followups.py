"""Independent neighbouring scope/answer cases reported after ac422ac."""
import pytest

from app.qa.agent.completeness import missing_limits, rule_checks
from app.qa.agent.policy_scope import policy_scope_action
from app.qa.citation import Evidence
from test_agent_graph import hit


def test_korean_baro_direct_arrival_preserves_real_target_and_negation():
    assert policy_scope_action('미국 본토에 바로 입국할 때 면세 한도는?', {'destination_country':'CN'}) == 'refuse'
    assert policy_scope_action('미국 본토에 바로 입국하지 않고 한국에 입국할 때 규정은?', {}) == 'continue'


@pytest.mark.parametrize('origin,expected', [('从香港入境','1'),('从澳门入境','2'),('不是从香港出发','2')])
def test_hong_kong_only_exception_does_not_cover_macau_or_negated_hong_kong(origin, expected):
    checks=rule_checks(origin+'，烟具限量？',{},[Evidence('E1',hit(text='烟具2个。其中，来自香港的旅客入境时烟具1个。'))],{})
    assert checks and not missing_limits(f'烟具{expected}个。[E1]',checks,{'E1'})
    wrong='2' if expected=='1' else '1'
    assert missing_limits(f'烟具{wrong}个。[E1]',checks,{'E1'})


@pytest.mark.parametrize('source,good', [('茶叶2kg-3kg。','茶叶至少2kg，茶叶最多3kg。[E1]'),
                                      ('茶叶2kg–3kg。','茶叶至少2kg，茶叶最多3kg。[E1]')])
def test_both_range_endpoints_with_units_are_positive(source, good):
    checks=rule_checks('茶叶重量范围？',{},[Evidence('E1',hit(text=source))],{})
    assert checks and not missing_limits(good,checks,{'E1'})
    assert missing_limits('茶叶至少2kg，茶叶最多-3kg。[E1]',checks,{'E1'})


@pytest.mark.parametrize('question,answer', [('设备下限？','设备至少2个。[E1]'),
    ('장비 최소 한도는?','장비2개 이상.[E1]')])
def test_lower_bound_only_question_does_not_require_maximum(question, answer):
    checks=rule_checks(question,{},[Evidence('E1',hit(text='设备장비至少2个，设备장비最多3个。'))],{})
    assert checks and not missing_limits(answer,checks,{'E1'})


def test_korean_maximum_question_does_not_require_minimum():
    checks=rule_checks('향수는 최대 몇 mL까지 가능한가요?',{},[Evidence('E1',hit(text='향수50mL 이상 100mL 이하.'))],{})
    assert checks and not missing_limits('향수100mL 이하.[E1]',checks,{'E1'})


def test_bound_request_is_per_item_not_global():
    ev=[Evidence('E1',hit(text='香水50mL以上100mL以下。茶叶2–3kg。'))]
    checks=rule_checks('香水上限和茶叶重量范围分别是多少？',{},ev,{})
    assert missing_limits('香水最多100mL，茶叶最多3kg。[E1]',checks,{'E1'})
    assert not missing_limits('香水最多100mL，茶叶至少2kg，茶叶最多3kg。[E1]',checks,{'E1'})


def test_age_label_carries_across_items_until_next_age_label():
    source='（1）成年旅客设备2个，香水100mL。\n（2）未成年旅客设备1个，香水50mL。'
    checks=rule_checks('成年和未成年旅客的设备和香水限量分别多少？',{},[Evidence('E1',hit(text=source))],{})
    good='成年旅客设备2个，香水100mL[E1]；未成年旅客设备1个，香水50mL[E1]。'
    assert checks and not missing_limits(good,checks,{'E1'})
    assert missing_limits('成年旅客设备2个，香水50mL[E1]；未成年旅客设备1个，香水50mL[E1]。',checks,{'E1'})


def test_korean_omitted_subject_cannot_hide_reverse_upper_bound():
    checks=rule_checks('장비 한도는?',{},[Evidence('E1',hit(text='장비 최대3개.'))],{})
    assert missing_limits('장비 최대3개[E1], 하지만 실제로 3개를 초과하여 반입할 수 있습니다[E1].',checks,{'E1'})


def test_repealed_age_definition_is_not_used_for_numeric_age():
    source='旧规定已废止：年满18岁为成年旅客。\n（1）成年旅客设备2个。\n（2）未成年旅客设备1个。'
    checks=rule_checks('设备限量？',{'age':'18岁'},[Evidence('E1',hit(text=source))],{})
    assert checks and missing_limits('设备2个。[E1]',checks,{'E1'})


def test_compatible_but_invented_lower_bound_is_not_source_supported():
    checks=rule_checks('设备限量？',{},[Evidence('E1',hit(text='设备最多3个，烟弹最多2个。'))],{})
    assert missing_limits('设备至少2个，设备最多3个。[E1]',checks,{'E1'})
    assert not missing_limits('设备最多3个。[E1]',checks,{'E1'})


def test_frequency_denial_cannot_override_correct_cited_frequency():
    checks=rule_checks('设备限量？',{},[Evidence('E1',hit(text='设备3个，每周最多一次。'))],{})
    assert missing_limits('设备3个，每周最多一次[E1]；设备使用次数不限[E1]。',checks,{'E1'})


@pytest.mark.parametrize('question',['设备下限？','设备上限？'])
def test_optional_real_bound_can_be_stated_without_becoming_mandatory(question):
    checks=rule_checks(question,{},[Evidence('E1',hit(text='设备至少2个，设备最多3个。'))],{})
    assert not missing_limits('设备至少2个，设备最多3个。[E1]',checks,{'E1'})
    assert missing_limits('设备至少1个，设备最多3个。[E1]',checks,{'E1'})


@pytest.mark.parametrize('origin,qty',[('从香港入境','1'),('从澳门入境','2'),('不是从香港出发','2')])
def test_hong_kong_only_original_wording_is_region_specific(origin,qty):
    checks=rule_checks(origin+'，烟具限量？',{},[Evidence('E1',hit(text='烟具2个。其中，自香港进境烟具1个。'))],{})
    assert not missing_limits(f'烟具{qty}个。[E1]',checks,{'E1'})


def test_combined_hong_kong_macau_exception_still_covers_both():
    source='烟具2个。其中，自香港特别行政区、澳门特别行政区进境烟具1个。'
    for origin in ['从香港入境','从澳门入境']:
        checks=rule_checks(origin+'，烟具限量？',{},[Evidence('E1',hit(text=source))],{})
        assert not missing_limits('烟具1个。[E1]',checks,{'E1'})


def test_negating_only_hong_kong_does_not_rule_out_macau_exception():
    checks=rule_checks('不是从香港出发，烟具限量？',{},[Evidence('E1',hit(text='烟具2个。其中，自香港、澳门进境烟具1个。'))],{})
    assert checks and missing_limits('烟具2个。[E1]',checks,{'E1'})


def test_shared_upper_modifier_can_apply_to_multiple_bare_items():
    checks=rule_checks('设备和香水的上限分别多少？',{},[Evidence('E1',hit(text='设备2-3个，香水50-100mL。'))],{})
    assert not missing_limits('设备最多3个，香水最多100mL。[E1]',checks,{'E1'})


def test_nonresident_identity_is_not_negation_of_departure():
    checks=rule_checks('非居民旅客从香港入境，烟具限量？',{},[Evidence('E1',hit(text='烟具2个。其中，自香港进境烟具1个。'))],{})
    assert not missing_limits('烟具1个。[E1]',checks,{'E1'})


def test_shared_age_label_can_span_different_correct_references():
    ev=[Evidence('E1',hit(text='成年旅客设备2个。')),
        Evidence('E2',hit(2,text='成年旅客香水100mL。')),
        Evidence('E3',hit(3,text='未成年旅客设备1个，香水50mL。'))]
    checks=rule_checks('成年和未成年旅客的设备和香水限量分别多少？',{},ev,{})
    good='成年旅客设备2个[E1]，香水100mL[E2]；未成年旅客设备1个，香水50mL[E3]。'
    assert not missing_limits(good,checks,{'E1','E2','E3'})
    assert missing_limits(good.replace('香水100mL[E2]','香水50mL[E2]'),checks,{'E1','E2','E3'})


def test_lower_bound_question_still_requires_applicable_frequency():
    checks=rule_checks('设备下限？',{},[Evidence('E1',hit(text='设备至少2个；每周一次。'))],{})
    assert missing_limits('设备至少2个。[E1]',checks,{'E1'})
    assert not missing_limits('设备至少2个，每周一次。[E1]',checks,{'E1'})
