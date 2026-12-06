"""Safety boundaries required by the changed-line CI coverage gate."""
from datetime import date

import pytest

from app.qa.agent.completeness import (
    applicable_branch, bound_units, conflicting_direction, missing_limits,
    number, repealed, rule_checks,
)
from app.qa.citation import Evidence
from test_agent_graph import hit


def test_unrecognized_number_and_invalid_repeal_date_do_not_invent_facts():
    assert number('万') is None
    assert not repealed('2024年13月40日废止', date(2026, 12, 6))


@pytest.mark.parametrize('origin,question,expected', [
    ('HK', '烟具限量？', 'HK_MO'),
    ('NON_HK_MO', '烟具限量？', 'NON_HK_MO'),
    ('', '홍콩에서 입국할 때 烟具限量？', 'HK_MO'),
    ('', '한국에서 입국할 때 烟具限量？', 'NON_HK_MO'),
])
def test_explicit_departure_aliases_and_korean_origins_select_only_their_branch(origin, question, expected):
    _, scope, missing = applicable_branch('烟具2个。其中，自香港进境烟具1个。', question,
                                          {'departure_region': origin})
    assert scope == expected and not missing


def test_identity_mentioned_in_body_cannot_be_assumed_to_label_entire_row():
    rows, unresolved = bound_units('设备限量？', {'traveler_status': '特殊身份'},
                                  ['设备2个；特殊身份另有规定。'])
    assert not rows and unresolved


def test_unrequested_frequency_subject_and_new_role_do_not_inherit_equipment_limit():
    checks = rule_checks('设备限量？', {}, [Evidence('E1', hit(
        text='设备2个；设备规定：现金每月三次；乘务员现金每周一次。'))], {})
    assert checks and all(a['kind'] == 'measure' for c in checks for a in c['required_limits'])
    assert not missing_limits('设备2个。[E1]', checks, {'E1'})


def test_lower_bound_reversal_is_detected_and_period_changes_are_not_polarity_conflicts():
    checks = rule_checks('设备限量？', {}, [Evidence('E1', hit(text='设备至少3个。'))], {})
    assert missing_limits('设备少于3个。[E1]', checks, {'E1'})
    required = {'kind': 'frequency', 'unit': 'day', 'period': '1', 'count': '1', 'relation': 'max'}
    other = {**required, 'period': '2', 'relation': 'greater'}
    assert not conflicting_direction(required, other)
    assert conflicting_direction({'kind': 'measure', 'unit': 'count', 'value': '3', 'relation': 'less'},
                                 {'kind': 'measure', 'unit': 'count', 'value': '3', 'relation': 'greater'})


def test_legacy_string_subject_checks_still_require_the_named_item():
    checks = rule_checks('设备限量？', {}, [Evidence('E1', hit(text='设备2个。'))], {})
    checks[0]['required_subjects'] = 'device'
    assert not missing_limits('设备2个。[E1]', checks, {'E1'})
    assert missing_limits('现金2美元。[E1]', checks, {'E1'})
