"""No real requests; source-preserving adapter recovery and non-guessing gates."""

import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'scripts'))
from agent_condition_recovery import recover_mapping  # noqa: E402
from issue48_formal_pipeline import map_formal  # noqa: E402


def q(field, kind='text', options=None):
    return {'field': field, 'type': kind, 'options': options or [], 'question': 'Synthetic field'}


@pytest.mark.parametrize('question,requested,expected', [
    ('韩国入境时带香水，额度是多少？', [q('destination_country', 'select', ['CN', 'KR']), q('direction', 'select', ['INBOUND', 'OUTBOUND'])], {'destination_country': 'KR', 'direction': 'INBOUND'}),
    ('한국에 향수를 가지고 입국합니다. 면세 한도는?', [q('item_name')], {'item_name': '향수'}),
])
def test_recovers_only_requested_explicit_original_facts(question, requested, expected):
    result, audit = recover_mapping({'qid': 'DEV001', 'question': question}, {'questions': requested}, map_formal)
    assert result == expected
    assert all(d['source'] == 'question' and d['source_text'] == question for d in audit['decisions'])


@pytest.mark.parametrize('question,requested', [
    ('我在中国机场过境，是否算入境？', [q('direction', 'select', ['INBOUND', 'OUTBOUND'])]),
    ('한국에 향수를 가지고 입국합니다.', [q('destination_country', 'select', ['中国', '韩国'])]),
    ('我带香水，适用什么规定？', [q('item_name'), q('age')]),
    ('不是入境中国，携带规定是什么？', [q('direction', 'select', ['INBOUND', 'OUTBOUND'])]),
    ('我是普通职员，能适用乘务员规则吗？', [q('traveler_status')]),
])
def test_ambiguity_unknown_facts_and_noncanonical_options_remain_blocked(question, requested):
    result, _ = recover_mapping({'qid': 'DEV002', 'question': question}, {'questions': requested}, map_formal)
    assert result is None


def test_explicit_semantic_hold_is_never_overridden():
    original = lambda *_: (None, {'unmapped': [{'field': 'direction', 'reason': 'SEMANTIC_HOLD'}]})
    result, audit = recover_mapping({'question': '韩国入境规定是什么？'},
                                     {'questions': [q('direction')]}, original)
    assert result is None and audit['unmapped'][0]['reason'] == 'SEMANTIC_HOLD'
