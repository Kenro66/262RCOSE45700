"""Independent reproductions of the six PR104 review findings."""
import pytest

from app.qa.agent.completeness import missing_limits, number, rule_checks
from app.qa.citation import Evidence
from test_agent_graph import hit, document


@pytest.mark.parametrize('trusted_alternative', [False, True])
def test_unselected_same_item_alternative_needs_applicability_support(trusted_alternative):
    evidence = [Evidence('E1', hit(text='旅客香水最多100mL。')),
                Evidence('E2', hit(2, text='离岛免税购物香水最多200mL。'))]
    audit = {'core_support': [{'chunk_id': 'chunk_1'}], 'applicability': {
        'status': 'supported',
        'support': [{'chunk_id': 'chunk_2'}] if trusted_alternative else []}}
    checks = rule_checks('旅客香水限量？', {}, evidence, audit)
    assert bool(missing_limits('香水最多100mL。[E1]', checks, {'E1'})) == trusted_alternative
    assert {c['chunk_id'] for c in checks} == ({'chunk_1', 'chunk_2'} if trusted_alternative else {'chunk_1'})


def test_wrong_same_item_upper_limit_cannot_hide_behind_one_correct_sentence():
    checks = rule_checks('香水限量？', {}, [Evidence('E1', hit(text='香水最多100mL，烟液最多50mL。'))], {})
    assert missing_limits('香水最多100mL。[E1] 香水最多50mL。[E1]', checks, {'E1'})
    assert not missing_limits('香水最多100mL。[E1]', checks, {'E1'})


@pytest.mark.parametrize('different_direction', [False, True])
def test_equal_text_different_jurisdictions_cannot_share_quantity(different_direction):
    evidence = [Evidence('E1', hit(text='设备最多2个。')), Evidence('E2', hit(2, text='设备最多2个。'))]
    docs = {'doc_1': document(), 'doc_2': document(2, country='CN' if different_direction else 'KR',
                                                 direction='OUTBOUND' if different_direction else 'INBOUND')}
    checks = rule_checks('比较中国与韩国海关的设备限量。', {}, evidence, {}, docs)
    assert missing_limits('中国设备最多2个。[E1] 韩国允许携带设备。[E2]', checks, {'E1', 'E2'})
    assert not missing_limits('中国设备最多2个。[E1] 韩国设备最多2个。[E2]', checks, {'E1', 'E2'})


def test_source_parenthetical_comma_keeps_cartridge_requirement():
    checks = rule_checks('카트리지 한도는?', {}, [Evidence('E1', hit(text='카트리지(기기, 일회용 포함) 1개.'))], {})
    assert checks and missing_limits('카트리지 면세 가능.[E1]', checks, {'E1'})
    assert not missing_limits('카트리지1개.[E1]', checks, {'E1'})


@pytest.mark.parametrize('text,value', [('五万', '50000'), ('一万二千', '12000'), ('万', '10000')])
def test_chinese_wan_amount_is_required(text, value):
    assert number(text) == value
    checks = rule_checks('现金限额？', {}, [Evidence('E1', hit(text=f'现金最多{text}元。'))], {})
    assert checks and missing_limits('现金可以携带。[E1]', checks, {'E1'})
    assert not missing_limits(f'现金最多{value}元。[E1]', checks, {'E1'})


def test_korean_combined_range_binds_both_quantities_and_local_polarity():
    checks = rule_checks('향수 한도는?', {}, [Evidence('E1', hit(text='향수至少50mL，향수最多100mL。'))], {})
    assert not missing_limits('향수는 50mL 이상 100mL 이하입니다.[E1]', checks, {'E1'})
    assert missing_limits('향수는 50mL 이상 100mL 이상입니다.[E1]', checks, {'E1'})
