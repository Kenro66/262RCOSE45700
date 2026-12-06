"""Exact follow-up review cases, with safety counterexamples."""
import pytest

from app.qa.agent.completeness import missing_limits, number, rule_checks
from app.qa.citation import Evidence
from test_agent_graph import hit


def test_korean_original_non_exceedance_is_upper_bound():
    checks = rule_checks('향수 한도는?', {}, [Evidence('E1', hit(text='향수는 100mL를 초과하지 않습니다.'))], {})
    assert checks
    assert not missing_limits('향수100mL 이하입니다.[E1]', checks, {'E1'})
    assert missing_limits('향수100mL 초과 반입이 가능합니다.[E1]', checks, {'E1'})


@pytest.mark.parametrize('selected', ['chunk_1', 'chunk_2'])
def test_untrusted_ambiguous_identity_cannot_invalidate_accepted_rule(selected):
    ev = [Evidence('E1', hit(text='设备最多2个。')), Evidence('E2', hit(2, text='（1）普通旅客设备3个。\n（2）乘务员设备1个。'))]
    checks = rule_checks('设备限量？', {}, ev, {'core_support':[{'chunk_id':selected}]})
    if selected == 'chunk_1':
        assert checks and not missing_limits('设备最多2个。[E1]', checks, {'E1'})
    else:
        assert any(c.get('binding_error') for c in checks)
        assert missing_limits('设备最多2个。[E1]', checks, {'E1'})


@pytest.mark.parametrize('definition,age,answered', [
    ('年满18岁为成年旅客。', '30岁', True),
    ('年满18岁为成年旅客。', '30', True),
    ('19세 이상이면 성인.', '30세', True),
    ('', '30岁', False),
    ('年满18岁为成年旅客。年满19岁为成年旅客。', '30岁', False),
    ('年满18岁为成年旅客。', '17岁', False),
])
def test_numeric_age_requires_explicit_unambiguous_source_definition(definition, age, answered):
    source = definition+'\n（1）成年旅客设备2个。\n（2）未成年旅客设备1个。'
    checks = rule_checks('设备限量？', {'age':age}, [Evidence('E1', hit(text=source))], {})
    assert checks
    assert bool(missing_limits('设备2个。[E1]', checks, {'E1'})) != answered


def test_frequency_only_regional_override_retains_quantity():
    source = '烟具2个；每周2次。其中，自香港进境烟具每周1次。'
    checks = rule_checks('从香港入境，烟具限量？', {}, [Evidence('E1', hit(text=source))], {})
    assert any(a['kind']=='measure' and a['value']=='2' for c in checks for a in c['required_limits'])
    assert missing_limits('烟具每周1次。[E1]', checks, {'E1'})
    assert not missing_limits('烟具2个，每周1次。[E1]', checks, {'E1'})


def test_opposite_bound_requires_its_own_citation_not_another_sentence():
    ev = [Evidence('E1', hit(text='设备至少3个。')), Evidence('E2', hit(2, text='设备最多3个。'))]
    checks = rule_checks('设备限量？', {}, ev, {})
    good = '设备至少3个[E1]，设备最多3个[E2]。'
    assert not missing_limits(good, checks, {'E1','E2'})
    assert not missing_limits('设备至少3个且最多3个[E1][E2]。', checks, {'E1','E2'})
    assert missing_limits(good+'设备最多3个[E1]。', checks, {'E1','E2'})
    assert missing_limits(good+'设备至少3个[E2]。', checks, {'E1','E2'})


@pytest.mark.parametrize('value', ['-3', '−3'])
def test_nonmetric_negative_quantity_cannot_equal_positive_limit(value):
    checks = rule_checks('设备限量？', {}, [Evidence('E1', hit(text='设备最多3个。'))], {})
    assert missing_limits(f'设备最多{value}个。[E1]', checks, {'E1'})
    assert missing_limits(f'设备最多3个[E1]。设备最多{value}个[E1]。', checks, {'E1'})


@pytest.mark.parametrize('period,parsed', [('열두','12'), ('십이','12'), ('12','12'), ('이십삼','23')])
def test_compound_korean_frequency_period_is_not_silently_truncated(period, parsed):
    assert number(period) == parsed
    checks = rule_checks('장비 한도는?', {}, [Evidence('E1', hit(text=f'장비3개; {period}주 내 두 번.'))], {})
    assert any(a['kind']=='frequency' and a['period']==parsed for c in checks for a in c['required_limits'])
    assert missing_limits('장비3개, 2주 내 두 번.[E1]', checks, {'E1'})
    assert not missing_limits(f'장비3개, {period}주 내 두 번.[E1]', checks, {'E1'})
