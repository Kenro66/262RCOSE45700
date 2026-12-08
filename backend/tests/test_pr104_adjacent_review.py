"""Adjacent review counterexamples after 1da3fd8."""
import pytest

from app.contracts import ChatStatus
from app.qa.agent.completeness import age_scope, missing_limits, rule_checks
from app.qa.citation import Evidence
from test_agent_graph import hit
from test_agent_completeness import LimitLLM, run_rule, generated


@pytest.mark.parametrize('unit', ['个', 'kg'])
def test_range_dash_is_not_a_negative_sign(unit):
    checks = rule_checks('设备免税上限？', {}, [Evidence('E1', hit(text=f'设备免税数量为1-3{unit}。'))], {})
    assert checks and all(not a.get('value', '').startswith('-') for c in checks for a in c['required_limits'])
    assert not missing_limits(f'设备最多3{unit}。[E1]', checks, {'E1'})
    assert missing_limits(f'设备最多-3{unit}。[E1]', checks, {'E1'})
    assert missing_limits(f'设备最多−3{unit}。[E1]', checks, {'E1'})


@pytest.mark.parametrize('item', ['茶叶', '咖啡豆', '红茶'])
def test_untrusted_identity_table_cannot_override_accepted_noncanonical_item(item):
    ev = [Evidence('E1', hit(text=f'{item}最多2千克。')),
          Evidence('E2', hit(2, text=f'（1）普通旅客{item}3千克。\n（2）乘务员{item}1千克。'))]
    checks = rule_checks(f'{item}限量？', {}, ev, {'core_support':[{'chunk_id':'chunk_1'}]})
    assert checks and not missing_limits(f'{item}最多2千克。[E1]', checks, {'E1'})
    assert missing_limits(f'{item}可以免税。[E1]', checks, {'E1'})


@pytest.mark.parametrize('trusted,same_document,works', [(True,True,True),(False,True,False),(True,False,False)])
def test_age_definition_must_be_accepted_and_from_the_same_document(trusted, same_document, works):
    limits = hit(text='（1）成年旅客设备2个。\n（2）未成年旅客设备1个。')
    definition = hit(2, text='年满18岁为成年旅客。')
    if same_document:
        definition = definition.model_copy(update={'document_id':limits.document_id})
    ev = [Evidence('E1', limits), Evidence('E2', definition)]
    audit = {'core_support':[{'chunk_id':'chunk_1'}],
             'definitions':{'status':'supported' if trusted else 'missing', 'support':[{'chunk_id':'chunk_2'}]}}
    checks = rule_checks('设备限量？', {'age':'30岁'}, ev, audit)
    assert checks and bool(missing_limits('设备2个。[E1]', checks, {'E1'})) != works


@pytest.mark.parametrize('age', ['不是成年人','并非成年旅客','성인이 아닙니다'])
@pytest.mark.asyncio
async def test_negated_age_is_not_affirmative_adulthood(age):
    assert age_scope(age) == ''
    llm = LimitLLM('设备2个。', '设备2个。[E1]')
    result, _ = await run_rule('中国入境设备限量？', '（1）成年旅客设备2个。\n（2）未成年旅客设备1个。',
                               llm, conditions={'age':age})
    assert result.response.status != ChatStatus.ANSWERED
    assert len(generated(llm)) <= 2


def test_negated_age_in_question_cannot_become_adult_scope():
    checks = rule_checks('不是成年人，设备限量？', {}, [Evidence('E1', hit(text='成年旅客设备2个。'))], {})
    assert checks and missing_limits('设备2个。[E1]', checks, {'E1'})
